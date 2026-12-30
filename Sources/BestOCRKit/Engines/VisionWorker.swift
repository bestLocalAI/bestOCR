import Darwin
import Foundation
import os
import Vision

/// Both shipped executables can re-exec themselves as a single-page worker.
/// No extra binary, PATH search or user-provided command is needed.
enum VisionWorker {
    static let flag = "--bestocr-vision-page-v1"
    static let executable = OSAllocatedUnfairLock<URL?>(initialState: nil)

    static func timeout(_ env: [String: String]) -> TimeInterval {
        guard let raw = env["BESTOCR_VISION_TIMEOUT"], let seconds = Double(raw),
              seconds.isFinite, (0.001...86_400).contains(seconds) else { return 60 }
        return seconds
    }

    static func perform(_ url: URL, languages: [String]) throws -> String {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = true
        request.recognitionLanguages = languages
        try VNImageRequestHandler(url: url).perform([request])
        return (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: "\n")
    }

    static func recognize(_ url: URL, languages: [String], host: URL?,
                          timeout: TimeInterval) async throws -> String {
        // Keep blocking process waits off Swift's cooperative executor.
        try await withCheckedThrowingContinuation { continuation in
            DispatchQueue.global(qos: .userInitiated).async {
                continuation.resume(with: Result {
                    guard let host else {
                        return try embedded(url, languages: languages, timeout: timeout)
                    }
                    let output = try Subprocess.run(
                        host, arguments: [flag, url.path] + languages,
                        timeout: timeout, isolatedWorker: true)
                    guard output.exitCode == 0 else {
                        throw WorkerError.failed(output.exitCode)
                    }
                    // An empty string is a valid blank page. An empty pipe is not.
                    return try JSONDecoder().decode(String.self, from: Data(output.stdout.utf8))
                })
            }
        }
    }

    enum WorkerError: LocalizedError {
        case failed(Int32)
        var errorDescription: String? {
            switch self {
            case .failed(let status): "Vision worker failed (exit \(status))"
            }
        }
    }

    // A library client that has not registered its executable cannot be
    // re-launched safely. Bound the caller's wait and allow at most one
    // unfinished framework call. Never queue more work behind a stuck request.
    private static let slot = DispatchSemaphore(value: 1)

    private static func embedded(_ url: URL, languages: [String],
                                 timeout: TimeInterval) throws -> String {
        let deadline = DispatchTime.now() + timeout
        guard slot.wait(timeout: deadline) == .success else {
            throw Subprocess.TimeoutError(seconds: timeout)
        }
        let result = OSAllocatedUnfairLock<Result<String, Error>?>(initialState: nil)
        let finished = DispatchSemaphore(value: 0)
        DispatchQueue(label: "bestocr.vision.embedded").async {
            defer { slot.signal() }
            let value = Result { try perform(url, languages: languages) }
            result.withLock { $0 = value }
            finished.signal()
        }
        guard finished.wait(timeout: deadline) == .success,
              let value = result.withLock({ $0 }) else {
            throw Subprocess.TimeoutError(seconds: timeout)
        }
        return try value.get()
    }
}

extension VisionEngine {
    /// Call first in a CLI entry point that can also serve as a Vision worker.
    /// An ordinary invocation registers this executable and returns. The private
    /// worker invocation exits before argument parsing, logging or MCP startup.
    public static func enableWorker() {
        let args = CommandLine.arguments.dropFirst()
        guard args.first == VisionWorker.flag else {
            VisionWorker.executable.withLock { $0 = Bundle.main.executableURL }
            return
        }
        guard args.count >= 3 else { exit(64) }
        do {
            let image = URL(fileURLWithPath: args[args.startIndex + 1])
            let text = try VisionWorker.perform(image, languages: Array(args.dropFirst(2)))
            try FileHandle.standardOutput.write(contentsOf: JSONEncoder().encode(text))
            exit(0)
        } catch {
            // Avoid forwarding framework diagnostics with input paths or text.
            exit(1)
        }
    }
}

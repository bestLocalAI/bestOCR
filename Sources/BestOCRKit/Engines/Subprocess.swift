import Darwin
import Foundation

/// Minimal subprocess runner with timeout — the shared mechanism for CLI-tool
/// engines (tesseract now; external protocol-v1 adapters in M2).
public enum Subprocess {
    public struct Result: Sendable {
        public let stdout: String
        public let stderr: String
        public let exitCode: Int32
    }

    public struct TimeoutError: Error, LocalizedError {
        public let seconds: TimeInterval
        public var errorDescription: String? { "process timed out after \(Int(seconds))s" }
    }

    /// NSLock-guarded byte box so pipe reads satisfy strict concurrency.
    private final class DataBox: @unchecked Sendable {
        private let lock = NSLock()
        private var data = Data()
        func set(_ d: Data) { lock.lock(); data = d; lock.unlock() }
        func get() -> Data { lock.lock(); defer { lock.unlock() }; return data }
    }

    public static func run(_ executable: URL, arguments: [String],
                           timeout: TimeInterval = 120) throws -> Result {
        try run(executable, arguments: arguments, timeout: timeout, isolatedWorker: false)
    }

    static func run(_ executable: URL, arguments: [String], timeout: TimeInterval,
                    isolatedWorker: Bool) throws -> Result {
        let process = Process()
        process.executableURL = executable
        process.arguments = arguments
        let outPipe = Pipe(), errPipe = Pipe()
        process.standardOutput = outPipe
        process.standardError = errPipe

        if isolatedWorker { process.standardInput = FileHandle.nullDevice }
        let done = DispatchSemaphore(value: 0)
        process.terminationHandler = { _ in done.signal() }
        // A launch failure must not leave readers blocked on unopened pipes.
        try process.run()

        let outBox = DataBox(), errBox = DataBox()
        let readGroup = DispatchGroup()
        // Drain both pipes concurrently so a chatty child never deadlocks on
        // a full pipe buffer before we observe termination.
        // Each on a queue of its own: when every thread of the shared pool waits
        // in this function, a block on a global queue never starts, and all of
        // them wait forever.
        readGroup.enter()
        DispatchQueue(label: "bestocr.subprocess.stdout").async {
            outBox.set(outPipe.fileHandleForReading.readDataToEndOfFile())
            readGroup.leave()
        }
        readGroup.enter()
        DispatchQueue(label: "bestocr.subprocess.stderr").async {
            errBox.set(errPipe.fileHandleForReading.readDataToEndOfFile())
            readGroup.leave()
        }

        let deadline = DispatchTime.now() + timeout
        if done.wait(timeout: deadline) == .timedOut {
            if isolatedWorker {
                // This child only runs one synchronous framework call. It may
                // not respond to cancellation, and has no artifacts to flush.
                if process.isRunning { _ = kill(process.processIdentifier, SIGKILL) }
                _ = done.wait(timeout: .now() + 1)
            } else {
                process.terminate()
            }
            throw TimeoutError(seconds: timeout)
        }
        if isolatedWorker {
            guard readGroup.wait(timeout: deadline) == .success else {
                throw TimeoutError(seconds: timeout)
            }
        } else {
            readGroup.wait()
        }
        return Result(stdout: String(data: outBox.get(), encoding: .utf8) ?? "",
                      stderr: String(data: errBox.get(), encoding: .utf8) ?? "",
                      exitCode: process.terminationStatus)
    }
}

import BestOCRKit
import Foundation
import Darwin

private typealias Bridge = ParagraphFusionBridge

private enum FusionError: Error {
    case usage, outputExists, workerFailed, timedOut, invalidResponse
}

private struct Worker: Sendable {
    let python: URL
    let scripts: URL
    let temp: URL
    let backend: String
    var pdf: URL { temp.appendingPathComponent("input.pdf") }

    // Never interpolate file names in a shell. The private temp directory
    // holds both the input snapshot and bounded, single-flight worker output.
    private func call(_ name: String, _ args: [String], allowKey: Bool = false) async throws -> Data {
        try Task.checkCancellation()
        let file = temp.appendingPathComponent(UUID().uuidString)
        try Data().write(to: file, options: .withoutOverwriting)
        defer { try? FileManager.default.removeItem(at: file) }
        let output = try FileHandle(forWritingTo: file)
        defer { try? output.close() }
        let process = Process()
        process.executableURL = python
        process.arguments = ["-E", "-s", scripts.appendingPathComponent(name).path] + args
        var env = ProcessInfo.processInfo.environment
        if !allowKey { env.removeValue(forKey: "OMLX_API_KEY") }
        process.environment = env
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        process.standardInput = FileHandle.nullDevice
        try process.run()
        let deadline = ContinuousClock.now.advanced(by: .seconds(420))
        do {
            while process.isRunning {
                guard try output.offset() <= 64 * 1024 * 1024 else { throw FusionError.invalidResponse }
                guard ContinuousClock.now < deadline else { throw FusionError.timedOut }
                try await Task.sleep(for: .milliseconds(50))
            }
        } catch {
            if process.isRunning { process.terminate() }
            throw error
        }
        if name == "run.py", process.terminationStatus == 2 {
            throw Bridge.Failure.incompleteOutput
        }
        guard process.terminationStatus == 0 else { throw FusionError.workerFailed }
        guard try output.offset() <= 64 * 1024 * 1024 else { throw FusionError.invalidResponse }
        return try Data(contentsOf: file)
    }

    func fuse(_ request: Data, plan: Bool) async throws -> Data {
        let input = temp.appendingPathComponent("request.json")
        try request.write(to: input, options: .atomic)
        return try await call("run.py", [pdf.path, input.path] + (plan ? ["--plan"] : []))
    }

    func document(_ audit: Data) async throws -> Data {
        let input = temp.appendingPathComponent("fusion.json")
        try audit.write(to: input, options: .withoutOverwriting)
        return try await call("document.py", [input.path])
    }

    private struct RawReceipt: Decodable {
        let engine, platform, model, runtime, quant, text: String
        let dpi: Int
        let degenerate: Bool
    }

    func recognize(_ page: Int) async throws -> Bridge.Receipt? {
        do {
            let data = try await call("local_ocr.py", [pdf.path, String(page), backend],
                                      allowKey: backend != "tesseract")
            let r = try JSONDecoder().decode(RawReceipt.self, from: data)
            // A mismatched local engine is a protocol error, not an invitation to
            // relabel the response as the selected backend or silently retry it.
            switch (backend, r.platform, r.engine) {
            case ("tesseract", "tesseract", "tesseract"),
                 ("glm", "omlx", "vlm.glm-ocr"),
                 ("ovis", "omlx", "vlm.ovisocr2"):
                break
            default:
                throw Bridge.Failure.invalidReceipt
            }
            return try Bridge.Receipt(engine: r.engine, platform: r.platform,
                                      model: r.model, runtime: r.runtime, quant: r.quant,
                                      dpi: r.dpi, text: r.text, degenerate: r.degenerate)
        } catch is CancellationError {
            throw CancellationError()
        } catch Bridge.Failure.invalidReceipt {
            throw Bridge.Failure.invalidReceipt
        } catch {
            FileHandle.standardError.write(Data("Page \(page): local OCR unavailable\n".utf8))
            return nil
        }
    }
}

@main
struct ParagraphFusionCLI {
    static func main() async {
        do {
            try await run()
        } catch Bridge.Failure.incompleteOutput {
            FileHandle.standardError.write(Data("Incomplete transcription. No document delivered.\n".utf8))
            exit(2)
        } catch Bridge.Failure.degradedTriage {
            FileHandle.standardError.write(Data("Triage unavailable. Check the PDF and pdftotext.\n".utf8))
            exit(1)
        } catch {
            FileHandle.standardError.write(Data("Local fusion failed. Check inputs and worker installation.\n".utf8))
            exit(1)
        }
    }

    static func selectedPages(_ value: String) throws -> [Int] {
        let pages = try value.split(separator: ",", omittingEmptySubsequences: false).map { token in
            guard let page = Int(token), page > 0, String(page) == token else { throw FusionError.usage }
            return page
        }
        guard !pages.isEmpty, Set(pages).count == pages.count else { throw FusionError.usage }
        return pages.sorted()
    }

    static func run() async throws {
        let args = CommandLine.arguments
        guard args.count == 6 || (args.count == 8 && args[6] == "--pages"),
              ["tesseract", "glm", "ovis"].contains(args[5]),
              args[1].hasPrefix("/"), args[2].hasPrefix("/") else {
            FileHandle.standardError.write(Data(
                "Usage: bestocr-fuse /absolute/python /absolute/tools/paragraph-fusion input.pdf new-output-dir tesseract|glm|ovis [--pages 2,4]\n".utf8))
            throw FusionError.usage
        }
        let selection = args.count == 8 ? try selectedPages(args[7]) : nil
        let fm = FileManager.default
        let dest = URL(fileURLWithPath: args[4])
        guard !fm.fileExists(atPath: dest.path) else { throw FusionError.outputExists }
        let temp = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let permissions: [FileAttributeKey: Any] = [.posixPermissions: 0o700]
        try fm.createDirectory(at: temp, withIntermediateDirectories: false, attributes: permissions)
        defer { try? fm.removeItem(at: temp) }
        let worker = Worker(python: URL(fileURLWithPath: args[1]),
                            scripts: URL(fileURLWithPath: args[2]), temp: temp, backend: args[5])
        let source = URL(fileURLWithPath: args[3]).resolvingSymlinksInPath()
        try fm.copyItem(at: source, to: worker.pdf)
        let report = TriageProbe.run(inputPath: worker.pdf.path, pages: selection)
        let result = try await Bridge.execute(report: report, requestedPages: selection) { data, plan in
            try await worker.fuse(data, plan: plan)
        } recognize: { page, _ in
            try await worker.recognize(page)
        }
        let audit = try JSONDecoder().decode(Bridge.Response.self, from: result)
        let data = try await worker.document(result)
        let document = try JSONDecoder().decode(BestOCRDocument.self, from: data)
        try document.validate(against: audit)
        try Task.checkCancellation()
        try fm.createDirectory(at: dest, withIntermediateDirectories: false, attributes: permissions)
        try result.write(to: dest.appendingPathComponent("fusion.json"), options: .withoutOverwriting)
        try data.write(to: dest.appendingPathComponent("document.json"), options: .withoutOverwriting)
        try Data(document.markdown.utf8).write(to: dest.appendingPathComponent("transcript.md"),
                                               options: .withoutOverwriting)
        print("Review pages: \(document.pages.filter { $0.review }.map(\.page))")
    }
}

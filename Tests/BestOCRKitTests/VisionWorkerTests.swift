import Darwin
import Foundation
import Testing
@testable import BestOCRKit

struct VisionWorkerTests {
    private func worker(in directory: URL, _ source: String) throws -> URL {
        let script = directory.appendingPathComponent("test worker")
        try ("#!/bin/sh\n" + source + "\n").write(to: script, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: script.path)
        return script
    }

    @Test func invalidTimeoutsDoNotDisableTheDeadline() {
        for value in ["", "NaN", "inf", "-1", "0", "1e300", "unlimited"] {
            #expect(VisionWorker.timeout(["BESTOCR_VISION_TIMEOUT": value]) == 60)
        }
        #expect(VisionWorker.timeout(["BESTOCR_VISION_TIMEOUT": "2.5"]) == 2.5)
    }

    @Test func preservesTextLanguagesAndPageNumbers() async throws {
        let dir = try Fixtures.tempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let script = try worker(in: dir, #"""
            test "$1" = "--bestocr-vision-page-v1" || exit 66
            test "$3" = "en-US" && test "$4" = "zh-Hant" || exit 67
            case "$2" in
              *"image file"*) printf '%s' '"First\n第二行"' ;;
              *) printf '%s' '""' ;;
            esac
            """#)
        let result = try await VisionEngine(worker: script, timeout: 5).recognize(
            OCRRequest(pages: [.init(pageNumber: 4, url: dir.appendingPathComponent("image file.png")),
                               .init(pageNumber: 7, url: dir.appendingPathComponent("blank.png"))],
                       languages: ["en", "zh-Hant"]))
        #expect(result.pages.map(\.text) == ["First\n第二行", ""])
        #expect(result.pages.map(\.page) == [4, 7])
        #expect(result.condition.platform == "vision")
    }

    @Test func failedOrEmptyWorkerCannotBecomeABlankPage() async throws {
        let dir = try Fixtures.tempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        for source in ["exit 0", "echo sensitive >&2; exit 1", "printf 'not JSON'"] {
            let script = try worker(in: dir, source)
            do {
                _ = try await VisionEngine(worker: script, timeout: 5).recognize(
                    OCRRequest(pages: [.init(pageNumber: 9, url: dir)]))
                Issue.record("expected a page failure")
            } catch let error as OCREngineError {
                #expect(error.engine == "vision")
                #expect(error.message.contains("page 9"))
                #expect(!error.message.contains("sensitive"))
            }
        }
    }

    @Test(.timeLimit(.minutes(1)))
    func timedOutChildIsGoneAndEarlierPagesAreNotReturnedAsSuccess() async throws {
        let dir = try Fixtures.tempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let script = try worker(in: dir, #"""
            case "$2" in
              *first) printf '%s' '"first page"' ;;
              *) trap '' TERM; echo $$ > "$2"; exec /bin/sleep 30 ;;
            esac
            """#)
        let pidFile = dir.appendingPathComponent("pid")
        let engine = VisionEngine(worker: script, timeout: 1)
        let start = ContinuousClock.now
        do {
            _ = try await engine.recognize(OCRRequest(pages: [
                .init(pageNumber: 3, url: dir.appendingPathComponent("first")),
                .init(pageNumber: 8, url: pidFile),
            ]))
            Issue.record("expected timeout")
        } catch let error as OCREngineError {
            #expect(error.engine == "vision")
            #expect(error.message.contains("page 8"))
            #expect(error.message.contains("timed out"))
        }
        #expect(start.duration(to: .now) < .seconds(10))
        let pid = try #require(Int32(String(contentsOf: pidFile, encoding: .utf8)
            .trimmingCharacters(in: .whitespacesAndNewlines)))
        let gone = kill(pid, 0) == -1 && errno == ESRCH
        #expect(gone)
    }

    @Test func timeoutFallsBackInAutoAndIsReportedByConsensus() async throws {
        let dir = try Fixtures.tempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let script = try worker(in: dir, "exec /bin/sleep 30")
        let registry = EngineRegistry(engines: [
            VisionEngine(worker: script, timeout: 0.25),
            StubEngine(id: "A", availability: .available, text: "hello"),
            StubEngine(id: "B", availability: .available, text: "hello"),
        ])
        let png = try Fixtures.textImage("hello")
        defer { try? FileManager.default.removeItem(at: png.deletingLastPathComponent()) }
        let log = RunLog(fileURL: dir.appendingPathComponent("runlog.jsonl"))
        let auto = try await RunPipeline.executeAuto(
            inputPath: png.path, dpi: 150, pageSpec: "", languages: [],
            docType: "screenshot", priority: .balanced, needsMath: false,
            outDir: dir.appendingPathComponent("auto"), registry: registry,
            evidence: EvidenceStore(rows: []), runLog: log)
        #expect(auto.result.engineID == "A")
        #expect(auto.attempts.first?.engineID == "vision")
        #expect(auto.attempts.first?.failure?.contains("timed out") == true)
        let consensus = try await ConsensusPipeline.execute(
            inputPath: png.path, engineIDs: ["vision", "A", "B"], dpi: 150,
            pageSpec: "", languages: [], docType: "test", outDir: dir.appendingPathComponent("consensus"),
            registry: registry, runLog: log)
        #expect(consensus.engines == ["A", "B"])
        #expect(consensus.skipped["vision"]?.contains("page 1: timed out") == true)
    }
}

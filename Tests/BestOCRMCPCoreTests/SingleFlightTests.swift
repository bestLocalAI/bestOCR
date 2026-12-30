import Foundation
@testable import BestOCRKit
import Testing
@testable import BestOCRMCPCore

struct SingleFlightTests {
    @Test func serializesConcurrentWork() async throws {
        let gate = SingleFlight()
        let recorder = Recorder()
        await withTaskGroup(of: Void.self) { group in
            for i in 0..<5 {
                group.addTask {
                    _ = try? await gate.run {
                        await recorder.enter(i)
                        try await Task.sleep(for: .milliseconds(20))
                        await recorder.exit(i)
                        return i
                    }
                }
            }
        }
        #expect(await recorder.maxConcurrent == 1)
    }

    @Test(.timeLimit(.minutes(1)))
    func visionTimeoutReleasesAlreadyQueuedWork() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        let script = dir.appendingPathComponent("stuck")
        try "#!/bin/sh\nexec /bin/sleep 30\n".write(to: script, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: script.path)
        let gate = SingleFlight()
        let (started, ready) = AsyncStream<Void>.makeStream()
        let start = ContinuousClock.now
        let first = Task {
            try await gate.run {
                ready.yield()
                ready.finish()
                return try await VisionEngine(worker: script, timeout: 0.5).recognize(
                    OCRRequest(pages: [.init(pageNumber: 7, url: dir)]))
            }
        }
        for await _ in started { break }
        let second = try await gate.run { 42 }
        #expect(second == 42)
        #expect(start.duration(to: .now) < .seconds(10))
        do {
            _ = try await first.value
            Issue.record("expected Vision to time out")
        } catch let error as OCREngineError {
            #expect(error.message.contains("page 7: timed out"))
        }
    }

    @Test func failedOperationDoesNotWedgeQueue() async throws {
        let gate = SingleFlight()
        struct Boom: Error {}
        _ = try? await gate.run { () -> Int in throw Boom() }
        let value = try await gate.run { 42 }
        #expect(value == 42)
    }
}

actor Recorder {
    var active = 0
    var maxConcurrent = 0
    func enter(_ i: Int) { active += 1; maxConcurrent = max(maxConcurrent, active) }
    func exit(_ i: Int) { active -= 1 }
}

import Foundation
import Testing
@testable import BestOCRKit

struct SubprocessTests {
    /// Each run blocks its thread until the program ends. With the output read on a global queue, as many runs as there are
    /// cores left no thread for the reading, and all of them waited forever.
    @Test(.timeLimit(.minutes(2)))
    func moreRunsAtOnceThanCoresAllEnd() async throws {
        let count = ProcessInfo.processInfo.activeProcessorCount * 4
        let outputs = try await withThrowingTaskGroup(of: String.self) { group in
            for i in 0..<count {
                group.addTask { try Subprocess.run(URL(fileURLWithPath: "/bin/echo"), arguments: ["\(i)"]).stdout }
            }
            return try await group.reduce(into: Set<String>()) { $0.insert($1) }
        }
        #expect(outputs == Set((0..<count).map { "\($0)\n" }))
    }
}

import Foundation
import Testing
@testable import BestOCRKit

struct AdapterProbeDiagnosticTests {
    // A shell fixture speaks the probe protocol without importing any OCR tool.
    private func probe(_ body: String) throws -> EngineAvailability {
        let script = FileManager.default.temporaryDirectory
            .appendingPathComponent("bestocr-probe-\(UUID().uuidString).sh")
        defer { try? FileManager.default.removeItem(at: script) }
        try body.write(to: script, atomically: true, encoding: .utf8)
        return AdapterProtocolV1.probe(python: URL(fileURLWithPath: "/bin/sh"),
                                       script: script, tool: "fake", installHint: "pip install fake")
    }

    @Test func failedImportIsOneLineWithAbbreviatedHomePaths() throws {
        let availability = try probe(#"""
        cat <<'JSON'
        {"protocol":1,"ok":false,"reason":"ImportError: /Users/Test User/Library/site-packages/fake.py\r\nfrom '/home/demo/env/lib.so'\u2028failed"}
        JSON
        """#)
        #expect(availability == .unavailable(
            reason: "ImportError: ~/Library/site-packages/fake.py⏎from '~/env/lib.so'⏎failed",
            installHint: "pip install fake"))
    }

    @Test func abbreviatesStderrBeforeTakingItsTail() throws {
        // Cutting the original text at 200 characters would start partway through the account name.
        let name = String(repeating: "x", count: 189)
        let availability = try probe("""
        printf '/Users/SyntheticAccount/\(name)\\nbroken\\n' >&2
        exit 3
        """)
        #expect(availability == .unavailable(
            reason: "probe exited 3 without a protocol reply: ~/\(name)⏎broken",
            installHint: "pip install fake"))
    }

    @Test func preservesOrdinaryImportErrors() throws {
        let availability = try probe(#"""
        cat <<'JSON'
        {"protocol":1,"ok":false,"reason":"ModuleNotFoundError: No module named 'fake'"}
        JSON
        """#)
        #expect(availability == .unavailable(
            reason: "ModuleNotFoundError: No module named 'fake'", installHint: "pip install fake"))
    }
}

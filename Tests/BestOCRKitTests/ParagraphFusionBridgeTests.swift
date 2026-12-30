import Foundation
import XCTest
@testable import BestOCRKit

final class ParagraphFusionBridgeTests: XCTestCase {
    func testLocalCondition() {
        XCTAssertThrowsError(try ParagraphFusionBridge.Receipt(
            engine: "vlm.example", platform: "ollama", model: "fixture", runtime: "test",
            quant: "fake", dpi: 150, text: "abc", degenerate: false))
        XCTAssertNoThrow(try ParagraphFusionBridge.Receipt(
            engine: "vlm.example", platform: "omlx", model: "fixture", runtime: "test",
            quant: "fake", dpi: 150, text: "abc", degenerate: false))
    }

    func testMixedPlanSelectsOnlySuspect() async throws {
        let report = TriageProbe.measure(pages: [String(repeating: "word ", count: 60), "short"],
                                         config: .init())
        let first = """
        {"version":1,"pages":[
          {"page":1,"upstream":"text_direct","route":"render_suspect_pages","needs_ocr":true},
          {"page":2,"upstream":"ocr_full","route":"text_direct","needs_ocr":false}]}
        """
        let last = """
        {"version":1,"pages":[
          {"page":1,"upstream":"text_direct","route":"render_suspect_pages","needs_ocr":true,"review":true,"issues":[],"text":"A"},
          {"page":2,"upstream":"ocr_full","route":"text_direct","needs_ocr":false,"review":false,"issues":[],"text":"B"}]}
        """
        let response = try await ParagraphFusionBridge.execute(report: report) { bytes, planning in
            let object = try XCTUnwrap(JSONSerialization.jsonObject(with: bytes) as? [String: Any])
            let ocr = try XCTUnwrap(object["ocr"] as? [String: Any])
            XCTAssertEqual(ocr.keys.sorted(), planning ? [] : ["1"])
            return Data((planning ? first : last).utf8)
        } recognize: { number, route in
            XCTAssertEqual(number, 1)
            XCTAssertEqual(route.rawValue, "render_suspect_pages")
            return try ParagraphFusionBridge.Receipt(engine: "vlm.example", platform: "omlx", model: "fixture",
                             runtime: "test", quant: "test", dpi: 150, text: "A", degenerate: false)
        }
        XCTAssertEqual(response, Data(last.utf8))
    }

    func testWrongPageRejectedBeforeRecognition() async throws {
        let report = TriageProbe.measure(pages: ["short"], config: .init())
        do {
            _ = try await ParagraphFusionBridge.execute(report: report) { _, _ in
                Data(#"{"version":1,"pages":[{"page":2,"upstream":"ocr_full","route":"ocr_full","needs_ocr":true}]}"#.utf8)
            } recognize: { _, _ in
                XCTFail("Recognition should not run")
                return nil
            }
            XCTFail("Invalid page accepted")
        } catch ParagraphFusionBridge.Failure.invalidPlan {}
    }

    func testMissingScanBlocksDelivery() async throws {
        let report = TriageProbe.measure(pages: [""], config: .init())
        do {
            _ = try await ParagraphFusionBridge.execute(report: report) { _, _ in
                Data(#"{"version":1,"pages":[{"page":1,"upstream":"ocr_full","route":"ocr_full","needs_ocr":true,"text":"","review":true,"issues":["no_transcript"]}]}"#.utf8)
            } recognize: { _, _ in nil }
            XCTFail("Missing page accepted")
        } catch ParagraphFusionBridge.Failure.incompleteOutput {}
    }

    func testWrongScanTextOrSilentMissingReceiptRejected() async throws {
        let report = TriageProbe.measure(pages: [""], config: .init())
        for hasReceipt in [true, false] {
            do {
                _ = try await ParagraphFusionBridge.execute(report: report) { _, _ in
                    Data(#"{"version":1,"pages":[{"page":1,"upstream":"ocr_full","route":"ocr_full","needs_ocr":true,"text":"unrelated","review":false,"issues":[]}]}"#.utf8)
                } recognize: { _, _ in
                    guard hasReceipt else { return nil }
                    return try ParagraphFusionBridge.Receipt(
                        engine: "tesseract", platform: "tesseract", model: "eng",
                        runtime: "test", quant: "none", dpi: 200, text: "observed", degenerate: false)
                }
                XCTFail("Undisclosed scan substitution accepted")
            } catch ParagraphFusionBridge.Failure.incompleteOutput {}
        }
    }
}

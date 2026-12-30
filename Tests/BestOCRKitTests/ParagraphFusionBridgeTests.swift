import Foundation
import XCTest
@testable import BestOCRKit

// No shared state. SwiftPM may dispatch the async XCTest methods on different executors.
final class ParagraphFusionBridgeTests: XCTestCase, @unchecked Sendable {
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
          {"page":2,"upstream":"ocr_full","route":"text_direct","why":"usable_short_layer","needs_ocr":false}]}
        """
        let last = """
        {"version":1,"pages":[
          {"page":1,"upstream":"text_direct","route":"render_suspect_pages","needs_ocr":true,"review":false,"issues":[],"text":"A",
           "condition":{"engine":"vlm.example","platform":"omlx","model":"fixture","runtime":"test","quant":"test","dpi":150},
           "raw":[{"id":"n0"}],"removed":[],"ocr_blocks":[{"id":"o0","text":"A"}],"excluded":[],
           "items":[{"text":"A","source":"native_words_ocr_layout","refs":["n0"],"ocr":["o0"]}]},
          {"page":2,"upstream":"ocr_full","route":"text_direct","why":"usable_short_layer","needs_ocr":false,"review":false,"issues":[],"text":"B",
           "raw":[{"id":"n0"}],"removed":[],"ocr_blocks":[],"excluded":[],
           "items":[{"text":"B","source":"native","refs":["n0"],"ocr":[]}]}]}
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

    func testSuspectCannotBecomeDirectAndScanNeedsJustification() async throws {
        for text in ["short", String(repeating: "x + ", count: 150)] {
            let report = TriageProbe.measure(pages: [text], config: .init())
            let upstream = try XCTUnwrap(report.perPageRoutes["1"])
            XCTAssertNotEqual(upstream, "text_direct")
            do {
                _ = try await ParagraphFusionBridge.execute(report: report) { _, _ in
                    Data("""
                    {"version":1,"pages":[{"page":1,"upstream":"\(upstream)","route":"text_direct","needs_ocr":false}]}
                    """.utf8)
                } recognize: { _, _ in
                    XCTFail("No OCR should run on an invalid plan")
                    return nil
                }
                XCTFail("Silent downgrade accepted")
            } catch ParagraphFusionBridge.Failure.invalidPlan {}
        }
    }

    func testScanPassesThroughIgnoringFooterButRejectsStaleOrMissingOCR() async throws {
        let report = TriageProbe.measure(pages: ["8"], config: .init())
        let scan = """
        {"version":1,"pages":[{"page":1,"upstream":"ocr_full","route":"ocr_full","why":"image_dominant",
          "needs_ocr":true,"text":"observed","review":false,"issues":[],
          "condition":{"engine":"tesseract","platform":"tesseract","model":"eng","runtime":"test","quant":"none","dpi":200},
          "raw":[{"id":"n0","text":"8"}],"removed":[],"ocr_blocks":[{"id":"o0","text":"observed"}],"excluded":[],
          "items":[{"text":"observed","source":"ocr_page","refs":[],"ocr":["o0"]}]}]}
        """
        let footer = """
        {"version":1,"pages":[{"page":1,"upstream":"ocr_full","route":"ocr_full","why":"image_dominant",
          "needs_ocr":true,"text":"8","review":true,"issues":["missing_ocr"],
          "raw":[{"id":"n0","text":"8"}],"removed":[],"ocr_blocks":[],"excluded":[],
          "items":[{"text":"8","source":"native_fallback","reason":"missing_ocr","refs":["n0"],"ocr":[]}]}]}
        """
        for observed in ["observed", "different", ""] {
            let message = Data((observed.isEmpty ? footer : scan).utf8)
            do {
                _ = try await ParagraphFusionBridge.execute(report: report) { _, _ in
                    message
                } recognize: { _, _ in
                    guard !observed.isEmpty else { return nil }
                    return try ParagraphFusionBridge.Receipt(
                        engine: "tesseract", platform: "tesseract", model: "eng",
                        runtime: "test", quant: "none", dpi: 200, text: observed, degenerate: false)
                }
                XCTAssertEqual(observed, "observed")
            } catch ParagraphFusionBridge.Failure.incompleteOutput {
                XCTAssertNotEqual(observed, "observed")
            }
        }
    }

    func testValidateConditionAndAuditBeforeDelivery() async throws {
        let report = TriageProbe.measure(pages: [String(repeating: "x + ", count: 150)], config: .init())
        let valid = """
        {"version":1,"pages":[{"page":1,"upstream":"render_suspect_pages","route":"render_suspect_pages",
          "needs_ocr":true,"text":"$$a=b$$","review":false,"issues":[],
          "condition":{"engine":"vlm.glm-ocr","platform":"omlx","model":"fixture","runtime":"test","quant":"8bit","dpi":150},
          "raw":[{"id":"n0"},{"id":"n1"},{"id":"f0","members":["n1"]}],"removed":["n0"],
          "ocr_blocks":[{"id":"o0","text":"$$a=b$$"}],"excluded":[],
          "items":[{"text":"$$a=b$$","source":"ocr_structure","refs":["f0"],"ocr":["o0"]}]}]}
        """
        for (find, replacement) in [
            ("", ""), ("fixture", "different"), ("8bit", "4bit"), ("test", "stale"), ("150", "200"),
            ("omlx", "ollama"), ("vlm.glm-ocr", "vlm.ovisocr2"),
            (#""members":["n1"]"#, #""members":[]"#),
            (#""refs":["f0"]"#, #""refs":["f0","n1"]"#),
            (#""ocr":["o0"]"#, #""ocr":["o0","o0"]"#),
            (#""o0","text":"$$a=b$$""#, #""o0","text":"$$a=c$$""#),
            (#""text":"$$a=b$$","review""#, #""text":"changed","review""#)
        ] {
            let altered = valid.replacingOccurrences(of: find, with: replacement)
            do {
                _ = try await ParagraphFusionBridge.execute(report: report) { _, planning in
                    Data((planning ? valid : altered).utf8)
                } recognize: { _, _ in
                    try ParagraphFusionBridge.Receipt(
                        engine: "vlm.glm-ocr", platform: "omlx", model: "fixture",
                        runtime: "test", quant: "8bit", dpi: 150, text: "$$a=b$$", degenerate: false)
                }
                XCTAssertTrue(find.isEmpty, "Accepted mutation of \(find)")
            } catch ParagraphFusionBridge.Failure.incompleteOutput {
                XCTAssertFalse(find.isEmpty, "Rejected valid control")
            }
        }
    }

    func testRepairedColumnsPreserveOriginalEvidenceAndRequireReview() async throws {
        let report = TriageProbe.measure(pages: [String(repeating: "x + ", count: 150)], config: .init())
        let valid = #"""
        {"version":1,"pages":[{"page":1,"upstream":"render_suspect_pages","route":"render_suspect_pages",
          "needs_ocr":true,"text":"$$y=x^2$$\n\n$$y=x_2$$","review":true,"issues":[],
          "condition":{"engine":"vlm.glm-ocr","platform":"omlx","model":"fixture","runtime":"test","quant":"8bit","dpi":150},
          "raw":[{"id":"n0","column":1},{"id":"n1","column":0}],"removed":[],
          "ocr_blocks":[{"id":"o0","text":"$$y=x_2$$"},{"id":"o1","text":"$$y=x^2$$"}],"excluded":[],
          "items":[{"text":"$$y=x^2$$","source":"ocr_structure","refs":["n1"],"ocr":["o1"],"order_repaired":true},
                   {"text":"$$y=x_2$$","source":"ocr_structure","refs":["n0"],"ocr":["o0"],"order_repaired":true}]}]}
        """#
        let unreviewed = valid.replacingOccurrences(of: #""review":true"#, with: #""review":false"#)
        let unlabeled = unreviewed.replacingOccurrences(of: #","order_repaired":true"#, with: "")
        // A repaired band may also contain items whose relative order did not change.
        let marked = unreviewed.replacingOccurrences(
            of: #"{"id":"o0","text":"$$y=x_2$$"},{"id":"o1","text":"$$y=x^2$$"}"#,
            with: #"{"id":"o1","text":"$$y=x^2$$"},{"id":"o0","text":"$$y=x_2$$"}"#)
        for sample in [valid, unreviewed, unlabeled, marked] {
            do {
                let output = try await ParagraphFusionBridge.execute(report: report) { _, _ in
                    Data(sample.utf8)
                } recognize: { _, _ in
                    try ParagraphFusionBridge.Receipt(
                        engine: "vlm.glm-ocr", platform: "omlx", model: "fixture", runtime: "test",
                        quant: "8bit", dpi: 150, text: "$$y=x_2$$\n\n$$y=x^2$$", degenerate: false)
                }
                XCTAssertEqual(output, Data(valid.utf8))
            } catch ParagraphFusionBridge.Failure.incompleteOutput {
                XCTAssertNotEqual(sample, valid)
            }
        }
    }

    func testNoncontiguousPagesAndCustomThresholdSurviveFallback() async throws {
        let report = TriageReport(
            pages: [3, 9].map { .init(page: $0, textChars: 100, hasTextLayer: true,
                                      fragmentRatio: 0.8, suspect: true) },
            suspectPages: [3, 9], divergence: nil, route: .renderSuspectPages,
            perPageRoutes: ["3": "render_suspect_pages", "9": "render_suspect_pages"],
            thresholds: .init(textCharsMin: 55, fragmentRatioMax: 0.6), degraded: nil)
        let rows = [3, 9].map { page in
            """
            {"page":\(page),"upstream":"render_suspect_pages","route":"render_suspect_pages",
             "needs_ocr":true,"text":"P\(page)","review":true,"issues":["missing_ocr"],
             "raw":[{"id":"n0"}],"removed":[],"ocr_blocks":[],"excluded":[],
             "items":[{"text":"P\(page)","source":"native_fallback","reason":"missing_ocr","refs":["n0"],"ocr":[]}]}
            """
        }.joined(separator: ",")
        let output = Data("{\"version\":1,\"pages\":[\(rows)]}".utf8)
        let accepted = try await ParagraphFusionBridge.execute(report: report, requestedPages: [9, 3]) { data, _ in
            let object = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
            XCTAssertEqual(object["per_page_routes"] as? [String: String], report.perPageRoutes)
            XCTAssertEqual(object["text_chars_min"] as? Int, 55)
            return output
        } recognize: { page, _ in
            XCTAssertTrue([3, 9].contains(page))
            return nil
        }
        XCTAssertEqual(accepted, output)
    }

    func testRejectSelectionTruncatedByTriageBeforePlanning() async throws {
        let report = TriageProbe.measure(pages: ["short"], config: .init())
        for requested in [[1, 99], [1, 1], [0, 1], []] {
            do {
                _ = try await ParagraphFusionBridge.execute(report: report, requestedPages: requested) { _, _ in
                    XCTFail("Incomplete selection must fail before calling the worker")
                    return Data()
                } recognize: { _, _ in
                    XCTFail("No recognition may run for a truncated selection")
                    return nil
                }
                XCTFail("Accepted incomplete page selection")
            } catch ParagraphFusionBridge.Failure.invalidPlan {}
        }
    }

    func testPlainOCRWitnessRequiresExplicitAttributionAndReview() async throws {
        let report = TriageProbe.measure(pages: [String(repeating: "x + ", count: 150)], config: .init())
        let valid = """
        {"version":1,"pages":[{"page":1,"upstream":"render_suspect_pages","route":"render_suspect_pages",
          "needs_ocr":true,"text":"$$a=b$$","review":true,"issues":[],
          "condition":{"engine":"tesseract","platform":"tesseract","model":"eng","runtime":"test","quant":"none","dpi":200},
          "raw":[{"id":"n0","text":"a=b"}],"removed":[],
          "ocr_blocks":[{"id":"o0","text":"a=b","verified_for":["n0"],"rendering":"$$a=b$$"}],"excluded":[],
          "items":[{"text":"$$a=b$$","source":"native_verified_structure","reason":"plain_ocr_verified",
                    "refs":["n0"],"ocr":["o0"]}]}]}
        """
        for message in [valid, valid.replacingOccurrences(of: #""review":true"#, with: #""review":false"#),
                        valid.replacingOccurrences(of: "plain_ocr_verified", with: "other"),
                        valid.replacingOccurrences(of: #""verified_for":["n0"]"#, with: #""verified_for":["n1"]"#),
                        valid.replacingOccurrences(of: #""rendering":"$$a=b$$""#, with: #""rendering":"$$a=c$$""#),
                        valid.replacingOccurrences(of: "native_verified_structure", with: "ocr_structure")] {
            do {
                _ = try await ParagraphFusionBridge.execute(report: report) { _, _ in
                    Data(message.utf8)
                } recognize: { _, _ in
                    try ParagraphFusionBridge.Receipt(
                        engine: "tesseract", platform: "tesseract", model: "eng",
                        runtime: "test", quant: "none", dpi: 200, text: "a=b", degenerate: false)
                }
                XCTAssertEqual(message, valid)
            } catch ParagraphFusionBridge.Failure.incompleteOutput {
                XCTAssertNotEqual(message, valid)
            }
        }
    }

    func testOverprintMustMatchLocationSizeAndText() async throws {
        let report = TriageProbe.measure(pages: [String(repeating: "word ", count: 60)], config: .init())
        let valid = """
        {"version":1,"pages":[{"page":1,"upstream":"text_direct","route":"text_direct",
          "needs_ocr":false,"text":"A","review":true,"issues":["overprint_collapsed"],
          "raw":[{"id":"n0","text":"A","box":[1,2,3,4],"size":12},
                 {"id":"n1","text":"A","box":[1,2,3,4],"size":12}],
          "removed":[],"overprints":{"n1":"n0"},"ocr_blocks":[],"excluded":[],
          "items":[{"text":"A","source":"native","refs":["n0"],"ocr":[]}]}]}
        """
        for sample in [valid, valid.replacingOccurrences(of: #""n1","text":"A""#, with: #""n1","text":"B""#),
                       valid.replacingOccurrences(of: "12}]", with: "10}]"),
                       valid.replacingOccurrences(of: #""n1":"n0""#, with: #""n1":"n1""#),
                       valid.replacingOccurrences(of: #""n1","text":"A","box":[1"#, with: #""n1","text":"A","box":[0"#)] {
            do {
                _ = try await ParagraphFusionBridge.execute(report: report) { _, _ in
                    Data(sample.utf8)
                } recognize: { _, _ in
                    XCTFail("A direct page cannot request OCR")
                    return nil
                }
                XCTAssertEqual(sample, valid)
            } catch ParagraphFusionBridge.Failure.incompleteOutput {
                XCTAssertNotEqual(sample, valid)
            }
        }
    }

    private var sampleDocument: String {
        #"{"format":"bestocr.document","pages":[{"blocks":[{"id":"p4-b1","item_index":0,"kind":"paragraph","markup":"plain","output_range":[0,3],"review_reasons":[],"source":"native","text":"𠮷e\#u{301}"},{"id":"p4-b2","item_index":0,"kind":"paragraph","markup":"plain","output_range":[5,8],"review_reasons":[],"source":"native","text":"參與者"}],"issues":[],"page":4,"review":false,"route":"text_direct"}],"pdf_page_count":6,"version":2}"# + "\n"
    }

    private func sampleAudit() throws -> ParagraphFusionBridge.Response {
        let raw = """
        {"version":1,"pdf_page_count":6,"pages":[{
          "page":4,"route":"text_direct","upstream":"text_direct","needs_ocr":false,
          "issues":[],"review":false,"text":"𠮷e\u{301}\\n\\n參與者",
          "items":[{"kind":"text","text":"𠮷e\u{301}\\n\\n參與者","source":"native","ocr":[],"refs":["n0"]}]
        }]}
        """
        return try JSONDecoder().decode(ParagraphFusionBridge.Response.self, from: Data(raw.utf8))
    }

    func testDocumentPreservesUnicodeScalarOffsetsAndOriginalPages() throws {
        let doc = try BestOCRDocument.read(Data(sampleDocument.utf8), against: sampleAudit())
        XCTAssertEqual(doc.pages[0].blocks.map(\.id), ["p4-b1", "p4-b2"])
        XCTAssertEqual(Data(doc.markdown.utf8), Data("<!-- page 4 -->\n\n𠮷e\u{301}\n\n參與者\n".utf8))
    }

    func testDocumentRejectsInvalidVersionRangeOrBlockIdentity() {
        let changes = [("\"version\":2", "\"version\":1"),
                       ("\"version\":2", "\"version\":2,\"version\":2"),
                       ("\"version\":2", "\"version\":2.0"), ("\"version\":2", "\"version\":2,\"x\":1"),
                       ("\"item_index\":0", "\"item_index\":-0"), ("paragraph", "heading"), ("p4-b2", "p4-b1"),
                       ("[0,3]", "[0,2]"), ("\"item_index\":0", "\"item_index\":1"),
                       ("\"pdf_page_count\":6", "\"pdf_page_count\":3")]
        for (before, after) in changes {
            let invalid = sampleDocument.replacingOccurrences(of: before, with: after)
            XCTAssertNotEqual(invalid, sampleDocument)
            XCTAssertThrowsError(try BestOCRDocument.read(Data(invalid.utf8), against: sampleAudit()))
        }
    }
}

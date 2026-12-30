// Runs on plain Swift/Foundation without requiring the PDF or VLM frameworks.
// Feed real run.py output and the frozen Tesseract receipts through the bridge.
import Foundation

@main
struct BridgeReplay {
    typealias Bridge = ParagraphFusionBridge
    struct Input: Decodable {
        let per_page_routes: [String: String]
        let text_chars_min: Int
        let ocr: [String: Raw]
    }
    struct Raw: Decodable, Sendable {
        let engine, platform, model, runtime, quant, text: String
        let dpi: Int
        let degenerate: Bool
    }

    static func main() async throws {
        func read(_ path: String) throws -> Data {
            try Data(contentsOf: URL(fileURLWithPath: path))
        }
        let plan = try read("plan.json")
        let output = try read("fusion.json")
        let pages = try JSONDecoder().decode(Bridge.Response.self, from: plan).pages
        let ocr = try JSONDecoder().decode([String: Raw].self, from: read("results/tesseract.json"))
        let routes = Dictionary(uniqueKeysWithValues: pages.map { (String($0.page), $0.upstream) })
        let report = TriageReport(
            pages: pages.map { page in
                .init(page: page.page, textChars: 0, hasTextLayer: false, fragmentRatio: 0,
                      suspect: page.upstream == "render_suspect_pages")
            }, suspectPages: [4,5,7], divergence: nil, route: .mixed, perPageRoutes: routes,
            thresholds: .init(textCharsMin: 200, fragmentRatioMax: 0.6), degraded: nil)
        let final = try await Bridge.execute(report: report) { data, planning in
            let input = try JSONDecoder().decode(Input.self, from: data)
            precondition(input.text_chars_min == 200 && input.per_page_routes == routes)
            precondition(planning ? input.ocr.isEmpty : input.ocr.mapValues(\.text) == ocr.mapValues(\.text))
            return planning ? plan : output
        } recognize: { page, _ in
            guard let r = ocr[String(page)] else { throw Bridge.Failure.invalidPlan }
            return try Bridge.Receipt(engine: r.engine, platform: r.platform, model: r.model,
                                      runtime: r.runtime, quant: r.quant, dpi: r.dpi,
                                      text: r.text, degenerate: r.degenerate)
        }
        precondition(final == output)
    }
}

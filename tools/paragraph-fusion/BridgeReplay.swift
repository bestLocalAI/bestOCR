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
    struct Raw: Decodable, Sendable, Equatable {
        let engine, platform, model, runtime, quant, text: String
        let dpi: Int
        let degenerate: Bool
    }

    static func main() async throws {
        // With one argument, replay an evaluate.py --tesseract directory.
        // Without arguments, retain the existing workflow's working-directory inputs.
        guard CommandLine.arguments.count <= 2 else { throw Bridge.Failure.invalidPlan }
        let root = CommandLine.arguments.dropFirst().first
        func read(_ path: String) throws -> Data {
            try Data(contentsOf: URL(fileURLWithPath: root ?? ".").appendingPathComponent(path))
        }
        let plan = try read("plan.json")
        let output = try read(root == nil ? "fusion.json" : "tesseract-fusion.json")
        let pages = try JSONDecoder().decode(Bridge.Response.self, from: plan).pages
        let receipts = try read(root == nil ? "results/tesseract.json" : "tesseract.json")
        let ocr = try JSONDecoder().decode([String: Raw].self, from: receipts)
        guard Set(pages.map(\.page)).count == pages.count else { throw Bridge.Failure.invalidPlan }
        let routes = Dictionary(uniqueKeysWithValues: pages.map { (String($0.page), $0.upstream) })
        let suspects = pages.filter { $0.upstream == "render_suspect_pages" }.map(\.page)
        let report = TriageReport(
            pages: pages.map { page in
                .init(page: page.page, textChars: 0, hasTextLayer: false, fragmentRatio: 0,
                      suspect: page.upstream == "render_suspect_pages")
            }, suspectPages: suspects, divergence: nil, route: .mixed, perPageRoutes: routes,
            thresholds: .init(textCharsMin: 200, fragmentRatioMax: 0.6), degraded: nil)
        let final = try await Bridge.execute(report: report) { data, planning in
            let input = try JSONDecoder().decode(Input.self, from: data)
            guard input.text_chars_min == 200, input.per_page_routes == routes,
                  planning ? input.ocr.isEmpty : input.ocr == ocr else { throw Bridge.Failure.invalidPlan }
            return planning ? plan : output
        } recognize: { page, _ in
            guard let r = ocr[String(page)] else { throw Bridge.Failure.invalidPlan }
            return try Bridge.Receipt(engine: r.engine, platform: r.platform, model: r.model,
                                      runtime: r.runtime, quant: r.quant, dpi: r.dpi,
                                      text: r.text, degenerate: r.degenerate)
        }
        guard final == output else { throw Bridge.Failure.incompleteOutput }
        if root != nil {
            let audit = try JSONDecoder().decode(Bridge.Response.self, from: final)
            let document = try BestOCRDocument.read(read("tesseract-document.json"), against: audit)
            let scripted = try JSONDecoder().decode(Bridge.Response.self, from: read("scripted-fusion.json"))
            let other = try BestOCRDocument.read(read("scripted-document.json"), against: scripted)
            do {
                let invalid = try JSONDecoder().decode([String: Data].self, from: read("invalid-wire.json"))
                guard !invalid.isEmpty else { throw Bridge.Failure.invalidPlan }
                for (name, data) in invalid {
                    if (try? BestOCRDocument.read(data, against: scripted)) != nil {
                        print("Incorrectly accepted case \(name)")
                        throw Bridge.Failure.incompleteOutput
                    }
                }
                print("Rejected \(invalid.count) invalid wire cases in Swift")
            }
            guard Data(other.markdown.utf8) == (try read("scripted.md")) else {
                throw Bridge.Failure.incompleteOutput
            }
            guard Data(document.markdown.utf8) == (try read("tesseract.md")) else {
                throw Bridge.Failure.incompleteOutput
            }
        }
        print("Validated \(pages.count) pages and \(ocr.count) receipts")
    }
}

// This bridge does not implement an OCR engine, shell, URL client or logger.
import Foundation

public enum ParagraphFusionBridge {
    public enum Failure: Error {
        case degradedTriage, invalidPlan, invalidReceipt, incompleteOutput
    }

    public struct Receipt: Encodable, Sendable {
        public let engine, platform, model, runtime, quant: String
        public let dpi: Int
        public let text: String
        public let degenerate: Bool

        fileprivate var condition: Condition {
            Condition(engine: engine, platform: platform, model: model, runtime: runtime,
                      quant: quant, dpi: dpi)
        }

        // Supply actual runtime metadata from the resolved local engine.
        // No URL, bearer token, process environment or raw backend response.
        public init(engine: String, platform: String, model: String, runtime: String,
                    quant: String, dpi: Int, text: String, degenerate: Bool) throws {
            let labels = [engine, platform, model, runtime, quant]
            guard labels.allSatisfy({ !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }),
                  ["omlx", "tesseract", "marker"].contains(platform),
                  !engine.hasPrefix("cloud."), dpi > 0,
                  !engine.hasPrefix("vlm.") || platform == "omlx" else {
                throw Failure.invalidReceipt
            }
            self.engine = engine
            self.platform = platform
            self.model = model
            self.runtime = runtime
            self.quant = quant
            self.dpi = dpi
            self.text = text
            self.degenerate = degenerate
        }
    }

    private struct Request: Encodable {
        let version = 1
        let per_page_routes: [String: String]
        let text_chars_min: Int
        var ocr: [String: Receipt] = [:]
    }

    // Decode only the audit fields needed for validation. Preserve the original bytes
    // for downstream consumers, including token offsets and future annotations.
    fileprivate struct Condition: Decodable, Sendable, Equatable {
        let engine, platform, model, runtime, quant: String
        let dpi: Int
    }
    struct Block: Decodable, Sendable {
        let id: String
        let members: [String]?
        let text: String?
        let box: [Double]?
        let size: Double?
        let verified_for: [String]?
        let rendering: String?
        let cells: [[String?]]?
    }
    struct Item: Decodable, Sendable {
        struct Conflict: Decodable, Sendable {}
        let kind: String?
        let heading: Bool?
        let inline_output: [[Int]]?
        let text, source: String
        let refs, ocr: [String]
        let conflicts: [Conflict]?
        let reason: String?
        let order_repaired: Bool?
    }
    public struct Page: Decodable, Sendable {
        public let page: Int
        public let upstream, route: String
        public let why: String?
        public let needs_ocr: Bool
        public let review: Bool?
        public let text: String?
        public let issues: [String]?
        fileprivate let condition: Condition?
        let raw, ocr_blocks, excluded: [Block]?
        fileprivate let removed: [String]?
        fileprivate let overprints: [String: String]?
        let items: [Item]?
    }
    public struct Response: Decodable, Sendable {
        public let version: Int
        public let pdf_page_count: Int?
        public let pages: [Page]
    }

    // Call the local worker twice, first with --plan, then with its OCR receipts.
    // Preserve the final bytes as the audit sidecar, including unknown fields.
    public static func execute(
        report: TriageReport,
        requestedPages: [Int]? = nil,
        worker: @Sendable (Data, Bool) async throws -> Data,
        recognize: @Sendable (Int, TriageReport.Route) async throws -> Receipt?
    ) async throws -> Data {
        guard report.degraded == nil else { throw Failure.degradedTriage }
        let ids = report.pages.map(\.page).sorted()
        // TriageProbe.run takes the intersection with the document. A partially
        // out-of-range selection must not be delivered as a complete result.
        if let requestedPages, ids != requestedPages.sorted() { throw Failure.invalidPlan }
        let routes = report.perPageRoutes
        guard report.thresholds.textCharsMin > 0,
              !ids.isEmpty, ids.allSatisfy({ $0 > 0 }), Set(ids).count == ids.count,
              Set(ids.map { String($0) }) == Set(routes.keys),
              routes.values.allSatisfy({ valid($0) }) else { throw Failure.invalidPlan }
        var body = Request(per_page_routes: routes, text_chars_min: report.thresholds.textCharsMin)
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        let decoder = JSONDecoder()
        let first = try await worker(encoder.encode(body), true)
        let plan = try decoder.decode(Response.self, from: first)
        guard plan.version == 1, plan.pages.map(\.page) == ids else { throw Failure.invalidPlan }
        // Validate the complete selection before scheduling any recognition.
        for p in plan.pages {
            guard routes[String(p.page)] == p.upstream, valid(p.route),
                  p.needs_ocr == (p.route != TriageReport.Route.textDirect.rawValue) else {
                throw Failure.invalidPlan
            }
            // Never silently drop a suspect page. #80 permits one downgrade for the
            // legacy character-count heuristic, after the worker checks the layer.
            if !p.needs_ocr, p.upstream != TriageReport.Route.textDirect.rawValue {
                guard p.upstream == TriageReport.Route.ocrFull.rawValue,
                      p.why == "usable_short_layer" else { throw Failure.invalidPlan }
            }
        }
        for p in plan.pages where p.needs_ocr {
            try Task.checkCancellation()
            guard let route = TriageReport.Route(rawValue: p.route) else { throw Failure.invalidPlan }
            // A nil receipt explicitly requests the worker's missing-OCR path.
            body.ocr[String(p.page)] = try await recognize(p.page, route)
        }
        try Task.checkCancellation()
        let final = try await worker(encoder.encode(body), false)
        try Task.checkCancellation()
        let result = try decoder.decode(Response.self, from: final)
        guard result.version == 1, result.pages.map(\.page) == ids else { throw Failure.invalidPlan }
        for (p, expected) in zip(result.pages, plan.pages) {
            let receipt = body.ocr[String(p.page)]
            guard p.route == expected.route, p.upstream == expected.upstream,
                  p.needs_ocr == expected.needs_ocr, p.why == expected.why,
                  p.condition == receipt?.condition,
                  let review = p.review, let issues = p.issues, !issues.contains("no_transcript"),
                  issues.isEmpty || review,
                  let text = p.text, !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  completeAudit(p, text: text, review: review)
            else { throw Failure.incompleteOutput }
            guard p.needs_ocr else { continue }
            if let receipt, !receipt.degenerate,
               !receipt.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                // A scan is passthrough. Reject stale content even when the IDs match.
                if p.route == TriageReport.Route.ocrFull.rawValue,
                   !text.utf8.elementsEqual(receipt.text.utf8) || p.items?.first?.source != "ocr_page" {
                    throw Failure.incompleteOutput
                }
            } else {
                // Native fallback must be disclosed on every page with failed OCR.
                guard p.route != TriageReport.Route.ocrFull.rawValue || p.why == "respect_full_route",
                      p.items?.allSatisfy({ $0.source == "native_fallback" }) == true,
                      review, issues.contains("missing_ocr") || issues.contains("degenerate_ocr")
                        || issues.contains("orientation_review") else {
                    throw Failure.incompleteOutput
                }
            }
        }
        return final
    }

    private static func completeAudit(_ p: Page, text: String, review: Bool) -> Bool {
        guard let items = p.items, let raw = p.raw, let removed = p.removed,
              let blocks = p.ocr_blocks, let excluded = p.excluded,
              items.map(\.text).joined(separator: "\n\n").utf8.elementsEqual(text.utf8),
              review || excluded.isEmpty else { return false }

        // All OCR blocks are consumed or explicitly excluded exactly once.
        let usedOCR = items.flatMap(\.ocr) + excluded.map(\.id)
        // The audit keeps the original OCR order. Reordered column evidence
        // requires review even if the worker omitted its per-item annotation.
        let originalOrder = blocks.map(\.id)
        guard covers(usedOCR, originalOrder), review || usedOCR == originalOrder,
              p.condition != nil || blocks.isEmpty else { return false }
        let byID = Dictionary(uniqueKeysWithValues: blocks.map { ($0.id, $0) })
        if items.first?.source == "ocr_page" {
            // Scans can have a native footer. It stays in raw, not in the transcript.
            guard p.route == TriageReport.Route.ocrFull.rawValue, items.count == 1,
                  items[0].refs.isEmpty, blocks.count == 1, items[0].ocr == [blocks[0].id],
                  let original = blocks[0].text else { return false }
            return original.utf8.elementsEqual(text.utf8)
        }

        // Counts include the constituent native lines of each table or fraction.
        let refs = items.flatMap(\.refs)
        let referenced = Set(refs)
        let duplicates = p.overprints ?? [:]
        let byNativeID = Dictionary(grouping: raw, by: \.id)
        guard duplicates.isEmpty || (review && p.issues?.contains("overprint_collapsed") == true),
              duplicates.allSatisfy({ hidden, kept in
                  guard duplicates[kept] == nil, let a = byNativeID[hidden]?.first,
                        let b = byNativeID[kept]?.first, a.box?.count == 4, a.box == b.box,
                        a.size != nil, a.size == b.size, let x = a.text, let y = b.text else {
                      return false
                  }
                  return x.utf8.elementsEqual(y.utf8)
              }) else { return false }
        let accounted = refs + removed + Array(duplicates.keys) + raw.flatMap { $0.members ?? [] }
        guard raw.allSatisfy({ $0.members == nil || referenced.contains($0.id) }),
              covers(accounted, raw.map(\.id)) else { return false }
        for item in items {
            guard !item.refs.isEmpty,
                  review || (item.reason == nil && item.order_repaired != true &&
                             (item.conflicts ?? []).isEmpty)
            else { return false }
            switch item.source {
            case "native":
                guard !p.needs_ocr, item.ocr.isEmpty else { return false }
            case "native_fallback":
                guard review, item.reason != nil, item.ocr.isEmpty else { return false }
            case "native_words_ocr_layout":
                guard p.condition != nil, !item.ocr.isEmpty else { return false }
            case "ocr_structure":
                guard p.condition != nil, item.ocr.count == 1,
                      let original = byID[item.ocr[0]]?.text,
                      original.utf8.elementsEqual(item.text.utf8) else { return false }
            case "native_verified_structure":
                // A plain-text witness checks values only. The markup comes from
                // native geometry and must never be attributed to the OCR engine.
                guard p.condition?.platform == "tesseract", p.condition?.engine == "tesseract",
                      item.ocr.count == 1, item.reason == "plain_ocr_verified", review,
                      let witness = byID[item.ocr[0]], witness.verified_for == item.refs,
                      let markup = witness.rendering, markup.utf8.elementsEqual(item.text.utf8)
                else { return false }
            default:
                return false
            }
        }
        return true
    }

    private static func covers(_ used: [String], _ all: [String]) -> Bool {
        let ids = Set(all)
        return !ids.contains("") && ids.count == all.count && used.count == all.count && Set(used) == ids
    }

    private static func valid(_ value: String) -> Bool {
        guard let route = TriageReport.Route(rawValue: value) else { return false }
        return route != .mixed
    }
}

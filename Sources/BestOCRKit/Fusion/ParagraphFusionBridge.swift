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

    public struct Page: Decodable, Sendable {
        public let page: Int
        public let upstream, route: String
        public let needs_ocr: Bool
        public let review: Bool?
        public let text: String?
        public let issues: [String]?
    }
    public struct Response: Decodable, Sendable {
        public let version: Int
        public let pages: [Page]
    }

    // Call the local worker twice, first with --plan, then with its OCR receipts.
    // Preserve the final bytes as the audit sidecar, including unknown fields.
    public static func execute(
        report: TriageReport,
        worker: @Sendable (Data, Bool) async throws -> Data,
        recognize: @Sendable (Int, TriageReport.Route) async throws -> Receipt?
    ) async throws -> Data {
        guard report.degraded == nil else { throw Failure.degradedTriage }
        let ids = report.pages.map(\.page).sorted()
        let routes = report.perPageRoutes
        guard !ids.isEmpty, ids.allSatisfy({ $0 > 0 }), Set(ids).count == ids.count,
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
            guard p.route == expected.route, p.upstream == expected.upstream,
                  p.needs_ocr == expected.needs_ocr,
                  let review = p.review, let issues = p.issues, !issues.contains("no_transcript"),
                  issues.isEmpty || review,
                  let text = p.text, !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            else { throw Failure.incompleteOutput }
            guard p.needs_ocr else { continue }
            let receipt = body.ocr[String(p.page)]
            if let receipt, !receipt.degenerate,
               !receipt.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                // A scan is passthrough. Reject stale content even when the IDs match.
                if p.route == TriageReport.Route.ocrFull.rawValue, text != receipt.text {
                    throw Failure.incompleteOutput
                }
            } else {
                // Native fallback must be disclosed on every page with failed OCR.
                guard review, issues.contains("missing_ocr") || issues.contains("degenerate_ocr")
                        || issues.contains("orientation_review") else {
                    throw Failure.incompleteOutput
                }
            }
        }
        return final
    }

    private static func valid(_ value: String) -> Bool {
        guard let route = TriageReport.Route(rawValue: value) else { return false }
        return route != .mixed
    }
}

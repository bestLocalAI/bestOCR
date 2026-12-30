import Foundation

/// The ordered, public reading view. See tools/paragraph-fusion/document.schema.json.
/// Text and ranges are exact. No normalization or Markdown parsing is required.
public struct BestOCRDocument: Sendable {
    public struct Block: Codable, Sendable {
        public enum Kind: String, Codable, Sendable {
            case heading, paragraph, math, table, scan
        }
        public enum Markup: String, Codable, Sendable {
            case plain, markdown, html, latex, verbatim, inline_latex
        }
        public let id, text, source: String
        public let kind: Kind
        public let markup: Markup
        public let item_index: Int
        public let output_range: [Int]
        public let review_reasons: [String]
        public let latex: String?
        public let cells: [[String]]?
        public let inline_math: [[Int]]?

        fileprivate var validPayload: Bool {
            if (source == "native_fallback" || source == "native_verified_structure")
                && review_reasons.isEmpty { return false }
            let plain = source == "native" || source == "native_fallback"
            let verified = source == "ocr_structure" || source == "native_verified_structure"
            guard (markup == .inline_latex) == (inline_math != nil) else { return false }
            switch (kind, markup) {
            case (.scan, .verbatim):
                return source == "ocr_page" && latex == nil && cells == nil
            case (.heading, .inline_latex), (.paragraph, .inline_latex):
                guard let ranges = inline_math, !ranges.isEmpty, latex == nil, cells == nil,
                      source == "native_words_ocr_layout" else { return false }
                let scalars = Array(text.unicodeScalars)
                var previous = 0
                for range in ranges {
                    guard range.count == 2, range[0] >= previous, range[1] <= scalars.count,
                          range[1] > range[0] else { return false }
                    let fragment = String(String.UnicodeScalarView(scalars[range[0]..<range[1]]))
                    guard (fragment.hasPrefix("$") && fragment.hasSuffix("$") && fragment.utf8.count > 2)
                       || (fragment.hasPrefix("\\(") && fragment.hasSuffix("\\)") && fragment.utf8.count > 4)
                    else { return false }
                    previous = range[1]
                }
                return true
            case (.heading, .plain), (.paragraph, .plain):
                return (plain || source == "native_words_ocr_layout") && latex == nil && cells == nil
            case (.math, .plain), (.table, .plain):
                return plain && latex == nil && cells == nil
            case (.math, .latex):
                guard verified, let latex, cells == nil, !latex.isEmpty else { return false }
                let raw = text.trimmingCharacters(in: .whitespacesAndNewlines)
                guard (raw.hasPrefix("$$") && raw.hasSuffix("$$")) ||
                      (raw.hasPrefix("\\[") && raw.hasSuffix("\\]")) else { return false }
                let body = String(raw.dropFirst(2).dropLast(2)).trimmingCharacters(in: .whitespacesAndNewlines)
                return body.utf8.elementsEqual(latex.utf8)
            case (.table, .html), (.table, .markdown):
                guard verified, let cells, latex == nil, cells.count >= 2, cells[0].count >= 2 else {
                    return false
                }
                guard (markup == .html) == text.trimmingCharacters(in: .whitespacesAndNewlines)
                    .lowercased().hasPrefix("<table") else { return false }
                return cells.allSatisfy { $0.count == cells[0].count }
            default:
                return false
            }
        }
    }
    public struct Page: Codable, Sendable {
        public let page: Int
        public let route: String
        public let review: Bool
        public let issues: [String]
        public let blocks: [Block]
        public var text: String { blocks.map(\.text).joined(separator: "\n\n") }
    }

    public let format: String
    public let version: Int
    public let pdf_page_count: Int?
    public let pages: [Page]

    public var markdown: String {
        pages.map { "<!-- page \($0.page) -->\n\n" + $0.text }.joined(separator: "\n\n") + "\n"
    }

    // A keyed Decoder has already lost duplicate keys and number spellings.
    // Read original bytes, re-encode the closed wire type, then check the audit.
    private struct Wire: Codable {
        let format: String
        let version: Int
        let pdf_page_count: Int?
        let pages: [Page]

        func encode(to encoder: Encoder) throws {
            var c = encoder.container(keyedBy: CodingKeys.self)
            try c.encode(format, forKey: .format)
            try c.encode(version, forKey: .version)
            try c.encode(pdf_page_count, forKey: .pdf_page_count)
            try c.encode(pages, forKey: .pages)
        }
    }

    /// Only accept a document paired with a receipt-checked worker response.
    public static func read(_ data: Data, against audit: ParagraphFusionBridge.Response) throws -> Self {
        let wire = try JSONDecoder().decode(Wire.self, from: data)
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        var canonical = try encoder.encode(wire)
        canonical.append(10)
        guard canonical == data, wire.format == "bestocr.document", wire.version == 2,
              !wire.pages.isEmpty, (wire.pdf_page_count ?? 1) <= 9_007_199_254_740_991 else {
            throw ParagraphFusionBridge.Failure.incompleteOutput
        }
        let document = Self(format: wire.format, version: wire.version,
                            pdf_page_count: wire.pdf_page_count, pages: wire.pages)
        try document.validate(against: audit)
        return document
    }

    private func validate(against audit: ParagraphFusionBridge.Response) throws {
        func validFlags(_ flags: [String]) -> Bool {
            flags == Set(flags).sorted() && flags.allSatisfy { flag in
                guard let first = flag.utf8.first, (97...122).contains(first) else { return false }
                return flag.utf8.allSatisfy { (97...122).contains($0) || (48...57).contains($0) || $0 == 95 }
            }
        }
        var previous = 0
        for page in pages {
            guard page.page > previous, page.page <= (pdf_page_count ?? 9_007_199_254_740_991),
                  ["text_direct", "render_suspect_pages", "ocr_full"].contains(page.route),
                  !page.blocks.isEmpty, validFlags(page.issues), !page.issues.contains("no_transcript"),
                  page.review == (!page.issues.isEmpty || page.blocks.contains { !$0.review_reasons.isEmpty })
            else {
                throw ParagraphFusionBridge.Failure.incompleteOutput
            }
            let allowed: Set<String>
            switch page.route {
            case "text_direct": allowed = ["native"]
            case "ocr_full": allowed = ["ocr_page", "native_fallback"]
            default: allowed = ["native_words_ocr_layout", "native_fallback", "ocr_structure", "native_verified_structure"]
            }
            previous = page.page
            var start = 0
            var lastItem = -1
            for (index, block) in page.blocks.enumerated() {
                let end = start + block.text.unicodeScalars.count
                guard block.id == "p\(page.page)-b\(index + 1)", end > start,
                      block.output_range == [start, end], block.item_index >= 0,
                      block.item_index == lastItem || block.item_index == lastItem + 1,
                      allowed.contains(block.source), block.kind != .scan || page.blocks.count == 1,
                      !block.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                      validFlags(block.review_reasons),
                      block.validPayload
                else { throw ParagraphFusionBridge.Failure.incompleteOutput }
                lastItem = block.item_index
                start = end + 2
            }
        }

        guard audit.version == 1, pdf_page_count == audit.pdf_page_count,
              pages.map(\.page) == audit.pages.map(\.page) else {
            throw ParagraphFusionBridge.Failure.incompleteOutput
        }
        for (page, original) in zip(pages, audit.pages) {
            guard page.route == original.route, page.review == original.review,
                  let body = original.text, page.text.utf8.elementsEqual(body.utf8),
                  let items = original.items else { throw ParagraphFusionBridge.Failure.incompleteOutput }
            var issues = original.issues ?? []
            if original.excluded?.isEmpty == false { issues.append("excluded_ocr") }
            guard page.issues == Set(issues).sorted() else { throw ParagraphFusionBridge.Failure.incompleteOutput }
            let groups = Dictionary(grouping: page.blocks, by: \.item_index)
            guard groups.count == items.count else { throw ParagraphFusionBridge.Failure.incompleteOutput }
            for (i, item) in items.enumerated() {
                var reasons = item.reason.map { [$0] } ?? []
                if item.conflicts?.isEmpty == false { reasons.append("word_conflict") }
                if item.order_repaired == true { reasons.append("order_repaired") }
                let kind = item.kind == "text" ? (item.heading == true ? "heading" : "paragraph")
                    : (item.kind == "page" ? "scan" : item.kind)
                guard let parts = groups[i], let first = parts.first,
                      parts.allSatisfy({ $0.source == item.source && $0.kind.rawValue == kind
                          && $0.review_reasons == Set(reasons).sorted() }),
                      parts.map(\.text).joined(separator: "\n\n").utf8.elementsEqual(item.text.utf8)
                else { throw ParagraphFusionBridge.Failure.incompleteOutput }
                if item.kind == "text" {
                    guard parts.allSatisfy({ !$0.text.contains("\n\n") }) else {
                        throw ParagraphFusionBridge.Failure.incompleteOutput
                    }
                } else if parts.count != 1 {
                    throw ParagraphFusionBridge.Failure.incompleteOutput
                }
                var ranges = [[Int]]()
                for part in parts {
                    let shift = part.output_range[0] - first.output_range[0]
                    for span in part.inline_math ?? [] { ranges.append(span.map { $0 + shift }) }
                }
                guard ranges == (item.inline_output ?? []) else { throw ParagraphFusionBridge.Failure.incompleteOutput }
                if let cells = first.cells {
                    let fromOCR = item.source == "ocr_structure"
                    let source = fromOCR ? original.ocr_blocks : original.raw
                    let ids = fromOCR ? item.ocr : item.refs
                    guard ids.count == 1, let rows = source?.first(where: { $0.id == ids[0] })?.cells,
                          try JSONEncoder().encode(cells) == JSONEncoder().encode(rows)
                    else { throw ParagraphFusionBridge.Failure.incompleteOutput }
                }
            }
        }
    }
}

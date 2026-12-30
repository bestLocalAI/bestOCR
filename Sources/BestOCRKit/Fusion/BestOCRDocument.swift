import Foundation

/// The ordered, public reading view. See tools/paragraph-fusion/document.schema.json.
/// Text and ranges are exact. No normalization or Markdown parsing is required.
public struct BestOCRDocument: Decodable, Sendable {
    public struct Block: Decodable, Sendable {
        public enum Kind: String, Decodable, Sendable {
            case heading, paragraph, math, table, scan
        }
        public enum Markup: String, Decodable, Sendable {
            case plain, markdown, html, latex, verbatim
        }
        public let id, text, source: String
        public let kind: Kind
        public let markup: Markup
        public let item_index: Int
        public let output_range: [Int]
        public let review_reasons: [String]
        public let latex: String?
        public let cells: [[String]]?

        fileprivate var validPayload: Bool {
            if (source == "native_fallback" || source == "native_verified_structure")
                && review_reasons.isEmpty { return false }
            let plain = source == "native" || source == "native_fallback"
            let verified = source == "ocr_structure" || source == "native_verified_structure"
            switch (kind, markup) {
            case (.scan, .verbatim):
                return source == "ocr_page" && latex == nil && cells == nil
            case (.heading, .plain), (.paragraph, .plain), (.heading, .markdown), (.paragraph, .markdown):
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
                return cells.allSatisfy { $0.count == cells[0].count }
            default:
                return false
            }
        }
    }
    public struct Page: Decodable, Sendable {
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

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        format = try values.decode(String.self, forKey: .format)
        version = try values.decode(Int.self, forKey: .version)
        pdf_page_count = try values.decode(Int?.self, forKey: .pdf_page_count)
        pages = try values.decode([Page].self, forKey: .pages)
        guard format == "bestocr.document", version == 1, !pages.isEmpty else {
            throw ParagraphFusionBridge.Failure.incompleteOutput
        }
        var previous = 0
        for page in pages {
            guard page.page > previous, page.page <= (pdf_page_count ?? Int.max),
                  ["text_direct", "render_suspect_pages", "ocr_full"].contains(page.route),
                  !page.blocks.isEmpty, page.review || page.issues.isEmpty else {
                throw ParagraphFusionBridge.Failure.incompleteOutput
            }
            previous = page.page
            var start = 0
            var lastItem = -1
            for (index, block) in page.blocks.enumerated() {
                let end = start + block.text.unicodeScalars.count
                guard block.id == "p\(page.page)-b\(index + 1)", end > start,
                      block.output_range == [start, end], block.item_index >= 0,
                      block.item_index == lastItem || block.item_index == lastItem + 1,
                      page.review || block.review_reasons.isEmpty,
                      block.validPayload
                else { throw ParagraphFusionBridge.Failure.incompleteOutput }
                lastItem = block.item_index
                start = end + 2
            }
        }
    }

    private enum CodingKeys: String, CodingKey {
        case format, version, pdf_page_count, pages
    }

    /// Require receipt-checked audit text, source and boundaries before publishing.
    public func validate(against audit: ParagraphFusionBridge.Response) throws {
        guard audit.version == 1, pdf_page_count == audit.pdf_page_count,
              pages.map(\.page) == audit.pages.map(\.page) else {
            throw ParagraphFusionBridge.Failure.incompleteOutput
        }
        for (page, original) in zip(pages, audit.pages) {
            guard page.route == original.route, page.review == original.review,
                  let body = original.text, page.text.utf8.elementsEqual(body.utf8),
                  let items = original.items else { throw ParagraphFusionBridge.Failure.incompleteOutput }
            let groups = Dictionary(grouping: page.blocks, by: \.item_index)
            guard groups.count == items.count else { throw ParagraphFusionBridge.Failure.incompleteOutput }
            for (i, item) in items.enumerated() {
                guard let parts = groups[i], parts.allSatisfy({ $0.source == item.source }),
                      parts.map(\.text).joined(separator: "\n\n").utf8.elementsEqual(item.text.utf8)
                else { throw ParagraphFusionBridge.Failure.incompleteOutput }
            }
        }
    }
}

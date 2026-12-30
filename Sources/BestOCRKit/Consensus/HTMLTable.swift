import Foundation

/// Parse only rectangular, explicitly closed document-engine tables (#40).
/// Validate the entire table before returning cells. A partial grid could
/// turn unrelated columns into apparent agreement. On failure the caller
/// keeps the original text on its ordinary line path.
final class HTMLTable: NSObject, XMLParserDelegate {
    static func cells(in fragment: Substring) -> [String]? {
        // Parse as a standalone fragment, with no declarations, DTDs or
        // external resources. Handle two common HTML spellings absent in XML.
        guard fragment.utf8.count <= 1_048_576,
              !fragment.contains("<!"), !fragment.contains("<?") else { return nil }
        let xml = String(fragment)
            .replacingOccurrences(of: "&nbsp;", with: " ")
            .replacingOccurrences(of: #"<br\s*>"#, with: "<br/>", options: [.regularExpression, .caseInsensitive])
        let parser = XMLParser(data: Data(xml.utf8))
        parser.externalEntityResolvingPolicy = .never
        let table = HTMLTable()
        parser.delegate = table
        guard parser.parse(), parser.parserError == nil,
              table.stack.isEmpty, !table.cells.isEmpty else { return nil }
        return table.cells
    }

    private var stack: [String] = []
    private var width: Int?
    private var columns = 0
    private var inCell = false
    private var raw = ""
    private var cells: [String] = []

    func parser(_ parser: XMLParser, didStartElement name: String, namespaceURI: String?,
                qualifiedName: String?, attributes: [String: String]) {
        let tag = name.lowercased()
        switch tag {
        case "table":
            guard stack.isEmpty else { return parser.abortParsing() }
        case "thead", "tbody", "tfoot":
            guard stack.last == "table" else { return parser.abortParsing() }
        case "tr":
            guard let parent = stack.last, ["table", "thead", "tbody", "tfoot"].contains(parent)
            else { return parser.abortParsing() }
            columns = 0
        case "th", "td":
            guard stack.last == "tr" else { return parser.abortParsing() }
            for (key, value) in attributes where ["colspan", "rowspan"].contains(key.lowercased()) {
                guard value == "1" else { return parser.abortParsing() }
            }
            inCell = true
            raw = ""
        case "br", "p", "div":
            guard inCell else { return parser.abortParsing() }
            raw += "\n"
        case "span", "a", "em", "i", "b", "strong", "u", "s", "sub", "sup", "code", "math":
            guard inCell else { return parser.abortParsing() }
        default:
            parser.abortParsing()
            return
        }
        stack.append(tag)
    }

    func parser(_ parser: XMLParser, foundCharacters text: String) {
        // The streaming parser delivers whitespace-only runs between inline
        // elements as well. Dropping these would fuse adjacent words.
        if inCell { raw += text }
        else if !text.allSatisfy(\.isWhitespace) { parser.abortParsing() }
    }

    func parser(_ parser: XMLParser, didEndElement name: String,
                namespaceURI: String?, qualifiedName: String?) {
        switch stack.popLast() {
        case "p", "div":
            raw += "\n"
        case "td", "th":
            inCell = false
            columns += 1
            if cells.count < ConsensusAlignment.maxItemsPerPage {
                let text = raw.replacingOccurrences(of: "\u{A0}", with: " ")
                    .split(whereSeparator: \.isNewline)
                    .map { $0.trimmingCharacters(in: .whitespaces) }
                    .filter { !$0.isEmpty }
                    .joined(separator: " ")
                cells.append(text)
            }
        case "tr":
            guard columns > 0, width == nil || width == columns else { return parser.abortParsing() }
            width = columns
        default: break
        }
    }
}

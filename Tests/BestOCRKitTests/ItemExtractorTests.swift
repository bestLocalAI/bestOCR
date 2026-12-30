import Foundation
import Testing
@testable import BestOCRKit

/// ItemExtractor (#11): page markdown → typed, normalized items.
struct ItemExtractorTests {

    @Test func splitsProseLinesAndClassifiesMath() {
        let text = """
        First prose line.

        $E = mc^2$
        """
        let items = ItemExtractor.extract(page: 1, text: text)
        #expect(items.count == 2)
        #expect(items[0].kind == .proseLine)
        #expect(items[0].text == "First prose line.")
        #expect(items[1].kind == .math)
    }

    @Test func tableRowsSplitIntoCells() {
        let text = """
        | Col A | Col B |
        |---|---|
        | 0.039 | 0.024 |
        """
        let items = ItemExtractor.extract(page: 1, text: text)
        // Header row → 2 cells; separator row dropped; data row → 2 cells.
        let cells = items.filter { $0.kind == .tableCell }
        #expect(cells.count == 4)
        #expect(cells.map(\.text).contains("0.039"))
        #expect(items.allSatisfy { $0.kind == .tableCell })
    }

    @Test func normalizationCollapsesWhitespaceForMatchingOnly() {
        let a = ItemExtractor.normalize("The  quick   brown fox")
        let b = ItemExtractor.normalize("The quick brown fox")
        #expect(a == b, "whitespace runs must not distinguish responses")
        let c = ItemExtractor.normalize("全形　空白")
        #expect(c == ItemExtractor.normalize("全形 空白"))
    }

    @Test func emptyAndSeparatorLinesProduceNoItems() {
        let items = ItemExtractor.extract(page: 3, text: "\n\n---\n   \n")
        #expect(items.isEmpty)
    }

    @Test func htmlCellsAlignWithPipeSlotsIncludingEmptyColumns() {
        let html = """
        <TABLE class="grid">
          <THEAD><TR><TH>Label</TH><TH>Min</TH><TH>Max</TH></TR></THEAD>
          <TBODY>
            <TR><TD>A &amp; <em>B</em></TD><TD>&nbsp;</TD><TD>0.024</TD></TR>
            <TR><TD/><TD>1</TD><TD></TD></TR>
          </TBODY>
        </TABLE>
        """
        let pipe = """
        | Label | Min | Max |
        | --- | --- | --- |
        | A & B | | 0.024 |
        | | 1 | |
        """
        let native = ItemExtractor.extract(page: 1, text: html)
        let markdown = ItemExtractor.extract(page: 1, text: pipe)
        #expect(native.map(\.text) == ["Label", "Min", "Max", "A & B", "", "0.024", "", "1", ""])
        #expect(native.allSatisfy { $0.kind == .tableCell })
        let slots = ConsensusAlignment.align(page: 1, extractions: ["doc.marker": native, "vlm": markdown])
        #expect(slots.count == 9)
        #expect(slots.allSatisfy { $0.responses.count == 2 })
        #expect(slots.allSatisfy { $0.responses["doc.marker"]?.canonical == $0.responses["vlm"]?.canonical })
    }

    @Test func htmlPreservesInlineContentAndWhitespaceWithoutSplittingLiteralPipes() {
        let text = """
        <table><tr><td data-label="a > b">
        <b>First</b>   <span>word</span><br>next<br/>line
        </td><td>&lt;a&gt; | &#x3B1; &#38; <math>x_1</math></td><td>---</td></tr></table>
        """
        let cells = ItemExtractor.extract(page: 1, text: text)
        #expect(cells.map(\.text) == ["First   word next line", "<a> | α & x_1", "---"])
        #expect(cells.first?.normalized == "First word next line")
    }

    @Test func sameLineTablesDoNotReorderMarkdownOrFormulas() {
        let table = "<table><tr><td>42</td></tr></table>"
        let text = """
        $x + y$
        Start \(table) middle \(table) end
        | one | two |
        | --- | --- |
        $$E=mc^2$$
        """
        let items = ItemExtractor.extract(page: 2, text: text)
        #expect(items.map(\.text) == ["$x + y$", "Start", "42", "middle", "42", "end",
                                      "one", "two", "$$E=mc^2$$"])
        #expect(items.map(\.kind) == [.math, .proseLine, .tableCell, .proseLine, .tableCell,
                                      .proseLine, .tableCell, .tableCell, .math])
    }

    @Test(arguments: [
        #"<table><tr><td colspan="2">a</td></tr></table>"#,
        #"<table><tr><td ROWSPAN="2">a</td></tr></table>"#,
        "<table><tr><td>a</td><td><table><tr><td>b</td></tr></table></td></tr></table>",
        "<table><tr><td>a</td></tr><tr><td>b</td><td>c</td></tr></table>",
        "<table><caption>Note</caption><tr><td>x</td></tr></table>",
        "<table><tr><td>unfinished</td>",
        "<table><tr><td>x</td></tr><tr><td>missing close</tr></table>",
        "<table><tr><td><img/></td></tr></table>",
    ])
    func ambiguousTablesStayIntact(_ text: String) {
        let items = ItemExtractor.extract(page: 1, text: text)
        #expect(items.map(\.text) == [text])
        #expect(items.first?.kind == .proseLine)
    }

    @Test func htmlCapsApplyToCellsAfterRecognizingTheCompleteTable() {
        let large = String(repeating: "x", count: ConsensusAlignment.maxLineLength + 1)
        let tail = String(repeating: "<td>y</td>", count: ConsensusAlignment.maxItemsPerPage)
        let text = "intro\n<table><tr><td>\(large)</td>\(tail)</tr></table>"
        let items = ItemExtractor.extract(page: 1, text: text)
        #expect(items.count == ConsensusAlignment.maxItemsPerPage)
        #expect(items.dropFirst().first?.text.count == ConsensusAlignment.maxLineLength)
        #expect(items.last?.kind == .tableCell)
    }
}

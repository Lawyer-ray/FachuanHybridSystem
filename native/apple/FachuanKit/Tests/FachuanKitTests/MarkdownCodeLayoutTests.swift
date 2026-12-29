import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

final class MarkdownCodeLayoutTests: XCTestCase {
    // MARK: - pieces 分片

    func testPiecesEmptyCodeReturnsNoPieces() {
        XCTAssertEqual(MarkdownCodeLayout.pieces(""), [])
    }

    func testPiecesShortCodeStaysWhole() {
        let code = "let a = 1\nlet b = 2"
        XCTAssertEqual(MarkdownCodeLayout.pieces(code), [code])
    }

    func testPiecesSplitsByLineCapWithoutBreakingLines() {
        let lines = (1...5).map { "line\($0)" }
        let code = lines.joined(separator: "\n")
        let parts = MarkdownCodeLayout.pieces(code, maxLines: 2, maxChars: 3000)
        XCTAssertEqual(parts, ["line1\nline2", "line3\nline4", "line5"])
        // 拼回（片间省略的换行补回）等于原文
        XCTAssertEqual(parts.joined(separator: "\n"), code)
    }

    func testPiecesSplitsByCharCapAtLineBoundary() {
        let code = ["aaaa", "bbbb", "cccc"].joined(separator: "\n")
        let parts = MarkdownCodeLayout.pieces(code, maxLines: 80, maxChars: 10)
        // "aaaa\nbbbb" = 9 字符；再接 "cccc" 会到 14 > 10 → 必须在换行边界分片
        XCTAssertEqual(parts, ["aaaa\nbbbb", "cccc"])
    }

    func testPiecesSplitsOverlongSingleLineOnCharacterBoundary() {
        let code = String(repeating: "x", count: 12)
        let parts = MarkdownCodeLayout.pieces(code, maxLines: 80, maxChars: 5)
        XCTAssertEqual(parts, ["xxxxx", "xxxxx", "xx"])
        XCTAssertEqual(parts.joined(), code)
    }

    func testPiecesOverlongLineKeepsFollowingLinesSeparate() {
        let code = "abcdefghij\nok"
        let parts = MarkdownCodeLayout.pieces(code, maxLines: 80, maxChars: 4)
        XCTAssertEqual(parts, ["abcd", "efgh", "ij", "ok"])
    }

    func testPiecesDoesNotSplitSurrogatePairsOrCombiningCharacters() {
        // 一个 emoji 是 2 个 UTF-16 单元，一个带重音的是两个字素；按 Character 切不得拆散它们。
        let code = "😀😀😀\u{0065}\u{0301}\u{0065}\u{0301}"
        let parts = MarkdownCodeLayout.pieces(code, maxLines: 80, maxChars: 2)
        XCTAssertEqual(parts, ["😀😀", "😀\u{0065}\u{0301}", "\u{0065}\u{0301}"])
        XCTAssertEqual(parts.joined(), code)
    }

    func testPiecesTreatsCJKWideCharactersAsOneCharacterEach() {
        let code = "一二三四五六七八九十"
        let parts = MarkdownCodeLayout.pieces(code, maxLines: 80, maxChars: 4)
        XCTAssertEqual(parts, ["一二三四", "五六七八", "九十"])
        XCTAssertEqual(parts.joined(), code)
    }

    func testPiecesPreservesTrailingNewlineAndBlankLines() {
        let code = "a\n\nb\n"
        let parts = MarkdownCodeLayout.pieces(code, maxLines: 80, maxChars: 3000)
        XCTAssertEqual(parts, [code])
        let split = MarkdownCodeLayout.pieces(code, maxLines: 1, maxChars: 3000)
        XCTAssertEqual(split, ["a", "", "b", ""])
    }

    // MARK: - lineCount / shouldCollapse

    func testLineCountIgnoresTrailingNewlineExtraLine() {
        XCTAssertEqual(MarkdownCodeLayout.lineCount(""), 0)
        XCTAssertEqual(MarkdownCodeLayout.lineCount("a"), 1)
        XCTAssertEqual(MarkdownCodeLayout.lineCount("a\n"), 1)
        XCTAssertEqual(MarkdownCodeLayout.lineCount("a\nb"), 2)
        XCTAssertEqual(MarkdownCodeLayout.lineCount("a\n\nb"), 3)
    }

    func testShouldCollapseThresholds() {
        let forty = (1...40).map { "line\($0)" }.joined(separator: "\n")
        XCTAssertFalse(MarkdownCodeLayout.shouldCollapse(forty), "40 行不折叠")
        let fortyOne = (1...41).map { "line\($0)" }.joined(separator: "\n")
        XCTAssertTrue(MarkdownCodeLayout.shouldCollapse(fortyOne), "41 行折叠")

        let exactly3000 = String(repeating: "a", count: 3000)
        XCTAssertFalse(MarkdownCodeLayout.shouldCollapse(exactly3000), "3000 字符不折叠")
        let over3000 = String(repeating: "a", count: 3001)
        XCTAssertTrue(MarkdownCodeLayout.shouldCollapse(over3000), "3001 字符折叠")
        XCTAssertTrue(MarkdownCodeLayout.shouldCollapse(fortyOne, lines: 40, chars: 10_000))
        XCTAssertFalse(MarkdownCodeLayout.shouldCollapse("a", lines: 40, chars: 3000))
    }

    // MARK: - wraps

    func testWrapsForTextAndMarkdownLanguages() {
        for language in ["text", "txt", "plain", "plaintext", "markdown", "md", "mdx", "TEXT", " Markdown "] {
            XCTAssertTrue(MarkdownCodeLayout.wraps(code: "short", language: language), "\(language) 必换行")
        }
        XCTAssertFalse(MarkdownCodeLayout.wraps(code: "let x = 1", language: "swift"))
        XCTAssertFalse(MarkdownCodeLayout.wraps(code: "short", language: ""))
    }

    func testWrapsTriggersOnOverlongLineCountsCJKAsTwoColumns() {
        let exactly240 = String(repeating: "a", count: 240)
        XCTAssertFalse(MarkdownCodeLayout.wraps(code: exactly240, language: "swift"))
        let over240 = String(repeating: "a", count: 241)
        XCTAssertTrue(MarkdownCodeLayout.wraps(code: over240, language: "swift"))

        // 120 个 CJK 字符 = 240 列不越界，121 个 = 242 列应换行
        XCTAssertFalse(MarkdownCodeLayout.wraps(code: String(repeating: "法", count: 120), language: "swift"))
        XCTAssertTrue(MarkdownCodeLayout.wraps(code: String(repeating: "法", count: 121), language: "swift"))
    }

    func testWrapsResetsColumnCountAfterNewline() {
        let longLine = String(repeating: "a", count: 200)
        let code = "\(longLine)\n\(longLine)"
        XCTAssertFalse(MarkdownCodeLayout.wraps(code: code, language: "swift"), "每行都 ≤240 列，不应因累计换行")
        let tooLong = "\(longLine)\n\(String(repeating: "b", count: 241))"
        XCTAssertTrue(MarkdownCodeLayout.wraps(code: tooLong, language: "swift"))
    }

    // MARK: - shouldHighlight

    func testShouldHighlightDisabledWhileStreaming() {
        XCTAssertFalse(MarkdownCodeLayout.shouldHighlight(code: "let x = 1", language: "swift", streaming: true))
        XCTAssertTrue(MarkdownCodeLayout.shouldHighlight(code: "let x = 1", language: "swift", streaming: false))
    }

    func testShouldHighlightCapsAt20000Characters() {
        let atLimit = String(repeating: "a", count: 20_000)
        let overLimit = String(repeating: "a", count: 20_001)
        XCTAssertTrue(MarkdownCodeLayout.shouldHighlight(code: atLimit, language: "swift", streaming: false))
        XCTAssertFalse(MarkdownCodeLayout.shouldHighlight(code: overLimit, language: "swift", streaming: false))
        XCTAssertEqual(MarkdownCodeLayout.highlightCharacterLimit, MarkdownSyntaxHighlighter.maxHighlightCharacters)
    }

    // MARK: - 高亮语言扩展与 diff 着色

    func testExpandedLanguagesMapAndTokenizeKeywords() {
        for raw in ["yaml", "yml"] {
            XCTAssertEqual(MarkdownSyntaxHighlighter.normalizedLanguage(raw), "yaml")
        }
        let yaml = MarkdownSyntaxHighlighter.tokenize("enabled: true", language: "yaml")
        XCTAssertTrue(yaml.contains { $0.kind == .keyword && "enabled: true"[$0.range] == "true" })

        let toml = MarkdownSyntaxHighlighter.tokenize("debug = true", language: "toml")
        XCTAssertTrue(toml.contains { $0.kind == .keyword })

        let html = MarkdownSyntaxHighlighter.tokenize("<div>ok</div>", language: "html")
        XCTAssertEqual(html.filter { $0.kind == .keyword }.map { "<div>ok</div>"[$0.range] }, ["div", "div"])

        let css = MarkdownSyntaxHighlighter.tokenize("display: flex;", language: "css")
        XCTAssertEqual(css.filter { $0.kind == .keyword }.map { "display: flex;"[$0.range] }, ["display", "flex"])

        let go = MarkdownSyntaxHighlighter.tokenize("func main() {}", language: "go")
        XCTAssertTrue(go.contains { $0.kind == .keyword && "func main() {}"[$0.range] == "func" })

        let rust = MarkdownSyntaxHighlighter.tokenize("fn main() {}", language: "rust")
        XCTAssertTrue(rust.contains { $0.kind == .keyword && "fn main() {}"[$0.range] == "fn" })

        let java = MarkdownSyntaxHighlighter.tokenize("public class A", language: "java")
        XCTAssertEqual(java.filter { $0.kind == .keyword }.map { "public class A"[$0.range] }, ["public", "class"])

        let kotlin = MarkdownSyntaxHighlighter.tokenize("fun main()", language: "kt")
        XCTAssertTrue(kotlin.contains { $0.kind == .keyword && "fun main()"[$0.range] == "fun" })

        let c = MarkdownSyntaxHighlighter.tokenize("static const int x;", language: "c")
        XCTAssertEqual(c.filter { $0.kind == .keyword }.count, 3)

        let cpp = MarkdownSyntaxHighlighter.tokenize("namespace demo {", language: "cpp")
        XCTAssertTrue(cpp.contains { $0.kind == .keyword })

        let csharp = MarkdownSyntaxHighlighter.tokenize("public string Name", language: "cs")
        XCTAssertTrue(csharp.contains { $0.kind == .keyword && "public string Name"[$0.range] == "public" })

        let ruby = MarkdownSyntaxHighlighter.tokenize("def run", language: "ruby")
        XCTAssertTrue(ruby.contains { $0.kind == .keyword && "def run"[$0.range] == "def" })

        let php = MarkdownSyntaxHighlighter.tokenize("function run()", language: "php")
        XCTAssertTrue(php.contains { $0.kind == .keyword && "function run()"[$0.range] == "function" })
    }

    func testDiffSpansMarkAddedAndRemovedLines() {
        let code = "--- a/demo\n+++ b/demo\n@@ -0,0 +1 @@\n-old\n+new\n keep"
        let spans = MarkdownSyntaxHighlighter.tokenize(code, language: "diff")
        XCTAssertEqual(MarkdownSyntaxHighlighter.normalizedLanguage("patch"), "diff")
        let added = spans.filter { $0.kind == .addition }.map { code[$0.range] }
        let removed = spans.filter { $0.kind == .removal }.map { code[$0.range] }
        XCTAssertEqual(added, ["+new"])
        XCTAssertEqual(removed, ["-old"])
        let highlighted = MarkdownSyntaxHighlighter.highlight("+new", language: "diff")
        XCTAssertTrue(highlighted.runs.contains { $0.foregroundColor == FachuanColor.statusGreenFg })
        let highlightedRemoved = MarkdownSyntaxHighlighter.highlight("-old", language: "diff")
        XCTAssertTrue(highlightedRemoved.runs.contains { $0.foregroundColor == FachuanColor.statusRedFg })
    }
}

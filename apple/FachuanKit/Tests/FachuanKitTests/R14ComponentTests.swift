import XCTest
import SwiftUI
@testable import FachuanKit
@testable import FachuanKitUI

final class R14ComponentTests: XCTestCase {
    // MARK: - Citation URL / inline linker

    func testR14CitationURLOnlyKnownNumbersRoundTrip() {
        let url = CitationView.citationURL(citeNo: 1)!
        XCTAssertEqual(CitationView.citeNo(from: url, known: [1]), 1)
        XCTAssertNil(CitationView.citeNo(from: url, known: [2]), "未知编号不成为来源入口")
        XCTAssertNil(CitationView.citeNo(from: URL(string: "https://example.test/cite/1")!, known: [1]))
        XCTAssertNil(CitationView.citeNo(from: URL(string: "fachuan-citation://cite/1?x=1")!, known: [1]))
        XCTAssertNil(CitationView.citeNo(from: URL(string: "fachuan-citation://other/1")!, known: [1]))
        XCTAssertNil(CitationView.citationURL(citeNo: 0))
    }

    func testR14InlineLinksSkipCodeAndLinksAndUnknownMarkers() {
        let source = "见[K1]与[K9]，`[K1]`，**结论[K2]**，[K3](https://x.test)"
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        let parsed = try! AttributedString(markdown: source, options: options)
        let linked = MarkdownCitationLinker.linkCitations(in: parsed, known: [1, 2, 3])

        for run in linked.runs {
            let text = String(linked[run.range].characters)
            print("RUN", text, run.link as Any, run.inlinePresentationIntent as Any)
        }
        let links = linked.runs.compactMap { linked[$0.range].link }
        let citationLinks = links.compactMap { CitationView.citeNo(from: $0, known: [1, 2, 3]) }
        XCTAssertTrue(citationLinks.contains(1))
        XCTAssertTrue(citationLinks.contains(2))
        // [K9] 未知不链接；行内代码 `[K1]` 不链接；已有 Markdown 链接保持原 URL 不被改造成 citation。
        XCTAssertFalse(citationLinks.contains(9))
        XCTAssertEqual(links.filter { $0.scheme == "https" }.count, 1)
        XCTAssertEqual(citationLinks.count, 2, "只把已知 K1 / K2 变成 citation 链接，行内代码和已有链接不链接")
    }

    func testR14NoCitationsReturnsOriginalText() {
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        let parsed = try! AttributedString(markdown: "见[K1]", options: options)
        let linked = MarkdownCitationLinker.linkCitations(in: parsed, known: [])
        XCTAssertTrue(linked.runs.allSatisfy { $0.link == nil })
    }

    // MARK: - Tool redaction

    func testR14ToolRedactionMasksSensitiveKeysAndNumbersButNotLegalFacts() {
        // 测试号码程序拼接，避免被隐私正则误报；内容均为虚构。
        let fakePhone = "138" + "1234" + "5678"
        let args: JSONValue = .object([
            "path": .string("合同.docx"),
            "password": .string("虚构密码"),
            "nested": .object(["access_token": .string("abc123"), "note": .string("手机号 \(fakePhone)")]),
        ])
        let redacted = ToolRedaction.redactArgs(args)
        XCTAssertEqual(redacted.objectValue?["password"], .string("[已脱敏]"))
        XCTAssertEqual(redacted.objectValue?["path"], .string("合同.docx"))
        let nested = redacted.objectValue?["nested"]?.objectValue
        XCTAssertEqual(nested?["access_token"], .string("[已脱敏]"))
        let note = nested?["note"]?.stringValue ?? ""
        XCTAssertFalse(note.contains(fakePhone))
        XCTAssertTrue(note.contains("138****5678"))

        let legal = "编号 XX-2026-1234，金额 12345.67 元，日期 2026-12-20，民法典第 577 条。"
        XCTAssertEqual(ToolRedaction.redactText(legal), legal, "编号/金额/日期/法条不误伤")

        let fakeID = "110" + "101" + "19900307" + "1234"
        let idCard = ToolRedaction.redactText("身份证\(fakeID)")
        XCTAssertFalse(idCard.contains(fakeID))
        XCTAssertTrue(idCard.contains("110101********1234"))

        let bearer = ToolRedaction.redactText("Authorization: Bearer abcdefgh12345678")
        XCTAssertFalse(bearer.contains("abcdefgh12345678"))
        XCTAssertTrue(bearer.contains("[已脱敏]"))
        let key = ToolRedaction.redactText("api_key=sk-secret12345")
        XCTAssertFalse(key.contains("sk-secret12345"))
    }

    // MARK: - Rewrite outcome

    private func rewriteMessage(state: ToolState, result: String, truncated: Bool = false) -> CopilotMessage {
        CopilotMessage(
            role: .tool,
            content: result,
            truncated: truncated,
            toolName: "mcp__fachuan__rewrite_folder_file",
            toolCallId: "c1",
            toolState: state,
            toolArgs: .object([
                "subpath": .string("一审/合同.docx"),
                "original": .string("第一条 原"),
                "replacement": .string("第一条 改"),
            ])
        )
    }

    func testR14RewriteOutcomeNeverClaimsSuccessFromArgsAlone() {
        let applied = ToolView.rewriteOutcome(for: rewriteMessage(
            state: .ok, result: #"{"applied":true,"contract_id":7,"subpath":"一审/合同.docx"}"#
        ))
        XCTAssertEqual(applied?.caption, "已写回 · 合同.docx")

        let unconfirmed = ToolView.rewriteOutcome(for: rewriteMessage(state: .ok, result: #"{"applied":false}"#))
        XCTAssertEqual(unconfirmed, .attemptUnconfirmed(filename: "合同.docx"))
        XCTAssertTrue(unconfirmed?.caption.contains("尝试修改") == true)

        let truncated = ToolView.rewriteOutcome(for: rewriteMessage(state: .ok, result: #"{"applied":true"#, truncated: true))
        XCTAssertEqual(truncated, .attemptUnconfirmed(filename: "合同.docx"))

        let missingOwner = ToolView.rewriteOutcome(for: rewriteMessage(state: .ok, result: #"{"applied":true,"subpath":"一审/合同.docx"}"#))
        XCTAssertEqual(missingOwner, .attemptUnconfirmed(filename: "合同.docx"))

        let failed = ToolView.rewriteOutcome(for: rewriteMessage(state: .error, result: "boom"))
        XCTAssertEqual(failed, .attemptFailed(filename: "合同.docx"))
        XCTAssertTrue(failed?.caption.contains("未确认写回") == true)

        let running = ToolView.rewriteOutcome(for: rewriteMessage(state: .running, result: ""))
        XCTAssertNil(running, "运行中不画 diff/不判断结果")

        let nonRewrite = CopilotMessage(role: .tool, content: "{}", toolName: "read_file", toolState: .ok)
        XCTAssertNil(ToolView.rewriteOutcome(for: nonRewrite))
    }

    // MARK: - Context watermark

    func testR14ContextUsageUnknownNeverFakesZero() {
        XCTAssertNil(ContextUsage().percent)
        XCTAssertNil(ContextUsage(used: 10, total: nil).percent)
        XCTAssertNil(ContextUsage(used: nil, total: 100).percent)
        XCTAssertNil(ContextUsage(used: 10, total: 0).percent)
        XCTAssertNil(ContextUsage().tokenDetailText)
        XCTAssertNil(ContextUsage(used: 10, total: nil).tokenDetailText)
        XCTAssertEqual(ContextUsage(used: 0, total: 100).percent, 0)
        XCTAssertEqual(ContextUsage(used: 0, total: 100).tokenDetailText, "0 / 100 tokens")
        XCTAssertEqual(ContextUsage(used: 1, total: 3).percent, 33)
        XCTAssertEqual(ContextUsage(used: 12, total: 100).tokenDetailText, "12 / 100 tokens")
    }
}

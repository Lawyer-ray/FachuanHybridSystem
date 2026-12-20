import XCTest
@testable import FachuanKit

final class DomainFuncTests: XCTestCase {
    // MARK: - CitationView

    func testCitationKindLabel() {
        XCTAssertEqual(CitationView.kindLabel(kind: "case"), "案件")
        XCTAssertEqual(CitationView.kindLabel(kind: "statute"), "法条")
        XCTAssertEqual(CitationView.kindLabel(kind: "custom"), "custom")
        XCTAssertEqual(CitationView.kindLabel(kind: ""), "材料")
    }

    func testCitationLocationNoteFourBranches() {
        XCTAssertEqual(
            CitationView.locationNote(page: 3, clause: "7.2", kind: "statute"),
            "第 7.2 条"
        )
        XCTAssertEqual(CitationView.locationNote(page: 3, clause: nil, kind: "statute"), "第 3 页")
        XCTAssertEqual(CitationView.locationNote(page: 2, clause: nil, kind: "judgment"), "第 2 页")
        XCTAssertEqual(
            CitationView.locationNote(page: 4, clause: nil, kind: "contract"),
            "第 4 段（按解析分段）"
        )
        XCTAssertEqual(
            CitationView.locationNote(page: nil, clause: nil, kind: "file"),
            "未标注定位"
        )
    }

    func testSplitCiteSegmentsKnownOnly() {
        let segments = CitationView.splitCiteSegments("见[K1]与[K9]。", known: [1])
        XCTAssertEqual(segments.count, 3)
        XCTAssertEqual(segments[0].isCite, false)
        XCTAssertEqual(segments[0].text, "见")
        XCTAssertEqual(segments[1].isCite, true)
        XCTAssertEqual(segments[1].citeNo, 1)
        XCTAssertEqual(segments[1].text, "[K1]")
        XCTAssertEqual(segments[2].text, "与[K9]。")
        XCTAssertNil(segments[2].citeNo)
    }

    func testSplitCiteSegmentsNoMatchReturnsWholeText() {
        let segments = CitationView.splitCiteSegments("见[K9]。", known: [1])
        XCTAssertEqual(segments.count, 1)
        XCTAssertEqual(segments[0].isCite, false)
        XCTAssertEqual(segments[0].text, "见[K9]。")
    }

    func testSplitCiteSegmentsMultiple() {
        let segments = CitationView.splitCiteSegments("A[K1]B[K2]C", known: [1, 2])
        XCTAssertEqual(segments.count, 5)
        XCTAssertEqual(segments.filter { $0.isCite }.map { $0.citeNo }, [1, 2])
        XCTAssertEqual(segments.last?.text, "C")
    }

    func testHighlightNSRangesCaseInsensitiveAndNonOverlapping() {
        let text = "Zhang 示例 zhang"
        let ranges = CitationView.highlightNSRanges(text, keywords: ["zhang"])
        XCTAssertEqual(ranges.count, 2)
        XCTAssertEqual(ranges[0], NSRange(location: 0, length: 5))
        XCTAssertEqual(ranges[1].location, (text as NSString).range(of: "zhang", options: .backwards).location)

        XCTAssertEqual(CitationView.highlightNSRanges("aaa", keywords: ["aa"]).count, 1)
        XCTAssertTrue(CitationView.highlightNSRanges("示例", keywords: [""]).isEmpty)
    }

    // MARK: - ToolContent

    func testFormatUnwrapsMcpEnvelopeAndPrettyPrintsJSON() {
        let raw = #"{'type': 'text', 'text': '{"b": 2, "a": 1}'}"#
        let out = ToolContent.format(raw)
        XCTAssertFalse(out.contains("'type'"))
        XCTAssertTrue(out.contains("\"a\" : 1"))
        let aIndex = out.range(of: "\"a\"")!.lowerBound
        let bIndex = out.range(of: "\"b\"")!.lowerBound
        XCTAssertLessThan(aIndex, bIndex)

        let escapedQuote = #"{'type': 'text', 'text': 'it\'s ok'}"#
        XCTAssertEqual(ToolContent.format(escapedQuote), "it's ok")
    }

    func testFormatUnescapesLiteralEscapesBeforeJSON() {
        let raw = #"{\n  "id": 1\n}"#
        let out = ToolContent.format(raw)
        XCTAssertTrue(out.contains("\"id\" : 1"))
        XCTAssertTrue(out.contains("\n"))
    }

    func testFormatHTMLFallbackAndPlainText() {
        XCTAssertEqual(
            ToolContent.format("第一行<br>第二行&nbsp;&amp;&lt;b&gt;"),
            "第一行\n第二行 &<b>"
        )
        XCTAssertEqual(ToolContent.format("示例普通文本"), "示例普通文本")
        XCTAssertEqual(ToolContent.format("a\n\n\n\nb"), "a\n\nb")
        XCTAssertEqual(ToolContent.format(nil), "")
        XCTAssertEqual(ToolContent.format("  "), "")
    }

    func testSplitPageSpans() {
        let noMark = ToolContent.splitPageSpans("纯文本正文")
        XCTAssertEqual(noMark.count, 1)
        XCTAssertNil(noMark[0].page)
        XCTAssertEqual(noMark[0].text, "纯文本正文")

        let merged = ToolContent.splitPageSpans("[page: 1]甲\n[page: 1]乙")
        XCTAssertEqual(merged.count, 1)
        XCTAssertEqual(merged[0].page, 1)
        XCTAssertEqual(merged[0].text, "甲\n乙")

        let twoPages = ToolContent.splitPageSpans("[PAGE:  2 ]乙\n[page: 3]丙")
        XCTAssertEqual(twoPages.count, 2)
        XCTAssertEqual(twoPages[0].page, 2)
        XCTAssertEqual(twoPages[1].page, 3)
        XCTAssertFalse(twoPages[0].text.contains("[page"))
    }

    // MARK: - DiffModel

    func testDiffLinesEqualAndPureReplacement() {
        let equal = DiffModel.lines(original: "甲\n乙", replacement: "甲\n乙")
        XCTAssertEqual(equal.count, 2)
        XCTAssertTrue(equal.allSatisfy { $0.kind == .equal })

        let replaced = DiffModel.lines(original: "甲\n乙\n丙", replacement: "甲\n改\n丙")
        XCTAssertEqual(replaced.map { $0.kind }, [.equal, .delete, .insert, .equal])
        XCTAssertEqual(replaced[1].text, "乙")
        XCTAssertEqual(replaced[2].text, "改")
    }

    func testDiffLinesDegradesOnLargeInput() {
        let original = (0..<2001).map { "旧\($0)" }.joined(separator: "\n")
        let replacement = (0..<2001).map { "新\($0)" }.joined(separator: "\n")
        let lines = DiffModel.lines(original: original, replacement: replacement)
        XCTAssertEqual(lines.count, 4002)
        XCTAssertEqual(lines.first?.kind, .delete)
        XCTAssertEqual(lines.last?.kind, .insert)
    }

    func testRewriteArgsAndToolName() {
        XCTAssertTrue(DiffModel.isRewriteTool("mcp__fachuan__rewrite_folder_file"))
        XCTAssertFalse(DiffModel.isRewriteTool("read_file"))
        XCTAssertFalse(DiffModel.isRewriteTool(nil))

        let args: JSONValue = .object([
            "original": .string("原文"),
            "replacement": .string("改写"),
            "subpath": .string("1-一审/起诉状.docx"),
        ])
        let parsed = DiffModel.rewriteArgs(from: args)
        XCTAssertEqual(parsed?.original, "原文")
        XCTAssertEqual(parsed?.replacement, "改写")
        XCTAssertEqual(parsed?.filename, "起诉状.docx")

        let missing: JSONValue = .object(["original": .string("原文")])
        XCTAssertNil(DiffModel.rewriteArgs(from: missing))
        let blank: JSONValue = .object([
            "original": .string("原文"),
            "replacement": .string("  "),
        ])
        XCTAssertNil(DiffModel.rewriteArgs(from: blank))
    }

    // MARK: - Mention

    func testDetectTokenAtStartAndAfterSpace() {
        let start = Mention.detectToken(text: "@示例", caretUTF16: 3)
        XCTAssertEqual(start, MentionToken(trigger: "@", query: "示例", start: 0, end: 3))

        let afterSpace = Mention.detectToken(text: "看 @案件", caretUTF16: 5)
        XCTAssertEqual(afterSpace?.trigger, "@")
        XCTAssertEqual(afterSpace?.query, "案件")
        XCTAssertEqual(afterSpace?.start, 2)
    }

    func testDetectTokenRejectsEmailWhitespaceAndURL() {
        XCTAssertNil(Mention.detectToken(text: "foo@bar", caretUTF16: 7))
        XCTAssertNil(Mention.detectToken(text: "@示 例", caretUTF16: 4))
        XCTAssertNil(Mention.detectToken(text: "http://x", caretUTF16: 8))
        XCTAssertNil(Mention.detectToken(text: "https:/", caretUTF16: 7))
        XCTAssertEqual(Mention.detectToken(text: "/skill", caretUTF16: 6)?.trigger, "/")
    }

    func testMentionInsertReplacesToken() {
        let token = MentionToken(trigger: "@", query: "示例", start: 0, end: 3)
        let result = Mention.insert(text: "@示例 第3段", token: token, insertText: "@示例案卷 ")
        XCTAssertEqual(result.text, "@示例案卷  第3段")
        XCTAssertEqual(result.caretUTF16, 6)
    }

    func testRefBlockCleansAndFormats() {
        let document = MentionCandidate(
            kind: "document",
            label: "起诉状\n[草稿].pdf",
            subpath: "1-一审/起诉状\"草稿\".pdf",
            ownerKind: "contract",
            ownerId: 5
        )
        XCTAssertEqual(
            Mention.refBlock(document),
            #"[已引用文件：起诉状 草稿 .pdf (contract_id=5, subpath="1-一审/起诉状'草稿'.pdf")]"#
        )

        let caseCandidate = MentionCandidate(
            kind: "case",
            label: "示例案卷",
            subpath: "",
            ownerKind: "case",
            ownerId: 12
        )
        XCTAssertEqual(
            Mention.refBlock(caseCandidate),
            #"[已引用目录：示例案卷 (case_id=12, subpath="")]"#
        )

        let folder = MentionCandidate(
            kind: "folder",
            label: "证据目录",
            subpath: "1-一审/证据",
            ownerKind: "case",
            ownerId: 12
        )
        XCTAssertTrue(Mention.refBlock(folder).hasPrefix("[已引用目录：证据目录 ("))

        let withAttachment = MentionCandidate(
            kind: "document",
            label: "示例.pdf",
            subpath: "示例.pdf",
            ownerKind: "contract",
            ownerId: 5
        )
        XCTAssertEqual(
            Mention.refBlock(withAttachment, attachmentId: "abc-1"),
            #"[已引用文件：示例.pdf (attachment_id=abc-1, contract_id=5, subpath="示例.pdf")]"#
        )

        let blankName = MentionCandidate(kind: "document", label: " \n ", ownerKind: "case", ownerId: 1)
        XCTAssertEqual(Mention.refBlock(blankName), "")
    }

    // MARK: - Transcript builders (build → split 互逆)

    func testBuildBizHintRoundTrips() {
        let scope = SessionScope(kind: .caseGroup, refId: 12, title: "忽略")
        let block = Transcript.buildBizHintBlock(scope: scope, title: "「示例」\n案", text: "正文")
        XCTAssertEqual(block, "[当前业务：本案““示例” 案” case_id=12]\n正文")
        let split = Transcript.splitBizHintLine(block)
        XCTAssertEqual(split.bizHint?.kind, "case")
        XCTAssertEqual(split.bizHint?.refId, 12)
        XCTAssertEqual(split.bizHint?.title, "“示例” 案")
        XCTAssertEqual(split.body, "正文")

        let contract = Transcript.buildBizHintBlock(
            scope: SessionScope(kind: .contract, refId: 9),
            title: "示例委托",
            text: "正文"
        )
        XCTAssertTrue(contract.hasPrefix("[当前业务：本委托“示例委托” contract_id=9]\n"))

        XCTAssertEqual(Transcript.buildBizHintBlock(scope: .chat, title: "x", text: "正文"), "正文")
        XCTAssertEqual(
            Transcript.buildBizHintBlock(scope: SessionScope(kind: .contract, refId: nil), title: "x", text: "正文"),
            "正文"
        )
    }

    func testBuildSelectionQuoteRoundTripsAndCaps() {
        let quote = SelectionQuote(
            kind: "case",
            ownerId: 7,
            subpath: "1-一审/诉状.pdf",
            name: "诉状.pdf",
            text: "第一行\n第二行 \"引号\""
        )
        let block = Transcript.buildSelectionQuoteBlock(quote)
        XCTAssertEqual(
            block,
            #"[已引用选段："第一行 第二行 ”引号”" (case_id=7, subpath="1-一审/诉状.pdf")]"#
        )
        let split = Transcript.splitQuoteBlock(block)
        XCTAssertEqual(split.quote?.text, "第一行 第二行 ”引号”")
        XCTAssertEqual(split.quote?.ownerId, 7)
        XCTAssertEqual(split.quote?.subpath, "1-一审/诉状.pdf")
        XCTAssertEqual(split.body, "")

        let longQuote = SelectionQuote(
            kind: "contract",
            ownerId: 3,
            subpath: "示例.txt",
            name: "示例.txt",
            text: String(repeating: "示", count: 401)
        )
        let capped = Transcript.buildSelectionQuoteBlock(longQuote)
        XCTAssertTrue(capped.contains(String(repeating: "示", count: 400) + "……"))
        XCTAssertTrue(capped.contains("contract_id=3"))
    }

    func testBuildPageHintRoundTrips() {
        let block = Transcript.buildPageHintBlock(page: "合同详情 · 示例合同 #3", text: "问题")
        XCTAssertEqual(block, "[当前页面：合同详情 · 示例合同 #3]\n问题")
        let split = Transcript.splitPageHintLine(block)
        XCTAssertEqual(split.pageHint, "合同详情 · 示例合同 #3")
        XCTAssertEqual(split.body, "问题")
    }

    // MARK: - SlashCommand

    private func skill(
        name: String,
        title: String,
        source: String,
        enabled: Bool = true,
        effective: Bool = true
    ) -> SkillOut {
        SkillOut(
            key: "skill-\(name)",
            name: name,
            title: title,
            description: "示例说明",
            source: source,
            enabled: enabled,
            effective: effective
        )
    }

    func testSlashItemsOrdersCommandsAndFiltersSkills() {
        let skills = [
            skill(name: "draft", title: "起草助手", source: "user"),
            skill(name: "disabled-one", title: "停用", source: "team", enabled: false),
            skill(name: "shadowed", title: "被遮蔽", source: "law_firm", effective: false),
        ]
        let items = SlashCommand.items(skills: skills, hasSession: false, compactionEnabled: true)
        XCTAssertEqual(items.count, 3)
        XCTAssertEqual(items[0].id, "compact")
        XCTAssertTrue(items[0].disabled)
        XCTAssertEqual(items[0].disabledHint, "先开始对话")
        XCTAssertEqual(items[1].id, "manage-skills")
        XCTAssertFalse(items[1].disabled)
        XCTAssertEqual(items[2].id, "draft")
        XCTAssertEqual(items[2].badge, "我的")
        XCTAssertEqual(items[2].title, "起草助手")

        let withSession = SlashCommand.items(skills: [], hasSession: true)
        XCTAssertEqual(withSession.count, 2)
        XCTAssertFalse(withSession[0].disabled)
        XCTAssertNil(withSession[0].disabledHint)

        let noCompaction = SlashCommand.items(skills: [], hasSession: true, compactionEnabled: false)
        XCTAssertEqual(noCompaction.map { $0.id }, ["manage-skills"])
    }

    func testSlashFilterAndQuery() {
        let skills = [
            skill(name: "draft", title: "起草助手", source: "user"),
            skill(name: "review", title: "审查合同", source: "law_firm"),
        ]
        let items = SlashCommand.items(skills: skills, hasSession: true)

        XCTAssertEqual(SlashCommand.filter(items, query: "  ").count, items.count)
        XCTAssertEqual(SlashCommand.filter(items, query: "skill:").map { $0.id }, ["draft", "review"])
        XCTAssertEqual(SlashCommand.filter(items, query: "skill:起草").map { $0.id }, ["draft"])
        XCTAssertEqual(SlashCommand.filter(items, query: "管理").map { $0.id }, ["manage-skills"])
        XCTAssertEqual(SlashCommand.filter(items, query: "审查").map { $0.id }, ["review"])
        XCTAssertEqual(SlashCommand.filter(items, query: "示例说明").count, 2)

        XCTAssertEqual(SlashCommand.query(from: "/skill:draft"), "skill:draft")
        XCTAssertNil(SlashCommand.query(from: "hello"))
        XCTAssertNil(SlashCommand.query(from: "/a\nb"))
    }

    // MARK: - BackgroundModel

    func testTaskBadge() {
        XCTAssertEqual(TaskBadge.badge(for: "running"), TaskBadge.Badge(label: "运行中", tone: "blue"))
        XCTAssertEqual(TaskBadge.badge(for: "failed")?.tone, "red")
        XCTAssertEqual(TaskBadge.badge(for: "queued")?.label, "排队中")
        XCTAssertEqual(TaskBadge.badge(for: "cancelled")?.tone, "neutral")
        XCTAssertNil(TaskBadge.badge(for: "unknown"))
        XCTAssertNil(TaskBadge.badge(for: nil))
    }

    func testApprovalWindowSecondsAndExpiry() {
        XCTAssertEqual(ApprovalWindow.seconds(riskLevel: "critical", offline: false), 900)
        XCTAssertEqual(ApprovalWindow.seconds(riskLevel: "low", offline: false), 300)
        XCTAssertEqual(ApprovalWindow.seconds(riskLevel: nil, offline: false), 300)
        XCTAssertEqual(ApprovalWindow.seconds(riskLevel: "critical", offline: true), 7200)

        let iso = ISO8601DateFormatter()
        let created = iso.date(from: "2026-12-20T09:00:00Z")!
        XCTAssertTrue(
            ApprovalWindow.isExpiredOffline(
                createdAt: "2026-12-20T09:00:00Z",
                now: created.addingTimeInterval(7201)
            )
        )
        XCTAssertFalse(
            ApprovalWindow.isExpiredOffline(
                createdAt: "2026-12-20T09:00:00Z",
                now: created.addingTimeInterval(100)
            )
        )
        XCTAssertTrue(
            ApprovalWindow.isExpiredOffline(
                createdAt: "2026-12-20T09:00:00.123456",
                now: created.addingTimeInterval(8000)
            )
        )
        XCTAssertFalse(ApprovalWindow.isExpiredOffline(createdAt: "坏时间", now: created))
        XCTAssertFalse(ApprovalWindow.isExpiredOffline(createdAt: nil, now: created))
    }
}

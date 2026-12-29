import XCTest
@testable import FachuanKit

final class StateTranscriptTests: XCTestCase {
    private let fileRef = #"[已引用文件：示例合同.docx (attachment_id=a1b2c3d4-0000-0000-0000-000000000000, contract_id=8, subpath="1-一审/示例合同.docx")]"#
    private let secondFileRef = #"[已引用文件：示例判决.pdf (attachment_id=b2c3d4e5-0000-0000-0000-000000000001, contract_id=9, subpath="示例判决.pdf")]"#
    private let quoteBlock = #"[已引用选段："示例条款文本" (contract_id=8, subpath="1-一审/示例合同.docx")]"#

    func testSplitRefBlocksParsesFileAndFolderBlocks() {
        let file = Transcript.splitRefBlocks(fileRef)
        XCTAssertEqual(file.refs, [SentRefMeta(
            kind: "contract",
            ownerId: 8,
            subpath: "1-一审/示例合同.docx",
            name: "示例合同.docx",
            isFolder: false
        )])
        XCTAssertEqual(file.body, "")

        let caseFile = Transcript.splitRefBlocks(
            #"[已引用文件：示例记录.txt (attachment_id=c3d4e5f6-0000-0000-0000-000000000002, case_id=99, subpath="证据/示例记录.txt")]"#
        )
        XCTAssertEqual(caseFile.refs.first?.kind, "case")
        XCTAssertEqual(caseFile.refs.first?.ownerId, 99)
        XCTAssertEqual(caseFile.refs.first?.subpath, "证据/示例记录.txt")
        XCTAssertEqual(caseFile.refs.first?.isFolder, false)

        let folder = Transcript.splitRefBlocks(
            "[已引用目录：1-一审 (contract_id=8, subpath=\"1-一审\")]\n[已引用目录：证据 (case_id=99, subpath=\"证据\")]"
        )
        XCTAssertEqual(folder.refs.count, 2)
        XCTAssertEqual(folder.refs[0], SentRefMeta(
            kind: "contract", ownerId: 8, subpath: "1-一审", name: "1-一审", isFolder: true
        ))
        XCTAssertEqual(folder.refs[1], SentRefMeta(
            kind: "case", ownerId: 99, subpath: "证据", name: "证据", isFolder: true
        ))
        XCTAssertEqual(folder.body, "")
    }

    func testSplitRefBlocksKeepsBodyAndIgnoresNonBlocks() {
        let mixed = Transcript.splitRefBlocks("\(fileRef)\n请对比关键条款。\n\(secondFileRef)")
        XCTAssertEqual(mixed.refs.count, 2)
        XCTAssertEqual(mixed.body, "请对比关键条款。")

        let plain = "普通提问\n[已引用文件：像但不是]"
        let unchanged = Transcript.splitRefBlocks(plain)
        XCTAssertTrue(unchanged.refs.isEmpty)
        XCTAssertEqual(unchanged.body, plain)
    }

    func testSplitQuoteBlockParsesAndHandlesNoQuote() {
        let parsed = Transcript.splitQuoteBlock("\(quoteBlock)\n请结合原文件分析")
        XCTAssertEqual(parsed.quote, SelectionQuote(
            kind: "contract",
            ownerId: 8,
            subpath: "1-一审/示例合同.docx",
            name: "示例合同.docx",
            text: "示例条款文本"
        ))
        XCTAssertEqual(parsed.body, "请结合原文件分析")

        let caseQuote = Transcript.splitQuoteBlock(
            #"[已引用选段："另一段" (case_id=99, subpath="证据/说明.txt")]"#
        )
        XCTAssertEqual(caseQuote.quote?.kind, "case")
        XCTAssertEqual(caseQuote.quote?.ownerId, 99)
        XCTAssertEqual(caseQuote.quote?.name, "说明.txt")

        let plain = "没有引用的消息"
        let unchanged = Transcript.splitQuoteBlock(plain)
        XCTAssertNil(unchanged.quote)
        XCTAssertEqual(unchanged.body, plain)
    }

    func testSplitPageHintLineOnlyMatchesFirstLine() {
        let parsed = Transcript.splitPageHintLine("[当前页面：办案列表页]\n这个页面有什么功能")
        XCTAssertEqual(parsed.pageHint, "办案列表页")
        XCTAssertEqual(parsed.body, "这个页面有什么功能")

        let plain = Transcript.splitPageHintLine("普通消息")
        XCTAssertNil(plain.pageHint)
        XCTAssertEqual(plain.body, "普通消息")

        let notFirst = Transcript.splitPageHintLine("前言行\n[当前页面：某页]")
        XCTAssertNil(notFirst.pageHint)
        XCTAssertEqual(notFirst.body, "前言行\n[当前页面：某页]")
    }

    func testSplitBizHintLineMatchesCurlyQuotesAndFirstLineOnly() {
        let contractHint = Transcript.splitBizHintLine("[当前业务：本委托“示例甲方” contract_id=8]\n梳理材料")
        XCTAssertEqual(contractHint.bizHint, BizHint(kind: "contract", title: "示例甲方", refId: 8))
        XCTAssertEqual(contractHint.body, "梳理材料")

        let caseHint = Transcript.splitBizHintLine("[当前业务：本案“示例公司诉示例银行案” case_id=217]\n梳理材料")
        XCTAssertEqual(caseHint.bizHint, BizHint(kind: "case", title: "示例公司诉示例银行案", refId: 217))
        XCTAssertEqual(caseHint.body, "梳理材料")

        let plain = Transcript.splitBizHintLine("普通消息")
        XCTAssertNil(plain.bizHint)
        XCTAssertEqual(plain.body, "普通消息")

        let notFirst = Transcript.splitBizHintLine("前言行\n[当前业务：本委托“示例甲方” contract_id=8]")
        XCTAssertNil(notFirst.bizHint)

        let oldQuotes = Transcript.splitBizHintLine("[当前业务：本委托「示例甲方」 contract_id=8]\n问")
        XCTAssertNil(oldQuotes.bizHint)
        XCTAssertEqual(oldQuotes.body, "[当前业务：本委托「示例甲方」 contract_id=8]\n问")
    }

    func testHistoryToMessagesUserAnchorsAndRefsRoundTrip() {
        let content = """
        [当前页面：合同详情]
        [当前业务：本委托“示例甲方” contract_id=8]
        \(fileRef)
        \(quoteBlock)
        请分析
        """
        let messages = Transcript.historyToMessages([
            AgentHistoryMessage(messageId: 1, role: "user", content: content)
        ])
        XCTAssertEqual(messages.count, 1)
        let message = messages[0]
        XCTAssertEqual(message.id, "db-1")
        XCTAssertEqual(message.serverId, 1)
        XCTAssertEqual(message.role, .user)
        XCTAssertEqual(message.content, "请分析")
        XCTAssertEqual(message.pageHint, "合同详情")
        XCTAssertEqual(message.bizHint, BizHint(kind: "contract", title: "示例甲方", refId: 8))
        XCTAssertEqual(message.refs, [SentRefMeta(
            kind: "contract",
            ownerId: 8,
            subpath: "1-一审/示例合同.docx",
            name: "示例合同.docx",
            isFolder: false
        )])
        XCTAssertEqual(message.quote?.text, "示例条款文本")
        XCTAssertEqual(message.quote?.name, "示例合同.docx")
        XCTAssertNil(message.model)
        XCTAssertTrue(message.citations.isEmpty)
    }

    func testHistoryMixedDateFormatsRemainIndependentWithinPage() {
        let timestamps = [
            "2026-01-02T11:04:05.125000+08:00", "2026-01-02T03:04:05Z",
            "2026-01-02 03:04:05", "2026-01-02T03:04:05.125000", "2026-01-02T03:04:05",
            "invalid", "", "2026-01-01T22:04:05.125-05:00",
        ]
        let rows = timestamps.enumerated().map {
            AgentHistoryMessage(messageId: $0.offset + 1, role: "assistant", content: "", createdAt: $0.element)
        }
        let anchor = Date(timeIntervalSince1970: 1_767_323_045)
        let fractional = anchor.addingTimeInterval(0.125)
        XCTAssertEqual(Transcript.historyToMessages(rows).map(\.createdAt),
                       [fractional, anchor, anchor, fractional, anchor, nil, nil, fractional])
    }

    func testUserBubbleKeepsWhitespaceAndSeparatesMixedAttachments() {
        let timestamp = Date(timeIntervalSince1970: 123)
        for body in ["", "  问题\r\n第二行\n", "【示例】\n", "[正文]  \n"] {
            let message = Transcript.userBubble(id: "local", content: body, createdAt: timestamp)
            XCTAssertEqual(message, CopilotMessage(id: "local", role: .user, content: body, createdAt: timestamp))
        }
        let message = Transcript.userBubble(
            id: "mixed", content: "\(quoteBlock)\n\(fileRef)\n[正文]\n[已上传附件：中文.pdf (attachment_id=aa-1)]"
        )
        XCTAssertEqual(message.content, "[正文]")
        XCTAssertEqual(message.quote?.text, "示例条款文本")
        XCTAssertEqual(message.refs.map(\.name), ["示例合同.docx"])
        XCTAssertEqual(message.attachmentRefs, [SentAttachmentRef(attachmentId: "aa-1", name: "中文.pdf")])
    }

    func testUserIDAdoptionPreservesOrderAndExcludesLocalCopies() {
        var copy = CopilotMessage(id: "copy", role: .user, content: "问题")
        copy.isLocalCopy = true
        let shown = [CopilotMessage(id: "existing", serverId: 1, role: .user, content: "问题"), copy,
                     CopilotMessage(id: "first", role: .user, content: "  问题"),
                     CopilotMessage(id: "second", role: .user, content: "问题\n")]
        let rows = [3, 1, 2].map { AgentHistoryMessage(messageId: $0, role: "user", content: "\(fileRef)\n问题") }
        let adopted = TranscriptReconciler.adoptUserServerIDs(shown, rows: rows)
        XCTAssertEqual(adopted.map(\.serverId), [1, nil, 2, 3])
        XCTAssertEqual(adopted.map(\.id), shown.map(\.id))
        XCTAssertEqual(TranscriptReconciler.adoptUserServerIDs(adopted, rows: rows), adopted)
    }

    func testHistoryToMessagesMapsAssistantMetadataAndToolRows() {
        let citationObject = JSONValue.object([
            "cite_no": .int(1),
            "kind": .string("statute"),
            "ref_id": .int(3),
            "name": .string("示例法条"),
            "page": .int(12),
            "chunk_id": .int(4),
            "keywords": .array([.string("示例"), .string("")]),
        ])
        let rows = [
            AgentHistoryMessage(messageId: 2, role: "assistant", content: "示例回答",
                                agentKind: "pi", rating: "up",
                                metadata: [
                                    "model": .string("kimi-test"),
                                    "truncated": .bool(true),
                                    "citations": .array([citationObject]),
                                ]),
            AgentHistoryMessage(messageId: 3, role: "tool", content: String(repeating: "x", count: 2500),
                                toolName: "lookup_file", agentKind: "pi",
                                metadata: ["tool_call_id": .string("call-9")]),
            AgentHistoryMessage(messageId: 4, role: "tool", content: "工具结果",
                                metadata: ["tool_name": .string("meta_tool"), "tool_call_id": .string("call-10")]),
            AgentHistoryMessage(messageId: 5, role: "assistant", content: "空模型",
                                metadata: ["model": .string(""), "citations": .array([.object(["cite_no": .int(0)])])]),
        ]
        let messages = Transcript.historyToMessages(rows)

        XCTAssertEqual(messages.count, 4)
        let assistant = messages[0]
        XCTAssertEqual(assistant.role, .assistant)
        XCTAssertEqual(assistant.serverId, 2)
        XCTAssertEqual(assistant.agentKind, "pi")
        XCTAssertEqual(assistant.model, "kimi-test")
        XCTAssertTrue(assistant.truncated)
        XCTAssertEqual(assistant.rating, "up")
        XCTAssertEqual(assistant.citations.count, 1)
        XCTAssertEqual(assistant.citations[0].citeNo, 1)
        XCTAssertEqual(assistant.citations[0].kind, "statute")
        XCTAssertEqual(assistant.citations[0].refId, 3)
        XCTAssertEqual(assistant.citations[0].name, "示例法条")
        XCTAssertEqual(assistant.citations[0].page, 12)
        XCTAssertEqual(assistant.citations[0].chunkId, 4)
        XCTAssertEqual(assistant.citations[0].keywords, ["示例"])

        let tool = messages[1]
        XCTAssertEqual(tool.role, .tool)
        XCTAssertEqual(tool.content.count, 2000)
        XCTAssertEqual(tool.toolName, "lookup_file")
        XCTAssertEqual(tool.toolCallId, "call-9")
        XCTAssertEqual(tool.agentKind, "pi")

        let metadataTool = messages[2]
        XCTAssertEqual(metadataTool.toolName, "meta_tool")
        XCTAssertEqual(metadataTool.toolCallId, "call-10")

        let emptyAssistant = messages[3]
        XCTAssertNil(emptyAssistant.model)
        XCTAssertTrue(emptyAssistant.citations.isEmpty)
        XCTAssertEqual(emptyAssistant.rating, nil)
        XCTAssertFalse(emptyAssistant.truncated)
    }

    func testHistoryToMessagesRatingOnlyAcceptsUpOrDown() {
        let rows = [
            AgentHistoryMessage(messageId: 1, role: "assistant", content: "a", rating: "up"),
            AgentHistoryMessage(messageId: 2, role: "assistant", content: "b", rating: "down"),
            AgentHistoryMessage(messageId: 3, role: "assistant", content: "c", rating: ""),
            AgentHistoryMessage(messageId: 4, role: "assistant", content: "d", rating: "maybe"),
        ]
        XCTAssertEqual(Transcript.historyToMessages(rows).map(\.rating), ["up", "down", nil, nil])
    }

    func testNarrowCitationsNormalizesAndMergesByCiteNo() {
        let first = Citation(
            citeNo: 2, kind: "unknown-kind", refId: 0, name: "A",
            page: 0, clause: "", chunkId: -1, text: "", keywords: ["", "kw"]
        )
        let badNo = Citation(citeNo: 0, kind: "case", refId: 1, name: "B",
                             page: nil, clause: nil, chunkId: nil, text: nil, keywords: nil)
        let emptyName = Citation(citeNo: 1, kind: "case", refId: 5, name: "",
                                 page: nil, clause: nil, chunkId: nil, text: nil, keywords: nil)
        let earlier = Citation(citeNo: 5, kind: "case", refId: 5, name: "先到", page: 3,
                               clause: "第一条", chunkId: 9, text: "文本", keywords: nil)
        let later = Citation(citeNo: 5, kind: "judgment", refId: 6, name: "后到", page: 4,
                             clause: nil, chunkId: nil, text: nil, keywords: ["关键词"])

        let narrowed = Transcript.narrowCitations([first, badNo, emptyName, earlier, later])
        XCTAssertEqual(narrowed.count, 2)
        XCTAssertEqual(narrowed[0].citeNo, 2)
        XCTAssertEqual(narrowed[0].kind, "file")
        XCTAssertNil(narrowed[0].refId)
        XCTAssertNil(narrowed[0].page)
        XCTAssertNil(narrowed[0].clause)
        XCTAssertNil(narrowed[0].chunkId)
        XCTAssertNil(narrowed[0].text)
        XCTAssertEqual(narrowed[0].keywords, ["kw"])
        XCTAssertEqual(narrowed[1].citeNo, 5)
        XCTAssertEqual(narrowed[1].kind, "judgment")
        XCTAssertEqual(narrowed[1].name, "后到")
        XCTAssertEqual(narrowed[1].refId, 6)
        XCTAssertEqual(narrowed[1].page, 4)
        XCTAssertEqual(narrowed[1].keywords, ["关键词"])

        XCTAssertTrue(Transcript.narrowCitations(nil).isEmpty)
        let allowed = ["case", "contract", "statute", "judgment", "file"].map { kind in
            Citation(citeNo: allowedNo(kind), kind: kind, refId: nil, name: kind,
                     page: nil, clause: nil, chunkId: nil, text: nil, keywords: nil)
        }
        let kept = Transcript.narrowCitations(allowed)
        XCTAssertEqual(kept.map(\.kind), ["case", "contract", "statute", "judgment", "file"])
    }

    func testAppendAttachmentBlockFormatsAndSanitizes() {
        XCTAssertEqual(
            Transcript.appendAttachmentBlock("请分析", filename: "材料.pdf", attachmentId: "att-1"),
            "请分析\n\n[已上传附件：材料.pdf (attachment_id=att-1)]"
        )
        XCTAssertEqual(
            Transcript.appendAttachmentBlock("", filename: "材料.pdf", attachmentId: "att-1"),
            "[已上传附件：材料.pdf (attachment_id=att-1)]"
        )
        let two = Transcript.appendAttachmentBlock(
            Transcript.appendAttachmentBlock("请分析", filename: "材料.pdf", attachmentId: "att-1"),
            filename: "补充.pdf",
            attachmentId: "att-2"
        )
        XCTAssertEqual(
            two,
            "请分析\n\n[已上传附件：材料.pdf (attachment_id=att-1)]\n[已上传附件：补充.pdf (attachment_id=att-2)]"
        )
        XCTAssertEqual(
            Transcript.appendAttachmentBlock("", filename: "a\nb[c].pdf", attachmentId: "x"),
            "[已上传附件：a b c .pdf (attachment_id=x)]"
        )
        XCTAssertEqual(
            Transcript.appendAttachmentBlock("", filename: " [] ", attachmentId: "x"),
            "[已上传附件：attachment (attachment_id=x)]"
        )
    }

    private func allowedNo(_ kind: String) -> Int {
        switch kind {
        case "case": return 1
        case "contract": return 2
        case "statute": return 3
        case "judgment": return 4
        default: return 5
        }
    }
}

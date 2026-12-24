import XCTest
@testable import FachuanKit

final class MessageActionTests: XCTestCase {
    // MARK: - 取回草稿

    func testRetrieveDraftExcludesThinkingToolsAndHiddenBlocks() {
        let assistant = CopilotMessage(
            role: .assistant,
            content: """
            <think>内部推理不应出现</think>
            [已引用文件：示例合同.docx (attachment_id=att-1, contract_id=8, subpath="1-一审/示例合同.docx")]
            结论是**有效**。[K1]
            <tool_call>{"name":"read_file","args":{"password":"secret-value"}}</tool_call> <!-- pragma: allowlist secret -->
            ```tool
            工具输出不应出现
            ```
            第二段正文。
            """,
            thinking: "思考属性也不应出现",
            thinkingDone: true,
            toolName: "read_file",
            toolArgs: .object([
                "password": .string("secret-value"),
                "path": .string("/tmp/示例合同.docx"),
            ])
        )

        let draft = MessageActions.retrieveDraft(from: assistant)
        XCTAssertNotNil(draft)
        let markdown = draft?.markdown ?? ""
        let plain = draft?.plainText ?? ""

        XCTAssertFalse(markdown.contains("内部推理不应出现"))
        XCTAssertFalse(markdown.contains("思考属性也不应出现"))
        XCTAssertFalse(markdown.contains("工具输出不应出现"))
        XCTAssertFalse(markdown.contains("read_file"))
        XCTAssertFalse(markdown.contains("secret-value"))
        XCTAssertFalse(markdown.contains("已引用文件"))
        XCTAssertFalse(markdown.contains("1-一审/示例合同.docx"))
        XCTAssertTrue(markdown.contains("结论是**有效**"))
        XCTAssertTrue(markdown.contains("第二段正文"))

        XCTAssertTrue(plain.contains("结论是有效"))
        XCTAssertFalse(plain.contains("**"))
        XCTAssertFalse(plain.contains("内部推理"))
        XCTAssertEqual(draft?.insertionText, plain)

        XCTAssertNil(MessageActions.retrieveDraft(from: CopilotMessage(role: .user, content: "普通提问")))
        XCTAssertNil(MessageActions.retrieveDraft(from: CopilotMessage(role: .assistant, content: "   ")))
    }

    // MARK: - 已有草稿不覆盖

    func testExistingDraftIsNeverOverwritten() {
        let blocked = MessageActions.planInsertToDraft(existingText: "我已经写了一半", incomingText: "回答正文")
        guard case .blocked(let reason) = blocked else {
            return XCTFail("已有草稿时必须阻止写入")
        }
        XCTAssertTrue(reason.contains("已有草稿"))
        XCTAssertTrue(reason.contains("未覆盖"))

        let materialsBlocked = MessageActions.planInsertToDraft(
            existingText: "   ",
            existingHasMaterials: true,
            incomingText: "回答正文"
        )
        guard case .blocked(let materialReason) = materialsBlocked else {
            return XCTFail("草稿带材料时也视为已有草稿")
        }
        XCTAssertTrue(materialReason.contains("未覆盖"))

        XCTAssertEqual(
            MessageActions.planInsertToDraft(existingText: "", incomingText: "  回答正文 \n"),
            .insert(text: "回答正文")
        )
        guard case .blocked = MessageActions.planInsertToDraft(existingText: "", incomingText: "  ") else {
            return XCTFail("空内容不能写入草稿")
        }
    }

    // MARK: - 编辑后另发

    func testUnknownMaterialsDoNotFollowEditedQuestion() {
        let original = CopilotMessage(
            role: .user,
            content: """
            [已引用文件：示例合同.docx (contract_id=8, subpath="1-一审/示例合同.docx")]
            [已引用选段："违约金条款" (contract_id=8, subpath="1-一审/示例合同.docx")]
            请分析违约金条款
            """,
            refs: [SentRefMeta(kind: "contract", ownerId: 8, subpath: "1-一审/示例合同.docx", name: "示例合同.docx")],
            quote: SelectionQuote(
                kind: "contract", ownerId: 8, subpath: "1-一审/示例合同.docx",
                name: "示例合同.docx", text: "违约金条款"
            )
        )
        var originalWithAttachment = original
        originalWithAttachment.attachmentNames = ["对账单.pdf"]
        let assistant = CopilotMessage(role: .assistant, content: "违约金为合同总额的 10%。")
        let edited = "违约金比例是多少？"

        let plan = MessageActions.planEditAndResend(
            assistant: assistant,
            originalQuestion: originalWithAttachment,
            editedText: edited,
            draftIsEmpty: true
        )
        XCTAssertFalse(plan.canResend)
        XCTAssertTrue(plan.requiresMaterialConfirmation)
        XCTAssertEqual(plan.originalQuestion, "请分析违约金条款")
        XCTAssertEqual(plan.editedQuestion, edited)
        XCTAssertTrue(plan.carriedMaterials.isEmpty)
        XCTAssertEqual(plan.unresolvedMaterials.count, 3)
        XCTAssertTrue(plan.blockReason?.contains("未静默携带") == true)
        XCTAssertFalse(plan.editedQuestion.contains("已引用"))
        XCTAssertFalse(plan.editedQuestion.contains("示例合同.docx"))
        XCTAssertFalse(plan.editedQuestion.contains("对账单.pdf"))

        // 只有当前草稿重新选择的材料才随新稿发出；其余仍列未知。
        let refKey = MessageActions.materialKey(for: original.refs[0])
        let reattached = MessageActions.planEditAndResend(
            assistant: assistant,
            originalQuestion: originalWithAttachment,
            editedText: edited,
            draftIsEmpty: true,
            reattachedMaterialKeys: [refKey]
        )
        XCTAssertEqual(reattached.carriedMaterials.map(\.key), [refKey])
        XCTAssertEqual(reattached.unresolvedMaterials.count, 2)
        XCTAssertFalse(reattached.canResend)

        // 用户明示放弃剩余旧材料后才可发送，且新稿仍不夹带材料块。
        let acknowledged = MessageActions.planEditAndResend(
            assistant: assistant,
            originalQuestion: originalWithAttachment,
            editedText: edited,
            draftIsEmpty: true,
            reattachedMaterialKeys: [refKey],
            acknowledgedDroppedKeys: Set(reattached.unresolvedMaterials.map(\.key))
        )
        XCTAssertTrue(acknowledged.canResend)
        XCTAssertFalse(acknowledged.requiresMaterialConfirmation)
        XCTAssertEqual(acknowledged.carriedMaterials.map(\.key), [refKey])
        XCTAssertNil(acknowledged.blockReason)

        let occupied = MessageActions.planEditAndResend(
            assistant: assistant,
            originalQuestion: nil,
            editedText: "新问题",
            draftIsEmpty: false
        )
        XCTAssertFalse(occupied.canResend)
        XCTAssertTrue(occupied.blockReason?.contains("未覆盖") == true)

        let marker = MessageActions.planEditAndResend(
            assistant: assistant,
            originalQuestion: nil,
            editedText: "[当前业务：本委托“示例委托” contract_id=8]\n新问题",
            draftIsEmpty: true
        )
        XCTAssertFalse(marker.canResend)
        XCTAssertTrue(marker.blockReason?.contains("标记") == true)
    }

    // MARK: - 复制到新会话

    func testCopyToNewSessionOnlyCopiesTextWithoutContext() {
        let assistant = CopilotMessage(
            role: .assistant,
            content: "## 结论\n\n- 违约金为 10%\n\n<think>内部推理</think>"
        )
        let copy = MessageActions.copyToNewSession(from: assistant)
        XCTAssertNotNil(copy)
        let seed = copy?.seedText ?? ""
        XCTAssertTrue(seed.contains("结论"))
        XCTAssertTrue(seed.contains("违约金为 10%"))
        XCTAssertFalse(seed.contains("##"))
        XCTAssertFalse(seed.contains("内部推理"))
        XCTAssertEqual(copy?.inheritsFullContext, false)
        XCTAssertEqual(copy?.notice, MessageActions.newSessionNotice)
        XCTAssertEqual(MessageActions.newSessionActionTitle, "复制到新会话")

        let notice = copy?.notice ?? ""
        XCTAssertTrue(notice.contains("复制到新会话"))
        XCTAssertTrue(notice.contains("不继承"))
        XCTAssertTrue(notice.contains("完整上下文"))
        XCTAssertFalse(notice.contains("分支"))
        XCTAssertFalse(MessageActions.newSessionActionTitle.contains("分支"))
        XCTAssertFalse(MessageActions.MessageRowAction.copyToNewSession.title.contains("分支"))
    }

    // MARK: - 导出范围与 partial 标注

    private func serverMessage(_ id: Int) -> CopilotMessage {
        CopilotMessage(serverId: id, role: .assistant, content: "回答 \(id)")
    }

    func testExportRangeModelMarksPartialAndDedupesPagination() {
        let loadedOnly = MessageActions.ExportRangeModel(loadedMessages: [serverMessage(3), serverMessage(4)])
        XCTAssertTrue(loadedOnly.isPartial)
        XCTAssertEqual(loadedOnly.completeness, .partial)
        XCTAssertEqual(loadedOnly.loadedCount, 2)
        XCTAssertTrue(loadedOnly.scopeNotice.contains("已加载的 2 条消息"))
        XCTAssertTrue(loadedOnly.scopeNotice.contains("partial"))

        var full = MessageActions.ExportRangeModel(loadedMessages: [serverMessage(3), serverMessage(4)], requestedFull: true)
        XCTAssertEqual(full.phase, .loading)
        // 重复的 4 不累加；加入更早的 2；短页结束翻页。
        full.receivePage([serverMessage(4), serverMessage(2)], limit: 200)
        XCTAssertEqual(full.loadedCount, 3)
        XCTAssertEqual(full.phase, .finished)
        XCTAssertTrue(full.isPartial, "服务端无权威总数时，翻到底也不能宣称完整")
        XCTAssertTrue(full.scopeNotice.contains("无法确认"))
        XCTAssertTrue(full.scopeNotice.contains("partial"))

        var complete = MessageActions.ExportRangeModel(
            loadedMessages: [serverMessage(3), serverMessage(4)],
            requestedFull: true,
            authoritativeTotal: 4
        )
        complete.receivePage([serverMessage(2), serverMessage(1)], limit: 200)
        XCTAssertEqual(complete.loadedCount, 4)
        XCTAssertTrue(complete.isComplete)
        XCTAssertFalse(complete.scopeNotice.contains("partial"))

        var cancelled = MessageActions.ExportRangeModel(
            loadedMessages: [serverMessage(3)],
            requestedFull: true,
            authoritativeTotal: 1
        )
        cancelled.cancel()
        XCTAssertTrue(cancelled.isPartial)
        XCTAssertTrue(cancelled.scopeNotice.contains("已取消"))
        XCTAssertTrue(cancelled.scopeNotice.contains("partial"))

        var failed = MessageActions.ExportRangeModel(
            loadedMessages: [serverMessage(3)],
            requestedFull: true,
            authoritativeTotal: 1
        )
        failed.fail("网络断开")
        XCTAssertTrue(failed.isPartial)
        XCTAssertTrue(failed.scopeNotice.contains("失败"))
        XCTAssertTrue(failed.scopeNotice.contains("网络断开"))
        XCTAssertTrue(failed.scopeNotice.contains("partial"))

        var loop = MessageActions.ExportRangeModel(loadedMessages: [serverMessage(5)], requestedFull: true)
        loop.receivePage([serverMessage(5)], limit: 200)
        XCTAssertEqual(loop.phase, .finished)
        XCTAssertEqual(loop.loadedCount, 1)
    }

    func testExportPreflightExplainsScopeAndSensitivity() {
        let messages = [
            CopilotMessage(role: .user, content: "问题"),
            CopilotMessage(role: .assistant, content: "回答"),
        ]
        let normal = SessionExporter.preflight(messages)
        XCTAssertEqual(normal.loadedCount, 2)
        XCTAssertEqual(normal.completeness, .partial)
        XCTAssertTrue(normal.rangeNotice.contains("当前已加载的 2 条消息"))
        XCTAssertTrue(normal.rangeNotice.contains("partial"))
        XCTAssertNil(normal.sensitivityNotice)
        XCTAssertFalse(normal.includesSensitiveData)

        let sensitive = SessionExporter.preflight(
            messages,
            options: SessionExportOptions(includeThinking: true, includeTools: true)
        )
        XCTAssertTrue(sensitive.includesSensitiveData)
        XCTAssertTrue(sensitive.sensitivityNotice?.contains("思考过程") == true)
        XCTAssertTrue(sensitive.sensitivityNotice?.contains("工具调用记录") == true)
        XCTAssertTrue(sensitive.sensitivityNotice?.contains("请勿外传") == true)

        let range = MessageActions.ExportRangeModel(loadedMessages: messages)
        let viaRange = SessionExporter.preflight(messages, range: range, includeTools: true)
        XCTAssertEqual(viaRange.completeness, .partial)
        XCTAssertTrue(viaRange.rangeNotice.contains("partial"))
        XCTAssertNotNil(viaRange.sensitivityNotice)

        let md = SessionExporter.toMarkdown([serverMessage(3)])
        XCTAssertTrue(md.contains("当前已加载的 1 条消息"))
        XCTAssertTrue(md.contains("partial"))
        let extended = SessionExporter.toMarkdown(messages, options: SessionExportOptions(includeThinking: true))
        XCTAssertTrue(extended.contains("敏感导出"))
    }

    // MARK: - 复制整段答复（复用导出可见性规则）

    func testClipboardPayloadReusesExporterVisibilityAndPreflight() {
        let fakeToken = "sk-" + "fake1234567890"
        let messages = [
            CopilotMessage(role: .user, content: "请审阅合同"),
            CopilotMessage(
                role: .assistant,
                content: """
                结论：请核对材料。
                [已引用文件：示例合同.docx (attachment_id=att-1, subpath="1-一审/示例合同.docx")]
                """,
                thinking: "内部思考 token=\(fakeToken)",
                thinkingDone: true,
                model: "kimi-2.6"
            ),
        ]

        let normal = SessionExporter.clipboardPayload(messages)
        XCTAssertEqual(normal.preflight.loadedCount, 2)
        XCTAssertEqual(normal.preflight.completeness, .partial)
        XCTAssertFalse(normal.requiresSensitiveConfirmation)
        XCTAssertNil(normal.preflight.sensitivityNotice)
        XCTAssertEqual(normal.text, SessionExporter.toMarkdown(messages))
        XCTAssertTrue(normal.text.contains("当前已加载的 2 条消息"))
        XCTAssertTrue(normal.text.contains("partial"))
        XCTAssertFalse(normal.text.contains("内部思考"))
        XCTAssertFalse(normal.text.contains("attachment_id"))
        XCTAssertFalse(normal.text.contains("1-一审/示例合同.docx"))

        let plain = SessionExporter.clipboardPayload(messages, markdown: false)
        XCTAssertEqual(plain.text, SessionExporter.toPlainText(messages))

        let sensitiveOptions = SessionExportOptions(includeThinking: true, includeTools: true)
        let sensitive = SessionExporter.clipboardPayload(messages, options: sensitiveOptions)
        XCTAssertTrue(sensitive.requiresSensitiveConfirmation)
        XCTAssertTrue(sensitive.preflight.sensitivityNotice?.contains("请勿外传") == true)
        XCTAssertEqual(sensitive.text, SessionExporter.toMarkdown(messages, options: sensitiveOptions))
        XCTAssertTrue(sensitive.text.contains("敏感导出"))
        XCTAssertTrue(sensitive.text.contains("内部思考"))
        XCTAssertFalse(sensitive.text.contains(fakeToken))
    }

    // MARK: - 隐私字段不导出

    func testExportExcludesPrivacyFieldsAndRedactsToolLines() {
        let fakePhone = "138" + "1234" + "5678"
        let fakeToken = "sk-" + "fake1234567890"
        let secret = "hunter2-fake" // pragma: allowlist secret
        let assetPath = "1-一审/示例合同.docx"
        let user = CopilotMessage(
            role: .user,
            content: "请分析合同",
            refs: [SentRefMeta(kind: "contract", ownerId: 8, subpath: assetPath, name: "示例合同.docx")],
            quote: SelectionQuote(
                kind: "contract", ownerId: 8, subpath: assetPath,
                name: "示例合同.docx", text: "违约金条款"
            ),
            bizHint: BizHint(kind: "contract", title: "示例委托", refId: 7)
        )
        let assistant = CopilotMessage(
            role: .assistant,
            content: """
            结论：请核对材料。
            [已引用文件：示例合同.docx (attachment_id=att-1, contract_id=8, subpath="1-一审/示例合同.docx")]
            联系 \(fakePhone)，Authorization: Bearer \(fakeToken)
            """,
            thinking: "内部思考 token=\(secret)",
            thinkingDone: true,
            model: "kimi-2.6"
        )
        let tool = CopilotMessage(
            role: .tool,
            content: "读取 /Users/fake/secret/示例合同.docx token=\(secret) https://internal.test/download?file=abc attachment_id=att-1 subpath=\"\(assetPath)\"",
            toolName: "read_file",
            toolArgs: .object([
                "password": .string(secret),
                "path": .string("/Users/fake/secret/示例合同.docx"),
            ])
        )

        let md = SessionExporter.toMarkdown([user, assistant, tool])
        XCTAssertFalse(md.contains("内部思考"))
        XCTAssertFalse(md.contains(secret))
        XCTAssertFalse(md.contains(fakePhone))
        XCTAssertFalse(md.contains(fakeToken))
        XCTAssertFalse(md.contains(assetPath))
        XCTAssertFalse(md.contains("attachment_id"))
        XCTAssertFalse(md.contains("read_file"))
        XCTAssertFalse(md.contains("password"))
        XCTAssertFalse(md.contains("已引用文件"))
        XCTAssertTrue(md.contains("示例合同.docx"), "只保留可读文件名")
        XCTAssertTrue(md.contains("违约金条款"))
        XCTAssertTrue(md.contains("本委托“示例委托” #7"))

        let extended = SessionExporter.toMarkdown(
            [user, assistant, tool],
            options: SessionExportOptions(includeThinking: true, includeTools: true)
        )
        XCTAssertTrue(extended.contains("敏感导出"))
        XCTAssertTrue(extended.contains("read_file"))
        XCTAssertFalse(extended.contains(secret))
        XCTAssertFalse(extended.contains(fakeToken))
        XCTAssertFalse(extended.contains(assetPath))
        XCTAssertFalse(extended.contains("/Users/fake"))
        XCTAssertFalse(extended.contains("https://internal.test"))
        XCTAssertFalse(extended.contains("att-1"))
        XCTAssertFalse(extended.contains("subpath=\""))

        let plain = SessionExporter.toPlainText(
            [user, assistant, tool],
            options: SessionExportOptions(includeTools: true)
        )
        XCTAssertFalse(plain.contains(secret))
        XCTAssertFalse(plain.contains(fakeToken))
        XCTAssertFalse(plain.contains(assetPath))
        XCTAssertFalse(plain.contains("/Users/fake"))
        XCTAssertTrue(plain.contains("敏感导出"))
    }

    // MARK: - 无障碍文案

    func testAccessibilityLabelsUseBusinessNames() {
        XCTAssertEqual(
            MessageActions.citationAccessibilityLabel(citeNo: 2, name: "签收单"),
            "来源 K2、签收单、查看节选"
        )
        XCTAssertEqual(
            MessageActions.citationAccessibilityLabel(citeNo: 3, name: "  "),
            "来源 K3、查看节选"
        )
        XCTAssertEqual(MessageActions.pendingChangesAccessibilityLabel(index: 1, total: 2), "待确认修改 1/2")
        XCTAssertEqual(MessageActions.pendingChangesAccessibilityLabel(index: 5, total: 2), "待确认修改 2/2")
        XCTAssertEqual(MessageActions.pendingChangesAccessibilityLabel(index: 0, total: 0), "待确认修改 0/0")
        XCTAssertEqual(
            MessageActions.actionAccessibilityLabel(for: .copyToNewSession),
            "复制到新会话（仅本条，不继承完整上下文）"
        )
        XCTAssertEqual(MessageActions.actionAccessibilityLabel(for: .regenerate), "重新生成回答")
        XCTAssertTrue(MessageActions.actionAccessibilityLabel(for: .rateUp).contains("有帮助"))
        XCTAssertTrue(MessageActions.actionAccessibilityLabel(for: .retrieveToDraft).contains("草稿"))
        XCTAssertTrue(MessageActions.actionAccessibilityLabel(for: .editAndResend).contains("编辑"))
    }

    func testStreamingAnnouncementsOnlyOnCompletion() {
        XCTAssertNil(MessageActions.streamingCompletionAnnouncement(
            wasStreaming: true, isStreaming: true, failed: false, truncated: false
        ))
        XCTAssertNil(MessageActions.streamingCompletionAnnouncement(
            wasStreaming: false, isStreaming: false, failed: false, truncated: false
        ))
        XCTAssertEqual(
            MessageActions.streamingCompletionAnnouncement(
                wasStreaming: true, isStreaming: false, failed: false, truncated: false
            ),
            "回答已完成"
        )
        XCTAssertEqual(
            MessageActions.streamingCompletionAnnouncement(
                wasStreaming: true, isStreaming: false, failed: true, truncated: false
            ),
            "回答未完成"
        )
        XCTAssertEqual(
            MessageActions.streamingCompletionAnnouncement(
                wasStreaming: true, isStreaming: false, failed: false, truncated: true
            ),
            "回答已中断"
        )
    }

    // MARK: - 动作菜单

    func testActionMenuHidesUnavailableActionsAndNeverEmpty() {
        let assistant = CopilotMessage(role: .assistant, content: "回答正文")
        let noHandlers = MessageActions.actionMenu(
            for: assistant,
            hasInsertToDraft: false,
            hasEditAndResend: false,
            hasCopyToNewSession: false
        )
        XCTAssertTrue(noHandlers.allSatisfy { !$0.isVisible })
        XCTAssertTrue(noHandlers.allSatisfy { $0.reason?.contains("未提供") == true })
        XCTAssertTrue(noHandlers.filter(\.isVisible).isEmpty, "无可用动作时 Menu 整体不渲染，不出现空菜单")

        let wired = MessageActions.actionMenu(
            for: assistant,
            hasInsertToDraft: true,
            hasEditAndResend: false,
            hasCopyToNewSession: true
        )
        let visible = wired.filter(\.isVisible)
        XCTAssertEqual(visible.map(\.action), [.retrieveToDraft, .copyToNewSession])
        XCTAssertTrue(visible.allSatisfy(\.isEnabled))
        let copyItem = visible.first { $0.action == .copyToNewSession }
        XCTAssertEqual(copyItem?.title, "复制到新会话")
        XCTAssertTrue(copyItem?.menuTitle.contains("不继承上下文") == true)
        XCTAssertFalse(copyItem?.menuTitle.contains("分支") == true)
        XCTAssertTrue(copyItem?.detail?.contains("不继承") == true)

        let emptyAssistant = CopilotMessage(role: .assistant, content: "   ")
        let disabled = MessageActions.actionMenu(
            for: emptyAssistant,
            hasInsertToDraft: true,
            hasEditAndResend: true,
            hasCopyToNewSession: true
        ).filter(\.isVisible)
        XCTAssertFalse(disabled.isEmpty)
        XCTAssertTrue(disabled.allSatisfy { !$0.isEnabled })
        XCTAssertTrue(disabled.allSatisfy { $0.reason?.isEmpty == false })

        let user = CopilotMessage(role: .user, content: "普通提问")
        let userItems = MessageActions.actionMenu(
            for: user,
            hasInsertToDraft: true,
            hasEditAndResend: true,
            hasCopyToNewSession: true
        )
        XCTAssertTrue(userItems.allSatisfy { !$0.isVisible })
    }

    // MARK: - 导出 v2（JSON DTO / citations / 后缀）

    func testExportFilenameFollowsFormat() {
        let now = Date(timeIntervalSince1970: 1_800_000_000)
        XCTAssertTrue(SessionExporter.filename([], now: now).hasSuffix(".md"))
        XCTAssertTrue(SessionExporter.filename([], format: .markdown, now: now).hasSuffix(".md"))
        XCTAssertTrue(SessionExporter.filename([], format: .plainText, now: now).hasSuffix(".txt"))
        XCTAssertTrue(SessionExporter.filename([], format: .json, now: now).hasSuffix(".json"))
    }

    func testExportAndCopyIncludeCitations() {
        let citation = Citation(citeNo: 1, kind: "contract", name: "示例合同.docx", page: 3, clause: "3", text: "示例节选不应进入正文")
        let assistant = CopilotMessage(role: .assistant, content: "结论是有效的[K1]。", citations: [citation])
        let md = SessionExporter.toMarkdown([assistant])
        XCTAssertTrue(md.contains("**来源：**"))
        XCTAssertTrue(md.contains("[K1] 合同 · 示例合同.docx · 第 3 条"))
        XCTAssertFalse(md.contains("示例节选不应进入正文"), "来源列表不默认带节选原文")
        let plain = SessionExporter.toPlainText([assistant])
        XCTAssertTrue(plain.contains("来源："))
        XCTAssertTrue(plain.contains("[K1] 合同 · 示例合同.docx · 第 3 条"))
        XCTAssertFalse(plain.contains("**来源：**"))
        let excluded = SessionExporter.toMarkdown([assistant], options: SessionExportOptions(includeCitations: false))
        XCTAssertFalse(excluded.contains("**来源：**"))
        let copied = SessionExporter.messageCopyText(assistant, markdown: true)
        XCTAssertTrue(copied.contains("结论是有效的[K1]。"))
        XCTAssertTrue(copied.contains("[K1] 合同 · 示例合同.docx · 第 3 条"))
        let noCitations = CopilotMessage(role: .assistant, content: "无来源正文")
        XCTAssertEqual(SessionExporter.messageCopyText(noCitations, markdown: true), "无来源正文")
        let conflicted = CopilotMessage(role: .assistant, content: "有冲突[K1]。", citations: [
            Citation(citeNo: 1, kind: "file", name: "甲材料.docx"),
            Citation(citeNo: 1, kind: "file", name: "乙材料.docx"),
        ])
        XCTAssertTrue(SessionExporter.toPlainText([conflicted]).contains("[K1] 来源冲突"))
    }

    func testExportJSONDTOModeWhitelistAndVersion() throws {
        let now = Date(timeIntervalSince1970: 1_800_000_000)
        let secret = "secret-value" // pragma: allowlist secret
        let user = CopilotMessage(role: .user, content: "帮我看看合同 token=\(secret)")
        let assistant = CopilotMessage(
            role: .assistant,
            content: "结论是有效的[K1]。",
            createdAt: now,
            truncated: true,
            thinking: "内部思考",
            agentKind: "pi",
            model: "kimi-2.6",
            citations: [Citation(citeNo: 1, kind: "contract", refId: 99, name: "示例合同.docx", page: 3, clause: "3", chunkId: 88, text: "示例节选内容", keywords: ["示例"])],
            finishReason: "ok"
        )
        let fullText = SessionExporter.toJSON(
            [user, assistant],
            mode: .full,
            options: SessionExportOptions(includeThinking: true),
            now: now
        )
        XCTAssertFalse(fullText.contains(secret))
        XCTAssertFalse(fullText.contains("refId"))
        XCTAssertFalse(fullText.contains("chunkId"))
        XCTAssertFalse(fullText.contains("keywords"))
        let full = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(fullText.utf8)) as? [String: Any])
        XCTAssertEqual(full["version"] as? String, "2.0")
        XCTAssertEqual(full["source"] as? String, "apple-macos")
        XCTAssertNotNil(full["exportedAt"] as? String)
        XCTAssertEqual(full["completeness"] as? String, "partial")
        let messages = try XCTUnwrap(full["messages"] as? [[String: Any]])
        XCTAssertEqual(messages.count, 2)
        let reply = messages[1]
        XCTAssertEqual(reply["model"] as? String, "kimi-2.6")
        XCTAssertEqual(reply["truncated"] as? Bool, true)
        XCTAssertEqual(reply["thinking"] as? String, "内部思考")
        let cites = try XCTUnwrap(reply["citations"] as? [[String: Any]])
        XCTAssertEqual(cites.first?["citeNo"] as? Int, 1)
        XCTAssertEqual(cites.first?["name"] as? String, "示例合同.docx")
        XCTAssertNil(cites.first?["refId"])

        let simpleText = SessionExporter.toJSON([assistant], mode: .simple, now: now)
        let simple = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(simpleText.utf8)) as? [String: Any])
        let simpleMessages = try XCTUnwrap(simple["messages"] as? [[String: Any]])
        XCTAssertEqual(Set(simpleMessages[0].keys), Set(["role", "content"]))
        XCTAssertEqual(simple["version"] as? String, "2.0")
    }
}

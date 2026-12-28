import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// MAC-01：九大右键菜单规划矩阵 + 标准法律引注格式 + 微信共享回退计划 + Dock 隐私守卫 + Proxy Icon 路径。
@MainActor
final class ContextMenuPlannerTests: XCTestCase {
    private static let appleRoot: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: Self.appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    private func codeOnly(_ text: String) -> String {
        text.components(separatedBy: .newlines)
            .filter { !$0.trimmingCharacters(in: .whitespaces).hasPrefix("//") }
            .joined(separator: "\n")
    }

    private func caps(
        loggedIn: Bool = true, streaming: Bool = false, privacy: Bool = false,
        weChat: Bool = true, editResend: Bool = false, highRisk: Bool = false
    ) -> ContextMenuCapabilities {
        ContextMenuCapabilities(
            isLoggedIn: loggedIn, isStreaming: streaming, isPrivacyShielded: privacy,
            hasWeChatService: weChat, canEditAndResend: editResend, isHighRiskLocked: highRisk
        )
    }

    private func item(_ items: [ContextActionItem], _ id: String, file: StaticString = #filePath, line: UInt = #line) -> ContextActionItem {
        guard let found = items.first(where: { $0.id == id }) else {
            XCTFail("missing menu item \(id)", file: file, line: line)
            return ContextActionItem(id: id, title: "", systemImage: "", isEnabled: false)
        }
        return found
    }

    private func expectEnabled(_ items: [ContextActionItem], _ ids: [String], file: StaticString = #filePath, line: UInt = #line) {
        for id in ids { XCTAssertTrue(item(items, id, file: file, line: line).isEnabled, "\(id) 应启用", file: file, line: line) }
    }

    private func expectDisabled(_ items: [ContextActionItem], _ pairs: [(String, String?)], file: StaticString = #filePath, line: UInt = #line) {
        for (id, reason) in pairs {
            let entry = item(items, id, file: file, line: line)
            XCTAssertFalse(entry.isEnabled, "\(id) 应禁用", file: file, line: line)
            XCTAssertNotNil(entry.disabledReason, "\(id) 禁用必须给原因", file: file, line: line)
            if let reason { XCTAssertEqual(entry.disabledReason, reason, file: file, line: line) }
        }
    }

    private func assertAllDisabled(_ items: [ContextActionItem], reason: String? = nil, file: StaticString = #filePath, line: UInt = #line) {
        XCTAssertFalse(items.isEmpty, file: file, line: line)
        for entry in items {
            XCTAssertFalse(entry.isEnabled, "\(entry.id) 应禁用", file: file, line: line)
            if let reason { XCTAssertEqual(entry.disabledReason, reason, file: file, line: line) }
        }
    }

    // MARK: - 基础值

    func testActionItemDisabledReasonInvariant() {
        let enabled = ContextActionItem(id: "a", title: "甲", systemImage: "doc")
        XCTAssertTrue(enabled.isEnabled)
        XCTAssertNil(enabled.disabledReason)
        XCTAssertEqual(ContextActionItem(id: "b", title: "乙", systemImage: "doc", isEnabled: false).disabledReason, "当前不可用")
        let explicit = ContextActionItem(id: "c", title: "丙", systemImage: "trash", isEnabled: false, disabledReason: "高风险操作已锁定", isDestructive: true)
        XCTAssertEqual(explicit.disabledReason, "高风险操作已锁定")
        XCTAssertTrue(explicit.isDestructive)
    }

    // MARK: - 1. 用户提问气泡

    func testUserBubbleMatrix() {
        let full = ContextMenuPlanner.userBubble(hasText: true, hasAttachments: true, hasRefs: true, hasQuote: true, capabilities: caps(editResend: true))
        XCTAssertEqual(full.map(\.id), ["user.copyText", "user.editAndResend", "user.copyMaterials", "user.newMultiLaneSession"])
        expectEnabled(full, full.map(\.id))
        let loggedOut = ContextMenuPlanner.userBubble(hasText: true, hasAttachments: false, hasRefs: true, hasQuote: false, capabilities: caps(loggedIn: false, editResend: true))
        expectEnabled(loggedOut, ["user.copyText", "user.copyMaterials"])
        expectDisabled(loggedOut, [("user.editAndResend", "请先登录"), ("user.newMultiLaneSession", "请先登录")])
        let streaming = ContextMenuPlanner.userBubble(hasText: true, hasAttachments: true, hasRefs: false, hasQuote: false, capabilities: caps(streaming: true, editResend: true))
        expectEnabled(streaming, ["user.copyText"])
        expectDisabled(streaming, [("user.editAndResend", "回答生成中，完成后可用"), ("user.newMultiLaneSession", "回答生成中，完成后可用")])
        let highRisk = ContextMenuPlanner.userBubble(hasText: true, hasAttachments: true, hasRefs: false, hasQuote: false, capabilities: caps(editResend: true, highRisk: true))
        expectEnabled(highRisk, highRisk.map(\.id))
        let sparse = ContextMenuPlanner.userBubble(hasText: true, hasAttachments: false, hasRefs: false, hasQuote: false, capabilities: caps(editResend: false))
        expectDisabled(sparse, [("user.copyMaterials", "这条提问没有引用材料"), ("user.editAndResend", "当前提问不可编辑重发")])
        XCTAssertTrue(ContextMenuPlanner.userBubble(hasText: true, hasAttachments: true, hasRefs: true, hasQuote: true, capabilities: caps(privacy: true)).isEmpty)
    }

    // MARK: - 2. 助手整行

    private func assistantItems(_ capabilities: ContextMenuCapabilities, hasContent: Bool = true, hasServerId: Bool = true) -> [ContextActionItem] {
        ContextMenuPlanner.assistantRow(
            hasContent: hasContent, hasServerId: hasServerId, canRegenerate: true, canContinue: true,
            canInsertToDraft: true, canCopyToNewSession: true, canOpenCandidateDraft: true,
            canSaveAsMemoryNote: true, capabilities: capabilities
        )
    }

    func testAssistantRowMatrix() {
        let full = assistantItems(caps(editResend: true))
        XCTAssertEqual(full.count, 9)
        expectEnabled(full, full.map(\.id))
        let mutating = ["assistant.insertToDraft", "assistant.editAndResend", "assistant.copyToNewSession",
                        "assistant.openCandidateDraft", "assistant.saveAsMemoryNote", "assistant.regenerate", "assistant.continueWriting"]
        let loggedOut = assistantItems(caps(loggedIn: false, editResend: true))
        expectEnabled(loggedOut, ["assistant.copyMarkdown", "assistant.copyPlainText"])
        expectDisabled(loggedOut, mutating.map { ($0, "请先登录") })
        let streaming = assistantItems(caps(streaming: true, editResend: true))
        expectEnabled(streaming, ["assistant.copyMarkdown", "assistant.copyPlainText"])
        expectDisabled(streaming, mutating.map { ($0, "回答生成中，完成后可用") })
        expectEnabled(assistantItems(caps(editResend: true, highRisk: true)), mutating + ["assistant.copyMarkdown", "assistant.copyPlainText"])
        let empty = assistantItems(caps(editResend: true), hasContent: false, hasServerId: false)
        expectDisabled(empty, [
            ("assistant.copyMarkdown", "这条回答没有可复制的正文"),
            ("assistant.regenerate", "当前回答不可重生成"),
            ("assistant.continueWriting", "当前回答不可继续写"),
        ])
        XCTAssertTrue(assistantItems(caps(privacy: true)).isEmpty)
    }

    // MARK: - 3/4. 代码块 & 表格卡

    func testCodeBlockAndTableCardMatrix() {
        let code = ContextMenuPlanner.codeBlock(hasCode: true, canSaveAsScript: true, capabilities: caps())
        XCTAssertEqual(code.map(\.id), ["code.copy", "code.saveAsScript"])
        expectEnabled(code, code.map(\.id))
        expectEnabled(ContextMenuPlanner.codeBlock(hasCode: true, canSaveAsScript: true, capabilities: caps(streaming: true)), ["code.copy"])
        expectDisabled(ContextMenuPlanner.codeBlock(hasCode: true, canSaveAsScript: true, capabilities: caps(streaming: true)), [("code.saveAsScript", "回答生成中，完成后可用")])
        expectEnabled(ContextMenuPlanner.codeBlock(hasCode: true, canSaveAsScript: true, capabilities: caps(highRisk: true)), ["code.copy", "code.saveAsScript"])
        let emptyCode = ContextMenuPlanner.codeBlock(hasCode: false, canSaveAsScript: false, capabilities: caps())
        expectDisabled(emptyCode, [("code.copy", "这个代码块没有可复制的代码"), ("code.saveAsScript", "当前代码块不支持另存为")])
        XCTAssertTrue(ContextMenuPlanner.codeBlock(hasCode: true, canSaveAsScript: true, capabilities: caps(privacy: true)).isEmpty)
        let table = ContextMenuPlanner.tableCard(cellText: "示例金额", rowText: "示例金额\t100", tsvText: "项\t金额\n示例\t100", canExportXLSX: true, capabilities: caps())
        XCTAssertEqual(table.map(\.id), ["table.copyCell", "table.copyRow", "table.copyTSV", "table.exportXLSX"])
        expectEnabled(table, table.map(\.id))
        let streamingTable = ContextMenuPlanner.tableCard(cellText: "甲", rowText: "甲", tsvText: "甲", canExportXLSX: true, capabilities: caps(streaming: true))
        expectEnabled(streamingTable, ["table.copyCell", "table.copyRow", "table.copyTSV"])
        expectDisabled(streamingTable, [("table.exportXLSX", "回答生成中，完成后可用")])
        expectDisabled(ContextMenuPlanner.tableCard(cellText: "甲", rowText: "甲", tsvText: "甲", canExportXLSX: false, capabilities: caps()), [("table.exportXLSX", "当前界面未提供表格导出")])
        let emptyTable = ContextMenuPlanner.tableCard(cellText: "  ", rowText: "", tsvText: "\n", canExportXLSX: true, capabilities: caps())
        expectDisabled(emptyTable, [("table.copyCell", "没有可复制的单元格"), ("table.copyRow", "没有可复制的行"), ("table.copyTSV", "表格为空")])
        expectEnabled(ContextMenuPlanner.tableCard(cellText: "甲", rowText: "甲", tsvText: "甲", canExportXLSX: true, capabilities: caps(highRisk: true)), ["table.copyCell", "table.copyRow", "table.copyTSV", "table.exportXLSX"])
        XCTAssertTrue(ContextMenuPlanner.tableCard(cellText: "甲", rowText: "甲", tsvText: "甲", canExportXLSX: true, capabilities: caps(privacy: true)).isEmpty)
    }

    // MARK: - 5. [Kn] 引用胶囊

    func testCitationChipMatrix() {
        let full = ContextMenuPlanner.citationChip(isConflict: false, hasOriginal: true, capabilities: caps())
        XCTAssertEqual(full.map(\.id), ["citation.openInWorkspace", "citation.quickLook", "citation.copyLegalCitation", "citation.saveOriginal"])
        expectEnabled(full, full.map(\.id))
        let conflict = ContextMenuPlanner.citationChip(isConflict: true, hasOriginal: true, capabilities: caps())
        assertAllDisabled(conflict)
        XCTAssertTrue(conflict.allSatisfy { ($0.disabledReason ?? "").contains("冲突") })
        let noOriginal = ContextMenuPlanner.citationChip(isConflict: false, hasOriginal: false, capabilities: caps())
        expectEnabled(noOriginal, ["citation.openInWorkspace", "citation.copyLegalCitation"])
        expectDisabled(noOriginal, [("citation.quickLook", "仅本轮摘录，无原件可预览"), ("citation.saveOriginal", "仅本轮摘录，无原件可保存")])
        let loggedOut = ContextMenuPlanner.citationChip(isConflict: false, hasOriginal: true, capabilities: caps(loggedIn: false))
        expectEnabled(loggedOut, ["citation.copyLegalCitation"])
        expectDisabled(loggedOut, [("citation.openInWorkspace", "请先登录"), ("citation.quickLook", "请先登录"), ("citation.saveOriginal", "请先登录")])
        expectEnabled(ContextMenuPlanner.citationChip(isConflict: false, hasOriginal: true, capabilities: caps(highRisk: true)), ["citation.openInWorkspace", "citation.quickLook", "citation.copyLegalCitation", "citation.saveOriginal"])
        expectEnabled(ContextMenuPlanner.citationChip(isConflict: false, hasOriginal: true, capabilities: caps(streaming: true)), ["citation.openInWorkspace", "citation.quickLook", "citation.copyLegalCitation", "citation.saveOriginal"])
        XCTAssertTrue(ContextMenuPlanner.citationChip(isConflict: false, hasOriginal: true, capabilities: caps(privacy: true)).isEmpty)
    }

    // MARK: - 6. 附件芯片

    func testAttachmentChipMatrix() {
        let full = ContextMenuPlanner.attachmentChip(isDraft: true, hasLocalData: true, needsReselection: false, canDownload: false, canRemove: true, capabilities: caps())
        XCTAssertEqual(full.map(\.id), ["attachment.quickLook", "attachment.saveAs", "attachment.sendToWeChat", "attachment.copyToPasteboard", "attachment.removeFromDraft"])
        expectEnabled(full, full.map(\.id))
        let noWeChat = ContextMenuPlanner.attachmentChip(isDraft: true, hasLocalData: true, needsReselection: false, canDownload: false, canRemove: true, capabilities: caps(weChat: false))
        expectDisabled(noWeChat, [("attachment.sendToWeChat", "未安装微信")])
        expectEnabled(noWeChat, ["attachment.copyToPasteboard"])
        let loggedOut = ContextMenuPlanner.attachmentChip(isDraft: true, hasLocalData: true, needsReselection: false, canDownload: false, canRemove: true, capabilities: caps(loggedIn: false))
        expectEnabled(loggedOut, ["attachment.quickLook", "attachment.saveAs", "attachment.copyToPasteboard"])
        expectDisabled(loggedOut, [("attachment.sendToWeChat", "请先登录")])
        let streaming = ContextMenuPlanner.attachmentChip(isDraft: true, hasLocalData: true, needsReselection: false, canDownload: false, canRemove: true, capabilities: caps(streaming: true))
        expectDisabled(streaming, [("attachment.removeFromDraft", "回答生成中，完成后可用")])
        expectEnabled(streaming, ["attachment.quickLook", "attachment.saveAs"])
        let highRisk = ContextMenuPlanner.attachmentChip(isDraft: true, hasLocalData: true, needsReselection: false, canDownload: false, canRemove: true, capabilities: caps(highRisk: true))
        expectDisabled(highRisk, ["attachment.sendToWeChat", "attachment.copyToPasteboard", "attachment.removeFromDraft"].map { ($0, "高风险操作已锁定，需先确认") })
        expectEnabled(highRisk, ["attachment.quickLook", "attachment.saveAs"])
        let invalid = ContextMenuPlanner.attachmentChip(isDraft: true, hasLocalData: false, needsReselection: true, canDownload: true, canRemove: true, capabilities: caps())
        expectDisabled(invalid, ["attachment.quickLook", "attachment.saveAs", "attachment.sendToWeChat", "attachment.copyToPasteboard"].map { ($0, "原件已失效，需重新选择") })
        expectEnabled(invalid, ["attachment.removeFromDraft"])
        let historical = ContextMenuPlanner.attachmentChip(isDraft: false, hasLocalData: true, needsReselection: false, canDownload: false, canRemove: false, capabilities: caps())
        expectDisabled(historical, [("attachment.removeFromDraft", "历史附件不支持移除")])
        XCTAssertTrue(ContextMenuPlanner.attachmentChip(isDraft: true, hasLocalData: true, needsReselection: false, canDownload: false, canRemove: true, capabilities: caps(privacy: true)).isEmpty)
    }

    // MARK: - 7. PDF 选区

    func testPDFSelectionMatrix() {
        let full = ContextMenuPlanner.pdfSelection(hasSelection: true, hasScope: true, canSaveFactNote: true, canVerify: true, capabilities: caps())
        XCTAssertEqual(full.map(\.id), ["pdf.quoteToComposer", "pdf.copyExcerpt", "pdf.saveFactNote", "pdf.verifySupport", "pdf.verifyReject", "pdf.verifyNeedMore"])
        expectEnabled(full, full.map(\.id))
        assertAllDisabled(ContextMenuPlanner.pdfSelection(hasSelection: false, hasScope: true, canSaveFactNote: true, canVerify: true, capabilities: caps()), reason: "请先选择 PDF 文本")
        expectDisabled(ContextMenuPlanner.pdfSelection(hasSelection: true, hasScope: false, canSaveFactNote: true, canVerify: true, capabilities: caps()), [("pdf.saveFactNote", "当前未绑定案件，无法存为事实笔记")])
        expectDisabled(ContextMenuPlanner.pdfSelection(hasSelection: true, hasScope: true, canSaveFactNote: false, canVerify: true, capabilities: caps()), [("pdf.saveFactNote", "当前界面未提供事实笔记")])
        expectDisabled(ContextMenuPlanner.pdfSelection(hasSelection: true, hasScope: true, canSaveFactNote: true, canVerify: false, capabilities: caps()), ["pdf.verifySupport", "pdf.verifyReject", "pdf.verifyNeedMore"].map { ($0, "当前来源不可核验") })
        let streaming = ContextMenuPlanner.pdfSelection(hasSelection: true, hasScope: true, canSaveFactNote: true, canVerify: true, capabilities: caps(streaming: true))
        expectDisabled(streaming, [("pdf.quoteToComposer", "回答生成中，完成后可用"), ("pdf.saveFactNote", "回答生成中，完成后可用")])
        expectEnabled(streaming, ["pdf.copyExcerpt", "pdf.verifySupport"])
        let loggedOut = ContextMenuPlanner.pdfSelection(hasSelection: true, hasScope: true, canSaveFactNote: true, canVerify: true, capabilities: caps(loggedIn: false))
        expectEnabled(loggedOut, ["pdf.copyExcerpt"])
        expectDisabled(loggedOut, ["pdf.quoteToComposer", "pdf.saveFactNote", "pdf.verifySupport", "pdf.verifyReject", "pdf.verifyNeedMore"].map { ($0, "请先登录") })
        expectEnabled(ContextMenuPlanner.pdfSelection(hasSelection: true, hasScope: true, canSaveFactNote: true, canVerify: true, capabilities: caps(highRisk: true)), full.map(\.id))
        XCTAssertTrue(ContextMenuPlanner.pdfSelection(hasSelection: true, hasScope: true, canSaveFactNote: true, canVerify: true, capabilities: caps(privacy: true)).isEmpty)
    }

    // MARK: - 8. 菜单栏行

    func testMenuBarCourtSmsAndInboxMatrix() {
        let sms = ContextMenuPlanner.menuBarCourtSmsRow(hasContent: true, hasDocuments: true, isCompleted: true, capabilities: caps())
        XCTAssertEqual(sms.map(\.id), ["menubar.courtSms.openDetail", "menubar.courtSms.copyContent", "menubar.courtSms.sendToWeChat", "menubar.courtSms.copyFileToClipboard"])
        expectEnabled(sms, sms.map(\.id))
        expectDisabled(ContextMenuPlanner.menuBarCourtSmsRow(hasContent: true, hasDocuments: true, isCompleted: true, capabilities: caps(weChat: false)), [("menubar.courtSms.sendToWeChat", "未安装微信")])
        expectEnabled(ContextMenuPlanner.menuBarCourtSmsRow(hasContent: true, hasDocuments: true, isCompleted: true, capabilities: caps(weChat: false)), ["menubar.courtSms.copyFileToClipboard"])
        let smsNotDone = ContextMenuPlanner.menuBarCourtSmsRow(hasContent: true, hasDocuments: true, isCompleted: false, capabilities: caps())
        expectDisabled(smsNotDone, [("menubar.courtSms.sendToWeChat", "暂无可发送的文书"), ("menubar.courtSms.copyFileToClipboard", "暂无可复制的文书")])
        let smsLoggedOut = ContextMenuPlanner.menuBarCourtSmsRow(hasContent: true, hasDocuments: true, isCompleted: true, capabilities: caps(loggedIn: false))
        expectEnabled(smsLoggedOut, ["menubar.courtSms.openDetail", "menubar.courtSms.copyContent"])
        expectDisabled(smsLoggedOut, [("menubar.courtSms.sendToWeChat", "请先登录"), ("menubar.courtSms.copyFileToClipboard", "请先登录")])
        let smsHighRisk = ContextMenuPlanner.menuBarCourtSmsRow(hasContent: true, hasDocuments: true, isCompleted: true, capabilities: caps(highRisk: true))
        expectEnabled(smsHighRisk, ["menubar.courtSms.openDetail", "menubar.courtSms.copyContent"])
        expectDisabled(smsHighRisk, ["menubar.courtSms.sendToWeChat", "menubar.courtSms.copyFileToClipboard"].map { ($0, "高风险操作已锁定，需先确认") })
        XCTAssertTrue(ContextMenuPlanner.menuBarCourtSmsRow(hasContent: true, hasDocuments: true, isCompleted: true, capabilities: caps(privacy: true)).isEmpty)
        let inbox = ContextMenuPlanner.menuBarInboxRow(hasSubject: true, hasAttachments: true, isUnread: true, canConvert: true, canArchive: true, capabilities: caps())
        XCTAssertEqual(inbox.map(\.id), ["menubar.inbox.toggleRead", "menubar.inbox.copySubject", "menubar.inbox.sendToWeChat", "menubar.inbox.copyFileToClipboard", "menubar.inbox.convertToPack", "menubar.inbox.archiveToFolder"])
        expectEnabled(inbox, inbox.map(\.id))
        XCTAssertEqual(item(inbox, "menubar.inbox.toggleRead").title, "标记为已读")
        XCTAssertEqual(item(inbox, "menubar.inbox.toggleRead").systemImage, "envelope.open")
        let readInbox = ContextMenuPlanner.menuBarInboxRow(hasSubject: true, hasAttachments: false, isUnread: false, canConvert: false, canArchive: false, capabilities: caps())
        XCTAssertEqual(item(readInbox, "menubar.inbox.toggleRead").title, "标记为未读")
        expectDisabled(readInbox, [("menubar.inbox.sendToWeChat", "没有可发送的附件"), ("menubar.inbox.copyFileToClipboard", "没有可复制的附件"), ("menubar.inbox.convertToPack", "当前邮件不可转换"), ("menubar.inbox.archiveToFolder", "当前邮件不可归档")])
        let inboxHighRisk = ContextMenuPlanner.menuBarInboxRow(hasSubject: true, hasAttachments: true, isUnread: true, canConvert: true, canArchive: true, capabilities: caps(highRisk: true))
        expectDisabled(inboxHighRisk, ["menubar.inbox.sendToWeChat", "menubar.inbox.copyFileToClipboard"].map { ($0, "高风险操作已锁定，需先确认") })
        expectEnabled(inboxHighRisk, ["menubar.inbox.toggleRead", "menubar.inbox.copySubject", "menubar.inbox.convertToPack", "menubar.inbox.archiveToFolder"])
        let inboxLoggedOut = ContextMenuPlanner.menuBarInboxRow(hasSubject: true, hasAttachments: true, isUnread: true, canConvert: true, canArchive: true, capabilities: caps(loggedIn: false))
        expectEnabled(inboxLoggedOut, ["menubar.inbox.copySubject"])
        expectDisabled(inboxLoggedOut, ["menubar.inbox.toggleRead", "menubar.inbox.sendToWeChat", "menubar.inbox.copyFileToClipboard", "menubar.inbox.convertToPack", "menubar.inbox.archiveToFolder"].map { ($0, "请先登录") })
        XCTAssertTrue(ContextMenuPlanner.menuBarInboxRow(hasSubject: true, hasAttachments: true, isUnread: true, canConvert: true, canArchive: true, capabilities: caps(privacy: true)).isEmpty)
    }

    func testMenuBarFinanceMatrix() {
        let invoice = ContextMenuPlanner.menuBarFinanceRow(kind: .invoice, isPending: true, hasSummaryText: true, hasInvoiceFile: true, capabilities: caps())
        XCTAssertEqual(invoice.map(\.id), ["menubar.finance.openDetail", "menubar.finance.copySummary", "menubar.finance.sendToWeChat", "menubar.finance.copyFileToClipboard"])
        expectEnabled(invoice, invoice.map(\.id))
        XCTAssertEqual(item(invoice, "menubar.finance.openDetail").title, "查看待认领详情")
        XCTAssertEqual(item(ContextMenuPlanner.menuBarFinanceRow(kind: .invoice, isPending: false, hasSummaryText: true, hasInvoiceFile: true, capabilities: caps()), "menubar.finance.openDetail").title, "查看已绑定详情")
        let payment = ContextMenuPlanner.menuBarFinanceRow(kind: .payment, isPending: true, hasSummaryText: true, hasInvoiceFile: false, capabilities: caps())
        expectDisabled(payment, [("menubar.finance.sendToWeChat", "收款记录没有可发送的文件"), ("menubar.finance.copyFileToClipboard", "收款记录没有可发送的文件")])
        let invoiceNoFile = ContextMenuPlanner.menuBarFinanceRow(kind: .invoice, isPending: true, hasSummaryText: true, hasInvoiceFile: false, capabilities: caps())
        expectDisabled(invoiceNoFile, [("menubar.finance.sendToWeChat", "发票原件尚未生成"), ("menubar.finance.copyFileToClipboard", "发票原件尚未生成")])
        expectDisabled(ContextMenuPlanner.menuBarFinanceRow(kind: .invoice, isPending: true, hasSummaryText: false, hasInvoiceFile: true, capabilities: caps()), [("menubar.finance.copySummary", "没有可复制的收款发票摘要")])
        let noWeChat = ContextMenuPlanner.menuBarFinanceRow(kind: .invoice, isPending: true, hasSummaryText: true, hasInvoiceFile: true, capabilities: caps(weChat: false))
        expectDisabled(noWeChat, [("menubar.finance.sendToWeChat", "未安装微信")])
        expectEnabled(noWeChat, ["menubar.finance.copyFileToClipboard"])
        let loggedOut = ContextMenuPlanner.menuBarFinanceRow(kind: .invoice, isPending: true, hasSummaryText: true, hasInvoiceFile: true, capabilities: caps(loggedIn: false))
        expectEnabled(loggedOut, ["menubar.finance.openDetail", "menubar.finance.copySummary"])
        expectDisabled(loggedOut, [("menubar.finance.sendToWeChat", "请先登录"), ("menubar.finance.copyFileToClipboard", "请先登录")])
        let highRisk = ContextMenuPlanner.menuBarFinanceRow(kind: .invoice, isPending: true, hasSummaryText: true, hasInvoiceFile: true, capabilities: caps(highRisk: true))
        expectDisabled(highRisk, ["menubar.finance.sendToWeChat", "menubar.finance.copyFileToClipboard"].map { ($0, "高风险操作已锁定，需先确认") })
        expectEnabled(ContextMenuPlanner.menuBarFinanceRow(kind: .invoice, isPending: true, hasSummaryText: true, hasInvoiceFile: true, capabilities: caps(streaming: true)), invoice.map(\.id))
        XCTAssertTrue(ContextMenuPlanner.menuBarFinanceRow(kind: .invoice, isPending: true, hasSummaryText: true, hasInvoiceFile: true, capabilities: caps(privacy: true)).isEmpty)
    }

    // MARK: - 9. 目录树 / 快照 / 任务中心

    func testFolderTreeMatrix() {
        let file = ContextMenuPlanner.folderTreeRow(isFolder: false, isFile: true, hasLocalData: true, canDownload: true, canReference: true, capabilities: caps())
        XCTAssertEqual(file.map(\.id), ["folderTree.reference", "folderTree.quickLook", "folderTree.saveAs", "folderTree.sendToWeChat", "folderTree.copyFileToClipboard"])
        expectEnabled(file, file.map(\.id))
        let folder = ContextMenuPlanner.folderTreeRow(isFolder: true, isFile: false, hasLocalData: false, canDownload: false, canReference: true, capabilities: caps())
        XCTAssertEqual(item(folder, "folderTree.reference").title, "引用此目录到输入框")
        expectEnabled(folder, ["folderTree.reference"])
        expectDisabled(folder, [("folderTree.quickLook", "目录不支持速览"), ("folderTree.saveAs", "目录不支持另存为"), ("folderTree.sendToWeChat", "目录不支持发送"), ("folderTree.copyFileToClipboard", "目录不支持复制文件")])
        let remoteOnly = ContextMenuPlanner.folderTreeRow(isFolder: false, isFile: true, hasLocalData: false, canDownload: true, canReference: true, capabilities: caps())
        expectDisabled(remoteOnly, [("folderTree.quickLook", "文件尚未下载")])
        expectEnabled(remoteOnly, ["folderTree.saveAs", "folderTree.sendToWeChat", "folderTree.copyFileToClipboard"])
        let loggedOut = ContextMenuPlanner.folderTreeRow(isFolder: false, isFile: true, hasLocalData: true, canDownload: false, canReference: true, capabilities: caps(loggedIn: false))
        expectEnabled(loggedOut, ["folderTree.quickLook", "folderTree.saveAs"])
        expectDisabled(loggedOut, [("folderTree.reference", "请先登录"), ("folderTree.sendToWeChat", "请先登录"), ("folderTree.copyFileToClipboard", "请先登录")])
        let streaming = ContextMenuPlanner.folderTreeRow(isFolder: false, isFile: true, hasLocalData: true, canDownload: false, canReference: true, capabilities: caps(streaming: true))
        expectDisabled(streaming, [("folderTree.reference", "回答生成中，完成后可用")])
        let highRisk = ContextMenuPlanner.folderTreeRow(isFolder: false, isFile: true, hasLocalData: true, canDownload: false, canReference: true, capabilities: caps(highRisk: true))
        expectDisabled(highRisk, ["folderTree.sendToWeChat", "folderTree.copyFileToClipboard"].map { ($0, "高风险操作已锁定，需先确认") })
        expectEnabled(highRisk, ["folderTree.reference", "folderTree.quickLook", "folderTree.saveAs"])
        XCTAssertTrue(ContextMenuPlanner.folderTreeRow(isFolder: false, isFile: true, hasLocalData: true, canDownload: false, canReference: true, capabilities: caps(privacy: true)).isEmpty)
    }

    func testSnapshotAndTaskCenterMatrix() {
        let snapshot = ContextMenuPlanner.snapshotTimelineRow(seq: 2, isCurrent: false, canCompare: true, canRestore: true, concurrencyProtected: true, isLoadingCompare: false, isRestoring: false, hasSummary: true, capabilities: caps())
        XCTAssertEqual(snapshot.map(\.id), ["snapshot.compare", "snapshot.restore", "snapshot.copySummary"])
        expectEnabled(snapshot, snapshot.map(\.id))
        XCTAssertEqual(item(snapshot, "snapshot.copySummary").title, "复制 v2 版本摘要")
        XCTAssertTrue(item(snapshot, "snapshot.restore").isDestructive)
        func snapshotRow(isCurrent: Bool = false, canCompare: Bool = true, canRestore: Bool = true, concurrencyProtected: Bool = true, isLoadingCompare: Bool = false, isRestoring: Bool = false, hasSummary: Bool = true, capabilities: ContextMenuCapabilities) -> [ContextActionItem] {
            ContextMenuPlanner.snapshotTimelineRow(seq: 2, isCurrent: isCurrent, canCompare: canCompare, canRestore: canRestore, concurrencyProtected: concurrencyProtected, isLoadingCompare: isLoadingCompare, isRestoring: isRestoring, hasSummary: hasSummary, capabilities: capabilities)
        }
        expectDisabled(snapshotRow(isCurrent: true, capabilities: caps()), [("snapshot.restore", "当前已是这一版")])
        expectDisabled(snapshotRow(concurrencyProtected: false, capabilities: caps()), [("snapshot.restore", "当前服务不支持并发保护，暂不能恢复")])
        expectDisabled(snapshotRow(isRestoring: true, capabilities: caps()), [("snapshot.restore", "正在恢复中")])
        expectDisabled(snapshotRow(isLoadingCompare: true, capabilities: caps()), [("snapshot.compare", "正在对照中")])
        let snapshotLoggedOut = snapshotRow(capabilities: caps(loggedIn: false))
        expectDisabled(snapshotLoggedOut, [("snapshot.compare", "请先登录"), ("snapshot.restore", "请先登录")])
        expectEnabled(snapshotLoggedOut, ["snapshot.copySummary"])
        expectDisabled(snapshotRow(capabilities: caps(highRisk: true)), [("snapshot.restore", "高风险操作已锁定，需先确认")])
        XCTAssertTrue(snapshotRow(capabilities: caps(privacy: true)).isEmpty)
        let approval = ContextMenuPlanner.taskCenterRow(kind: .approval, category: .pending, supportsCancel: true, canOpenSession: true, showsResync: true, hasTitle: true, capabilities: caps())
        XCTAssertEqual(approval.map(\.id), ["taskCenter.openPending", "taskCenter.openSession", "taskCenter.resync", "taskCenter.cancel", "taskCenter.copyTitle"])
        expectEnabled(approval, approval.map(\.id))
        XCTAssertEqual(item(approval, "taskCenter.openPending").title, "处理待审批…")
        let question = ContextMenuPlanner.taskCenterRow(kind: .question, category: .pending, supportsCancel: true, canOpenSession: false, showsResync: false, hasTitle: true, capabilities: caps())
        XCTAssertEqual(item(question, "taskCenter.openPending").title, "处理待答提问…")
        expectDisabled(question, [("taskCenter.openSession", "没有可打开的原会话"), ("taskCenter.resync", "当前任务不需要重新同步")])
        let running = ContextMenuPlanner.taskCenterRow(kind: .chatRun, category: .running, supportsCancel: false, canOpenSession: true, showsResync: false, hasTitle: true, capabilities: caps())
        XCTAssertNil(running.first(where: { $0.id == "taskCenter.openPending" }))
        expectDisabled(running, [("taskCenter.cancel", "仅排队中的任务可取消")])
        expectDisabled(ContextMenuPlanner.taskCenterRow(kind: .approval, category: .pending, supportsCancel: false, canOpenSession: true, showsResync: false, hasTitle: true, capabilities: caps()), [("taskCenter.cancel", "当前任务不支持取消")])
        let highRisk = ContextMenuPlanner.taskCenterRow(kind: .approval, category: .pending, supportsCancel: true, canOpenSession: true, showsResync: true, hasTitle: true, capabilities: caps(highRisk: true))
        expectDisabled(highRisk, [("taskCenter.cancel", "高风险操作已锁定，需先确认")])
        expectEnabled(highRisk, ["taskCenter.openPending", "taskCenter.openSession", "taskCenter.resync", "taskCenter.copyTitle"])
        let loggedOut = ContextMenuPlanner.taskCenterRow(kind: .approval, category: .pending, supportsCancel: true, canOpenSession: true, showsResync: true, hasTitle: true, capabilities: caps(loggedIn: false))
        expectEnabled(loggedOut, ["taskCenter.copyTitle"])
        expectDisabled(loggedOut, ["taskCenter.openPending", "taskCenter.openSession", "taskCenter.resync", "taskCenter.cancel"].map { ($0, "请先登录") })
        XCTAssertTrue(ContextMenuPlanner.taskCenterRow(kind: .approval, category: .pending, supportsCancel: true, canOpenSession: true, showsResync: true, hasTitle: true, capabilities: caps(privacy: true)).isEmpty)
    }

    // MARK: - LegalCitationFormatter

    func testLegalCitationFormatterCitationCases() {
        let contract = Citation(citeNo: 3, kind: "contract", name: "购销合同", page: 4, clause: "12.2")
        XCTAssertEqual(LegalCitationFormatter.format(citation: contract, pageAnchor: .physicalPage(4)), "见证据3《购销合同》第4页第12.2条")
        XCTAssertEqual(LegalCitationFormatter.format(citation: contract), "见证据3《购销合同》第12.2条")
        XCTAssertEqual(LegalCitationFormatter.format(citation: contract, pageAnchor: .physicalPage(7)), "见证据3《购销合同》第7页第12.2条")
        let contractNoClause = Citation(citeNo: 3, kind: "contract", name: "购销合同", page: 4)
        XCTAssertEqual(LegalCitationFormatter.format(citation: contractNoClause), "见证据3《购销合同》第4段")
        XCTAssertEqual(LegalCitationFormatter.format(citation: contractNoClause, pageAnchor: .findInExcerpt("示例摘录")), "见证据3《购销合同》第4段")
        XCTAssertEqual(LegalCitationFormatter.format(citation: contractNoClause, pageAnchor: .multipleMatches("示例摘录", count: 2)), "见证据3《购销合同》第4段")
        XCTAssertEqual(LegalCitationFormatter.format(citation: Citation(citeNo: 5, kind: "statute", name: "民法典", page: 12)), "见证据5《民法典》第12页")
        XCTAssertEqual(LegalCitationFormatter.format(citation: Citation(citeNo: 3, kind: "contract", name: "购销合同")), "见证据3《购销合同》")
        XCTAssertEqual(LegalCitationFormatter.format(citation: Citation(citeNo: 3, kind: "contract", name: "购销合同", page: -2)), "见证据3《购销合同》")
        XCTAssertEqual(LegalCitationFormatter.format(citation: Citation(citeNo: 3, kind: "contract", name: "购销合同", page: 0)), "见证据3《购销合同》")
        XCTAssertEqual(LegalCitationFormatter.format(citation: contractNoClause, pageAnchor: .physicalPage(-1)), "见证据3《购销合同》第4段")
        XCTAssertEqual(LegalCitationFormatter.format(citation: Citation(citeNo: 4, kind: "contract", name: "示例合同", clause: "第十二条")), "见证据4《示例合同》第十二条")
        XCTAssertEqual(LegalCitationFormatter.format(citation: Citation(citeNo: 0, kind: "file", name: "示例材料")), "见证据《示例材料》")
        XCTAssertEqual(LegalCitationFormatter.format(evidence: EvidenceItem(citeNo: 2, name: "示例材料", conflict: true)), "证据2（来源编号冲突）")
        let evidence = EvidenceItem(citeNo: 3, kind: "contract", name: "购销合同", page: 4, clause: "12.2")
        XCTAssertEqual(LegalCitationFormatter.format(evidence: evidence, pageAnchor: .physicalPage(4)), "见证据3《购销合同》第4页第12.2条")
    }

    func testLegalCitationFormatterExcerptAndSanitization() {
        let excerpt = LegalCitationFormatter.formatPDFSelection(text: "合同第12.2条约定，\n  违约金为 10%。", fileName: "示例合同.pdf", pageNumber: 4)
        XCTAssertEqual(excerpt, "《示例合同.pdf》第4页：合同第12.2条约定， 违约金为 10%。")
        XCTAssertNil(LegalCitationFormatter.formatPDFSelection(text: "  \n\t ", fileName: "示例合同.pdf", pageNumber: 4))
        XCTAssertEqual(LegalCitationFormatter.formatPDFSelection(text: "示例摘录", fileName: "示例合同.pdf", pageNumber: -3), "《示例合同.pdf》：示例摘录")
        XCTAssertEqual(LegalCitationFormatter.formatPDFSelection(text: "示例摘录", fileName: "示例合同.pdf", pageNumber: 0), "《示例合同.pdf》：示例摘录")
        XCTAssertEqual(LegalCitationFormatter.formatPDFSelection(text: "示例摘录", fileName: nil, pageNumber: nil), "示例摘录")
        XCTAssertEqual(LegalCitationFormatter.formatPDFSelection(text: "示例摘录", fileName: "  ", pageNumber: 2), "第2页：示例摘录")
        let long = String(repeating: "甲", count: 200)
        let truncated = LegalCitationFormatter.sanitizedInline(long)
        XCTAssertEqual(truncated?.count, LegalCitationFormatter.maxExcerptLength)
        XCTAssertTrue(truncated?.hasSuffix("…") == true)
        XCTAssertNil(LegalCitationFormatter.sanitizedInline("   "))
        XCTAssertEqual(LegalCitationFormatter.sanitizedInline("示\u{0007}例\n甲"), "示例 甲")
        XCTAssertEqual(LegalCitationFormatter.sanitizedInline("abc", maxLength: 2), "a…")
        XCTAssertEqual(LegalCitationFormatter.sanitizedInline("abc", maxLength: 1), "…")
    }

    // MARK: - MacSharingBridge

    func testMacSharingBridgeFallbackPlanAndIdentity() {
        XCTAssertEqual(MacSharingBridge.weChatServiceIdentifier, "com.tencent.xinWeChat.WeChatMacShare")
        #if os(macOS)
        XCTAssertEqual(MacSharingBridge.weChatServiceName.rawValue, MacSharingBridge.weChatServiceIdentifier)
        #endif
        let file = URL.temporaryDirectory.appending(path: "示例合同.pdf")
        XCTAssertEqual(MacSharingBridge.weChatFallbackPlan(fileURLs: [file], weChatAvailable: true), .weChat)
        XCTAssertEqual(MacSharingBridge.weChatFallbackPlan(fileURLs: [file], weChatAvailable: false), .copyFallback)
        XCTAssertEqual(MacSharingBridge.weChatFallbackPlan(fileURLs: []), .unavailable)
        let web = URL(string: "https://example.test/a.pdf")!
        XCTAssertEqual(MacSharingBridge.weChatFallbackPlan(fileURLs: [web], weChatAvailable: true), .unavailable)
        XCTAssertEqual(MacSharingBridge.weChatFallbackPlan(fileURLs: [file, web], weChatAvailable: true), .unavailable)
        let actual = MacSharingBridge.weChatFallbackPlan(fileURLs: [file])
        XCTAssertTrue(actual == .weChat || actual == .copyFallback, "默认分支取本机微信可用性，仅允许已装/未装两条")
        XCTAssertFalse(MacSharingBridge.canShareToWeChat(items: []))
        XCTAssertFalse(MacSharingBridge.shareToWeChat(fileURLs: []))
        XCTAssertFalse(MacSharingBridge.shareToWeChat(fileURLs: [web]))
        XCTAssertFalse(MacSharingBridge.copyFilesToPasteboard([]))
        XCTAssertFalse(MacSharingBridge.copyFilesToPasteboard([web]))
    }

    // MARK: - Dock 隐私守卫 & Proxy Icon

    func testDockMenuVisibilityAndDockMenuBuilderSourceGuard() throws {
        let shielded = DockMenuVisibility.resolve(isPrivacyShielded: true, isLoggedIn: true)
        XCTAssertFalse(shielded.showsSummary)
        XCTAssertEqual(shielded.maxRecentItems, 0)
        let loggedOut = DockMenuVisibility.resolve(isPrivacyShielded: false, isLoggedIn: false)
        XCTAssertFalse(loggedOut.showsSummary)
        XCTAssertEqual(loggedOut.maxRecentItems, 0)
        XCTAssertFalse(DockMenuVisibility.resolve(isPrivacyShielded: true, isLoggedIn: false).showsSummary)
        let unlocked = DockMenuVisibility.resolve(isPrivacyShielded: false, isLoggedIn: true)
        XCTAssertTrue(unlocked.showsSummary)
        XCTAssertEqual(unlocked.maxRecentItems, 3)
        let text = try source("Apps/macOS/DockMenuBuilder.swift")
        XCTAssertTrue(text.hasPrefix("#if os(macOS)"), "DockMenuBuilder 整文件受 macOS 条件保护")
        for needle in [
            "enum DockMenuAction", "case openMainWindow", "case newIndependentWindow", "case openSession(String)",
            "static func buildMenu(", "DockMenuVisibility.resolve(", "guard visibility.showsSummary else { return menu }",
            "recentItems.prefix(visibility.maxRecentItems)", "\"打开主窗口\"", "\"新建独立办案窗口\"",
            "待审批", "待认领", "\"新建对话\"", "\"打开法院短信\"", "\"打开收件箱\"", "\"打开收款发票\"",
            "openSession(recent.id)", "representedObject = target", "#available(macOS 27.0, *)", "attributedTitle",
        ] {
            XCTAssertTrue(text.contains(needle), "DockMenuBuilder 缺失结构：\(needle)")
        }
        let guardRange = try XCTUnwrap(text.range(of: "guard visibility.showsSummary else { return menu }"))
        let beforeGuard = String(text[..<guardRange.lowerBound])
        XCTAssertTrue(beforeGuard.contains("\"打开主窗口\""))
        XCTAssertTrue(beforeGuard.contains("\"新建独立办案窗口\""))
        XCTAssertFalse(beforeGuard.contains("recentItems.prefix"), "隐私守卫前不得读取最近会话")
        XCTAssertFalse(beforeGuard.contains("recent.title"), "隐私守卫前不得拼接最近会话标题")
        XCTAssertFalse(beforeGuard.contains(".openSession"), "隐私分支不得出现会话跳转动作")
    }

    func testWindowProxyPathBuildAndCoordinatorSourceGuard() throws {
        let path = WindowProxyPath(clientName: "示例甲公司", contractName: "示例合同", caseName: "（20XX）粤01民初某某号", documentName: "示例判决书.pdf")
        XCTAssertFalse(path.isEmpty)
        XCTAssertEqual(path.segments, ["示例甲公司", "示例合同", "（20XX）粤01民初某某号", "示例判决书.pdf"])
        XCTAssertEqual(path.displayTitle, "示例甲公司 ▸ 示例合同 ▸ （20XX）粤01民初某某号 ▸ 示例判决书.pdf")
        XCTAssertEqual(path.menuLabels, path.segments)
        let synthetic = try XCTUnwrap(path.representedURL)
        XCTAssertTrue(synthetic.isFileURL)
        XCTAssertEqual(synthetic.lastPathComponent, "示例判决书.pdf")
        XCTAssertEqual(synthetic.pathComponents.filter { $0 != "/" }, path.segments)
        let empty = WindowProxyPath()
        XCTAssertTrue(empty.isEmpty)
        XCTAssertEqual(empty.displayTitle, "")
        XCTAssertNil(empty.representedURL)
        let partial = WindowProxyPath(clientName: nil, contractName: "  ", caseName: "示例案件\n", documentName: "/")
        XCTAssertEqual(partial.segments, ["示例案件"])
        let tempFile = URL.temporaryDirectory.appending(path: "示例判决书.pdf")
        XCTAssertEqual(WindowProxyPath(clientName: "示例甲公司", documentName: "示例判决书.pdf", documentURL: tempFile).representedURL, tempFile)
        let withWeb = WindowProxyPath(documentName: "示例判决书.pdf", documentURL: URL(string: "https://example.test/a.pdf")!)
        XCTAssertNil(withWeb.documentURL)
        XCTAssertEqual(withWeb.representedURL?.lastPathComponent, "示例判决书.pdf")
        XCTAssertEqual(WindowProxyPath.sanitizedSegment("示例/甲:公司\n"), "示例甲公司")
        XCTAssertNil(WindowProxyPath.sanitizedSegment("   "))
        XCTAssertNil(WindowProxyPath.sanitizedSegment(nil))
        let capped = try XCTUnwrap(WindowProxyPath.sanitizedSegment(String(repeating: "甲", count: 80)))
        XCTAssertEqual(capped.count, WindowProxyPath.maxSegmentLength)
        XCTAssertTrue(capped.hasSuffix("…"))
        let text = try source("Apps/macOS/WindowProxyCoordinator.swift")
        XCTAssertTrue(text.hasPrefix("#if os(macOS)"))
        for needle in [
            "trackedWindow?.representedURL = nil", "previous.representedURL = nil", "func privacyShieldChanged(isShielded: Bool)",
            "func documentPathMenu(", "func window(_ window: NSWindow, shouldPopUpDocumentPathMenu menu: NSMenu) -> Bool",
            "NSWindow.didResignKeyNotification", "NSWindow.willCloseNotification",
            "NSApplication.willResignActiveNotification", "NSApplication.willTerminateNotification",
            "WindowProxyPath", "#available(macOS 27.0, *)", "attributedTitle",
        ] {
            XCTAssertTrue(text.contains(needle), "WindowProxyCoordinator 缺失结构：\(needle)")
        }
    }

    // MARK: - 新文件源码守卫

    func testNewContextMenuFilesRespectArchitectureGuards() throws {
        let planner = try source("FachuanKit/Sources/FachuanKit/ContextMenuPlanner.swift")
        XCTAssertFalse(planner.contains("import SwiftUI"), "FachuanKit 禁引 SwiftUI")
        XCTAssertFalse(planner.contains("import WebKit"), "FachuanKit 禁引 WebKit")
        XCTAssertFalse(planner.contains("import AppKit"), "FachuanKit 规划器不引 AppKit")
        let formatter = try source("FachuanKit/Sources/FachuanKit/LegalCitationFormatter.swift")
        XCTAssertFalse(formatter.contains("import SwiftUI"))
        XCTAssertFalse(formatter.contains("import WebKit"))
        let messageMenus = try source("FachuanKit/Sources/FachuanKitUI/MessageRow+ContextMenus.swift")
        for needle in ["fachuanContextMenu(", "fachuanAssistantContextMenu(", "fachuanCodeBlockContextMenu(", "fachuanTableContextMenu(", "fachuanCitationContextMenu(", ".contextMenu {", ".help(", "if items.isEmpty", "@MainActor (String) -> Void"] {
            XCTAssertTrue(messageMenus.contains(needle), "MessageRow+ContextMenus 缺失：\(needle)")
        }
        XCTAssertFalse(messageMenus.contains("import AppKit"), "SwiftUI 右键菜单不引 AppKit")
        let messageCode = codeOnly(messageMenus)
        XCTAssertFalse(messageCode.contains("CopilotStore"))
        XCTAssertFalse(messageCode.contains("AppModel"))
        let menuBar = try source("FachuanKit/Sources/FachuanKitUI/MenuBar/MenuBarContextMenus.swift")
        for needle in ["fachuanMenuBarCourtSmsContextMenu(", "fachuanMenuBarInboxContextMenu(", "fachuanMenuBarPaymentContextMenu(", "fachuanMenuBarInvoiceContextMenu(", "fachuanContextMenu(", "@MainActor (String) -> Void"] {
            XCTAssertTrue(menuBar.contains(needle), "MenuBarContextMenus 缺失：\(needle)")
        }
        let menuBarCode = codeOnly(menuBar)
        XCTAssertFalse(menuBarCode.contains("MenuBarWorkbenchStore"))
        XCTAssertFalse(menuBarCode.contains("AppModel"))
        let sharing = try source("FachuanKit/Sources/FachuanKitUI/MacSharingBridge.swift")
        for needle in ["#if os(macOS)", "NSSharingService", "com.tencent.xinWeChat.WeChatMacShare", "NSPasteboard", "org.nspasteboard.ConcealedType", "org.nspasteboard.TransientType", "copyFilesToPasteboard", "presentSharingPicker", "weChatFallbackPlan", "#else"] {
            XCTAssertTrue(sharing.contains(needle), "MacSharingBridge 缺失：\(needle)")
        }
    }
}

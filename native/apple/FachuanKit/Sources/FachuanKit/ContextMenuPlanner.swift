import Foundation

/// 单个右键菜单项（纯值）：业务启停判据在 FachuanKit 规划，SwiftUI / AppKit 只负责渲染与执行。
public struct ContextActionItem: Identifiable, Equatable, Sendable {
    public let id: String
    public let title: String
    public let systemImage: String
    public let isEnabled: Bool
    public let disabledReason: String?
    public let isDestructive: Bool

    public init(
        id: String, title: String, systemImage: String,
        isEnabled: Bool = true, disabledReason: String? = nil, isDestructive: Bool = false
    ) {
        self.id = id
        self.title = title
        self.systemImage = systemImage
        self.isEnabled = isEnabled
        self.disabledReason = isEnabled ? nil : (disabledReason ?? "当前不可用")
        self.isDestructive = isDestructive
    }
}

/// 右键菜单能力开关（壳层按 App 同源状态组装，全部规划器共用）：
/// - `isPrivacyShielded == true`：规划器一律返回空数组（菜单隐藏），绝不暴露案名/正文相关动作；
/// - `isHighRiskLocked == true`：破坏性动作与文件外发（微信 / 剪贴板）一律禁用；
/// - 复制文字类本地只读动作离线可用，其余动作按登录/流式/能力开关禁用并给出原因。
public struct ContextMenuCapabilities: Equatable, Sendable {
    public var isLoggedIn: Bool
    public var isStreaming: Bool
    public var isPrivacyShielded: Bool
    public var hasWeChatService: Bool
    public var canEditAndResend: Bool
    public var isHighRiskLocked: Bool

    public init(
        isLoggedIn: Bool = false, isStreaming: Bool = false, isPrivacyShielded: Bool = false,
        hasWeChatService: Bool = false, canEditAndResend: Bool = false, isHighRiskLocked: Bool = false
    ) {
        self.isLoggedIn = isLoggedIn
        self.isStreaming = isStreaming
        self.isPrivacyShielded = isPrivacyShielded
        self.hasWeChatService = hasWeChatService
        self.canEditAndResend = canEditAndResend
        self.isHighRiskLocked = isHighRiskLocked
    }
}

/// 九大业务对象的右键菜单规划器（纯值，可 100% 单测）。
public enum ContextMenuPlanner {
    public enum MenuBarFinanceRowKind: String, Equatable, Sendable {
        case payment
        case invoice
    }

    // MARK: - 1. 用户提问气泡

    public static func userBubble(
        hasText: Bool, hasAttachments: Bool, hasRefs: Bool, hasQuote: Bool,
        capabilities: ContextMenuCapabilities
    ) -> [ContextActionItem] {
        guard !capabilities.isPrivacyShielded else { return [] }
        let login = loginBlocker(capabilities)
        let streaming = streamingBlocker(capabilities)
        let hasMaterials = hasAttachments || hasRefs || hasQuote
        return [
            item("user.copyText", "复制提问正文", "doc.on.doc", enabled: hasText, reason: "没有可复制的提问正文"),
            item("user.editAndResend", "取回编辑重发", "square.and.pencil",
                 enabled: hasText && capabilities.canEditAndResend,
                 reason: "当前提问不可编辑重发", blockers: [login, streaming]),
            item("user.copyMaterials", "复制引用材料清单", "list.bullet.rectangle",
                 enabled: hasMaterials, reason: "这条提问没有引用材料"),
            item("user.newMultiLaneSession", "以此提问新建多栏合议会话", "rectangle.split.3x1",
                 enabled: hasText, reason: "没有可用于新建会话的提问正文", blockers: [login, streaming]),
        ]
    }

    // MARK: - 2. 助手整行

    public static func assistantRow(
        hasContent: Bool, hasServerId: Bool, canRegenerate: Bool, canContinue: Bool,
        canInsertToDraft: Bool, canCopyToNewSession: Bool, canOpenCandidateDraft: Bool,
        canSaveAsMemoryNote: Bool, capabilities: ContextMenuCapabilities
    ) -> [ContextActionItem] {
        guard !capabilities.isPrivacyShielded else { return [] }
        let login = loginBlocker(capabilities)
        let streaming = streamingBlocker(capabilities)
        let copyReason = "这条回答没有可复制的正文"
        return [
            item("assistant.copyMarkdown", "复制回答（Markdown）", "doc.on.doc", enabled: hasContent, reason: copyReason),
            item("assistant.copyPlainText", "复制纯文本", "textformat", enabled: hasContent, reason: copyReason),
            item("assistant.insertToDraft", "取回到草稿", "arrow.down.doc",
                 enabled: hasContent && canInsertToDraft, reason: "当前界面未提供取回到草稿", blockers: [login, streaming]),
            item("assistant.editAndResend", "编辑后另发", "square.and.pencil",
                 enabled: hasContent && capabilities.canEditAndResend, reason: "当前界面未提供编辑后另发",
                 blockers: [login, streaming]),
            item("assistant.copyToNewSession", "复制到新会话", "plus.bubble",
                 enabled: hasContent && canCopyToNewSession, reason: "当前界面未提供复制到新会话",
                 blockers: [login, streaming]),
            item("assistant.openCandidateDraft", "生成候选稿", "doc.badge.plus",
                 enabled: hasContent && canOpenCandidateDraft, reason: "当前界面未提供生成候选稿",
                 blockers: [login, streaming]),
            item("assistant.saveAsMemoryNote", "保存为案件笔记", "note.text.badge.plus",
                 enabled: hasContent && canSaveAsMemoryNote, reason: "当前界面未提供保存为案件笔记",
                 blockers: [login, streaming]),
            item("assistant.regenerate", "重生成", "arrow.clockwise",
                 enabled: hasServerId && canRegenerate, reason: "当前回答不可重生成", blockers: [login, streaming]),
            item("assistant.continueWriting", "继续写", "arrow.uturn.forward",
                 enabled: hasServerId && canContinue, reason: "当前回答不可继续写", blockers: [login, streaming]),
        ]
    }

    // MARK: - 3. 代码块

    public static func codeBlock(
        hasCode: Bool, canSaveAsScript: Bool, capabilities: ContextMenuCapabilities
    ) -> [ContextActionItem] {
        guard !capabilities.isPrivacyShielded else { return [] }
        return [
            item("code.copy", "复制代码", "doc.on.doc", enabled: hasCode, reason: "这个代码块没有可复制的代码"),
            item("code.saveAsScript", "另存为脚本文件…", "square.and.arrow.down",
                 enabled: hasCode && canSaveAsScript, reason: "当前代码块不支持另存为",
                 blockers: [streamingBlocker(capabilities)]),
        ]
    }

    // MARK: - 4. 表格卡

    public static func tableCard(
        cellText: String, rowText: String, tsvText: String, canExportXLSX: Bool,
        capabilities: ContextMenuCapabilities
    ) -> [ContextActionItem] {
        guard !capabilities.isPrivacyShielded else { return [] }
        let hasCell = !cellText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        let hasRow = !rowText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        let hasTSV = !tsvText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        return [
            item("table.copyCell", "复制单元格", "doc.on.doc", enabled: hasCell, reason: "没有可复制的单元格"),
            item("table.copyRow", "复制本行", "rectangle.split.1x2", enabled: hasRow, reason: "没有可复制的行"),
            item("table.copyTSV", "复制整表（TSV）", "tablecells", enabled: hasTSV, reason: "表格为空"),
            item("table.exportXLSX", "导出为 Excel（.xlsx）…", "square.and.arrow.up",
                 enabled: hasTSV && canExportXLSX, reason: "当前界面未提供表格导出",
                 blockers: [streamingBlocker(capabilities)]),
        ]
    }

    // MARK: - 5. [Kn] 引用胶囊

    public static func citationChip(
        isConflict: Bool, hasOriginal: Bool, capabilities: ContextMenuCapabilities
    ) -> [ContextActionItem] {
        guard !capabilities.isPrivacyShielded else { return [] }
        let login = loginBlocker(capabilities)
        let conflict = isConflict ? "来源编号冲突，无法使用该来源" : nil
        return [
            item("citation.openInWorkspace", "在成果区打开", "sidebar.right",
                 enabled: true, blockers: [conflict, login]),
            item("citation.quickLook", "QuickLook 速览", "eye",
                 enabled: true, blockers: [conflict, login, hasOriginal ? nil : "仅本轮摘录，无原件可预览"]),
            item("citation.copyLegalCitation", "复制标准法律引注", "text.quote",
                 enabled: true, blockers: [conflict]),
            item("citation.saveOriginal", "保存原件…", "square.and.arrow.down",
                 enabled: true, blockers: [conflict, login, hasOriginal ? nil : "仅本轮摘录，无原件可保存"]),
        ]
    }

    // MARK: - 6. 附件芯片

    public static func attachmentChip(
        isDraft: Bool, hasLocalData: Bool, needsReselection: Bool, canDownload: Bool, canRemove: Bool,
        capabilities: ContextMenuCapabilities
    ) -> [ContextActionItem] {
        guard !capabilities.isPrivacyShielded else { return [] }
        let login = loginBlocker(capabilities)
        let highRisk = highRiskBlocker(capabilities, destructive: true)
        let streaming = streamingBlocker(capabilities)
        let available = (hasLocalData || canDownload) && !needsReselection
        let unavailable = needsReselection ? "原件已失效，需重新选择" : "原件尚未下载"
        let remoteLogin = hasLocalData ? nil : login
        return [
            item("attachment.quickLook", "QuickLook 速览", "eye",
                 enabled: hasLocalData && !needsReselection, reason: unavailable),
            item("attachment.saveAs", "另存为…", "square.and.arrow.down",
                 enabled: available, reason: unavailable, blockers: [remoteLogin]),
            item("attachment.sendToWeChat", "发送到微信（官方扩展）", "paperplane",
                 enabled: available, reason: unavailable,
                 blockers: [login, highRisk, weChatBlocker(capabilities)]),
            item("attachment.copyToPasteboard", "复制文件到剪贴板（兜底）", "doc.on.clipboard",
                 enabled: available, reason: unavailable, blockers: [remoteLogin, highRisk]),
            item("attachment.removeFromDraft", "从草稿移除", "trash",
                 enabled: isDraft && canRemove, reason: isDraft ? "当前不可移除" : "历史附件不支持移除",
                 destructive: true, blockers: [streaming, highRisk]),
        ]
    }

    // MARK: - 7. PDF 选区

    public static func pdfSelection(
        hasSelection: Bool, hasScope: Bool, canSaveFactNote: Bool, canVerify: Bool,
        capabilities: ContextMenuCapabilities
    ) -> [ContextActionItem] {
        guard !capabilities.isPrivacyShielded else { return [] }
        let login = loginBlocker(capabilities)
        let streaming = streamingBlocker(capabilities)
        let selectionReason = "请先选择 PDF 文本"
        let saveReason = hasSelection
            ? (hasScope ? "当前界面未提供事实笔记" : "当前未绑定案件，无法存为事实笔记")
            : selectionReason
        let verifyReason = hasSelection ? "当前来源不可核验" : selectionReason
        return [
            item("pdf.quoteToComposer", "引用此段证据到输入框（带页码锚点）", "quote.opening",
                 enabled: hasSelection, reason: selectionReason, blockers: [login, streaming]),
            item("pdf.copyExcerpt", "复制标准法律摘录", "doc.on.doc", enabled: hasSelection, reason: selectionReason),
            item("pdf.saveFactNote", "存为本案事实笔记…", "note.text",
                 enabled: hasSelection && hasScope && canSaveFactNote,
                 reason: saveReason, blockers: [login, streaming]),
            item("pdf.verifySupport", "核验标记 · 支持", "checkmark.circle",
                 enabled: hasSelection && canVerify, reason: verifyReason, blockers: [login]),
            item("pdf.verifyReject", "核验标记 · 不支持", "xmark.circle",
                 enabled: hasSelection && canVerify, reason: verifyReason, blockers: [login]),
            item("pdf.verifyNeedMore", "核验标记 · 需补证", "questionmark.circle",
                 enabled: hasSelection && canVerify, reason: verifyReason, blockers: [login]),
        ]
    }

    // MARK: - 8. 菜单栏：法院短信 / 收件箱 / 收款与发票

    public static func menuBarCourtSmsRow(
        hasContent: Bool, hasDocuments: Bool, isCompleted: Bool,
        capabilities: ContextMenuCapabilities
    ) -> [ContextActionItem] {
        guard !capabilities.isPrivacyShielded else { return [] }
        let login = loginBlocker(capabilities)
        let highRisk = highRiskBlocker(capabilities, destructive: true)
        let weChat = weChatBlocker(capabilities)
        let documentsReady = hasDocuments && isCompleted
        return [
            item("menubar.courtSms.openDetail", "查看短信详情", "text.bubble", enabled: true),
            item("menubar.courtSms.copyContent", "复制短信正文", "doc.on.doc",
                 enabled: hasContent, reason: "没有可复制的短信正文"),
            item("menubar.courtSms.sendToWeChat", "发送到微信（官方扩展）", "paperplane",
                 enabled: documentsReady, reason: "暂无可发送的文书", blockers: [login, highRisk, weChat]),
            item("menubar.courtSms.copyFileToClipboard", "复制文件到剪贴板（兜底）", "doc.on.clipboard",
                 enabled: documentsReady, reason: "暂无可复制的文书", blockers: [login, highRisk]),
        ]
    }

    public static func menuBarInboxRow(
        hasSubject: Bool, hasAttachments: Bool, isUnread: Bool, canConvert: Bool, canArchive: Bool,
        capabilities: ContextMenuCapabilities
    ) -> [ContextActionItem] {
        guard !capabilities.isPrivacyShielded else { return [] }
        let login = loginBlocker(capabilities)
        let highRisk = highRiskBlocker(capabilities, destructive: true)
        let weChat = weChatBlocker(capabilities)
        return [
            item("menubar.inbox.toggleRead", isUnread ? "标记为已读" : "标记为未读",
                 isUnread ? "envelope.open" : "envelope.badge", enabled: true, blockers: [login]),
            item("menubar.inbox.copySubject", "复制主题", "doc.on.doc",
                 enabled: hasSubject, reason: "没有可复制的主题"),
            item("menubar.inbox.sendToWeChat", "发送到微信（官方扩展）", "paperplane",
                 enabled: hasAttachments, reason: "没有可发送的附件", blockers: [login, highRisk, weChat]),
            item("menubar.inbox.copyFileToClipboard", "复制文件到剪贴板（兜底）", "doc.on.clipboard",
                 enabled: hasAttachments, reason: "没有可复制的附件", blockers: [login, highRisk]),
            item("menubar.inbox.convertToPack", "转成材料包", "shippingbox",
                 enabled: canConvert, reason: "当前邮件不可转换", blockers: [login]),
            item("menubar.inbox.archiveToFolder", "归档到案件文件夹", "archivebox",
                 enabled: canArchive, reason: "当前邮件不可归档", blockers: [login]),
        ]
    }

    public static func menuBarFinanceRow(
        kind: MenuBarFinanceRowKind, isPending: Bool, hasSummaryText: Bool, hasInvoiceFile: Bool,
        capabilities: ContextMenuCapabilities
    ) -> [ContextActionItem] {
        guard !capabilities.isPrivacyShielded else { return [] }
        let login = loginBlocker(capabilities)
        let highRisk = highRiskBlocker(capabilities, destructive: true)
        let weChat = weChatBlocker(capabilities)
        let fileReason = kind == .invoice ? "发票原件尚未生成" : "收款记录没有可发送的文件"
        return [
            item("menubar.finance.openDetail", isPending ? "查看待认领详情" : "查看已绑定详情",
                 "rectangle.rightthird.inset.filled", enabled: true),
            item("menubar.finance.copySummary", "复制金额与付款方", "doc.on.doc",
                 enabled: hasSummaryText, reason: "没有可复制的收款发票摘要"),
            item("menubar.finance.sendToWeChat", "发送到微信（官方扩展）", "paperplane",
                 enabled: hasInvoiceFile, reason: fileReason, blockers: [login, highRisk, weChat]),
            item("menubar.finance.copyFileToClipboard", "复制文件到剪贴板（兜底）", "doc.on.clipboard",
                 enabled: hasInvoiceFile, reason: fileReason, blockers: [login, highRisk]),
        ]
    }

    // MARK: - 9. 文件目录树 / 快照时间轴 / 任务中心行

    public static func folderTreeRow(
        isFolder: Bool, isFile: Bool, hasLocalData: Bool, canDownload: Bool, canReference: Bool,
        capabilities: ContextMenuCapabilities
    ) -> [ContextActionItem] {
        guard !capabilities.isPrivacyShielded else { return [] }
        let login = loginBlocker(capabilities)
        let streaming = streamingBlocker(capabilities)
        let highRisk = highRiskBlocker(capabilities, destructive: true)
        let weChat = weChatBlocker(capabilities)
        let fileReady = isFile && (hasLocalData || canDownload)
        let remoteLogin = hasLocalData ? nil : login
        return [
            item("folderTree.reference",
                 isFolder ? "引用此目录到输入框" : "引用此文件到输入框",
                 isFolder ? "folder" : "link",
                 enabled: (isFolder || isFile) && canReference, reason: "当前节点不可引用",
                 blockers: [login, streaming]),
            item("folderTree.quickLook", "QuickLook 速览", "eye",
                 enabled: isFile && hasLocalData, reason: isFile ? "文件尚未下载" : "目录不支持速览"),
            item("folderTree.saveAs", "另存为…", "square.and.arrow.down",
                 enabled: fileReady, reason: isFile ? "文件尚未下载" : "目录不支持另存为",
                 blockers: [remoteLogin]),
            item("folderTree.sendToWeChat", "发送到微信（官方扩展）", "paperplane",
                 enabled: fileReady, reason: isFile ? "文件尚未下载" : "目录不支持发送",
                 blockers: [login, highRisk, weChat]),
            item("folderTree.copyFileToClipboard", "复制文件到剪贴板（兜底）", "doc.on.clipboard",
                 enabled: fileReady, reason: isFile ? "文件尚未下载" : "目录不支持复制文件",
                 blockers: [login, highRisk]),
        ]
    }

    public static func snapshotTimelineRow(
        seq: Int, isCurrent: Bool, canCompare: Bool, canRestore: Bool, concurrencyProtected: Bool,
        isLoadingCompare: Bool, isRestoring: Bool, hasSummary: Bool,
        capabilities: ContextMenuCapabilities
    ) -> [ContextActionItem] {
        guard !capabilities.isPrivacyShielded else { return [] }
        let login = loginBlocker(capabilities)
        let highRisk = highRiskBlocker(capabilities, destructive: true)
        let restoreBlock: String? = {
            if isRestoring { return "正在恢复中" }
            if isCurrent { return "当前已是这一版" }
            if !concurrencyProtected { return "当前服务不支持并发保护，暂不能恢复" }
            if !canRestore { return "当前快照不可恢复" }
            return nil
        }()
        return [
            item("snapshot.compare", isLoadingCompare ? "正在对照…" : "与当前稿段落对照", "arrow.left.arrow.right",
                 enabled: canCompare && !isLoadingCompare,
                 reason: canCompare ? "正在对照中" : "当前快照不可对照", blockers: [login]),
            item("snapshot.restore", "恢复至此版…", "clock.arrow.circlepath",
                 enabled: true, destructive: true, blockers: [login, highRisk, restoreBlock]),
            item("snapshot.copySummary", "复制 v\(seq) 版本摘要", "doc.on.doc",
                 enabled: hasSummary, reason: "没有可复制的版本摘要"),
        ]
    }

    public static func taskCenterRow(
        kind: TaskCenterEntryKind, category: TaskCenterCategory, supportsCancel: Bool,
        canOpenSession: Bool, showsResync: Bool, hasTitle: Bool,
        capabilities: ContextMenuCapabilities
    ) -> [ContextActionItem] {
        guard !capabilities.isPrivacyShielded else { return [] }
        let login = loginBlocker(capabilities)
        let highRisk = highRiskBlocker(capabilities, destructive: true)
        let cancelReason: String? = supportsCancel
            ? nil
            : (category == .pending ? "当前任务不支持取消" : "仅排队中的任务可取消")
        var items: [ContextActionItem] = []
        if category == .pending, kind == .approval || kind == .question {
            let title = kind == .approval ? "处理待审批…" : "处理待答提问…"
            items.append(item("taskCenter.openPending", title, "checkmark.shield",
                              enabled: true, blockers: [login]))
        }
        items.append(contentsOf: [
            item("taskCenter.openSession", "打开原会话", "arrow.up.right.square",
                 enabled: canOpenSession, reason: "没有可打开的原会话", blockers: [login]),
            item("taskCenter.resync", "重新同步", "arrow.clockwise",
                 enabled: showsResync, reason: "当前任务不需要重新同步", blockers: [login]),
            item("taskCenter.cancel", "取消任务", "stop.circle",
                 enabled: true, destructive: true, blockers: [login, highRisk, cancelReason]),
            item("taskCenter.copyTitle", "复制任务标题", "doc.on.doc",
                 enabled: hasTitle, reason: "没有可复制的任务标题"),
        ])
        return items
    }

    // MARK: - 共用门禁

    private static func item(
        _ id: String, _ title: String, _ systemImage: String,
        enabled: Bool, reason: String? = nil, destructive: Bool = false, blockers: [String?] = []
    ) -> ContextActionItem {
        let blocker = blockers.compactMap { $0 }.first
        let ok = enabled && blocker == nil
        return ContextActionItem(
            id: id, title: title, systemImage: systemImage,
            isEnabled: ok, disabledReason: ok ? nil : (blocker ?? reason), isDestructive: destructive
        )
    }

    private static func loginBlocker(_ capabilities: ContextMenuCapabilities) -> String? {
        capabilities.isLoggedIn ? nil : "请先登录"
    }

    private static func streamingBlocker(_ capabilities: ContextMenuCapabilities) -> String? {
        capabilities.isStreaming ? "回答生成中，完成后可用" : nil
    }

    private static func highRiskBlocker(_ capabilities: ContextMenuCapabilities, destructive: Bool) -> String? {
        capabilities.isHighRiskLocked && destructive ? "高风险操作已锁定，需先确认" : nil
    }

    private static func weChatBlocker(_ capabilities: ContextMenuCapabilities) -> String? {
        capabilities.hasWeChatService ? nil : "未安装微信"
    }
}

// MARK: - Dock 右键可见性（DockMenuBuilder 共用，纯值可单测）

/// Dock 右键菜单隐私守卫：隐私遮罩或未登录时只允许「打开主窗口 / 新建独立办案窗口」，
/// 绝不列出最近会话/案件标题；解锁态最多展示 3 条最近项。
public struct DockMenuVisibility: Equatable, Sendable {
    public static let recentLimit = 3

    public let showsSummary: Bool
    public let maxRecentItems: Int

    public init(showsSummary: Bool, maxRecentItems: Int) {
        self.showsSummary = showsSummary
        self.maxRecentItems = maxRecentItems
    }

    public static func resolve(isPrivacyShielded: Bool, isLoggedIn: Bool) -> DockMenuVisibility {
        let unlocked = !isPrivacyShielded && isLoggedIn
        return DockMenuVisibility(showsSummary: unlocked, maxRecentItems: unlocked ? recentLimit : 0)
    }
}

// MARK: - 标题栏 Proxy Icon 路径（WindowProxyCoordinator 共用，纯值可单测）

/// 标题栏 Proxy Icon 的层级路径：客户 ▸ 合同 ▸ 案件 ▸ 文书。
/// 各段清洗空白/控制字符/路径分隔符并截断超长文本；`representedURL` 优先使用真实临时缓存文件。
public struct WindowProxyPath: Equatable, Sendable {
    public static let maxSegmentLength = 48

    public let segments: [String]
    public let documentURL: URL?

    public init(
        clientName: String? = nil, contractName: String? = nil, caseName: String? = nil,
        documentName: String? = nil, documentURL: URL? = nil
    ) {
        self.segments = [clientName, contractName, caseName, documentName].compactMap(Self.sanitizedSegment)
        self.documentURL = documentURL?.isFileURL == true ? documentURL : nil
    }

    public static func sanitizedSegment(_ raw: String?) -> String? {
        guard let raw else { return nil }
        var scalars = String.UnicodeScalarView()
        for scalar in raw.unicodeScalars where !CharacterSet.controlCharacters.contains(scalar) {
            if scalar == "/" || scalar == "\\" || scalar == ":" { continue }
            scalars.append(scalar)
        }
        let cleaned = String(scalars).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleaned.isEmpty else { return nil }
        let limit = max(maxSegmentLength, 1)
        guard cleaned.count > limit else { return cleaned }
        if limit == 1 { return "…" }
        return String(cleaned.prefix(limit - 1)) + "…"
    }

    public var isEmpty: Bool { segments.isEmpty }

    public var displayTitle: String { segments.joined(separator: " ▸ ") }

    public var menuLabels: [String] { segments }

    public var representedURL: URL? {
        if let documentURL { return documentURL }
        guard !segments.isEmpty else { return nil }
        return URL(fileURLWithPath: "/" + segments.joined(separator: "/"), isDirectory: false)
    }
}

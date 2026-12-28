namespace Fachuan.Core;

/// <summary>
/// 单个右键菜单项（纯值，移植自 <c>FachuanKit/ContextMenuPlanner.swift</c> 的 <c>ContextActionItem</c>）：
/// 业务启停判据在 Core 规划，Shell 只负责渲染与执行。
/// 不变量：<see cref="IsEnabled"/> 为 false 时 <see cref="DisabledReason"/> 必非空（缺省「当前不可用」）。
/// </summary>
public sealed record ContextActionItem
{
    public const string DefaultDisabledReason = "当前不可用";

    public ContextActionItem(
        string id,
        string title,
        string glyph,
        bool isEnabled = true,
        string? disabledReason = null,
        bool isDestructive = false)
    {
        Id = id;
        Title = title;
        Glyph = glyph;
        IsEnabled = isEnabled;
        DisabledReason = isEnabled ? null : (disabledReason ?? DefaultDisabledReason);
        IsDestructive = isDestructive;
    }

    /// <summary>可测契约 id（如 <c>user.copyText</c>），与 macOS 逐字一致：不本地化、不改名。</summary>
    public string Id { get; }

    public string Title { get; }

    /// <summary>Segoe Fluent Icons 字形（见 <see cref="FluentIcons"/>），由 macOS 的 SF Symbol 名逐项映射而来。</summary>
    public string Glyph { get; }

    public bool IsEnabled { get; }

    public string? DisabledReason { get; }

    public bool IsDestructive { get; }
}

/// <summary>
/// 右键菜单图标字形常量表（Segoe Fluent Icons 私有区码位）：macOS 用 SF Symbol 名，Windows 统一收口到本表，
/// 不把字形码位散落在 XAML 或规划器里。每个常量注释里的 SF Symbol 名是移植来源。
/// </summary>
public static class FluentIcons
{
    public const string Copy = "\uE8C8";      // doc.on.doc
    public const string Paste = "\uE77F";     // doc.on.clipboard / arrow.down.doc / quote.opening
    public const string Edit = "\uE70F";      // square.and.pencil
    public const string Add = "\uE710";       // plus.bubble / doc.badge.plus
    public const string Delete = "\uE74D";    // trash
    public const string CheckMark = "\uE73E"; // checkmark.circle / checkmark.shield
    public const string Cancel = "\uE711";    // xmark.circle
    public const string Help = "\uE897";      // questionmark.circle
    public const string Refresh = "\uE72C";   // arrow.clockwise
    public const string Forward = "\uE72A";   // arrow.uturn.forward
    public const string Save = "\uE74E";      // square.and.arrow.down / note.text / note.text.badge.plus
    public const string Upload = "\uE898";    // square.and.arrow.up
    public const string Send = "\uE724";      // paperplane
    public const string Preview = "\uE7B3";   // eye
    public const string OpenPane = "\uE8A0";  // sidebar.right / rectangle.rightthird.inset.filled
    public const string Folder = "\uE8B7";    // folder / shippingbox / archivebox
    public const string Link = "\uE71B";      // link
    public const string List = "\uE8FD";      // list.bullet.rectangle / tablecells
    public const string ViewAll = "\uE8A9";   // rectangle.split.3x1 / rectangle.split.1x2
    public const string Document = "\uE8A5";  // textformat / text.bubble / envelope.badge
    public const string OpenFile = "\uE8E5";  // envelope.open
    public const string History = "\uE81C";   // clock.arrow.circlepath
    public const string Switch = "\uE8AB";    // arrow.left.arrow.right
    public const string NewWindow = "\uE8F4"; // arrow.up.right.square
    public const string Stop = "\uE71A";      // stop.circle
}

/// <summary>
/// 右键菜单能力开关（壳层按 App 同源状态组装，所有规划器共用）：
/// - <see cref="IsPrivacyShielded"/>：规划器一律返回空数组（菜单隐藏），绝不暴露案名 / 正文相关动作；
/// - <see cref="IsHighRiskLocked"/>：破坏性动作与文件外发（微信 / 剪贴板）一律禁用；
/// - 复制文字类本地只读动作离线可用，其余动作按登录 / 流式 / 能力开关禁用并给出原因。
/// </summary>
public sealed record ContextMenuCapabilities
{
    public bool IsLoggedIn { get; init; }
    public bool IsStreaming { get; init; }
    public bool IsPrivacyShielded { get; init; }
    public bool HasWeChatService { get; init; }
    public bool CanEditAndResend { get; init; }
    public bool IsHighRiskLocked { get; init; }
}

/// <summary>任务中心条目的类别（对应 macOS <c>TaskCenterCategory</c>；Windows 尚无 TaskCenterModel.cs，先在本文件定义）。</summary>
public enum TaskCenterCategory
{
    Pending,
    Running,
    Ended,
}

/// <summary>任务中心条目的种类（对应 macOS <c>TaskCenterEntryKind</c>；随 TaskCenterModel 移植时移出本文件）。</summary>
public enum TaskCenterEntryKind
{
    Approval,
    Question,
    ChatRun,
    SessionSubtask,
    StandaloneTask,
    FollowUpJob,
    Other,
}

/// <summary>收款 / 发票菜单栏行的类别（对应 macOS <c>MenuBarFinanceRowKind</c>）。</summary>
public enum MenuBarFinanceRowKind
{
    Payment,
    Invoice,
}

/// <summary>
/// 九大业务对象的右键菜单规划器（纯值，可 100% 单测；移植自 <c>FachuanKit/ContextMenuPlanner.swift</c>）。
/// 三条硬不变量：隐私锁 → 空数组；阻断取第一个非空 blocker；禁用必有原因。
/// </summary>
public static class ContextMenuPlanner
{
    // MARK: - 1. 用户提问气泡

    public static IReadOnlyList<ContextActionItem> UserBubble(
        bool hasText,
        bool hasAttachments,
        bool hasRefs,
        bool hasQuote,
        ContextMenuCapabilities capabilities)
    {
        if (capabilities.IsPrivacyShielded) return Array.Empty<ContextActionItem>();
        var login = LoginBlocker(capabilities);
        var streaming = StreamingBlocker(capabilities);
        var hasMaterials = hasAttachments || hasRefs || hasQuote;
        return new[]
        {
            Item("user.copyText", "复制提问正文", FluentIcons.Copy,
                enabled: hasText, reason: "没有可复制的提问正文"),
            Item("user.editAndResend", "取回编辑重发", FluentIcons.Edit,
                enabled: hasText && capabilities.CanEditAndResend,
                reason: "当前提问不可编辑重发",
                blockers: new string?[] { login, streaming }),
            Item("user.copyMaterials", "复制引用材料清单", FluentIcons.List,
                enabled: hasMaterials, reason: "这条提问没有引用材料"),
            Item("user.newMultiLaneSession", "以此提问新建多栏合议会话", FluentIcons.ViewAll,
                enabled: hasText, reason: "没有可用于新建会话的提问正文",
                blockers: new string?[] { login, streaming }),
        };
    }

    // MARK: - 2. 助手整行

    public static IReadOnlyList<ContextActionItem> AssistantRow(
        bool hasContent,
        bool hasServerId,
        bool canRegenerate,
        bool canContinue,
        bool canInsertToDraft,
        bool canCopyToNewSession,
        bool canOpenCandidateDraft,
        bool canSaveAsMemoryNote,
        ContextMenuCapabilities capabilities)
    {
        if (capabilities.IsPrivacyShielded) return Array.Empty<ContextActionItem>();
        var login = LoginBlocker(capabilities);
        var streaming = StreamingBlocker(capabilities);
        var copyReason = "这条回答没有可复制的正文";
        var mutations = new string?[] { login, streaming };
        return new[]
        {
            Item("assistant.copyMarkdown", "复制回答（Markdown）", FluentIcons.Copy,
                enabled: hasContent, reason: copyReason),
            Item("assistant.copyPlainText", "复制纯文本", FluentIcons.Document,
                enabled: hasContent, reason: copyReason),
            Item("assistant.insertToDraft", "取回到草稿", FluentIcons.Paste,
                enabled: hasContent && canInsertToDraft, reason: "当前界面未提供取回到草稿",
                blockers: mutations),
            Item("assistant.editAndResend", "编辑后另发", FluentIcons.Edit,
                enabled: hasContent && capabilities.CanEditAndResend, reason: "当前界面未提供编辑后另发",
                blockers: mutations),
            Item("assistant.copyToNewSession", "复制到新会话", FluentIcons.Add,
                enabled: hasContent && canCopyToNewSession, reason: "当前界面未提供复制到新会话",
                blockers: mutations),
            Item("assistant.openCandidateDraft", "生成候选稿", FluentIcons.Add,
                enabled: hasContent && canOpenCandidateDraft, reason: "当前界面未提供生成候选稿",
                blockers: mutations),
            Item("assistant.saveAsMemoryNote", "保存为案件笔记", FluentIcons.Save,
                enabled: hasContent && canSaveAsMemoryNote, reason: "当前界面未提供保存为案件笔记",
                blockers: mutations),
            Item("assistant.regenerate", "重生成", FluentIcons.Refresh,
                enabled: hasServerId && canRegenerate, reason: "当前回答不可重生成",
                blockers: mutations),
            Item("assistant.continueWriting", "继续写", FluentIcons.Forward,
                enabled: hasServerId && canContinue, reason: "当前回答不可继续写",
                blockers: mutations),
        };
    }

    // MARK: - 3. 代码块

    public static IReadOnlyList<ContextActionItem> CodeBlock(
        bool hasCode,
        bool canSaveAsScript,
        ContextMenuCapabilities capabilities)
    {
        if (capabilities.IsPrivacyShielded) return Array.Empty<ContextActionItem>();
        return new[]
        {
            Item("code.copy", "复制代码", FluentIcons.Copy,
                enabled: hasCode, reason: "这个代码块没有可复制的代码"),
            Item("code.saveAsScript", "另存为脚本文件…", FluentIcons.Save,
                enabled: hasCode && canSaveAsScript, reason: "当前代码块不支持另存为",
                blockers: new string?[] { StreamingBlocker(capabilities) }),
        };
    }

    // MARK: - 4. 表格卡

    public static IReadOnlyList<ContextActionItem> TableCard(
        string? cellText,
        string? rowText,
        string? tsvText,
        bool canExportXlsx,
        ContextMenuCapabilities capabilities)
    {
        if (capabilities.IsPrivacyShielded) return Array.Empty<ContextActionItem>();
        var hasCell = !string.IsNullOrWhiteSpace(cellText);
        var hasRow = !string.IsNullOrWhiteSpace(rowText);
        var hasTsv = !string.IsNullOrWhiteSpace(tsvText);
        return new[]
        {
            Item("table.copyCell", "复制单元格", FluentIcons.Copy,
                enabled: hasCell, reason: "没有可复制的单元格"),
            Item("table.copyRow", "复制本行", FluentIcons.ViewAll,
                enabled: hasRow, reason: "没有可复制的行"),
            Item("table.copyTSV", "复制整表（TSV）", FluentIcons.List,
                enabled: hasTsv, reason: "表格为空"),
            Item("table.exportXlsx", "导出为 Excel（.xlsx）…", FluentIcons.Upload,
                enabled: hasTsv && canExportXlsx, reason: "当前界面未提供表格导出",
                blockers: new string?[] { StreamingBlocker(capabilities) }),
        };
    }

    // MARK: - 5. [Kn] 引用胶囊

    public static IReadOnlyList<ContextActionItem> CitationChip(
        bool isConflict,
        bool hasOriginal,
        ContextMenuCapabilities capabilities)
    {
        if (capabilities.IsPrivacyShielded) return Array.Empty<ContextActionItem>();
        var login = LoginBlocker(capabilities);
        var conflict = isConflict ? "来源编号冲突，无法使用该来源" : null;
        return new[]
        {
            Item("citation.openInWorkspace", "在成果区打开", FluentIcons.OpenPane,
                enabled: true, blockers: new string?[] { conflict, login }),
            Item("citation.quickLook", "QuickLook 速览", FluentIcons.Preview,
                enabled: true,
                blockers: new string?[] { conflict, login, hasOriginal ? null : "仅本轮摘录，无原件可预览" }),
            Item("citation.copyLegalCitation", "复制标准法律引注", FluentIcons.Copy,
                enabled: true, blockers: new string?[] { conflict }),
            Item("citation.saveOriginal", "保存原件…", FluentIcons.Save,
                enabled: true,
                blockers: new string?[] { conflict, login, hasOriginal ? null : "仅本轮摘录，无原件可保存" }),
        };
    }

    // MARK: - 6. 附件芯片

    public static IReadOnlyList<ContextActionItem> AttachmentChip(
        bool isDraft,
        bool hasLocalData,
        bool needsReselection,
        bool canDownload,
        bool canRemove,
        ContextMenuCapabilities capabilities)
    {
        if (capabilities.IsPrivacyShielded) return Array.Empty<ContextActionItem>();
        var login = LoginBlocker(capabilities);
        var highRisk = HighRiskBlocker(capabilities, destructive: true);
        var streaming = StreamingBlocker(capabilities);
        var available = (hasLocalData || canDownload) && !needsReselection;
        var unavailable = needsReselection ? "原件已失效，需重新选择" : "原件尚未下载";
        var remoteLogin = hasLocalData ? null : login;
        return new[]
        {
            Item("attachment.quickLook", "QuickLook 速览", FluentIcons.Preview,
                enabled: hasLocalData && !needsReselection, reason: unavailable),
            Item("attachment.saveAs", "另存为…", FluentIcons.Save,
                enabled: available, reason: unavailable,
                blockers: new string?[] { remoteLogin }),
            Item("attachment.sendToWeChat", "发送到微信（官方扩展）", FluentIcons.Send,
                enabled: available, reason: unavailable,
                blockers: new string?[] { login, highRisk, WeChatBlocker(capabilities) }),
            Item("attachment.copyToPasteboard", "复制文件到剪贴板（兜底）", FluentIcons.Paste,
                enabled: available, reason: unavailable,
                blockers: new string?[] { remoteLogin, highRisk }),
            Item("attachment.removeFromDraft", "从草稿移除", FluentIcons.Delete,
                enabled: isDraft && canRemove,
                reason: isDraft ? "当前不可移除" : "历史附件不支持移除",
                destructive: true,
                blockers: new string?[] { streaming, highRisk }),
        };
    }

    // MARK: - 7. PDF 选区

    public static IReadOnlyList<ContextActionItem> PdfSelection(
        bool hasSelection,
        bool hasScope,
        bool canSaveFactNote,
        bool canVerify,
        ContextMenuCapabilities capabilities)
    {
        if (capabilities.IsPrivacyShielded) return Array.Empty<ContextActionItem>();
        var login = LoginBlocker(capabilities);
        var streaming = StreamingBlocker(capabilities);
        var selectionReason = "请先选择 PDF 文本";
        var saveReason = hasSelection
            ? (hasScope ? "当前界面未提供事实笔记" : "当前未绑定案件，无法存为事实笔记")
            : selectionReason;
        var verifyReason = hasSelection ? "当前来源不可核验" : selectionReason;
        return new[]
        {
            Item("pdf.quoteToComposer", "引用此段证据到输入框（带页码锚点）", FluentIcons.Paste,
                enabled: hasSelection, reason: selectionReason,
                blockers: new string?[] { login, streaming }),
            Item("pdf.copyExcerpt", "复制标准法律摘录", FluentIcons.Copy,
                enabled: hasSelection, reason: selectionReason),
            Item("pdf.saveFactNote", "存为本案事实笔记…", FluentIcons.Save,
                enabled: hasSelection && hasScope && canSaveFactNote,
                reason: saveReason, blockers: new string?[] { login, streaming }),
            Item("pdf.verifySupport", "核验标记 · 支持", FluentIcons.CheckMark,
                enabled: hasSelection && canVerify, reason: verifyReason,
                blockers: new string?[] { login }),
            Item("pdf.verifyReject", "核验标记 · 不支持", FluentIcons.Cancel,
                enabled: hasSelection && canVerify, reason: verifyReason,
                blockers: new string?[] { login }),
            Item("pdf.verifyNeedMore", "核验标记 · 需补证", FluentIcons.Help,
                enabled: hasSelection && canVerify, reason: verifyReason,
                blockers: new string?[] { login }),
        };
    }

    // MARK: - 8. 菜单栏：法院短信 / 收件箱 / 收款与发票

    public static IReadOnlyList<ContextActionItem> MenuBarCourtSmsRow(
        bool hasContent,
        bool hasDocuments,
        bool isCompleted,
        ContextMenuCapabilities capabilities)
    {
        if (capabilities.IsPrivacyShielded) return Array.Empty<ContextActionItem>();
        var login = LoginBlocker(capabilities);
        var highRisk = HighRiskBlocker(capabilities, destructive: true);
        var weChat = WeChatBlocker(capabilities);
        var documentsReady = hasDocuments && isCompleted;
        return new[]
        {
            Item("menubar.courtSms.openDetail", "查看短信详情", FluentIcons.Document, enabled: true),
            Item("menubar.courtSms.copyContent", "复制短信正文", FluentIcons.Copy,
                enabled: hasContent, reason: "没有可复制的短信正文"),
            Item("menubar.courtSms.sendToWeChat", "发送到微信（官方扩展）", FluentIcons.Send,
                enabled: documentsReady, reason: "暂无可发送的文书",
                blockers: new string?[] { login, highRisk, weChat }),
            Item("menubar.courtSms.copyFileToClipboard", "复制文件到剪贴板（兜底）", FluentIcons.Paste,
                enabled: documentsReady, reason: "暂无可复制的文书",
                blockers: new string?[] { login, highRisk }),
        };
    }

    public static IReadOnlyList<ContextActionItem> MenuBarInboxRow(
        bool hasSubject,
        bool hasAttachments,
        bool isUnread,
        bool canConvert,
        bool canArchive,
        ContextMenuCapabilities capabilities)
    {
        if (capabilities.IsPrivacyShielded) return Array.Empty<ContextActionItem>();
        var login = LoginBlocker(capabilities);
        var highRisk = HighRiskBlocker(capabilities, destructive: true);
        var weChat = WeChatBlocker(capabilities);
        return new[]
        {
            Item("menubar.inbox.toggleRead", isUnread ? "标记为已读" : "标记为未读",
                isUnread ? FluentIcons.OpenFile : FluentIcons.Document,
                enabled: true, blockers: new string?[] { login }),
            Item("menubar.inbox.copySubject", "复制主题", FluentIcons.Copy,
                enabled: hasSubject, reason: "没有可复制的主题"),
            Item("menubar.inbox.sendToWeChat", "发送到微信（官方扩展）", FluentIcons.Send,
                enabled: hasAttachments, reason: "没有可发送的附件",
                blockers: new string?[] { login, highRisk, weChat }),
            Item("menubar.inbox.copyFileToClipboard", "复制文件到剪贴板（兜底）", FluentIcons.Paste,
                enabled: hasAttachments, reason: "没有可复制的附件",
                blockers: new string?[] { login, highRisk }),
            Item("menubar.inbox.convertToPack", "转成材料包", FluentIcons.Folder,
                enabled: canConvert, reason: "当前邮件不可转换",
                blockers: new string?[] { login }),
            Item("menubar.inbox.archiveToFolder", "归档到案件文件夹", FluentIcons.Folder,
                enabled: canArchive, reason: "当前邮件不可归档",
                blockers: new string?[] { login }),
        };
    }

    public static IReadOnlyList<ContextActionItem> MenuBarFinanceRow(
        MenuBarFinanceRowKind kind,
        bool isPending,
        bool hasSummaryText,
        bool hasInvoiceFile,
        ContextMenuCapabilities capabilities)
    {
        if (capabilities.IsPrivacyShielded) return Array.Empty<ContextActionItem>();
        var login = LoginBlocker(capabilities);
        var highRisk = HighRiskBlocker(capabilities, destructive: true);
        var weChat = WeChatBlocker(capabilities);
        var fileReason = kind == MenuBarFinanceRowKind.Invoice ? "发票原件尚未生成" : "收款记录没有可发送的文件";
        return new[]
        {
            Item("menubar.finance.openDetail", isPending ? "查看待认领详情" : "查看已绑定详情",
                FluentIcons.OpenPane, enabled: true),
            Item("menubar.finance.copySummary", "复制金额与付款方", FluentIcons.Copy,
                enabled: hasSummaryText, reason: "没有可复制的收款发票摘要"),
            Item("menubar.finance.sendToWeChat", "发送到微信（官方扩展）", FluentIcons.Send,
                enabled: hasInvoiceFile, reason: fileReason,
                blockers: new string?[] { login, highRisk, weChat }),
            Item("menubar.finance.copyFileToClipboard", "复制文件到剪贴板（兜底）", FluentIcons.Paste,
                enabled: hasInvoiceFile, reason: fileReason,
                blockers: new string?[] { login, highRisk }),
        };
    }

    // MARK: - 9. 文件目录树 / 快照时间轴 / 任务中心行

    public static IReadOnlyList<ContextActionItem> FolderTreeRow(
        bool isFolder,
        bool isFile,
        bool hasLocalData,
        bool canDownload,
        bool canReference,
        ContextMenuCapabilities capabilities)
    {
        if (capabilities.IsPrivacyShielded) return Array.Empty<ContextActionItem>();
        var login = LoginBlocker(capabilities);
        var streaming = StreamingBlocker(capabilities);
        var highRisk = HighRiskBlocker(capabilities, destructive: true);
        var weChat = WeChatBlocker(capabilities);
        var fileReady = isFile && (hasLocalData || canDownload);
        var remoteLogin = hasLocalData ? null : login;
        return new[]
        {
            Item("folderTree.reference",
                isFolder ? "引用此目录到输入框" : "引用此文件到输入框",
                isFolder ? FluentIcons.Folder : FluentIcons.Link,
                enabled: (isFolder || isFile) && canReference, reason: "当前节点不可引用",
                blockers: new string?[] { login, streaming }),
            Item("folderTree.quickLook", "QuickLook 速览", FluentIcons.Preview,
                enabled: isFile && hasLocalData, reason: isFile ? "文件尚未下载" : "目录不支持速览"),
            Item("folderTree.saveAs", "另存为…", FluentIcons.Save,
                enabled: fileReady, reason: isFile ? "文件尚未下载" : "目录不支持另存为",
                blockers: new string?[] { remoteLogin }),
            Item("folderTree.sendToWeChat", "发送到微信（官方扩展）", FluentIcons.Send,
                enabled: fileReady, reason: isFile ? "文件尚未下载" : "目录不支持发送",
                blockers: new string?[] { login, highRisk, weChat }),
            Item("folderTree.copyFileToClipboard", "复制文件到剪贴板（兜底）", FluentIcons.Paste,
                enabled: fileReady, reason: isFile ? "文件尚未下载" : "目录不支持复制文件",
                blockers: new string?[] { login, highRisk }),
        };
    }

    public static IReadOnlyList<ContextActionItem> SnapshotTimelineRow(
        int seq,
        bool isCurrent,
        bool canCompare,
        bool canRestore,
        bool concurrencyProtected,
        bool isLoadingCompare,
        bool isRestoring,
        bool hasSummary,
        ContextMenuCapabilities capabilities)
    {
        if (capabilities.IsPrivacyShielded) return Array.Empty<ContextActionItem>();
        var login = LoginBlocker(capabilities);
        var highRisk = HighRiskBlocker(capabilities, destructive: true);
        // 阻断优先级（迁移时保持原序）：正在恢复 > 已是当前版 > 无并发保护 > 不可恢复。
        var restoreBlock = isRestoring
            ? "正在恢复中"
            : isCurrent
                ? "当前已是这一版"
                : !concurrencyProtected
                    ? "当前服务不支持并发保护，暂不能恢复"
                    : !canRestore
                        ? "当前快照不可恢复"
                        : null;
        return new[]
        {
            Item("snapshot.compare", isLoadingCompare ? "正在对照…" : "与当前稿段落对照", FluentIcons.Switch,
                enabled: canCompare && !isLoadingCompare,
                reason: canCompare ? "正在对照中" : "当前快照不可对照",
                blockers: new string?[] { login }),
            Item("snapshot.restore", "恢复至此版…", FluentIcons.History,
                enabled: true, destructive: true,
                blockers: new string?[] { login, highRisk, restoreBlock }),
            Item("snapshot.copySummary", $"复制 v{seq} 版本摘要", FluentIcons.Copy,
                enabled: hasSummary, reason: "没有可复制的版本摘要"),
        };
    }

    public static IReadOnlyList<ContextActionItem> TaskCenterRow(
        TaskCenterEntryKind kind,
        TaskCenterCategory category,
        bool supportsCancel,
        bool canOpenSession,
        bool showsResync,
        bool hasTitle,
        ContextMenuCapabilities capabilities)
    {
        if (capabilities.IsPrivacyShielded) return Array.Empty<ContextActionItem>();
        var login = LoginBlocker(capabilities);
        var highRisk = HighRiskBlocker(capabilities, destructive: true);
        var cancelReason = supportsCancel
            ? null
            : (category == TaskCenterCategory.Pending ? "当前任务不支持取消" : "仅排队中的任务可取消");
        var items = new List<ContextActionItem>();
        if (category == TaskCenterCategory.Pending && kind is TaskCenterEntryKind.Approval or TaskCenterEntryKind.Question)
        {
            var title = kind == TaskCenterEntryKind.Approval ? "处理待审批…" : "处理待答提问…";
            items.Add(Item("taskCenter.openPending", title, FluentIcons.CheckMark,
                enabled: true, blockers: new string?[] { login }));
        }
        items.Add(Item("taskCenter.openSession", "打开原会话", FluentIcons.NewWindow,
            enabled: canOpenSession, reason: "没有可打开的原会话",
            blockers: new string?[] { login }));
        items.Add(Item("taskCenter.resync", "重新同步", FluentIcons.Refresh,
            enabled: showsResync, reason: "当前任务不需要重新同步",
            blockers: new string?[] { login }));
        items.Add(Item("taskCenter.cancel", "取消任务", FluentIcons.Stop,
            enabled: true, destructive: true,
            blockers: new string?[] { login, highRisk, cancelReason }));
        items.Add(Item("taskCenter.copyTitle", "复制任务标题", FluentIcons.Copy,
            enabled: hasTitle, reason: "没有可复制的任务标题"));
        return items;
    }

    // MARK: - 共用门禁

    private static ContextActionItem Item(
        string id,
        string title,
        string glyph,
        bool enabled,
        string? reason = null,
        bool destructive = false,
        params string?[] blockers)
    {
        var blocker = blockers.FirstOrDefault(b => b is not null);
        var ok = enabled && blocker is null;
        return new ContextActionItem(id, title, glyph, ok, ok ? null : (blocker ?? reason), destructive);
    }

    private static string? LoginBlocker(ContextMenuCapabilities capabilities) =>
        capabilities.IsLoggedIn ? null : "请先登录";

    private static string? StreamingBlocker(ContextMenuCapabilities capabilities) =>
        capabilities.IsStreaming ? "回答生成中，完成后可用" : null;

    private static string? HighRiskBlocker(ContextMenuCapabilities capabilities, bool destructive) =>
        capabilities.IsHighRiskLocked && destructive ? "高风险操作已锁定，需先确认" : null;

    private static string? WeChatBlocker(ContextMenuCapabilities capabilities) =>
        capabilities.HasWeChatService ? null : "未安装微信";
}

/// <summary>
/// 托盘 / Dock 右键菜单隐私守卫（移植自 macOS <c>DockMenuVisibility</c>）：
/// 隐私遮罩或未登录时只允许「打开主窗口 / 新建独立办案窗口」，绝不列出最近会话 / 案件标题；
/// 解锁态最多展示 3 条最近项。
/// </summary>
public sealed record DockMenuVisibility
{
    public const int RecentLimit = 3;

    private DockMenuVisibility(bool showsSummary, int maxRecentItems)
    {
        ShowsSummary = showsSummary;
        MaxRecentItems = maxRecentItems;
    }

    public bool ShowsSummary { get; }

    public int MaxRecentItems { get; }

    public static DockMenuVisibility Resolve(bool isPrivacyShielded, bool isLoggedIn)
    {
        var unlocked = !isPrivacyShielded && isLoggedIn;
        return new DockMenuVisibility(unlocked, unlocked ? RecentLimit : 0);
    }
}

/// <summary>
/// 标题栏 Proxy Icon 的层级路径：客户 ▸ 合同 ▸ 案件 ▸ 文书（移植自 macOS <c>WindowProxyPath</c>）。
/// 各段清洗空白 / 控制字符 / 路径分隔符并截断超长文本；有真实缓存文件时优先用该文件的绝对本地路径。
/// </summary>
public sealed record WindowProxyPath
{
    public const int MaxSegmentLength = 48;

    public WindowProxyPath(
        string? clientName = null,
        string? contractName = null,
        string? caseName = null,
        string? documentName = null,
        string? documentPath = null)
    {
        var segments = new List<string>(4);
        foreach (var raw in new[] { clientName, contractName, caseName, documentName })
        {
            if (SanitizedSegment(raw) is { } segment) segments.Add(segment);
        }
        Segments = segments;
        DocumentPath = IsLocalAbsolutePath(documentPath) ? documentPath : null;
    }

    public IReadOnlyList<string> Segments { get; }

    /// <summary>真实缓存文件的绝对本地路径；URL / 相对路径一律丢弃（对应 macOS 的 <c>isFileURL</c> 判定）。</summary>
    public string? DocumentPath { get; }

    /// <summary>清洗一段路径文本：剔除控制字符与 <c>/</c> <c>\</c> <c>:</c>，去首尾空白，超长按 text element 截断加省略号。</summary>
    public static string? SanitizedSegment(string? raw)
    {
        if (raw is null) return null;
        var sb = new System.Text.StringBuilder(raw.Length);
        foreach (var ch in raw)
        {
            if (char.IsControl(ch)) continue;
            if (ch is '/' or '\\' or ':') continue;
            sb.Append(ch);
        }
        var cleaned = sb.ToString().Trim();
        if (cleaned.Length == 0) return null;
        var limit = Math.Max(MaxSegmentLength, 1);
        // macOS 用 String.count 按 grapheme 计数，这里同样按 text element 截断（复用 DisplayText 的代理对/组合序列保护）。
        var total = new System.Globalization.StringInfo(cleaned).LengthInTextElements;
        if (total <= limit) return cleaned;
        if (limit == 1) return "…";
        return DisplayText.TruncateByTextElements(cleaned, limit - 1) + "…";
    }

    public bool IsEmpty => Segments.Count == 0;

    public string DisplayTitle => string.Join(" ▸ ", Segments);

    public IReadOnlyList<string> MenuLabels => Segments;

    private static bool IsLocalAbsolutePath(string? path)
    {
        if (string.IsNullOrWhiteSpace(path)) return false;
        if (path!.Contains("://", StringComparison.Ordinal)) return false;
        if (path.StartsWith('/')) return true;
        if (path.StartsWith(@"\\", StringComparison.Ordinal)) return true;
        return path.Length >= 3 && char.IsLetter(path[0]) && path[1] == ':' && (path[2] == '\\' || path[2] == '/');
    }
}

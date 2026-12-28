using System.Text;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// MAC-01 移植守卫：标准法律引注格式（<see cref="LegalCitation"/>）+ 九类右键菜单规划器
/// （<see cref="ContextMenuPlanner"/>）+ Dock 隐私守卫 / Proxy Icon 路径。
/// 全部使用虚构数据（示例合同 / 示例材料 / 示例公司），不含真实姓名、案号、手机号、邮箱或公司名。
/// </summary>
public class LegalCitationAndContextMenuTests
{
    private static ContextMenuCapabilities Caps(
        bool loggedIn = true,
        bool streaming = false,
        bool privacy = false,
        bool weChat = true,
        bool editResend = false,
        bool highRisk = false) => new()
        {
            IsLoggedIn = loggedIn,
            IsStreaming = streaming,
            IsPrivacyShielded = privacy,
            HasWeChatService = weChat,
            CanEditAndResend = editResend,
            IsHighRiskLocked = highRisk,
        };

    private static ContextActionItem Item(IReadOnlyList<ContextActionItem> items, string id) =>
        items.Single(i => i.Id == id);

    private static Citation Cite(
        int citeNo,
        string kind = "contract",
        string name = "示例合同",
        int? page = null,
        string? clause = null) => new()
        {
            CiteNo = citeNo,
            Kind = kind,
            Name = name,
            Page = page,
            Clause = clause,
        };

    // MARK: - 基础值不变量

    [Fact]
    public void ContextActionItem_DisabledReasonInvariant()
    {
        var enabled = new ContextActionItem("user.copyText", "复制提问正文", FluentIcons.Copy);
        Assert.True(enabled.IsEnabled);
        Assert.Null(enabled.DisabledReason);
        Assert.False(enabled.IsDestructive);

        var disabled = new ContextActionItem("user.copyText", "复制提问正文", FluentIcons.Copy, isEnabled: false);
        Assert.False(disabled.IsEnabled);
        Assert.Equal(ContextActionItem.DefaultDisabledReason, disabled.DisabledReason);

        var explicitReason = new ContextActionItem(
            "attachment.removeFromDraft", "从草稿移除", FluentIcons.Delete,
            isEnabled: false, disabledReason: "高风险操作已锁定，需先确认", isDestructive: true);
        Assert.Equal("高风险操作已锁定，需先确认", explicitReason.DisabledReason);
        Assert.True(explicitReason.IsDestructive);
    }

    [Fact]
    public void AllPlanners_ReturnEmptyArrays_WhenPrivacyShielded()
    {
        var shielded = Caps(privacy: true);
        Assert.Empty(ContextMenuPlanner.UserBubble(true, true, true, true, shielded));
        Assert.Empty(ContextMenuPlanner.AssistantRow(true, true, true, true, true, true, true, true, shielded));
        Assert.Empty(ContextMenuPlanner.CodeBlock(true, true, shielded));
        Assert.Empty(ContextMenuPlanner.TableCard("示例金额", "示例金额\t100", "项\t金额", true, shielded));
        Assert.Empty(ContextMenuPlanner.CitationChip(false, true, shielded));
        Assert.Empty(ContextMenuPlanner.AttachmentChip(true, true, false, false, true, shielded));
        Assert.Empty(ContextMenuPlanner.PdfSelection(true, true, true, true, shielded));
        Assert.Empty(ContextMenuPlanner.MenuBarCourtSmsRow(true, true, true, shielded));
        Assert.Empty(ContextMenuPlanner.MenuBarInboxRow(true, true, true, true, true, shielded));
        Assert.Empty(ContextMenuPlanner.MenuBarFinanceRow(MenuBarFinanceRowKind.Invoice, true, true, true, shielded));
        Assert.Empty(ContextMenuPlanner.FolderTreeRow(false, true, true, false, true, shielded));
        Assert.Empty(ContextMenuPlanner.SnapshotTimelineRow(2, false, true, true, true, false, false, true, shielded));
        Assert.Empty(ContextMenuPlanner.TaskCenterRow(
            TaskCenterEntryKind.Approval, TaskCenterCategory.Pending, true, true, true, true, shielded));
    }

    // MARK: - 1. 用户提问气泡

    [Fact]
    public void UserBubble_KeepsReadOnlyCopyOffline_AndGatesMutationsOnLoginAndStreaming()
    {
        var full = ContextMenuPlanner.UserBubble(true, true, true, true, Caps(editResend: true));
        Assert.Equal(
            new[] { "user.copyText", "user.editAndResend", "user.copyMaterials", "user.newMultiLaneSession" },
            full.Select(i => i.Id).ToArray());
        Assert.All(full, i => Assert.True(i.IsEnabled));

        var loggedOut = ContextMenuPlanner.UserBubble(true, false, true, false, Caps(loggedIn: false, editResend: true));
        Assert.True(Item(loggedOut, "user.copyText").IsEnabled);
        Assert.True(Item(loggedOut, "user.copyMaterials").IsEnabled);
        Assert.False(Item(loggedOut, "user.editAndResend").IsEnabled);
        Assert.Equal("请先登录", Item(loggedOut, "user.editAndResend").DisabledReason);
        Assert.Equal("请先登录", Item(loggedOut, "user.newMultiLaneSession").DisabledReason);

        var streaming = ContextMenuPlanner.UserBubble(true, true, false, false, Caps(streaming: true, editResend: true));
        Assert.True(Item(streaming, "user.copyText").IsEnabled);
        Assert.Equal("回答生成中，完成后可用", Item(streaming, "user.editAndResend").DisabledReason);

        var sparse = ContextMenuPlanner.UserBubble(true, false, false, false, Caps(editResend: false));
        Assert.Equal("这条提问没有引用材料", Item(sparse, "user.copyMaterials").DisabledReason);
        Assert.Equal("当前提问不可编辑重发", Item(sparse, "user.editAndResend").DisabledReason);
    }

    [Fact]
    public void AssistantRow_CoversNineItems_AndBlocksMutationsOnly()
    {
        var full = ContextMenuPlanner.AssistantRow(true, true, true, true, true, true, true, true, Caps(editResend: true));
        Assert.Equal(9, full.Count);
        Assert.All(full, i => Assert.True(i.IsEnabled));

        var loggedOut = ContextMenuPlanner.AssistantRow(true, true, true, true, true, true, true, true, Caps(loggedIn: false, editResend: true));
        Assert.True(Item(loggedOut, "assistant.copyMarkdown").IsEnabled);
        Assert.True(Item(loggedOut, "assistant.copyPlainText").IsEnabled);
        foreach (var id in new[]
                 {
                     "assistant.insertToDraft", "assistant.editAndResend", "assistant.copyToNewSession",
                     "assistant.openCandidateDraft", "assistant.saveAsMemoryNote", "assistant.regenerate",
                     "assistant.continueWriting",
                 })
        {
            Assert.False(Item(loggedOut, id).IsEnabled, id);
            Assert.Equal("请先登录", Item(loggedOut, id).DisabledReason);
        }

        var empty = ContextMenuPlanner.AssistantRow(false, false, true, true, true, true, true, true, Caps(editResend: true));
        Assert.Equal("这条回答没有可复制的正文", Item(empty, "assistant.copyMarkdown").DisabledReason);
        Assert.Equal("当前回答不可重生成", Item(empty, "assistant.regenerate").DisabledReason);
        Assert.Equal("当前回答不可继续写", Item(empty, "assistant.continueWriting").DisabledReason);
    }

    // MARK: - 3/4. 代码块与表格卡

    [Fact]
    public void CodeBlockAndTableCard_GateOnContentAndStreaming()
    {
        var code = ContextMenuPlanner.CodeBlock(true, true, Caps(streaming: true));
        Assert.True(Item(code, "code.copy").IsEnabled);
        Assert.Equal("回答生成中，完成后可用", Item(code, "code.saveAsScript").DisabledReason);

        var emptyCode = ContextMenuPlanner.CodeBlock(false, false, Caps());
        Assert.Equal("这个代码块没有可复制的代码", Item(emptyCode, "code.copy").DisabledReason);
        Assert.Equal("当前代码块不支持另存为", Item(emptyCode, "code.saveAsScript").DisabledReason);

        // 全角空格 U+3000 也算空表内容。
        var emptyTable = ContextMenuPlanner.TableCard("\u3000", "", "\n", true, Caps());
        Assert.Equal("没有可复制的单元格", Item(emptyTable, "table.copyCell").DisabledReason);
        Assert.Equal("没有可复制的行", Item(emptyTable, "table.copyRow").DisabledReason);
        Assert.Equal("表格为空", Item(emptyTable, "table.copyTSV").DisabledReason);

        var table = ContextMenuPlanner.TableCard("示例金额", "示例金额\t100", "项\t金额", false, Caps());
        Assert.Equal("当前界面未提供表格导出", Item(table, "table.exportXlsx").DisabledReason);
        Assert.True(Item(table, "table.copyTSV").IsEnabled);
    }

    // MARK: - 5/6/7. 引用胶囊 / 附件芯片 / PDF 选区

    [Fact]
    public void CitationChip_ConflictDisablesEveryAction_AndHighRiskDoesNot()
    {
        var full = ContextMenuPlanner.CitationChip(false, true, Caps());
        Assert.Equal(
            new[] { "citation.openInWorkspace", "citation.quickLook", "citation.copyLegalCitation", "citation.saveOriginal" },
            full.Select(i => i.Id).ToArray());
        Assert.All(full, i => Assert.True(i.IsEnabled));

        var conflict = ContextMenuPlanner.CitationChip(true, true, Caps());
        Assert.NotEmpty(conflict);
        Assert.All(conflict, i =>
        {
            Assert.False(i.IsEnabled);
            Assert.Contains("冲突", i.DisabledReason ?? "");
        });

        var noOriginal = ContextMenuPlanner.CitationChip(false, false, Caps());
        Assert.True(Item(noOriginal, "citation.copyLegalCitation").IsEnabled);
        Assert.Equal("仅本轮摘录，无原件可预览", Item(noOriginal, "citation.quickLook").DisabledReason);
        Assert.Equal("仅本轮摘录，无原件可保存", Item(noOriginal, "citation.saveOriginal").DisabledReason);

        // 高风险锁定只禁破坏性 / 外发动作，不禁本地复制与打开。
        var highRisk = ContextMenuPlanner.CitationChip(false, true, Caps(highRisk: true));
        Assert.All(highRisk, i => Assert.True(i.IsEnabled));

        // 未登录时本地只读动作仍然可用。
        var loggedOut = ContextMenuPlanner.CitationChip(false, true, Caps(loggedIn: false));
        Assert.True(Item(loggedOut, "citation.copyLegalCitation").IsEnabled);
        Assert.Equal("请先登录", Item(loggedOut, "citation.openInWorkspace").DisabledReason);
        Assert.Equal("请先登录", Item(loggedOut, "citation.saveOriginal").DisabledReason);
    }

    [Fact]
    public void AttachmentChip_HighRiskLocksExternalSendButKeepsLocalCopy()
    {
        var highRisk = ContextMenuPlanner.AttachmentChip(true, true, false, false, true, Caps(highRisk: true));
        Assert.True(Item(highRisk, "attachment.quickLook").IsEnabled);
        Assert.True(Item(highRisk, "attachment.saveAs").IsEnabled);
        foreach (var id in new[] { "attachment.sendToWeChat", "attachment.copyToPasteboard", "attachment.removeFromDraft" })
        {
            Assert.Equal("高风险操作已锁定，需先确认", Item(highRisk, id).DisabledReason);
        }

        var noWeChat = ContextMenuPlanner.AttachmentChip(true, true, false, false, true, Caps(weChat: false));
        Assert.Equal("未安装微信", Item(noWeChat, "attachment.sendToWeChat").DisabledReason);
        Assert.True(Item(noWeChat, "attachment.copyToPasteboard").IsEnabled);

        var invalid = ContextMenuPlanner.AttachmentChip(true, false, true, true, true, Caps());
        Assert.Equal("原件已失效，需重新选择", Item(invalid, "attachment.quickLook").DisabledReason);
        Assert.Equal("原件已失效，需重新选择", Item(invalid, "attachment.saveAs").DisabledReason);
        Assert.True(Item(invalid, "attachment.removeFromDraft").IsEnabled);

        var historical = ContextMenuPlanner.AttachmentChip(false, true, false, false, false, Caps());
        Assert.Equal("历史附件不支持移除", Item(historical, "attachment.removeFromDraft").DisabledReason);
        Assert.True(Item(historical, "attachment.removeFromDraft").IsDestructive);

        var loggedOut = ContextMenuPlanner.AttachmentChip(true, true, false, false, true, Caps(loggedIn: false));
        // 已下载到本地时另存为 / 剪贴板复制都不需要登录，只有微信外发需要。
        Assert.True(Item(loggedOut, "attachment.saveAs").IsEnabled);
        Assert.True(Item(loggedOut, "attachment.copyToPasteboard").IsEnabled);
        Assert.Equal("请先登录", Item(loggedOut, "attachment.sendToWeChat").DisabledReason);
    }

    [Fact]
    public void PdfSelection_RequiresSelectionAndScope()
    {
        var noSelection = ContextMenuPlanner.PdfSelection(false, true, true, true, Caps());
        Assert.NotEmpty(noSelection);
        Assert.All(noSelection, i =>
        {
            Assert.False(i.IsEnabled);
            Assert.Equal("请先选择 PDF 文本", i.DisabledReason);
        });

        var noScope = ContextMenuPlanner.PdfSelection(true, false, true, true, Caps());
        Assert.Equal("当前未绑定案件，无法存为事实笔记", Item(noScope, "pdf.saveFactNote").DisabledReason);

        var noFactNote = ContextMenuPlanner.PdfSelection(true, true, false, true, Caps());
        Assert.Equal("当前界面未提供事实笔记", Item(noFactNote, "pdf.saveFactNote").DisabledReason);

        var noVerify = ContextMenuPlanner.PdfSelection(true, true, true, false, Caps());
        Assert.Equal("当前来源不可核验", Item(noVerify, "pdf.verifySupport").DisabledReason);
        Assert.Equal("当前来源不可核验", Item(noVerify, "pdf.verifyReject").DisabledReason);
        Assert.Equal("当前来源不可核验", Item(noVerify, "pdf.verifyNeedMore").DisabledReason);

        var streaming = ContextMenuPlanner.PdfSelection(true, true, true, true, Caps(streaming: true));
        Assert.Equal("回答生成中，完成后可用", Item(streaming, "pdf.quoteToComposer").DisabledReason);
        Assert.True(Item(streaming, "pdf.copyExcerpt").IsEnabled);
        Assert.True(Item(streaming, "pdf.verifySupport").IsEnabled);

        var loggedOut = ContextMenuPlanner.PdfSelection(true, true, true, true, Caps(loggedIn: false));
        Assert.True(Item(loggedOut, "pdf.copyExcerpt").IsEnabled);
        Assert.Equal("请先登录", Item(loggedOut, "pdf.quoteToComposer").DisabledReason);
        Assert.Equal("请先登录", Item(loggedOut, "pdf.verifyNeedMore").DisabledReason);
    }

    // MARK: - 8. 菜单栏三行

    [Fact]
    public void MenuBarRows_GateWeChatDocumentsAndReadToggle()
    {
        var smsNotDone = ContextMenuPlanner.MenuBarCourtSmsRow(true, true, false, Caps());
        Assert.Equal("暂无可发送的文书", Item(smsNotDone, "menubar.courtSms.sendToWeChat").DisabledReason);
        Assert.Equal("暂无可复制的文书", Item(smsNotDone, "menubar.courtSms.copyFileToClipboard").DisabledReason);
        Assert.True(Item(smsNotDone, "menubar.courtSms.openDetail").IsEnabled);
        Assert.True(Item(smsNotDone, "menubar.courtSms.copyContent").IsEnabled);

        var noWeChat = ContextMenuPlanner.MenuBarCourtSmsRow(true, true, true, Caps(weChat: false));
        Assert.Equal("未安装微信", Item(noWeChat, "menubar.courtSms.sendToWeChat").DisabledReason);
        Assert.True(Item(noWeChat, "menubar.courtSms.copyFileToClipboard").IsEnabled);

        var unread = ContextMenuPlanner.MenuBarInboxRow(true, true, true, true, true, Caps());
        Assert.Equal("标记为已读", Item(unread, "menubar.inbox.toggleRead").Title);
        Assert.Equal(FluentIcons.OpenFile, Item(unread, "menubar.inbox.toggleRead").Glyph);
        var read = ContextMenuPlanner.MenuBarInboxRow(true, false, false, false, false, Caps());
        Assert.Equal("标记为未读", Item(read, "menubar.inbox.toggleRead").Title);
        Assert.Equal("没有可发送的附件", Item(read, "menubar.inbox.sendToWeChat").DisabledReason);
        Assert.Equal("当前邮件不可转换", Item(read, "menubar.inbox.convertToPack").DisabledReason);
        Assert.Equal("当前邮件不可归档", Item(read, "menubar.inbox.archiveToFolder").DisabledReason);

        var invoice = ContextMenuPlanner.MenuBarFinanceRow(MenuBarFinanceRowKind.Invoice, true, true, false, Caps());
        Assert.Equal("查看待认领详情", Item(invoice, "menubar.finance.openDetail").Title);
        Assert.Equal("发票原件尚未生成", Item(invoice, "menubar.finance.sendToWeChat").DisabledReason);
        Assert.Equal("发票原件尚未生成", Item(invoice, "menubar.finance.copyFileToClipboard").DisabledReason);
        var payment = ContextMenuPlanner.MenuBarFinanceRow(MenuBarFinanceRowKind.Payment, false, false, false, Caps());
        Assert.Equal("查看已绑定详情", Item(payment, "menubar.finance.openDetail").Title);
        Assert.Equal("收款记录没有可发送的文件", Item(payment, "menubar.finance.copyFileToClipboard").DisabledReason);
        Assert.Equal("没有可复制的收款发票摘要", Item(payment, "menubar.finance.copySummary").DisabledReason);
    }

    // MARK: - 9. 目录树 / 快照 / 任务中心

    [Fact]
    public void FolderTreeRow_DistinguishesFileFromFolder()
    {
        var folder = ContextMenuPlanner.FolderTreeRow(true, false, false, false, true, Caps());
        Assert.Equal("引用此目录到输入框", Item(folder, "folderTree.reference").Title);
        Assert.Equal(FluentIcons.Folder, Item(folder, "folderTree.reference").Glyph);
        Assert.True(Item(folder, "folderTree.reference").IsEnabled);
        Assert.Equal("目录不支持速览", Item(folder, "folderTree.quickLook").DisabledReason);
        Assert.Equal("目录不支持另存为", Item(folder, "folderTree.saveAs").DisabledReason);
        Assert.Equal("目录不支持发送", Item(folder, "folderTree.sendToWeChat").DisabledReason);
        Assert.Equal("目录不支持复制文件", Item(folder, "folderTree.copyFileToClipboard").DisabledReason);

        var file = ContextMenuPlanner.FolderTreeRow(false, true, true, false, true, Caps());
        Assert.Equal("引用此文件到输入框", Item(file, "folderTree.reference").Title);
        Assert.Equal(FluentIcons.Link, Item(file, "folderTree.reference").Glyph);
        Assert.All(file, i => Assert.True(i.IsEnabled));

        var remoteOnly = ContextMenuPlanner.FolderTreeRow(false, true, false, true, true, Caps());
        Assert.Equal("文件尚未下载", Item(remoteOnly, "folderTree.quickLook").DisabledReason);
        Assert.True(Item(remoteOnly, "folderTree.saveAs").IsEnabled);
        Assert.True(Item(remoteOnly, "folderTree.copyFileToClipboard").IsEnabled);

        var streaming = ContextMenuPlanner.FolderTreeRow(false, true, true, false, true, Caps(streaming: true));
        Assert.Equal("回答生成中，完成后可用", Item(streaming, "folderTree.reference").DisabledReason);
    }

    [Fact]
    public void SnapshotTimelineRow_RestoreBlockerPrecedence()
    {
        var full = ContextMenuPlanner.SnapshotTimelineRow(2, false, true, true, true, false, false, true, Caps());
        Assert.Equal(new[] { "snapshot.compare", "snapshot.restore", "snapshot.copySummary" },
            full.Select(i => i.Id).ToArray());
        Assert.Equal("复制 v2 版本摘要", Item(full, "snapshot.copySummary").Title);
        Assert.True(Item(full, "snapshot.restore").IsDestructive);

        // 优先级：正在恢复 > 已是当前版 > 无并发保护 > 不可恢复。
        Assert.Equal("正在恢复中", ContextMenuPlanner
            .SnapshotTimelineRow(2, true, true, false, false, false, true, true, Caps())
            .Single(i => i.Id == "snapshot.restore").DisabledReason);
        Assert.Equal("当前已是这一版", ContextMenuPlanner
            .SnapshotTimelineRow(2, true, true, true, true, false, false, true, Caps())
            .Single(i => i.Id == "snapshot.restore").DisabledReason);
        Assert.Equal("当前服务不支持并发保护，暂不能恢复", ContextMenuPlanner
            .SnapshotTimelineRow(2, false, true, true, false, false, false, true, Caps())
            .Single(i => i.Id == "snapshot.restore").DisabledReason);
        Assert.Equal("当前快照不可恢复", ContextMenuPlanner
            .SnapshotTimelineRow(2, false, true, false, true, false, false, true, Caps())
            .Single(i => i.Id == "snapshot.restore").DisabledReason);

        var loading = ContextMenuPlanner.SnapshotTimelineRow(2, false, true, true, true, true, false, true, Caps());
        Assert.Equal("正在对照…", Item(loading, "snapshot.compare").Title);
        Assert.Equal("正在对照中", Item(loading, "snapshot.compare").DisabledReason);

        var loggedOut = ContextMenuPlanner.SnapshotTimelineRow(2, false, true, true, true, false, false, true, Caps(loggedIn: false));
        Assert.True(Item(loggedOut, "snapshot.copySummary").IsEnabled);
        Assert.Equal("请先登录", Item(loggedOut, "snapshot.restore").DisabledReason);
        Assert.Equal("请先登录", Item(loggedOut, "snapshot.compare").DisabledReason);

        var highRisk = ContextMenuPlanner.SnapshotTimelineRow(2, false, true, true, true, false, false, true, Caps(highRisk: true));
        Assert.Equal("高风险操作已锁定，需先确认", Item(highRisk, "snapshot.restore").DisabledReason);
        Assert.True(Item(highRisk, "snapshot.compare").IsEnabled);
    }

    [Fact]
    public void TaskCenterRow_OpenPendingOnlyForPendingApprovalOrQuestion()
    {
        var approval = ContextMenuPlanner.TaskCenterRow(
            TaskCenterEntryKind.Approval, TaskCenterCategory.Pending, true, true, true, true, Caps());
        Assert.Equal(
            new[] { "taskCenter.openPending", "taskCenter.openSession", "taskCenter.resync", "taskCenter.cancel", "taskCenter.copyTitle" },
            approval.Select(i => i.Id).ToArray());
        Assert.Equal("处理待审批…", Item(approval, "taskCenter.openPending").Title);
        Assert.True(Item(approval, "taskCenter.cancel").IsDestructive);

        var question = ContextMenuPlanner.TaskCenterRow(
            TaskCenterEntryKind.Question, TaskCenterCategory.Pending, true, false, false, true, Caps());
        Assert.Equal("处理待答提问…", Item(question, "taskCenter.openPending").Title);
        Assert.Equal("没有可打开的原会话", Item(question, "taskCenter.openSession").DisabledReason);
        Assert.Equal("当前任务不需要重新同步", Item(question, "taskCenter.resync").DisabledReason);

        var running = ContextMenuPlanner.TaskCenterRow(
            TaskCenterEntryKind.ChatRun, TaskCenterCategory.Running, false, true, false, true, Caps());
        Assert.DoesNotContain(running, i => i.Id == "taskCenter.openPending");
        Assert.Equal("仅排队中的任务可取消", Item(running, "taskCenter.cancel").DisabledReason);

        var pendingNoCancel = ContextMenuPlanner.TaskCenterRow(
            TaskCenterEntryKind.Approval, TaskCenterCategory.Pending, false, true, false, true, Caps());
        Assert.Equal("当前任务不支持取消", Item(pendingNoCancel, "taskCenter.cancel").DisabledReason);

        var ended = ContextMenuPlanner.TaskCenterRow(
            TaskCenterEntryKind.StandaloneTask, TaskCenterCategory.Ended, true, true, false, false, Caps());
        Assert.DoesNotContain(ended, i => i.Id == "taskCenter.openPending");
        Assert.Equal("没有可复制的任务标题", Item(ended, "taskCenter.copyTitle").DisabledReason);

        var loggedOut = ContextMenuPlanner.TaskCenterRow(
            TaskCenterEntryKind.Approval, TaskCenterCategory.Pending, true, true, true, true, Caps(loggedIn: false));
        Assert.True(Item(loggedOut, "taskCenter.copyTitle").IsEnabled);
        Assert.Equal("请先登录", Item(loggedOut, "taskCenter.openPending").DisabledReason);
        Assert.Equal("请先登录", Item(loggedOut, "taskCenter.cancel").DisabledReason);

        var highRisk = ContextMenuPlanner.TaskCenterRow(
            TaskCenterEntryKind.Approval, TaskCenterCategory.Pending, true, true, true, true, Caps(highRisk: true));
        Assert.Equal("高风险操作已锁定，需先确认", Item(highRisk, "taskCenter.cancel").DisabledReason);
        Assert.True(Item(highRisk, "taskCenter.openPending").IsEnabled);
    }

    [Fact]
    public void EveryDisabledItemAcrossPlanners_CarriesANonEmptyReason_AndEveryGlyphIsMapped()
    {
        var scenarios = new[]
        {
            Caps(loggedIn: false),
            Caps(streaming: true),
            Caps(highRisk: true),
            Caps(weChat: false),
            Caps(editResend: false, loggedIn: false, streaming: true, highRisk: true, weChat: false),
        };
        foreach (var caps in scenarios)
        {
            var all = new List<ContextActionItem>();
            all.AddRange(ContextMenuPlanner.UserBubble(true, false, false, false, caps));
            all.AddRange(ContextMenuPlanner.AssistantRow(false, false, false, false, false, false, false, false, caps));
            all.AddRange(ContextMenuPlanner.CodeBlock(false, false, caps));
            all.AddRange(ContextMenuPlanner.TableCard("", "", "", false, caps));
            all.AddRange(ContextMenuPlanner.CitationChip(true, false, caps));
            all.AddRange(ContextMenuPlanner.AttachmentChip(false, false, true, false, false, caps));
            all.AddRange(ContextMenuPlanner.PdfSelection(false, false, false, false, caps));
            all.AddRange(ContextMenuPlanner.MenuBarCourtSmsRow(false, false, false, caps));
            all.AddRange(ContextMenuPlanner.MenuBarInboxRow(false, false, false, false, false, caps));
            all.AddRange(ContextMenuPlanner.MenuBarFinanceRow(MenuBarFinanceRowKind.Payment, false, false, false, caps));
            all.AddRange(ContextMenuPlanner.FolderTreeRow(false, false, false, false, false, caps));
            all.AddRange(ContextMenuPlanner.SnapshotTimelineRow(2, true, false, false, false, true, true, false, caps));
            all.AddRange(ContextMenuPlanner.TaskCenterRow(
                TaskCenterEntryKind.Approval, TaskCenterCategory.Pending, false, false, false, false, caps));

            Assert.NotEmpty(all);
            foreach (var entry in all)
            {
                if (!entry.IsEnabled)
                {
                    Assert.False(string.IsNullOrWhiteSpace(entry.DisabledReason), $"{entry.Id} 禁用必须给原因");
                }
                else
                {
                    Assert.Null(entry.DisabledReason);
                }
                Assert.False(string.IsNullOrEmpty(entry.Id));
                Assert.Equal(1, entry.Glyph.Length);
                Assert.True(entry.Glyph[0] >= '\uE000' && entry.Glyph[0] <= '\uF8FF', $"{entry.Id} 必须是 Segoe Fluent 私有区字形");
            }
        }

        // SF Symbol → Segoe Fluent 映射抽查（复制 / 微信外发 / 保存 / 删除）。
        Assert.Equal(FluentIcons.Copy, Item(ContextMenuPlanner.UserBubble(true, true, true, true, Caps()), "user.copyText").Glyph);
        Assert.Equal(FluentIcons.Send, Item(ContextMenuPlanner.MenuBarInboxRow(true, true, true, true, true, Caps()), "menubar.inbox.sendToWeChat").Glyph);
        Assert.Equal(FluentIcons.Save, Item(ContextMenuPlanner.PdfSelection(true, true, true, true, Caps()), "pdf.saveFactNote").Glyph);
        Assert.Equal(FluentIcons.Delete, Item(ContextMenuPlanner.AttachmentChip(true, true, false, false, true, Caps()), "attachment.removeFromDraft").Glyph);
    }

    // MARK: - LegalCitation：引注格式化

    [Fact]
    public void LegalCitation_FormatsPageAnchorClauseAndKindSpecificLocation()
    {
        var contract = Cite(3, "contract", "示例合同", 4, "12.2");
        Assert.Equal("见证据3《示例合同》第4页第12.2条", LegalCitation.Format(contract, physicalPageAnchor: 4));
        Assert.Equal("见证据3《示例合同》第12.2条", LegalCitation.Format(contract));
        Assert.Equal("见证据3《示例合同》第7页第12.2条", LegalCitation.Format(contract, physicalPageAnchor: 7));

        var contractNoClause = Cite(3, "contract", "示例合同", 4);
        // 非 statute/judgment 的页码是解析分段：第 N 段。
        Assert.Equal("见证据3《示例合同》第4段", LegalCitation.Format(contractNoClause));
        Assert.Equal("见证据5《示例法典》第12页", LegalCitation.Format(Cite(5, "statute", "示例法典", 12)));
        Assert.Equal("见证据6《示例判决》第9页", LegalCitation.Format(Cite(6, "judgment", "示例判决", 9)));
        Assert.Equal("见证据5《示例法典》第12页", LegalCitation.Format(Cite(5, " STATUTE ", "示例法典", 12)));

        // 页锚 0 / 负数按无锚点降级，不伪造页码。
        Assert.Equal("见证据3《示例合同》第4段", LegalCitation.Format(contractNoClause, physicalPageAnchor: 0));
        Assert.Equal("见证据3《示例合同》第4段", LegalCitation.Format(contractNoClause, physicalPageAnchor: -1));

        // 引用自身页码 0 / 负数降级为只列编号与名称。
        Assert.Equal("见证据3《示例合同》", LegalCitation.Format(Cite(3, "contract", "示例合同", 0)));
        Assert.Equal("见证据3《示例合同》", LegalCitation.Format(Cite(3, "contract", "示例合同", -2)));
        Assert.Equal("见证据3《示例合同》", LegalCitation.Format(Cite(3, "contract", "示例合同")));

        // citeNo <= 0 时省略编号，名称空白时省略书名号。
        Assert.Equal("见证据《示例材料》", LegalCitation.Format(Cite(0, "file", "示例材料")));
        Assert.Equal("见证据1", LegalCitation.Format(Cite(1, "file", "  ")));
    }

    [Fact]
    public void LegalCitation_ClauseDeduplication_AndExplicitConflictWording()
    {
        Assert.Equal("见证据4《示例合同》第十二条", LegalCitation.Format(Cite(4, "contract", "示例合同", clause: "第十二条")));
        Assert.Equal("见证据4《示例合同》第3条", LegalCitation.Format(Cite(4, "contract", "示例合同", clause: "第3条")));
        Assert.Equal("见证据4《示例合同》第三条", LegalCitation.Format(Cite(4, "contract", "示例合同", clause: "三")));
        // 条款优先于页码（无页锚时）。
        Assert.Equal("见证据4《示例合同》第9条", LegalCitation.Format(Cite(4, "contract", "示例合同", 4, "9")));
        // 条款是纯空白时视为无条款。
        Assert.Equal("见证据4《示例合同》第4段", LegalCitation.Format(Cite(4, "contract", "示例合同", 4, "   ")));

        Assert.Equal("证据2（来源编号冲突）", LegalCitation.Format(2, "file", "示例材料", null, null, conflict: true));
        Assert.Equal("证据（来源编号冲突）", LegalCitation.Format(0, "file", "示例材料", null, null, conflict: true));
        Assert.Equal("见证据2《示例材料》", LegalCitation.Format(2, "file", "示例材料", null, null, conflict: false));
    }

    [Fact]
    public void LegalCitation_SanitizedInline_CollapsesWhitespaceDropsControlCharsAndTruncatesByScalar()
    {
        // 换行 / 全角空格 U+3000 / NBSP 都折叠成单空格。
        Assert.Equal("示例合同 第4段 说明", LegalCitation.SanitizedInline("  示例合同\n\u3000第4段\u00A0说明 "));
        // U+0000 / U+0007 / U+007F 控制字符整体剔除。
        Assert.Equal("示例 甲", LegalCitation.SanitizedInline("示\u0000例\u0007\n甲\u007F"));
        Assert.Null(LegalCitation.SanitizedInline("  \n\t\u3000 "));
        Assert.Null(LegalCitation.SanitizedInline("\u0001\u0002"));
        Assert.Null(LegalCitation.SanitizedInline(null));

        // 恰好等于上限不补省略号；超一个 scalar 才截断。
        var exactly = new string('甲', LegalCitation.MaxExcerptLength);
        Assert.Equal(exactly, LegalCitation.SanitizedInline(exactly));
        var over = new string('甲', LegalCitation.MaxExcerptLength + 1);
        var truncated = LegalCitation.SanitizedInline(over);
        Assert.Equal(new string('甲', LegalCitation.MaxExcerptLength - 1) + "…", truncated);

        // emoji（代理对）按 scalar 截断：绝不出现孤立代理项。
        var emoji = string.Concat(Enumerable.Repeat("😀", LegalCitation.MaxExcerptLength + 10));
        var cutEmoji = LegalCitation.SanitizedInline(emoji)!;
        Assert.Equal(LegalCitation.MaxExcerptLength, cutEmoji.EnumerateRunes().Count());
        Assert.EndsWith("…", cutEmoji);
        Assert.True(char.IsLowSurrogate(cutEmoji[^2]), "省略号前必须是完整的代理对");
        // 119 个完整代理对 + 省略号：说明没有任何一个 emoji 被劈开。
        Assert.Equal((LegalCitation.MaxExcerptLength - 1) * 2 + 1, cutEmoji.Length);

        Assert.Equal("a…", LegalCitation.SanitizedInline("abc", 2));
        Assert.Equal("…", LegalCitation.SanitizedInline("abc", 1));
        Assert.Equal("…", LegalCitation.SanitizedInline("abc", 0));
    }

    [Fact]
    public void LegalCitation_NameLengthAndPdfSelectionFormatting()
    {
        var longName = new string('甲', LegalCitation.MaxNameLength + 5);
        Assert.Equal(
            $"见证据1《{new string('甲', LegalCitation.MaxNameLength - 1)}…》",
            LegalCitation.Format(Cite(1, "contract", longName)));

        Assert.Equal(
            "《示例合同.pdf》第4页：示例合同第12.2条约定， 示例金额为 10%。",
            LegalCitation.FormatPdfSelection("示例合同第12.2条约定，\n  示例金额为 10%。", "示例合同.pdf", 4));
        Assert.Null(LegalCitation.FormatPdfSelection("  \n\t ", "示例合同.pdf", 4));
        // 负页 / 零页按无页码降级，但仍保留文件名。
        Assert.Equal("《示例合同.pdf》：示例摘录", LegalCitation.FormatPdfSelection("示例摘录", "示例合同.pdf", -3));
        Assert.Equal("《示例合同.pdf》：示例摘录", LegalCitation.FormatPdfSelection("示例摘录", "示例合同.pdf", 0));
        Assert.Equal("示例摘录", LegalCitation.FormatPdfSelection("示例摘录"));
        Assert.Equal("第2页：示例摘录", LegalCitation.FormatPdfSelection("示例摘录", "  ", 2));
        Assert.Null(LegalCitation.FormatPdfSelection("", "示例合同.pdf", 2));
    }

    // MARK: - Dock 隐私守卫与 Proxy Icon 路径

    [Fact]
    public void DockMenuVisibility_HidesRecentsUntilUnlocked()
    {
        var shielded = DockMenuVisibility.Resolve(isPrivacyShielded: true, isLoggedIn: true);
        Assert.False(shielded.ShowsSummary);
        Assert.Equal(0, shielded.MaxRecentItems);

        var loggedOut = DockMenuVisibility.Resolve(isPrivacyShielded: false, isLoggedIn: false);
        Assert.False(loggedOut.ShowsSummary);
        Assert.Equal(0, loggedOut.MaxRecentItems);
        Assert.False(DockMenuVisibility.Resolve(true, false).ShowsSummary);

        var unlocked = DockMenuVisibility.Resolve(isPrivacyShielded: false, isLoggedIn: true);
        Assert.True(unlocked.ShowsSummary);
        Assert.Equal(3, unlocked.MaxRecentItems);
    }

    [Fact]
    public void WindowProxyPath_BuildsSanitizedSegmentsAndKeepsOnlyLocalPaths()
    {
        var path = new WindowProxyPath("示例甲公司", "示例合同", "示例案件甲", "示例文书.pdf");
        Assert.False(path.IsEmpty);
        Assert.Equal(new[] { "示例甲公司", "示例合同", "示例案件甲", "示例文书.pdf" }, path.Segments.ToArray());
        Assert.Equal("示例甲公司 ▸ 示例合同 ▸ 示例案件甲 ▸ 示例文书.pdf", path.DisplayTitle);
        Assert.Equal(path.Segments, path.MenuLabels);
        Assert.Null(path.DocumentPath);

        // 空白段、纯分隔符段、换行都被清洗掉。
        var partial = new WindowProxyPath(null, "  ", "示例案件甲\n", "/");
        Assert.Equal(new[] { "示例案件甲" }, partial.Segments.ToArray());
        Assert.True(new WindowProxyPath().IsEmpty);
        Assert.Equal("", new WindowProxyPath().DisplayTitle);

        Assert.Equal("示例甲公司", WindowProxyPath.SanitizedSegment("示例/甲:公司\\\n"));
        Assert.Null(WindowProxyPath.SanitizedSegment("   "));
        Assert.Null(WindowProxyPath.SanitizedSegment(null));
        var capped = WindowProxyPath.SanitizedSegment(new string('甲', 80))!;
        Assert.Equal(WindowProxyPath.MaxSegmentLength, new System.Globalization.StringInfo(capped).LengthInTextElements);
        Assert.EndsWith("…", capped);

        // 只接受本地绝对路径；URL 一律丢弃（对应 macOS isFileURL 判定）。
        var withLocal = new WindowProxyPath(documentName: "示例文书.pdf", documentPath: "/tmp/示例文书.pdf");
        Assert.Equal("/tmp/示例文书.pdf", withLocal.DocumentPath);
        var withUrl = new WindowProxyPath(documentName: "示例文书.pdf", documentPath: "https://example.test/a.pdf");
        Assert.Null(withUrl.DocumentPath);
        Assert.Equal("示例文书.pdf", withUrl.DisplayTitle);
        var withRelative = new WindowProxyPath(documentName: "示例文书.pdf", documentPath: "文件夹/示例文书.pdf");
        Assert.Null(withRelative.DocumentPath);
    }
}

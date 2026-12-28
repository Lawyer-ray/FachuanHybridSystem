using System.Text.RegularExpressions;

namespace Fachuan.Core;

// 消息级「内容操作」纯模型：隐藏块剥离、取回草稿、草稿守卫、复制正文、纯文本提取。零 IO、零 UI。
//
// 语义权威是 Mac `native/apple/FachuanKit/Sources/FachuanKit/MessageActions.swift`。
// 命名说明：Windows 侧 `MessageActions` 这个类型名已被 `DisplayHelpers.cs` 占用（重生成/续写/重试谓词），
// 故本文件用 `MessageContentActions`；`MessageActions.swift` 里的动作菜单由 `ContextMenuPlanner` 承担，
// 导出翻页状态机（`ExportRangeModel`）不在本切片。`SessionExport` 复用本文件的同一份剥离与清洗口径。
//
// 硬边界：
// - `<think|thinking>` / `<tool_call|tool_result|function_call>` / `<system-reminder>` 与 ```tool 围栏块
//   **整块**删除（含内容），永不进入草稿、剪贴板或导出；
// - 出站引用/归属协议前缀（6 种，全角与半角冒号）按行删除，不留在正文；
// - 输入框已有文字或材料时，取回一律拒绝覆盖并返回可展示原因。

/// <summary>
/// 导出完整性：服务端不返回权威总数 / 取消 / 失败时只能是 <see cref="Partial"/>。
/// 对应 Mac <c>ExportCompleteness</c>；JSON 里写作 <c>partial</c> / <c>complete</c>。
/// </summary>
public enum ExportCompleteness
{
    Complete,
    Partial,
}

/// <summary>
/// 取回草稿的两份等价文本：<see cref="Markdown"/> 保留 Markdown 编辑，<see cref="PlainText"/> 作为输入框纯文本。
/// 思考过程、工具参数、工具输出与隐藏协议块永远不进入这里。
/// </summary>
public sealed class RetrievedDraft
{
    public RetrievedDraft(string markdown, string plainText)
    {
        Markdown = markdown;
        PlainText = plainText;
    }

    public string Markdown { get; }

    public string PlainText { get; }

    /// <summary>写入输入框的默认文本：纯文本，避免 Markdown 标记污染新问题。</summary>
    public string InsertionText => PlainText;
}

public enum DraftInsertPlanKind
{
    Insert,
    Blocked,
}

/// <summary>
/// 取回/编辑另发写入草稿前的守卫结果：**输入框已有文字或材料时绝不覆盖**，并带可展示的拒绝原因。
/// 对应 Mac <c>MessageActions.DraftInsertPlan</c>。
/// </summary>
public sealed class DraftInsertPlan
{
    private DraftInsertPlan(DraftInsertPlanKind kind, string text, string? reason)
    {
        Kind = kind;
        Text = text;
        Reason = reason;
    }

    public DraftInsertPlanKind Kind { get; }

    /// <summary>可写入草稿的文本；<see cref="DraftInsertPlanKind.Blocked"/> 时为空串。</summary>
    public string Text { get; }

    /// <summary>被阻止时给用户看的原因；<see cref="DraftInsertPlanKind.Insert"/> 时为 null。</summary>
    public string? Reason { get; }

    public bool IsInsert => Kind == DraftInsertPlanKind.Insert;

    public bool IsBlocked => Kind == DraftInsertPlanKind.Blocked;

    public static DraftInsertPlan Insert(string text) => new(DraftInsertPlanKind.Insert, text, null);

    public static DraftInsertPlan Blocked(string reason) => new(DraftInsertPlanKind.Blocked, "", reason);
}

public static partial class MessageContentActions
{
    /// <summary>取回文本为空时的拒绝原因（Mac 同文案）。</summary>
    public const string EmptyIncomingReason = "没有可取回到草稿的正文。";

    /// <summary>输入框已有草稿/材料时的拒绝原因（Mac 同文案）。</summary>
    public const string DraftOccupiedReason = "输入框已有草稿，未覆盖；请先处理现有草稿后再取回。";

    /// <summary>
    /// 出站协议前缀（与 <see cref="Transcript"/> 的拦截清单一致）：这些是给模型读的业务/引用标记，
    /// 不能混进草稿、剪贴板、导出正文或无障碍播报里。全角与半角冒号各一份（Mac 同清单）。
    /// </summary>
    private static readonly string[] HiddenProtocolPrefixes =
    {
        "[已引用文件：", "[已引用目录：", "[已引用选段：", "[已上传附件：", "[当前业务：", "[当前页面：",
        "[已引用文件:", "[已引用目录:", "[已引用选段:", "[已上传附件:", "[当前业务:", "[当前页面:",
    };

    // MARK: - 隐藏协议块

    /// <summary>是否含任一隐藏协议前缀（用于「新稿不得夹带引用标记」类校验）。</summary>
    public static bool ContainsProtocolMarker(string? text)
    {
        if (string.IsNullOrEmpty(text)) return false;
        foreach (var prefix in HiddenProtocolPrefixes)
        {
            if (text.Contains(prefix, StringComparison.Ordinal)) return true;
        }
        return false;
    }

    /// <summary>
    /// 去掉思考/工具标签围栏与隐藏协议前缀行，只留正文。纯函数；取回草稿、复制与导出共用。
    /// </summary>
    public static string StripHiddenBlocks(string? text)
    {
        if (string.IsNullOrEmpty(text)) return "";
        var output = text.Replace("\r\n", "\n", StringComparison.Ordinal);
        output = ThinkBlock().Replace(output, "");
        output = ToolBlock().Replace(output, "");
        output = SystemReminderBlock().Replace(output, "");
        output = ToolFence().Replace(output, "");
        var kept = new List<string>();
        foreach (var line in output.Split('\n'))
        {
            // 隐藏前缀整行删除：所有 12 种前缀（6 种 × 全/半角冒号）都不会留在正文里。
            if (ContainsProtocolMarker(line.Trim())) continue;
            kept.Add(line);
        }
        output = BlankRun().Replace(string.Join("\n", kept), "\n\n");
        return output.Trim();
    }

    // MARK: - 正文 / 纯文本

    /// <summary>Markdown → 纯文本（复用 <see cref="MarkdownInline.ToPlainText"/>，与搜索/复制纯文本同口径）。</summary>
    public static string PlainText(string? markdown) =>
        string.IsNullOrEmpty(markdown) ? "" : MarkdownInline.ToPlainText(markdown).Trim();

    /// <summary>
    /// 单条消息的可复制正文：隐藏协议块已剥离。<paramref name="markdown"/> 为 false 时再转纯文本。
    /// 来源附录由 <see cref="SessionExporter.MessageCopyText"/> 追加，本方法不重复渲染。
    /// </summary>
    public static string CopyText(CopilotMessage message, bool markdown = true)
    {
        var body = StripHiddenBlocks(message.Content);
        if (body.Length == 0) return "";
        return markdown ? body : PlainText(body);
    }

    // MARK: - 取回到草稿

    /// <summary>
    /// 从助手回答取回草稿文本：只认助手行，隐藏块与协议前缀先剥离，正文为空返回 null。
    /// </summary>
    public static RetrievedDraft? RetrieveDraft(CopilotMessage message)
    {
        if (message.Role != MessageRole.Assistant) return null;
        var body = StripHiddenBlocks(message.Content);
        if (body.Length == 0) return null;
        var plain = PlainText(body);
        if (plain.Length == 0) return null;
        return new RetrievedDraft(body, plain);
    }

    /// <summary>
    /// 取回/编辑另发写入草稿前的守卫：**已有文字或材料时绝不覆盖**。
    /// <paramref name="incomingText"/> 会去首尾空白，空白时拒绝（不写空草稿）。
    /// </summary>
    public static DraftInsertPlan PlanInsertToDraft(
        string? existingText,
        bool existingHasMaterials,
        string? incomingText)
    {
        var incoming = (incomingText ?? "").Trim();
        if (incoming.Length == 0) return DraftInsertPlan.Blocked(EmptyIncomingReason);
        var existing = (existingText ?? "").Trim();
        if (existing.Length > 0 || existingHasMaterials) return DraftInsertPlan.Blocked(DraftOccupiedReason);
        return DraftInsertPlan.Insert(incoming);
    }

    // MARK: - 隐藏块正则（与 Mac `hiddenBlockRegexes` 同序同义）

    [GeneratedRegex(@"(?is)<think(?:ing)?\b[^>]*>.*?</think(?:ing)?>")]
    private static partial Regex ThinkBlock();

    [GeneratedRegex(@"(?is)<(?:tool_call|tool_calls|tool_result|function_call|function_calls)\b[^>]*>.*?</(?:tool_call|tool_calls|tool_result|function_call|function_calls)>")]
    private static partial Regex ToolBlock();

    [GeneratedRegex(@"(?is)<system-reminder\b[^>]*>.*?</system-reminder>")]
    private static partial Regex SystemReminderBlock();

    [GeneratedRegex(@"(?ms)^```(?:tool|tool_call|tool_result|thinking)[^\n]*\n.*?^```[^\n]*$")]
    private static partial Regex ToolFence();

    [GeneratedRegex(@"\n{3,}")]
    private static partial Regex BlankRun();
}

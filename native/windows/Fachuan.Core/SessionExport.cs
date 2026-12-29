using System.Globalization;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;

namespace Fachuan.Core;

// 会话导出（转录 → Markdown / 纯文本 / JSON）。**不做文件 IO**：只返回文本 + 净化过的文件名，写盘由壳层负责。
//
// 语义权威是 Mac `native/apple/FachuanKit/Sources/FachuanKit/SessionExport.swift`
//（其 Markdown / 纯文本渲染对齐 Web `frontend/src/features/copilot/domain/export.ts`）。
//
// 导出范围与隐私口径：
// - 服务端历史接口不返回总数，无法确认完整时一律标注 partial（文件头 + preflight 双重说明）；
// - 默认不含思考过程、原始工具参数、凭据与文件地址；
// - 扩展导出（IncludeThinking / IncludeTools）在 preflight 与文件头明确提示敏感性；
// - 隐藏协议块、隐藏协议前缀行与界面按钮名不进入 Markdown / 纯文本 / JSON；
// - JSON 顶层文档字段稳定（version 2.0），只含白名单元数据；`attachment_id` / `chunk_id` /
//   `keywords` / `subpath` 等内部定位符一律不出现。

/// <summary>导出选项。默认值即 Mac 的 <c>SessionExportOptions.init()</c>：partial、不含思考与工具、含来源。</summary>
public sealed class SessionExportOptions
{
    /// <summary>是否把 <see cref="CopilotMessage.Thinking"/> 写进导出（默认否：卷宗只要结论）。</summary>
    public bool IncludeThinking { get; init; }

    /// <summary>是否把工具调用行写进导出（默认否：工具结果对卷宗是噪音）。</summary>
    public bool IncludeTools { get; init; }

    /// <summary>文档标题（默认「法穿问答」；进文件名前会被净化）。</summary>
    public string Title { get; init; } = SessionExporter.DefaultTitle;

    /// <summary>导出完整性；默认 <see cref="ExportCompleteness.Partial"/>（客户端无法确认历史完整）。</summary>
    public ExportCompleteness Completeness { get; init; } = ExportCompleteness.Partial;

    /// <summary>导出范围声明；null 时按 <see cref="Completeness"/> 与消息条数自动生成。</summary>
    public string? RangeNotice { get; init; }

    /// <summary>是否把来源列表写进 Markdown / 纯文本正文与单条复制（默认包含）。</summary>
    public bool IncludeCitations { get; init; } = true;

    /// <summary>含思考过程或工具调用记录时为 true：落盘前必须再次向用户确认。</summary>
    public bool IncludesSensitiveData => IncludeThinking || IncludeTools;
}

/// <summary>导出前说明：范围（已加载 N 条 / 无法确认完整）与扩展导出的敏感性提示。</summary>
public sealed class ExportPreflight
{
    public int LoadedCount { get; init; }

    public ExportCompleteness Completeness { get; init; }

    public string RangeNotice { get; init; } = "";

    public string? SensitivityNotice { get; init; }

    public bool IncludesSensitiveData { get; init; }
}

public enum SessionExportFormat
{
    Markdown,
    PlainText,
    Json,
}

/// <summary>JSON 导出模式：<see cref="Simple"/> 只含 role/content（喂给外部工具）；<see cref="Full"/> 带白名单元数据与来源。</summary>
public enum SessionJsonMode
{
    Simple,
    Full,
}

/// <summary>JSON 导出的来源白名单：<c>ref_id</c>/<c>chunk_id</c>/<c>keywords</c> 等内部字段一律不出现。</summary>
public sealed class SessionExportCitation
{
    [JsonPropertyName("cite_no")] public int CiteNo { get; set; }
    [JsonPropertyName("kind")] public string Kind { get; set; } = "";
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("page")] public int? Page { get; set; }
    [JsonPropertyName("clause")] public string? Clause { get; set; }
    [JsonPropertyName("text")] public string? Text { get; set; }
    [JsonPropertyName("conflict")] public bool? Conflict { get; set; }
}

/// <summary>JSON 导出的消息白名单：<c>tool_args</c>/<c>attachment_names</c> 等内部字段不序列化。</summary>
public sealed class SessionExportMessage
{
    [JsonPropertyName("role")] public string Role { get; set; } = "";
    [JsonPropertyName("content")] public string Content { get; set; } = "";
    [JsonPropertyName("created_at")] public string? CreatedAt { get; set; }
    [JsonPropertyName("model")] public string? Model { get; set; }
    [JsonPropertyName("agent_kind")] public string? AgentKind { get; set; }
    [JsonPropertyName("truncated")] public bool? Truncated { get; set; }
    [JsonPropertyName("finish_reason")] public string? FinishReason { get; set; }
    [JsonPropertyName("citations")] public List<SessionExportCitation>? Citations { get; set; }
    [JsonPropertyName("thinking")] public string? Thinking { get; set; }
    [JsonPropertyName("tool_name")] public string? ToolName { get; set; }
    [JsonPropertyName("tool_output")] public string? ToolOutput { get; set; }
}

/// <summary>顶层导出文档：<c>version</c> + <c>exported_at</c> 便于只读归档与将来演进。</summary>
public sealed class SessionExportDocument
{
    [JsonPropertyName("version")] public string Version { get; set; } = "";
    [JsonPropertyName("exported_at")] public string ExportedAt { get; set; } = "";
    [JsonPropertyName("title")] public string Title { get; set; } = "";
    [JsonPropertyName("source")] public string Source { get; set; } = "";
    [JsonPropertyName("completeness")] public string Completeness { get; set; } = "";
    [JsonPropertyName("range_notice")] public string RangeNotice { get; set; } = "";
    [JsonPropertyName("sensitivity_notice")] public string? SensitivityNotice { get; set; }
    [JsonPropertyName("messages")] public List<SessionExportMessage> Messages { get; set; } = new();
}

/// <summary>
/// 「复制整段答复」载荷：文本与预检同源（同一渲染 + 脱敏 + 范围/敏感说明），供剪贴板入口复用。
/// </summary>
public sealed class SessionClipboardPayload
{
    public string Text { get; init; } = "";

    public ExportPreflight Preflight { get; init; } = new();

    /// <summary>含思考过程/工具调用记录时，写入剪贴板前必须再次向用户确认。</summary>
    public bool RequiresSensitiveConfirmation => Preflight.IncludesSensitiveData;
}

public static partial class SessionExporter
{
    /// <summary>默认导出标题（Mac/Web 同值）。</summary>
    public const string DefaultTitle = "法穿问答";

    /// <summary>JSON 文档版本；字段语义变更时才递增。</summary>
    public const string DocumentVersion = "2.0";

    /// <summary>导出源标识（与 Mac 的 <c>apple-macos</c> 对位）。</summary>
    public const string ExportSource = "windows-native";

    /// <summary>文件名主干的最大字素数（超长按 text element 截断，不会劈开 emoji）。</summary>
    public const int MaxFileStemElements = 60;

    private const string RedactedPlaceholder = "[已脱敏]";

    private static readonly string[] CitationKinds = { "case", "contract", "statute", "judgment", "file" };

    // 导出 JSON 选项：snake_case 字段名由 [JsonPropertyName] 显式给出（FachuanJson.Options 无命名策略），
    // 空字段省略与 Mac 的 Codable（nil 不编码）一致；UnsafeRelaxedJsonEscaping 让 CJK 保持可读
    //（产物是磁盘上的 JSON 文件，从不进 HTML）。
    private static readonly JsonSerializerOptions ExportJsonOptions = new()
    {
        WriteIndented = true,
        Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
    };

    // MARK: - 文本导出

    public static string ToMarkdown(IReadOnlyList<CopilotMessage> messages, SessionExportOptions? options = null) =>
        Render(messages, options ?? new SessionExportOptions(), markdown: true);

    public static string ToPlainText(IReadOnlyList<CopilotMessage> messages, SessionExportOptions? options = null) =>
        Render(messages, options ?? new SessionExportOptions(), markdown: false);

    /// <summary>
    /// 复制整段答复：复用 <see cref="ToMarkdown"/> / <see cref="ToPlainText"/> 的可见性规则与
    /// <see cref="Preflight"/> 的敏感性提示，不另写渲染器。
    /// </summary>
    public static SessionClipboardPayload ClipboardPayload(
        IReadOnlyList<CopilotMessage> messages,
        bool markdown = true,
        SessionExportOptions? options = null)
    {
        var opts = options ?? new SessionExportOptions();
        return new SessionClipboardPayload
        {
            Text = markdown ? ToMarkdown(messages, opts) : ToPlainText(messages, opts),
            Preflight = Preflight(messages, opts),
        };
    }

    /// <summary>
    /// 单条消息复制正文：与导出共用同一来源列表（无来源时输出与纯正文一致）。
    /// </summary>
    public static string MessageCopyText(CopilotMessage message, bool markdown = true)
    {
        var body = MessageContentActions.CopyText(message, markdown);
        var appendix = CitationAppendix(message, markdown);
        if (appendix is null) return body;
        return body.Length == 0 ? appendix : body + "\n\n" + appendix;
    }

    /// <summary>
    /// 来源列表：与界面底部 <c>K1</c> 来源 chip 同一编号体系；同号不同内容标「来源冲突」；
    /// 不输出节选原文，避免把未在回答里出现的段落带出。
    /// </summary>
    public static string? CitationAppendix(CopilotMessage message, bool markdown = true)
    {
        if (message.Role != MessageRole.Assistant) return null;
        var items = NormalizeCitations(message.Citations);
        if (items.Count == 0) return null;
        var lines = new List<string>();
        foreach (var item in items)
        {
            if (item.Conflict)
            {
                lines.Add($"[K{item.CiteNo}] 来源冲突");
                continue;
            }
            var kind = CitationView.KindLabel(item.Kind);
            var location = CitationView.LocationNote(item.Page, item.Clause, item.Kind);
            lines.Add($"[K{item.CiteNo}] {kind} · {SanitizeText(item.Name)} · {location}");
        }
        if (markdown)
        {
            var bullets = new List<string> { "**来源：**" };
            bullets.AddRange(lines.Select(l => $"- {l}"));
            return string.Join("\n", bullets);
        }
        var plain = new List<string> { "来源：" };
        plain.AddRange(lines);
        return string.Join("\n", plain);
    }

    // MARK: - JSON 导出

    /// <summary>
    /// JSON 结构化导出（只读归档）：<see cref="SessionJsonMode.Simple"/> 仅 role/content，
    /// <see cref="SessionJsonMode.Full"/> 带白名单元数据与来源。
    /// </summary>
    public static string ToJson(
        IReadOnlyList<CopilotMessage> messages,
        SessionJsonMode mode = SessionJsonMode.Full,
        SessionExportOptions? options = null,
        DateTimeOffset? now = null)
    {
        var opts = options ?? new SessionExportOptions();
        var full = mode == SessionJsonMode.Full;
        var exported = new List<SessionExportMessage>();
        foreach (var message in messages)
        {
            switch (message.Role)
            {
                case MessageRole.User:
                    exported.Add(new SessionExportMessage
                    {
                        Role = "user",
                        Content = SanitizeText(message.Content),
                        CreatedAt = full ? IsoDate(message.CreatedAt) : null,
                    });
                    break;

                case MessageRole.Tool:
                    if (!opts.IncludeTools) continue;
                    var toolOutput = SanitizeText(message.Content, toolOutput: true);
                    exported.Add(new SessionExportMessage
                    {
                        Role = "tool",
                        Content = full ? "" : toolOutput,
                        CreatedAt = full ? IsoDate(message.CreatedAt) : null,
                        ToolName = full ? SanitizeText(message.ToolName ?? "工具调用") : null,
                        ToolOutput = full ? Clip(toolOutput, 200) : null,
                    });
                    break;

                case MessageRole.Assistant:
                    var row = new SessionExportMessage
                    {
                        Role = "assistant",
                        Content = SanitizeText(message.Content),
                        CreatedAt = full ? IsoDate(message.CreatedAt) : null,
                        Model = full ? OptionalSanitized(message.Model) : null,
                        AgentKind = full ? OptionalSanitized(message.AgentKind) : null,
                        Truncated = full && message.Truncated ? true : null,
                        FinishReason = full ? OptionalSanitized(message.FinishReason) : null,
                    };
                    if (full && opts.IncludeCitations)
                    {
                        var items = NormalizeCitations(message.Citations);
                        if (items.Count > 0) row.Citations = items.Select(ToExportCitation).ToList();
                    }
                    if (full && opts.IncludeThinking)
                    {
                        var thinking = SanitizeText(message.Thinking);
                        if (thinking.Length > 0) row.Thinking = thinking;
                    }
                    exported.Add(row);
                    break;
            }
        }

        var document = new SessionExportDocument
        {
            Version = DocumentVersion,
            ExportedAt = IsoTimestamp(now ?? DateTimeOffset.Now),
            Title = TitleOf(opts),
            Source = ExportSource,
            Completeness = CompletenessText(opts.Completeness),
            RangeNotice = opts.RangeNotice ?? RangeNotice(messages.Count, opts.Completeness),
            SensitivityNotice = SensitivityNotice(opts.IncludeThinking, opts.IncludeTools),
            Messages = exported,
        };
        return JsonSerializer.Serialize(document, ExportJsonOptions) + "\n";
    }

    // MARK: - 预检 / 范围说明

    /// <summary>导出前说明：范围（已加载 N 条 / partial）与扩展导出敏感性。</summary>
    public static ExportPreflight Preflight(IReadOnlyList<CopilotMessage> messages, SessionExportOptions? options = null)
    {
        var opts = options ?? new SessionExportOptions();
        return new ExportPreflight
        {
            LoadedCount = messages.Count,
            Completeness = opts.Completeness,
            RangeNotice = opts.RangeNotice ?? RangeNotice(messages.Count, opts.Completeness),
            SensitivityNotice = SensitivityNotice(opts.IncludeThinking, opts.IncludeTools),
            IncludesSensitiveData = opts.IncludesSensitiveData,
        };
    }

    public static string RangeNotice(int loadedCount, ExportCompleteness completeness) => completeness == ExportCompleteness.Complete
        ? $"导出范围：当前已加载的 {loadedCount} 条消息（已确认完整）。"
        : $"导出范围：当前已加载的 {loadedCount} 条消息；更早历史未加载或无法确认完整，已标注为部分记录（partial）。";

    public static string? SensitivityNotice(bool includeThinking, bool includeTools)
    {
        var parts = new List<string>();
        if (includeThinking) parts.Add("思考过程");
        if (includeTools) parts.Add("工具调用记录");
        if (parts.Count == 0) return null;
        return $"敏感导出：包含{string.Join("与", parts)}，可能含有模型内部推理、工具入参与材料摘录；仅供内部复核，请勿外传。";
    }

    /// <summary>枚举 → JSON 里的 <c>complete</c> / <c>partial</c> 字面量。</summary>
    public static string CompletenessText(ExportCompleteness completeness) =>
        completeness == ExportCompleteness.Complete ? "complete" : "partial";

    // MARK: - 文件名

    /// <summary>导出格式 → 扩展名（<c>md</c> / <c>txt</c> / <c>json</c>）。</summary>
    public static string FileExtension(SessionExportFormat format) => format switch
    {
        SessionExportFormat.PlainText => "txt",
        SessionExportFormat.Json => "json",
        _ => "md",
    };

    /// <summary>
    /// <c>法穿问答-2026-11-20-0930.md</c>（标题按 <see cref="FileStem"/> 净化，格式决定扩展名）。
    /// 只返回文件名，不含目录：路径拼接与写盘由壳层负责。
    /// </summary>
    public static string Filename(
        string? title,
        SessionExportFormat format = SessionExportFormat.Markdown,
        DateTimeOffset? now = null)
    {
        var stamp = (now ?? DateTimeOffset.Now).ToString("yyyy-MM-dd-HHmm", CultureInfo.InvariantCulture);
        return $"{FileStem(title)}-{stamp}.{FileExtension(format)}";
    }

    /// <summary>
    /// 标题 → 文件名主干：只保留字母/数字/汉字与 <c>-</c>/<c>_</c>；其余一切字符（路径分隔符、<c>.</c>、<c>:</c>、
    /// <c>* ? " &lt; &gt; |</c>、控制字符、emoji…）归一成单个 <c>-</c>，首尾 <c>-</c> 去掉 —— 因此 <c>..</c>、
    /// <c>../</c>、<c>C:\…</c> 都无法成型，也不可能出现盘符、UNC 前缀或尾随点；
    /// 超长按 text element 截断，空标题回落默认标题。
    /// </summary>
    public static string FileStem(string? title)
    {
        var source = SanitizeText(title);
        var builder = new StringBuilder(source.Length);
        var lastDash = false;
        foreach (var ch in source)
        {
            if (char.IsLetterOrDigit(ch) || ch == '_' || ch == '-')
            {
                builder.Append(ch);
                lastDash = ch == '-';
                continue;
            }
            if (builder.Length > 0 && !lastDash)
            {
                builder.Append('-');
                lastDash = true;
            }
        }
        var stem = builder.ToString().Trim('-');
        stem = DisplayText.TruncateByTextElements(stem, MaxFileStemElements).Trim('-');
        return stem.Length == 0 ? DefaultTitle : stem;
    }

    // MARK: - 文本清洗

    /// <summary>
    /// 导出文本统一清洗：去隐藏协议块 → 号码/凭据脱敏（<see cref="ToolRedaction.RedactText"/>）→
    /// 凭据赋值补漏 → 内部定位符与文件地址脱敏。
    /// <paramref name="toolOutput"/> 为 true 时额外抹掉工具输出里的 URL（可能指向内网文件下载地址）。
    /// </summary>
    public static string SanitizeText(string? text, bool toolOutput = false)
    {
        if (string.IsNullOrEmpty(text)) return "";
        var output = MessageContentActions.StripHiddenBlocks(text);
        output = ToolRedaction.RedactText(output);
        output = CredentialRx().Replace(output, "$1" + RedactedPlaceholder);
        output = AttachmentIdRx().Replace(output, "attachment_id=[已省略]");
        output = SubpathRx().Replace(output, "subpath=[已省略]");
        output = FileUrlRx().Replace(output, "[文件地址已省略]");
        output = UnixPathRx().Replace(output, "[文件地址已省略]");
        output = WindowsPathRx().Replace(output, "[文件地址已省略]");
        if (toolOutput) output = ToolUrlRx().Replace(output, "[链接已省略]");
        // 已脱敏占位符再次被后续规则命中会把 `]` 叠成 `]]` 或留下相邻占位符；统一收回单个占位符。
        output = output.Replace(RedactedPlaceholder + "]", RedactedPlaceholder, StringComparison.Ordinal);
        output = output.Replace(RedactedPlaceholder + " " + RedactedPlaceholder, RedactedPlaceholder, StringComparison.Ordinal);
        return output;
    }

    /// <summary>
    /// 单行化并截到 <paramref name="max"/> 个 text element，超出补 <c>…</c>。
    /// 按字素截断，不会劈开代理对（emoji）或汉字组合序列。
    /// </summary>
    public static string Clip(string? text, int max)
    {
        var normalized = WhitespaceRun().Replace(text ?? "", " ").Trim();
        if (max < 0) return normalized;
        if (new StringInfo(normalized).LengthInTextElements <= max) return normalized;
        return DisplayText.TruncateByTextElements(normalized, max) + "…";
    }

    // MARK: - 渲染

    private static string Render(IReadOnlyList<CopilotMessage> messages, SessionExportOptions options, bool markdown)
    {
        var lines = new List<string> { markdown ? $"# {TitleOf(options)}" : TitleOf(options), "" };
        var notice = options.RangeNotice ?? RangeNotice(messages.Count, options.Completeness);
        lines.Add(markdown ? $"> {notice}" : notice);
        lines.Add("");
        if (SensitivityNotice(options.IncludeThinking, options.IncludeTools) is { } warning)
        {
            lines.Add(markdown ? $"> ⚠️ {warning}" : $"⚠️ {warning}");
            lines.Add("");
        }

        foreach (var message in messages)
        {
            switch (message.Role)
            {
                case MessageRole.User:
                    lines.Add(markdown ? "## 我：" : "我：");
                    lines.Add("");
                    if (ReferenceLine(message) is { } reference)
                    {
                        lines.Add(markdown ? $"> 引用：{reference}" : $"引用：{reference}");
                        lines.Add("");
                    }
                    var question = SanitizeText(message.Content);
                    if (question.Length > 0)
                    {
                        lines.Add(question);
                        lines.Add("");
                    }
                    break;

                case MessageRole.Tool:
                    if (!options.IncludeTools) break;
                    lines.Add(ToolLine(message));
                    lines.Add("");
                    break;

                case MessageRole.Assistant:
                    lines.Add(markdown ? $"### {AnswerHeading(message)}" : AnswerHeading(message));
                    lines.Add("");
                    var thinking = SanitizeText(message.Thinking);
                    if (options.IncludeThinking && thinking.Length > 0)
                    {
                        if (markdown)
                        {
                            var parts = thinking.Split('\n');
                            for (var i = 0; i < parts.Length; i++)
                            {
                                lines.Add($"> {(i == 0 ? "思考：" : "")}{parts[i]}");
                            }
                        }
                        else
                        {
                            lines.Add($"思考：{thinking}");
                        }
                        lines.Add("");
                    }
                    var body = SanitizeText(message.Content);
                    if (body.Length > 0)
                    {
                        lines.Add(body);
                        lines.Add("");
                    }
                    if (options.IncludeCitations && CitationAppendix(message, markdown) is { } appendix)
                    {
                        lines.Add(appendix);
                        lines.Add("");
                    }
                    if (message.Truncated)
                    {
                        lines.Add(markdown ? "> （本条被中断，内容可能不完整）" : "（本条被中断，内容可能不完整）");
                        lines.Add("");
                    }
                    break;
            }
        }
        return string.Join("\n", lines).Trim() + "\n";
    }

    /// <summary>
    /// 引用 chip 压成一行可读文本；只留业务名/文件名，不带 <c>subpath</c>、<c>attachment_id</c> 等文件地址。
    /// </summary>
    private static string? ReferenceLine(CopilotMessage message)
    {
        var parts = new List<string>();
        if (message.BizHint is { } biz)
        {
            parts.Add($"{(biz.Kind == "case" ? "本案" : "本委托")}“{SanitizeText(biz.Title)}” #{biz.RefId}");
        }
        var page = (message.PageHint ?? "").Trim();
        if (page.Length > 0) parts.Add($"页面：{SanitizeText(page)}");
        foreach (var item in message.Refs)
        {
            parts.Add($"{(item.IsFolder ? "目录" : "文件")}：{SanitizeText(item.Name)}");
        }
        if (message.Quote is { } quote)
        {
            parts.Add($"选段：{SanitizeText(quote.Name)}「{Clip(quote.Text, 40)}」");
        }
        return parts.Count == 0 ? null : string.Join("；", parts);
    }

    /// <summary>助手栏头：<c>pi · kimi-2.6</c>（旧数据无 agent 时按 pi）。</summary>
    private static string AnswerHeading(CopilotMessage message)
    {
        var kind = string.IsNullOrEmpty(message.AgentKind) ? TurnOutline.DefaultAgentKind : message.AgentKind!;
        var agent = SanitizeText(kind);
        var model = SanitizeText((message.Model ?? "").Trim());
        return model.Length == 0 ? agent : $"{agent} · {model}";
    }

    /// <summary>工具行：<c>- 🔧 工具名：结果首行</c>。</summary>
    private static string ToolLine(CopilotMessage message)
    {
        var name = SanitizeText(message.ToolName ?? "工具调用");
        var first = SanitizeText(FirstLine(message.Content), toolOutput: true);
        return $"- 🔧 {name}：{(first.Length == 0 ? "（无输出）" : Clip(first, 80))}";
    }

    private static string FirstLine(string? text)
    {
        if (string.IsNullOrEmpty(text)) return "";
        var idx = text.IndexOf('\n');
        return idx < 0 ? text : text[..idx];
    }

    private static string TitleOf(SessionExportOptions options)
    {
        var title = SanitizeText(options.Title).Trim();
        return title.Length == 0 ? DefaultTitle : title;
    }

    // MARK: - 来源归一

    private sealed record CitationRow(
        int CiteNo,
        string Kind,
        string Name,
        int? Page,
        string? Clause,
        string? Text,
        bool Conflict);

    /// <summary>
    /// 只保留 <c>cite_no &gt; 0</c>；同号同内容去重（位置留在首次出现处），同号不同内容输出「来源冲突」
    /// 占位且不任取一条（Mac <c>EvidenceModel.normalizeCitations</c> 口径）。
    /// </summary>
    private static List<CitationRow> NormalizeCitations(IReadOnlyList<Citation>? raw)
    {
        var order = new List<int>();
        var groups = new Dictionary<int, List<CitationRow>>();
        foreach (var citation in raw ?? Array.Empty<Citation>())
        {
            if (citation.CiteNo <= 0) continue;
            var row = NormalizeCitation(citation);
            if (!groups.TryGetValue(citation.CiteNo, out var group))
            {
                group = new List<CitationRow>();
                groups[citation.CiteNo] = group;
                order.Add(citation.CiteNo);
            }
            group.Add(row);
        }
        var result = new List<CitationRow>();
        foreach (var citeNo in order)
        {
            var group = groups[citeNo];
            var first = group[0];
            result.Add(!first.Conflict && group.All(row => row == first)
                ? first
                : new CitationRow(citeNo, "file", "", null, null, null, true));
        }
        return result;
    }

    private static CitationRow NormalizeCitation(Citation citation)
    {
        var rawKind = (citation.Kind ?? "").Trim().ToLowerInvariant();
        var kind = CitationKinds.Contains(rawKind) ? rawKind : "file";
        return new CitationRow(
            citation.CiteNo,
            kind,
            (citation.Name ?? "").Trim(),
            citation.Page is > 0 ? citation.Page : null,
            string.IsNullOrWhiteSpace(citation.Clause) ? null : citation.Clause!.Trim(),
            string.IsNullOrWhiteSpace(citation.Text) ? null : citation.Text!.Trim(),
            false);
    }

    private static SessionExportCitation ToExportCitation(CitationRow row)
    {
        if (row.Conflict)
        {
            return new SessionExportCitation
            {
                CiteNo = row.CiteNo,
                Kind = "file",
                Name = "来源冲突",
                Conflict = true,
            };
        }
        var excerpt = row.Text ?? "";
        return new SessionExportCitation
        {
            CiteNo = row.CiteNo,
            Kind = SanitizeText(row.Kind),
            // 与 CitationView.DisplayName 同规则：无名字回落类别标签。
            Name = SanitizeText(row.Name.Length == 0 ? CitationView.KindLabel(row.Kind) : row.Name),
            Page = row.Page,
            Clause = row.Clause is null ? null : SanitizeText(row.Clause),
            Text = excerpt.Length == 0 ? null : Clip(SanitizeText(excerpt), 120),
        };
    }

    // MARK: - 时间 / 可选字段

    private static string IsoTimestamp(DateTimeOffset value) =>
        value.ToUniversalTime().ToString("yyyy'-'MM'-'dd'T'HH':'mm':'ss'Z'", CultureInfo.InvariantCulture);

    private static string? IsoDate(DateTime? value)
    {
        if (value is not { } date) return null;
        var utc = date.Kind == DateTimeKind.Utc ? date : date.ToUniversalTime();
        return utc.ToString("yyyy'-'MM'-'dd'T'HH':'mm':'ss'Z'", CultureInfo.InvariantCulture);
    }

    private static string? OptionalSanitized(string? value)
    {
        if (value is null) return null;
        var cleaned = SanitizeText(value).Trim();
        return cleaned.Length == 0 ? null : cleaned;
    }

    // MARK: - 清洗正则（与 Mac `SessionExporter` 同序同义）

    [GeneratedRegex("""(?i)("?(?:password|passwd|pwd|secret|token|api[_-]?key|authorization|cookie)"?\s*[:=]\s*"?(?!\[已脱敏\]))[^"\s,;\]\}]+""")]
    private static partial Regex CredentialRx();

    [GeneratedRegex(@"\battachment_id=[A-Za-z0-9_-]+")]
    private static partial Regex AttachmentIdRx();

    [GeneratedRegex(@"\bsubpath=""[^""]*""")]
    private static partial Regex SubpathRx();

    [GeneratedRegex("""(?i)\bfile://[^\s，。；)）\]"']+""")]
    private static partial Regex FileUrlRx();

    [GeneratedRegex("""(?<![\w:])/(?:Users|home|private|tmp|var|Volumes|mnt|data)/[^\s，。；)）\]"']+""")]
    private static partial Regex UnixPathRx();

    [GeneratedRegex("""\b[A-Za-z]:\\[^\s，。；)）\]"']+""")]
    private static partial Regex WindowsPathRx();

    [GeneratedRegex("""(?i)https?://[^\s，。；)）\]"']+""")]
    private static partial Regex ToolUrlRx();

    [GeneratedRegex(@"\s+")]
    private static partial Regex WhitespaceRun();
}

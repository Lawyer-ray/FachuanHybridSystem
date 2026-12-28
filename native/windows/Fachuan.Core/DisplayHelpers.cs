using System.Globalization;

namespace Fachuan.Core;

/// <summary>Shared display strings for session rows (title fallbacks, scope badges, option ids).</summary>
public static class SessionText
{
    public const string Untitled = "未命名会话";

    public static string DisplayTitle(string? title) => string.IsNullOrEmpty(title) ? Untitled : title;

    public static string ScopeBadge(string? origin, string? scopeName)
    {
        if (string.IsNullOrEmpty(scopeName)) return "";
        var prefix = origin switch
        {
            "case" => "案件",
            "contract" => "合同",
            _ => "",
        };
        return string.IsNullOrEmpty(prefix) ? scopeName : $"{prefix} · {scopeName}";
    }

    /// <summary>Parses "case:123" / "contract:42" / "123" into the numeric id (whitespace tolerated).</summary>
    public static bool TryParseOptionId(string? rawId, out long id)
    {
        id = 0;
        if (string.IsNullOrWhiteSpace(rawId)) return false;
        var s = rawId.Trim();
        var colon = s.IndexOf(':');
        if (colon >= 0) s = s[(colon + 1)..].Trim();
        return long.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out id);
    }
}

/// <summary>Short text helpers used by window chrome, composer and question dialogs.</summary>
public static class DisplayText
{
    public static string TrimTrailingSlash(string value) => value.TrimEnd('/');

    /// <summary>Avatar initial: first text element uppercased, or "律" when empty (never splits surrogate pairs).</summary>
    public static string Initial(string? name)
    {
        var t = (name ?? "").Trim();
        if (t.Length == 0) return "律";
        var si = new StringInfo(t);
        var first = si.LengthInTextElements > 0 ? si.SubstringByTextElements(0, 1) : t[..1];
        return first.ToUpperInvariant();
    }

    /// <summary>
    /// Truncates to at most <paramref name="maxChars"/> UTF-16 code units without ever splitting a
    /// surrogate pair or a grapheme cluster (combining sequence / emoji ZWJ). This is the fixed-WCHAR-
    /// buffer-safe variant for Win32 tooltips (NOTIFYICONDATAW.szTip = 128 WCHAR,
    /// THUMBBUTTON.szTip = 260 WCHAR): the result never exceeds the buffer limit, and a boundary
    /// that would cut through an emoji drops that whole grapheme instead of producing a lone
    /// surrogate (audit R1 T9). Null/empty/limit&lt;=0 returns "".
    /// </summary>
    public static string TruncateSafe(string? text, int maxChars)
    {
        if (string.IsNullOrEmpty(text) || maxChars <= 0) return "";
        if (text.Length <= maxChars) return text;
        // ParseCombiningCharacters gives the start index of every text element; the end of element
        // i is the start of element i+1 (or the string length). Keep elements while the cumulative
        // UTF-16 length stays within maxChars.
        var starts = StringInfo.ParseCombiningCharacters(text);
        var keep = 0;
        for (var i = 0; i < starts.Length; i++)
        {
            var end = i + 1 < starts.Length ? starts[i + 1] : text.Length;
            if (end > maxChars) break;
            keep = end;
        }
        return keep == 0 ? "" : text[..keep];
    }

    /// <summary>
    /// Truncates to at most <paramref name="maxElements"/> text elements (graphemes), keeping every
    /// kept element whole. Unlike <see cref="TruncateSafe"/> the UTF-16 length may be up to 2x the
    /// element count (an emoji is 2 units, a ZWJ family many more); use this for UI text where the
    /// user counts visible characters, e.g. tool-arg JSON previews.
    /// </summary>
    public static string TruncateByTextElements(string? text, int maxElements)
    {
        if (string.IsNullOrEmpty(text) || maxElements <= 0) return "";
        var starts = StringInfo.ParseCombiningCharacters(text);
        if (starts.Length <= maxElements) return text;
        var end = maxElements < starts.Length ? starts[maxElements] : text.Length;
        return text[..end];
    }

    /// <summary>Title bar subtitle: trims, keeps <= maxChars, otherwise truncates by text elements + ellipsis.</summary>
    public static string TitleBarSubtitle(string? title, int maxChars = 24)
    {
        var t = (title ?? "").Trim();
        var si = new StringInfo(t);
        // Compare text elements (graphemes/surrogate pairs), not UTF-16 code units: 13 emoji are
        // 26 chars but only 13 elements and must not get an ellipsis at maxChars=24.
        if (si.LengthInTextElements <= maxChars) return t;
        var count = Math.Min(Math.Max(0, maxChars - 1), si.LengthInTextElements);
        return si.SubstringByTextElements(0, count) + "…";
    }
}

/// <summary>Human-readable attachment sizes (invariant decimal point so tests and logs are stable).</summary>
public static class FileSize
{
    public static string Format(long bytes, CultureInfo? culture = null)
    {
        var c = culture ?? CultureInfo.InvariantCulture;
        return bytes < 1024
            ? bytes.ToString(c) + " B"
            : bytes < 1024 * 1024
                ? (bytes / 1024.0).ToString("0.0", c) + " KB"
                : (bytes / (1024.0 * 1024.0)).ToString("0.0", c) + " MB";
    }
}

/// <summary>Thinking-level labels shown in the model dropdown.</summary>
public static class ThinkingText
{
    public static string Label(string? level) => (level ?? "") switch
    {
        "" => "默认",
        "off" => "不思考",
        "minimal" => "极简",
        "low" => "低",
        "medium" => "中",
        "high" => "高",
        "xhigh" => "极高",
        "max" => "最大",
        _ => level ?? "",
    };
}

/// <summary>Question-dialog option display text.</summary>
public static class QuestionText
{
    public static string OptionDisplay(QuestionOption option) =>
        string.IsNullOrEmpty(option.Description) ? option.Label : $"{option.Label} — {option.Description}";
}

/// <summary>Whether a finished assistant message can be regenerated/continued.</summary>
public static class MessageActions
{
    public static bool CanRegenerate(CopilotMessage m) => m.FinishReason is null or "ok" or "degraded";
    public static bool CanContinue(CopilotMessage m) => m.Truncated || m.FinishReason is "cancelled" or "error";

    /// <summary>
    /// True for a finished assistant bubble whose turn failed (SSE error frame / error finish) and
    /// can be retried by re-sending the prompting user message as a fresh turn (R1 F-05).
    /// </summary>
    public static bool CanRetry(CopilotMessage m) =>
        m.Role == MessageRole.Assistant && !m.Streaming
        && (m.Failed || string.Equals(m.FinishReason, "error", StringComparison.OrdinalIgnoreCase));

    /// <summary>
    /// The wire text to re-send when retrying the assistant row at <paramref name="index"/>: the
    /// nearest earlier user message. Null when the row is not retryable, has no prompting user
    /// row, or that prompt is blank.
    /// </summary>
    public static string? RetryPrompt(IReadOnlyList<CopilotMessage>? messages, int index)
    {
        if (messages is null || index < 0 || index >= messages.Count) return null;
        if (!CanRetry(messages[index])) return null;
        for (var i = index - 1; i >= 0; i--)
        {
            var row = messages[i];
            if (row.Role == MessageRole.User)
            {
                var text = (row.OutboundText ?? row.Content ?? "").Trim();
                return text.Length == 0 ? null : text;
            }
        }
        return null;
    }
}

/// <summary>Attachment size limits shared by the Shell pickers/drop/paste paths.</summary>
public static class UploadLimits
{
    public const long MaxAttachmentBytes = 20 * 1024 * 1024;

    /// <summary>Mirrors backend/apps/agent/services/attachments.py ALLOWED_EXTENSIONS (keep in sync).</summary>
    public static readonly string[] AllowedAttachmentExtensions =
        { ".pdf", ".docx", ".doc", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".txt" };

    public static bool IsAllowedAttachment(string? fileName)
    {
        if (string.IsNullOrWhiteSpace(fileName)) return false;
        var ext = Path.GetExtension(fileName);
        foreach (var allowed in AllowedAttachmentExtensions)
        {
            if (string.Equals(ext, allowed, StringComparison.OrdinalIgnoreCase)) return true;
        }
        return false;
    }

    public enum SizeCheck { Empty, Ok, TooLarge }

    public static SizeCheck Classify(long bytes, long maxBytes = MaxAttachmentBytes)
    {
        if (bytes <= 0) return SizeCheck.Empty;
        return bytes > maxBytes ? SizeCheck.TooLarge : SizeCheck.Ok;
    }
}

/// <summary>Pure layout constants shared between Core tests and Shell rendering.</summary>
public static class MarkdownLayout
{
    /// <summary>Column count for a table: max(header columns, widest row), at least 1.</summary>
    public static int TableColumnCount(MarkdownBlock.Table table)
    {
        var columns = Math.Max(table.Header.Count, table.Rows.Count == 0 ? 0 : table.Rows.Max(r => r.Count));
        return columns == 0 ? 1 : columns;
    }
}

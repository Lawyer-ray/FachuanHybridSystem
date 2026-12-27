namespace Fachuan.Core;

/// <summary>
/// Citation display helpers, mirroring <c>FachuanKit/CitationView.swift</c>.
/// </summary>
public static class CitationView
{
    public static string KindLabel(string? kind) => kind switch
    {
        "case" => "案件",
        "contract" => "合同",
        "statute" => "法条",
        "judgment" => "裁判文书",
        "file" => "材料",
        _ => string.IsNullOrEmpty(kind) ? "材料" : kind!,
    };

    public static string LocationNote(int? page, string? clause, string kind)
    {
        var c = clause?.Trim();
        if (!string.IsNullOrEmpty(c)) return $"第 {c} 条";
        if (page is { } p)
        {
            return kind is "statute" or "judgment" ? $"第 {p} 页" : $"第 {p} 段（按解析分段）";
        }
        return "未标注定位";
    }

    public static string DisplayName(Citation c)
    {
        return string.IsNullOrEmpty(c.Name) ? KindLabel(c.Kind) : c.Name;
    }
}

/// <summary>
/// Tool display helpers, mirroring <c>FachuanKit/ToolView.swift</c>.
/// </summary>
public static class ToolView
{
    public static string ShortName(string? name)
    {
        var raw = (name ?? "").Trim();
        if (raw.Length == 0) return "工具";
        var idx = raw.LastIndexOf("__", StringComparison.Ordinal);
        return idx >= 0 ? raw[(idx + 2)..] : raw;
    }

    public static ToolState StateOf(CopilotMessage message)
    {
        if (message.ToolState is { } state) return state;
        return message.Content.Length == 0 ? ToolState.Running : ToolState.Ok;
    }

    public static (string Text, string Tone) Label(ToolState state) => state switch
    {
        ToolState.Preparing => ("准备中", "muted"),
        ToolState.Running => ("运行中", "warn"),
        ToolState.Paused => ("等待中", "warn"),
        ToolState.Ok => ("完成", "ok"),
        ToolState.Error => ("失败", "error"),
        ToolState.Stopped => ("已中止", "muted"),
        _ => ("", "muted"),
    };

    public static string? DurationText(CopilotMessage message)
    {
        if (message.ToolStartedAt is not { } started || message.ToolEndedAt is not { } ended) return null;
        var seconds = Math.Max(0, (ended - started).TotalSeconds);
        if (seconds < 1) return $"{(int)(seconds * 1000)}ms";
        return $"{seconds:0.0}s";
    }

    // One shared options instance for every FormatArgs call (the previous code allocated a new
    // JsonSerializerOptions per call). UnsafeRelaxedJsonEscaping keeps CJK literal instead of
    // escaping every character to \uXXXX (10k CJK: 30,039 B vs 60,039 B, audit R1 T8); this text
    // only ever goes into a native TextBlock (never HTML), so relaxed escaping is safe here.
    private static readonly System.Text.Json.JsonSerializerOptions PrettyRelaxed = new()
    {
        WriteIndented = true,
        Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
    };

    /// <summary>
    /// Format tool args as pretty JSON (bounded by text elements, never splitting a surrogate pair
    /// or combining sequence). Bounded output ends with a single ellipsis and keeps at most
    /// <paramref name="maxChars"/> visible characters (audit R1 T8).
    /// </summary>
    public static string FormatArgs(System.Text.Json.JsonElement? args, int maxChars = 2000)
    {
        if (args is not { } a || a.ValueKind == System.Text.Json.JsonValueKind.Undefined) return "{}";
        string text;
        try
        {
            text = System.Text.Json.JsonSerializer.Serialize(a, PrettyRelaxed);
        }
        catch (System.Text.Json.JsonException)
        {
            text = a.ToString();
        }
        // Count text elements (visible characters), not UTF-16 code units: 2000 emoji are 4000
        // units but only 2000 visible chars and must not be truncated early.
        var elements = System.Globalization.StringInfo.ParseCombiningCharacters(text);
        if (elements.Length <= maxChars) return text;
        return DisplayText.TruncateByTextElements(text, maxChars) + "…";
    }

    public static string TruncateContent(string content, int maxChars = 2000)
    {
        // Count Unicode scalars (a surrogate pair is 1), matching Transcript.CountChars and the
        // Rust chars().take(2000): cutting by UTF-16 code units can split an emoji in half.
        var count = 0;
        var i = 0;
        while (i < content.Length && count < maxChars)
        {
            i += char.IsHighSurrogate(content[i]) && i + 1 < content.Length && char.IsLowSurrogate(content[i + 1]) ? 2 : 1;
            count++;
        }
        return i >= content.Length ? content : content[..i] + "\n…（内容过长，已截断）";
    }
}

/// <summary>
/// Chat layout container width constant (mirrors macOS 780pt chat column).
/// </summary>
public static class ChatLayout
{
    public const double ContentMaxWidth = 780;
    public const double SidebarWidth = 272;
}

/// <summary>Human-friendly timestamps for session list and message rows.</summary>
public static class TimeText
{
    public static DateTime? ParseIso(string? raw)
    {
        if (string.IsNullOrWhiteSpace(raw)) return null;
        if (DateTimeOffset.TryParse(raw, out var dto)) return dto.LocalDateTime;
        return null;
    }

    /// <summary>Today → HH:mm; this year → M月d日; else yyyy/M/d.</summary>
    public static string ShortDate(string? raw, DateTime? now = null)
    {
        var date = ParseIso(raw);
        if (date == null) return "";
        var n = now ?? DateTime.Now;
        if (date.Value.Date == n.Date) return date.Value.ToString("HH:mm");
        if (date.Value.Year == n.Year) return $"{date.Value.Month}月{date.Value.Day}日";
        return $"{date.Value.Year}/{date.Value.Month}/{date.Value.Day}";
    }

    public static string Clock(DateTime? date) => date?.ToString("HH:mm") ?? "";

    /// <summary>Message row timestamp: today HH:mm, otherwise M/d HH:mm (injectable now for tests).</summary>
    public static string MessageClock(DateTime? value, DateTime? now = null)
    {
        if (value is not { } dt) return "";
        var today = (now ?? DateTime.Now).Date;
        return dt.Date == today ? dt.ToString("HH:mm") : dt.ToString("M/d HH:mm");
    }
}

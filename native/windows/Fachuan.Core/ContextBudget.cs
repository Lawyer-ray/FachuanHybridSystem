using System.Globalization;

namespace Fachuan.Core;

/// <summary>Rough token estimate for a draft (never presented as exact).</summary>
public static class TokenEstimate
{
    public const int MaxChars = 200_000;

    public static int ApproximateTokens(string? text)
    {
        if (string.IsNullOrEmpty(text)) return 0;
        var len = Math.Min(text!.Length, MaxChars);
        var cjk = 0;
        for (var i = 0; i < len; i++)
        {
            var c = text[i];
            if (c >= 0x2E80 && c <= 0x9FFF || c >= 0xAC00 && c <= 0xD7AF || c >= 0xF900 && c <= 0xFAFF) cjk++;
        }
        var other = len - cjk;
        return (int)Math.Round(cjk * 0.7 + other * 0.25);
    }
}

public enum ContextLevel { None, Ok, Warning, Danger }

/// <summary>
/// Context-usage percentage classification + display formatting (pure, testable). Thresholds are
/// clamped so bad values (NaN/0/negative) can never make every turn look critical.
/// </summary>
public static class ContextBudget
{
    public const double DefaultWarnPercent = 80;
    public const double DefaultDangerPercent = 90;

    public static ContextLevel Classify(long? used, long? total, int draftApprox = 0,
        double warnPercent = DefaultWarnPercent, double dangerPercent = DefaultDangerPercent)
    {
        var percent = Percent(used, total, draftApprox);
        if (percent == null) return ContextLevel.None;
        return ClassifyValue(percent.Value, warnPercent, dangerPercent);
    }

    /// <summary>Classifies a server-provided percentage (null/NaN → None).</summary>
    public static ContextLevel ClassifyPercent(double? percent,
        double warnPercent = DefaultWarnPercent, double dangerPercent = DefaultDangerPercent)
    {
        if (percent is not { } p || !double.IsFinite(p)) return ContextLevel.None;
        return ClassifyValue(Math.Clamp(Math.Round(p, 1), 0, 100), warnPercent, dangerPercent);
    }

    private static ContextLevel ClassifyValue(double percent, double warnPercent, double dangerPercent)
    {
        var warn = double.IsFinite(warnPercent) ? Math.Clamp(warnPercent, 1, 99) : DefaultWarnPercent;
        // Clamp the fallback too: a NaN dangerPercent with a low warn made danger < warn.
        var danger = Math.Clamp(double.IsFinite(dangerPercent) ? dangerPercent : DefaultDangerPercent, warn + 0.01, 100);
        if (percent >= danger) return ContextLevel.Danger;
        if (percent >= warn) return ContextLevel.Warning;
        return ContextLevel.Ok;
    }

    public static double? Percent(long? used, long? total, int draftApprox = 0)
    {
        if (used == null || total == null || total <= 0) return null;
        var value = (used.Value + Math.Max(0, draftApprox)) / (double)total.Value * 100.0;
        return Math.Clamp(Math.Round(value, 1), 0, 100);
    }

    public static string Format(long? used, long? total, int draftApprox = 0, double? serverPercent = null)
    {
        if (used == null || total == null || total <= 0) return "";
        var pct = serverPercent is { } sp && double.IsFinite(sp)
            ? Math.Clamp(Math.Round(sp, 1), 0, 100)
            : Percent(used, total, draftApprox)!.Value;
        var extra = draftApprox > 0 ? $"，含输入 ~{draftApprox}" : "";
        return $"上下文 {pct.ToString("0.#", CultureInfo.InvariantCulture)}%（{Compact(used.Value)} / {Compact(total.Value)}{extra}）";
    }

    private static string Compact(long n) => n switch
    {
        >= 1_000_000 => (n / 1_000_000.0).ToString("0.#", CultureInfo.InvariantCulture) + "M",
        >= 1_000 => (n / 1_000.0).ToString("0.#", CultureInfo.InvariantCulture) + "k",
        _ => n.ToString(CultureInfo.InvariantCulture),
    };
}

/// <summary>Local-only classification of a surfaced error message (no network, no AI diagnosis).</summary>
public enum ErrorCategory { Unknown, ContextOverflow, Auth, RateLimit, Quota, Network, Timeout }

public sealed record ErrorClassInfo(ErrorCategory Category, int? RequestTokens = null, int? ContextTokens = null);

public static class ErrorClassifier
{
    public static ErrorClassInfo Classify(string? message, int? status = null)
    {
        var m = (message ?? "").ToLowerInvariant();
        // Deliberately NOT HTTP 413: that is a request-byte limit, not the context window.
        if (m.Contains("context length") || m.Contains("context size") || m.Contains("context limit")
            || m.Contains("context_length_exceeded") || m.Contains("prompt is too long")
            || m.Contains("maximum context") || m.Contains("too many tokens")
            || m.Contains("context window") || m.Contains("context is too long")
            || m.Contains("上下文长度") || m.Contains("上下文超限") || m.Contains("超出上下文")
            || m.Contains("上下文超出") || m.Contains("超过上下文") || m.Contains("上下文窗口") || m.Contains("上下文已满")
            || m.Contains("上下文已超出"))
        {
            var (req, ctx) = ParseContextOverflow(message ?? "");
            return new ErrorClassInfo(ErrorCategory.ContextOverflow, req, ctx);
        }
        // "请求失败（HTTP 429）" style messages carry the status inside the text: the Shell's
        // single Classify call site passes no status argument.
        if (m.Contains("rate limit") || m.Contains("too many requests") || m.Contains("限流")
            || m.Contains("使用人数较多") || HasHttpStatus(m, "429") || status == 429)
            return new ErrorClassInfo(ErrorCategory.RateLimit);
        if (m.Contains("quota") || m.Contains("insufficient_quota") || m.Contains("余额"))
            return new ErrorClassInfo(ErrorCategory.Quota);
        if (m.Contains("未登录") || m.Contains("unauthorized") || m.Contains("登录已过期")
            || m.Contains("访问凭证") || HasHttpStatus(m, "401") || status == 401)
            return new ErrorClassInfo(ErrorCategory.Auth);
        if (m.Contains("timeout") || m.Contains("超时"))
            return new ErrorClassInfo(ErrorCategory.Timeout);
        if (m.Contains("网络") || m.Contains("network") || m.Contains("无法连接") || m.Contains("connection") || status == null && m.Contains("dns"))
            return new ErrorClassInfo(ErrorCategory.Network);
        return new ErrorClassInfo(ErrorCategory.Unknown);
    }

    /// <summary>
    /// True when the lowercase text contains "http {code}" followed by a non-digit (so
    /// "HTTP 4290" does not match "429"). Kept as a text check because the only Shell caller
    /// passes the message without a status argument.
    /// </summary>
    private static bool HasHttpStatus(string lower, string code)
    {
        var needle = "http " + code;
        var pos = 0;
        while (true)
        {
            var idx = lower.IndexOf(needle, pos, StringComparison.Ordinal);
            if (idx < 0) return false;
            var end = idx + needle.Length;
            if (end >= lower.Length || !char.IsAsciiDigit(lower[end])) return true;
            pos = idx + 1;
        }
    }

    /// <summary>Pulls "(request tokens) ... (context tokens)" style numbers when present.</summary>
    private static (int?, int?) ParseContextOverflow(string message)
    {
        var nums = new List<int>();
        var i = 0;
        while (i < message.Length && nums.Count < 2)
        {
            if (char.IsAsciiDigit(message[i]))
            {
                var j = i;
                while (j < message.Length && char.IsAsciiDigit(message[j])) j++;
                if (int.TryParse(message.AsSpan(i, j - i), out var n) && !PrecededByHttp(message, i)) nums.Add(n);
                i = j;
            }
            else
            {
                i++;
            }
        }
        if (nums.Count == 2 && nums[0] > 0 && nums[1] > 0 && nums[0] != nums[1])
        {
            // Heuristic: larger one is usually the window size in "N tokens > M tokens" messages.
            return nums[0] > nums[1] ? (nums[0], nums[1]) : (nums[1], nums[0]);
        }
        return (null, null);

        // Skip HTTP status codes ("HTTP 400: context length ...") so they are not read as token
        // counts. The preceding token (letters/digits/'.'/'/' up to the previous space) is the
        // whole "HTTP", "HTTPS" or "HTTP/1.1" form; it must *start* with "http" to count.
        static bool PrecededByHttp(string message, int digitStart)
        {
            // A digit inside the version token itself ("HTTP/1.1") is part of the protocol, not
            // a token count: the containing token starts with "http".
            var cs = digitStart;
            while (cs > 0 && (char.IsAsciiLetterOrDigit(message[cs - 1]) || message[cs - 1] is '.' or '/')) cs--;
            var ce = digitStart + 1;
            while (ce < message.Length && (char.IsAsciiLetterOrDigit(message[ce]) || message[ce] is '.' or '/')) ce++;
            if (message.AsSpan(cs, ce - cs).StartsWith("http", StringComparison.OrdinalIgnoreCase)) return true;

            var k = digitStart - 1;
            // ':' is a separator in "HTTP: 400" / "HTTP:400" as well as plain whitespace.
            while (k >= 0 && (message[k] == ' ' || message[k] == ':')) k--;
            var end = k + 1;
            while (k >= 0 && (char.IsAsciiLetterOrDigit(message[k]) || message[k] is '.' or '/')) k--;
            var token = message.AsSpan(k + 1, end - k - 1).TrimEnd('/');
            // Strip an HTTP-version suffix ("HTTP/1.1" → "HTTP") so the method word survives.
            var slash = token.LastIndexOf('/');
            if (slash >= 0 && slash + 1 < token.Length && char.IsAsciiDigit(token[slash + 1]))
            {
                token = token[..slash];
            }
            // For path-like prefixes ("x/http", "/HTTP") judge the final segment only, matching
            // the old letter-only backtrack that treated "http" after a separator as the method.
            var lastSlash = token.LastIndexOf('/');
            if (lastSlash >= 0) token = token[(lastSlash + 1)..];
            return token.StartsWith("http", StringComparison.OrdinalIgnoreCase);
        }
    }
}

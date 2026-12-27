using System.Text;
using System.Text.RegularExpressions;

namespace Fachuan.Core;

/// <summary>
/// Pure log redaction shared by the Shell logger (cross-platform unit-testable, no UI/IO).
/// Strips CR/LF (log injection), masks secrets, e-mails and Windows/Unix paths/user names, and
/// truncates to a bounded length without splitting a UTF-16 surrogate pair.
/// Fails closed on regex timeout or unexpected error.
/// All six patterns are source-generated (<c>[GeneratedRegex]</c>, audit R1 T10): the first call on
/// the startup path no longer pays the 15 ms runtime regex compilation (measured 14.9 ms → 9.4 ms).
/// </summary>
public static partial class LogRedaction
{
    public const int DefaultMaxMessageChars = 4096;

    [GeneratedRegex(
        @"(?i)(bearer\s+[A-Za-z0-9._~+/=\-]+|eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+|(?:access_token|refresh_token|password|passwd|pwd|secret|token|ticket|authorization|cookie|api[_-]?key|apikey)\b\s*[=:]\s*(?:bearer\s+)?(?:""(?:[^""\\]|\\.)*""?|'(?:[^'\\]|\\.)*'?|[^&""\s,;}]+)|""(?:access_token|refresh_token|password|passwd|pwd|secret|token|ticket|authorization|cookie|api[_-]?key|apikey)""\s*:\s*(?:""(?:[^""\\]|\\.)*""?|[^,}\s]+)|sk-[A-Za-z0-9_\-]{16,})",
        RegexOptions.None, 100)]
    private static partial Regex SecretRx();

    [GeneratedRegex(
        @"[A-Za-z0-9._+\-]+(?:@|%40)[A-Za-z0-9.\-]+\.[A-Za-z]{2,}",
        RegexOptions.None, 100)]
    private static partial Regex EmailRx();

    // A Windows drive path: not preceded by an identifier character (CJK letters count as \w for
    // \b, which used to miss "读取C:\Users\alice\…"), allowing spaces until a quote/pipe/EOL.
    [GeneratedRegex(
        @"(?i)(?<![A-Za-z0-9_])[a-z]:\\(?:(?!:(?:\s|$))[^""'<>|\r\n])*", RegexOptions.None, 100)]
    private static partial Regex WinPathRx();

    [GeneratedRegex(
        @"\\\\(?:(?!:(?:\s|$))[^""'<>|\r\n])*", RegexOptions.None, 100)]
    private static partial Regex UncRx();

    // Unix/macOS home paths: mask the whole path starting at /Users/<name> or /home/<name>
    // (aligned with Linux fachuan_core::log_redaction; stops at quote/pipe/EOL or ": " so trailing
    // diagnostics survive, allowing spaces in names like WinPathRx).
    [GeneratedRegex(
        @"(?i)(?<![A-Za-z0-9_])/(?:users|home)/(?:(?!:(?:\s|$))[^""'<>|\r\n])*", RegexOptions.None, 100)]
    private static partial Regex UnixHomeRx();

    [GeneratedRegex(
        @"(?i)(?<=[\\/](?:users|home)[\\/])[^\\/\s""'<>]+", RegexOptions.None, 100)]
    private static partial Regex UserSegmentRx();

    /// <summary>
    /// Sanitizes text before logging. Never throws; null/empty becomes "".
    /// Output is single-line and at most <paramref name="maxChars"/> characters plus an ellipsis.
    /// </summary>
    public static string Redact(string? text, int maxChars = DefaultMaxMessageChars)
    {
        if (string.IsNullOrEmpty(text)) return "";
        try
        {
            var oneLine = text.Replace("\r", " ").Replace("\n", " ");
            oneLine = SecretRx().Replace(oneLine, "%Secret%");
            oneLine = EmailRx().Replace(oneLine, "%Email%");
            oneLine = WinPathRx().Replace(oneLine, "%Path%");
            oneLine = UncRx().Replace(oneLine, "%Path%");
            oneLine = UnixHomeRx().Replace(oneLine, "%Path%");
            oneLine = UserSegmentRx().Replace(oneLine, "%User%");
            return TruncateSafe(oneLine, maxChars);
        }
        catch (RegexMatchTimeoutException)
        {
            return "[redaction timeout: message dropped]";
        }
        catch (Exception)
        {
            return "[redaction error: message dropped]";
        }
    }

    /// <summary>
    /// Single-line, length-bounded token for structured fields such as the log category/level.
    /// </summary>
    public static string SanitizeToken(string? token, int maxChars = 64)
    {
        if (string.IsNullOrEmpty(token)) return "";
        if (maxChars < 0) maxChars = 0;
        var sb = new StringBuilder(Math.Min(token.Length, maxChars));
        foreach (var ch in token)
        {
            if (sb.Length >= maxChars) break;
            sb.Append(ch is '\r' or '\n' or '\t' or ']' or '[' ? '_' : ch);
        }
        return sb.ToString();
    }

    private static string TruncateSafe(string value, int maxChars)
    {
        if (maxChars < 0) maxChars = 0;
        if (value.Length <= maxChars) return value;
        var cut = maxChars;
        // Don't leave a dangling high surrogate at the end of the truncated text.
        if (cut > 0 && char.IsHighSurrogate(value[cut - 1])) cut--;
        return value[..cut] + "…";
    }
}

namespace Fachuan.Core;

/// <summary>Whitelisted launch request parsed from a command line (first launch or redirected second instance).</summary>
public sealed record AppLaunchRequest(string? SessionId = null, string? ApprovalId = null, string? DeepLink = null)
{
    public bool IsEmpty => string.IsNullOrEmpty(SessionId) && string.IsNullOrEmpty(ApprovalId) && string.IsNullOrEmpty(DeepLink);
}

/// <summary>
/// Pure command-line parser for the small whitelist the app supports:
/// <c>--session &lt;id&gt;</c> / <c>--session=&lt;id&gt;</c>, <c>--approval &lt;id&gt;</c> / <c>--approval=&lt;id&gt;</c>
/// and a <c>fachuan://</c> deep link (bare argument or <c>--url &lt;url&gt;</c>).
/// Unknown flags are ignored (never logged with values). Accepts either an already-split argv or a
/// raw Windows command line (which includes the exe path and keeps original quotes).
/// <c>--session</c> values are strict UUIDs because the id is interpolated into API paths
/// (<c>agent/sessions/{id}/...</c>): allowing '/', '?', '#', '..' or control characters would let a
/// crafted command line escape the intended endpoint (C-17).
/// A deep link is only gated here (scheme prefix, control characters, length); what it may open is
/// decided by <see cref="DeepLinkParser"/> in the shell before any navigation happens.
/// </summary>
public static class LaunchArguments
{
    private const int MaxIdLength = 128;

    /// <summary>
    /// Raw deep-link argument length cap: the parser's own path + query budget plus room for the
    /// scheme/host, so an oversized argument is dropped before it reaches <see cref="DeepLinkParser"/>.
    /// </summary>
    public const int MaxDeepLinkLength = DeepLinkParser.MaxPathLength + DeepLinkParser.MaxEncodedQueryLength + 128;

    /// <summary>
    /// Strict UUID check for a session id (canonical 8-4-4-4-12 or 32 hex, case-insensitive).
    /// Rejects path separators, query/fragment markers, whitespace, braces and control characters.
    /// </summary>
    public static bool IsValidSessionId(string? value)
    {
        if (string.IsNullOrEmpty(value)) return false;
        if (value.Length != 36 && value.Length != 32) return false;
        if (value.Length == 36)
        {
            return Guid.TryParseExact(value, "D", out _);
        }
        return Guid.TryParseExact(value, "N", out _);
    }

    public static AppLaunchRequest Parse(IEnumerable<string>? args)
    {
        if (args == null) return new AppLaunchRequest();
        var list = new List<string>();
        foreach (var a in args)
        {
            if (!string.IsNullOrEmpty(a)) list.Add(a);
            else list.Add("");
        }
        return ParseTokens(list);
    }

    public static AppLaunchRequest ParseCommandLine(string? rawCommandLine)
        => ParseTokens(Tokenize(rawCommandLine ?? ""));

    private static AppLaunchRequest ParseTokens(IReadOnlyList<string> tokens)
    {
        string? session = null;
        string? approval = null;
        string? deepLink = null;
        for (var i = 1; i < tokens.Count; i++)
        {
            var t = tokens[i];
            if (MatchOption(t, "--session", out var inline))
            {
                var value = inline ?? (i + 1 < tokens.Count ? tokens[++i] : null);
                var cleaned = Clean(value);
                // Reject the whole value when it is not a UUID instead of keeping a stale earlier
                // flag: a malformed later --session must not silently fall back to an older id.
                if (cleaned != null && IsValidSessionId(cleaned)) session = cleaned;
                else if (cleaned != null) session = null;
            }
            else if (MatchOption(t, "--approval", out inline))
            {
                var value = inline ?? (i + 1 < tokens.Count ? tokens[++i] : null);
                approval = Clean(value) ?? approval;
            }
            else if (MatchOption(t, "--url", out inline))
            {
                // --url is a general-purpose option (another protocol handler may pass an https
                // address): only a fachuan:// value becomes a deep link, anything else is ignored.
                var value = inline ?? (i + 1 < tokens.Count ? tokens[++i] : null);
                if (CleanDeepLink(value) is { } url) deepLink = url;
            }
            else if (CleanDeepLink(t) is { } bareDeepLink)
            {
                deepLink = bareDeepLink;
            }
        }
        return new AppLaunchRequest(session, approval, deepLink);
    }

    /// <summary>
    /// Keeps the raw deep link untouched (the shell re-parses it with <see cref="DeepLinkParser"/>):
    /// only the scheme prefix, control characters and length are enforced here.
    /// </summary>
    private static string? CleanDeepLink(string? raw)
    {
        var s = (raw ?? "").Trim();
        if (s.Length == 0 || s.Length > MaxDeepLinkLength) return null;
        if (!s.StartsWith(DeepLinkParser.Scheme + "://", StringComparison.OrdinalIgnoreCase)) return null;
        foreach (var ch in s)
        {
            if (char.IsControl(ch)) return null;
        }
        return s;
    }

    private static bool MatchOption(string token, string name, out string? inline)
    {
        inline = null;
        if (token.Equals(name, StringComparison.OrdinalIgnoreCase)) return true;
        var prefix = name + "=";
        if (token.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
        {
            inline = token[prefix.Length..];
            return true;
        }
        return false;
    }

    private static string? Clean(string? raw)
    {
        var s = (raw ?? "").Trim();
        if (s.Length == 0 || s.Length > MaxIdLength) return null;
        foreach (var ch in s)
        {
            if (char.IsControl(ch)) return null;
        }
        return s;
    }

    private static List<string> Tokenize(string raw)
    {
        // Windows CommandLineToArgvW-compatible enough for our flags: whitespace separates tokens,
        // double quotes group (with \" escaping), single quotes are literal.
        var tokens = new List<string>();
        var cur = new System.Text.StringBuilder();
        var inQuotes = false;
        var has = false;
        for (var i = 0; i < raw.Length; i++)
        {
            var ch = raw[i];
            if (inQuotes)
            {
                if (ch == '\\' && i + 1 < raw.Length && raw[i + 1] == '"')
                {
                    cur.Append('"');
                    i++;
                }
                else if (ch == '"')
                {
                    inQuotes = false;
                }
                else
                {
                    cur.Append(ch);
                }
                continue;
            }
            if (ch == '"')
            {
                inQuotes = true;
                has = true;
            }
            else if (char.IsWhiteSpace(ch))
            {
                if (has || cur.Length > 0)
                {
                    tokens.Add(cur.ToString());
                    cur.Clear();
                    has = false;
                }
            }
            else
            {
                cur.Append(ch);
            }
        }
        if (has || cur.Length > 0) tokens.Add(cur.ToString());
        return tokens;
    }
}

namespace Fachuan.Core;

/// <summary>Whitelisted launch request parsed from a command line (first launch or redirected second instance).</summary>
public sealed record AppLaunchRequest(string? SessionId = null, string? ApprovalId = null)
{
    public bool IsEmpty => string.IsNullOrEmpty(SessionId) && string.IsNullOrEmpty(ApprovalId);
}

/// <summary>
/// Pure command-line parser for the small whitelist the app supports:
/// <c>--session &lt;id&gt;</c> / <c>--session=&lt;id&gt;</c> and <c>--approval &lt;id&gt;</c> / <c>--approval=&lt;id&gt;</c>.
/// Unknown flags are ignored (never logged with values). Accepts either an already-split argv or a
/// raw Windows command line (which includes the exe path and keeps original quotes).
/// </summary>
public static class LaunchArguments
{
    private const int MaxIdLength = 128;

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
        for (var i = 1; i < tokens.Count; i++)
        {
            var t = tokens[i];
            if (MatchOption(t, "--session", out var inline))
            {
                var value = inline ?? (i + 1 < tokens.Count ? tokens[++i] : null);
                session = Clean(value) ?? session;
            }
            else if (MatchOption(t, "--approval", out inline))
            {
                var value = inline ?? (i + 1 < tokens.Count ? tokens[++i] : null);
                approval = Clean(value) ?? approval;
            }
        }
        return new AppLaunchRequest(session, approval);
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

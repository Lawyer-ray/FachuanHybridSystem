namespace Fachuan.Core;

/// <summary>One ranked session search result with the title match span used for highlighting.</summary>
public sealed class SessionSearchHit
{
    public SessionSearchHit(AgentSession session, int score, int titleMatchStart, int titleMatchLength)
    {
        Session = session;
        Score = score;
        TitleMatchStart = titleMatchStart;
        TitleMatchLength = titleMatchLength;
    }

    public AgentSession Session { get; }
    public int Score { get; }
    /// <summary>Start index of the matched title substring, or -1 when the title itself did not match.</summary>
    public int TitleMatchStart { get; }
    public int TitleMatchLength { get; }
}

/// <summary>
/// The backend task-state enum is <c>queued</c> / <c>running</c> / <c>succeeded</c> / <c>failed</c> /
/// <c>cancelled</c>: there is no <c>pending</c>. Ranking and the store's task actions share this one
/// predicate so a queued task is never treated as idle on one surface and active on another.
/// </summary>
public static class AgentTaskState
{
    public static bool IsActive(string? state) => state is "queued" or "running";
}

/// <summary>
/// Pure session-list search ranking (no UI dependencies, cross-platform unit-testable).
/// Multi-token AND semantics: every whitespace-separated token must match title or scope name.
/// Scoring favours exact/prefix/word-boundary matches over plain substrings and adds a small
/// recency/running bonus; ties keep the original (already server-ordered) sequence.
/// </summary>
public static class SessionSearch
{
    private const int ExactScore = 100;
    private const int PrefixScore = 80;
    private const int AcronymScore = 60;
    private const int WordBoundaryScore = 55;
    private const int SubstringScore = 45;
    private const int ScopeExactScore = 40;
    private const int ScopePrefixScore = 30;
    private const int ScopeSubstringScore = 20;
    private const int RunningBonus = 4;

    public static List<SessionSearchHit> Rank(IReadOnlyList<AgentSession> sessions, string? query, DateTime? now = null)
    {
        var hits = new List<SessionSearchHit>(sessions.Count);
        if (sessions.Count == 0) return hits;

        var tokens = Tokenize(query);
        var reference = now ?? DateTime.Now;
        if (tokens.Count == 0)
        {
            for (var i = 0; i < sessions.Count; i++)
            {
                hits.Add(new SessionSearchHit(sessions[i], 0, -1, 0));
            }
            return hits;
        }

        for (var i = 0; i < sessions.Count; i++)
        {
            var session = sessions[i];
            var title = session.Title ?? "";
            var scope = session.ScopeName ?? "";
            var total = 0;
            var matched = true;
            var bestTitleStart = -1;
            var bestTitleLength = 0;
            var bestTitleScore = 0;

            foreach (var token in tokens)
            {
                var titleScore = ScoreText(title, token, out var matchStart, out var matchLength, out var isBoundary);
                if (titleScore > 0)
                {
                    if (isBoundary) titleScore += 5;
                    if (titleScore > bestTitleScore)
                    {
                        bestTitleScore = titleScore;
                        bestTitleStart = matchStart;
                        bestTitleLength = matchLength;
                    }
                }
                var scopeScore = ScoreScope(scope, token);
                var tokenScore = Math.Max(titleScore, scopeScore);
                if (tokenScore <= 0)
                {
                    matched = false;
                    break;
                }
                total += tokenScore;
            }

            if (!matched) continue;

            if (AgentTaskState.IsActive(session.TaskState)) total += RunningBonus;
            total += RecencyBonus(session.UpdatedAt, reference);
            hits.Add(new SessionSearchHit(session, total, bestTitleStart, bestTitleLength));
        }

        // Stable ordering: score desc, then newest updated_at, then original index.
        var indexed = new List<(SessionSearchHit Hit, int Index, DateTime Updated)>(hits.Count);
        for (var i = 0; i < hits.Count; i++)
        {
            var updated = TimeText.ParseIso(hits[i].Session.UpdatedAt) ?? DateTime.MinValue;
            indexed.Add((hits[i], i, updated));
        }
        indexed.Sort((a, b) =>
        {
            var byScore = b.Hit.Score.CompareTo(a.Hit.Score);
            if (byScore != 0) return byScore;
            var byUpdated = b.Updated.CompareTo(a.Updated);
            if (byUpdated != 0) return byUpdated;
            return a.Index.CompareTo(b.Index);
        });

        var result = new List<SessionSearchHit>(indexed.Count);
        foreach (var entry in indexed) result.Add(entry.Hit);
        return result;
    }

    private static List<string> Tokenize(string? query)
    {
        var tokens = new List<string>();
        if (string.IsNullOrWhiteSpace(query)) return tokens;
        foreach (var raw in query.Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries))
        {
            var token = raw.Trim();
            if (token.Length > 0) tokens.Add(token);
        }
        return tokens;
    }

    /// <summary>Returns a score &gt; 0 when <paramref name="token"/> matches <paramref name="text"/>.</summary>
    private static int ScoreText(string text, string token, out int matchStart, out int matchLength, out bool isBoundary)
    {
        matchStart = -1;
        matchLength = 0;
        isBoundary = false;
        if (text.Length == 0) return 0;

        if (string.Equals(text, token, StringComparison.OrdinalIgnoreCase))
        {
            matchStart = 0;
            matchLength = text.Length;
            isBoundary = true;
            return ExactScore;
        }

        if (text.StartsWith(token, StringComparison.OrdinalIgnoreCase))
        {
            matchStart = 0;
            matchLength = token.Length;
            isBoundary = true;
            return PrefixScore;
        }

        var idx = text.IndexOf(token, StringComparison.OrdinalIgnoreCase);
        if (idx >= 0)
        {
            matchStart = idx;
            matchLength = token.Length;
            isBoundary = IsWordBoundary(text, idx);
            var baseScore = isBoundary ? WordBoundaryScore : SubstringScore;
            // Earlier matches rank slightly higher, bounded so it never drops below the next tier.
            return baseScore - Math.Min(idx, 20);
        }

        var acronymIdx = AcronymIndex(text, token);
        if (acronymIdx >= 0)
        {
            matchStart = acronymIdx;
            matchLength = AcronymSpan(text, acronymIdx, token.Length);
            isBoundary = true;
            return AcronymScore;
        }

        return 0;
    }

    private static int ScoreScope(string scope, string token)
    {
        if (scope.Length == 0) return 0;
        if (string.Equals(scope, token, StringComparison.OrdinalIgnoreCase)) return ScopeExactScore;
        if (scope.StartsWith(token, StringComparison.OrdinalIgnoreCase)) return ScopePrefixScore;
        if (scope.Contains(token, StringComparison.OrdinalIgnoreCase)) return ScopeSubstringScore;
        return 0;
    }

    /// <summary>Word-boundary when the match starts at 0 or after whitespace/punctuation/dot/underscore.</summary>
    private static bool IsWordBoundary(string text, int index)
    {
        if (index <= 0) return true;
        var prev = text[index - 1];
        return !char.IsLetterOrDigit(prev);
    }

    /// <summary>
    /// Matches an ASCII acronym against title word initials (e.g. "fb" → "Fachuan Bot").
    /// Returns the index of the first initial character, or -1.
    /// </summary>
    private static int AcronymIndex(string text, string token)
    {
        if (token.Length == 0) return -1;
        foreach (var ch in token)
        {
            if (ch > 0x7F || !char.IsLetterOrDigit(ch)) return -1;
        }

        var initials = new List<int>();
        var atWordStart = true;
        for (var i = 0; i < text.Length; i++)
        {
            var ch = text[i];
            if (!char.IsLetterOrDigit(ch))
            {
                atWordStart = true;
                continue;
            }
            if (atWordStart || (char.IsUpper(ch) && i > 0 && char.IsLower(text[i - 1])))
            {
                initials.Add(i);
            }
            atWordStart = false;
        }
        if (initials.Count < token.Length) return -1;

        for (var start = 0; start + token.Length <= initials.Count; start++)
        {
            var ok = true;
            for (var k = 0; k < token.Length; k++)
            {
                if (char.ToLowerInvariant(text[initials[start + k]]) != char.ToLowerInvariant(token[k]))
                {
                    ok = false;
                    break;
                }
            }
            if (ok) return initials[start];
        }
        return -1;
    }

    private static int AcronymSpan(string text, int start, int tokenLength)
    {
        // Highlight from the first initial through the tokenLength-th initial character.
        var seen = 0;
        var atWordStart = start == 0 || !char.IsLetterOrDigit(text[start - 1]);
        for (var i = start; i < text.Length; i++)
        {
            var ch = text[i];
            if (!char.IsLetterOrDigit(ch))
            {
                atWordStart = true;
                continue;
            }
            var isInitial = atWordStart || (char.IsUpper(ch) && i > 0 && char.IsLower(text[i - 1]));
            if (isInitial)
            {
                seen++;
                if (seen == tokenLength) return i - start + 1;
            }
            atWordStart = false;
        }
        return text.Length - start;
    }

    private static int RecencyBonus(string? updatedAt, DateTime now)
    {
        var updated = TimeText.ParseIso(updatedAt);
        if (updated == null) return 0;
        var age = now - updated.Value;
        if (age < TimeSpan.Zero) return 10;
        if (age <= TimeSpan.FromHours(24)) return 10;
        if (age <= TimeSpan.FromDays(7)) return 6;
        if (age <= TimeSpan.FromDays(30)) return 3;
        return 0;
    }
}

namespace Fachuan.Core;

/// <summary>One text occurrence inside a loaded chat message (in-chat find-bar navigation unit).</summary>
public sealed class MessageSearchHit
{
    public MessageSearchHit(
        string messageId,
        MessageRole role,
        int messageIndex,
        int occurrenceIndex,
        int occurrenceTotal,
        int start,
        int length,
        string snippet,
        int snippetStart,
        int snippetLength)
    {
        MessageId = messageId;
        Role = role;
        MessageIndex = messageIndex;
        OccurrenceIndex = occurrenceIndex;
        OccurrenceTotal = occurrenceTotal;
        Start = start;
        Length = length;
        Snippet = snippet;
        SnippetStart = snippetStart;
        SnippetLength = snippetLength;
    }

    /// <summary><see cref="CopilotMessage.Id"/> of the hit message (used by the UI to find its row).</summary>
    public string MessageId { get; }
    public MessageRole Role { get; }
    /// <summary>Index of the message in the searched snapshot (0-based, load order).</summary>
    public int MessageIndex { get; }
    /// <summary>0-based occurrence index across the whole result (navigation order).</summary>
    public int OccurrenceIndex { get; }
    /// <summary>Total occurrences in the result (== <see cref="MessageSearchResult.Hits"/>.Count).</summary>
    public int OccurrenceTotal { get; }
    /// <summary>Offset of the occurrence in the normalized plain text (whitespace collapsed, markdown stripped).</summary>
    public int Start { get; }
    public int Length { get; }
    /// <summary>Single-line context window around the occurrence (no newlines; ellipsis at clipped edges).</summary>
    public string Snippet { get; }
    /// <summary>Offset of the occurrence inside <see cref="Snippet"/> (clamped, always in range).</summary>
    public int SnippetStart { get; }
    public int SnippetLength { get; }
}

/// <summary>Pure result of searching the loaded message window.</summary>
public sealed class MessageSearchResult
{
    public static readonly MessageSearchResult Empty = new(
        Array.Empty<string>(), Array.Empty<MessageSearchHit>(), 0, 0, false);

    public MessageSearchResult(
        IReadOnlyList<string> tokens,
        IReadOnlyList<MessageSearchHit> hits,
        int loadedCount,
        int searchedCount,
        bool truncated)
    {
        Tokens = tokens;
        Hits = hits;
        LoadedCount = loadedCount;
        SearchedCount = searchedCount;
        Truncated = truncated;
    }

    /// <summary>Whitespace-separated tokens extracted from the query (AND semantics).</summary>
    public IReadOnlyList<string> Tokens { get; }
    public IReadOnlyList<MessageSearchHit> Hits { get; }
    /// <summary>All loaded messages in the snapshot (for the "仅搜索已加载的 N 条消息" hint).</summary>
    public int LoadedCount { get; }
    /// <summary>User/assistant messages with non-empty text that were actually scanned.</summary>
    public int SearchedCount { get; }
    /// <summary>True when a text-length cap or the per-message occurrence cap trimmed the result.</summary>
    public bool Truncated { get; }
    public bool HasQuery => Tokens.Count > 0;
}

/// <summary>
/// One message's cached normalization for <see cref="MessageSearch.SearchCached"/>: reusable only
/// while <see cref="Content"/> is the same string instance and <see cref="Role"/> matches.
/// </summary>
public readonly record struct MessageSearchTextCacheEntry(
    string Content,
    MessageRole Role,
    string Normalized,
    bool Truncated);

/// <summary>
/// Pure in-conversation message search over the already-loaded <see cref="CopilotMessage"/>
/// window (no UI, no network, no history fetch). Multi-token AND semantics match
/// <see cref="SessionSearch"/>: every whitespace-separated token must appear in the message.
/// Assistant text is searched after <see cref="MarkdownInline.ToPlainText"/> (same source as the
/// copy-as-plain-text button); user text is searched verbatim because the user bubble renders
/// raw text. Tool rows are skipped (rendered collapsed and truncated by the transcript loader).
/// </summary>
public static class MessageSearch
{
    /// <summary>Max occurrences recorded per message (long tool/assistant output cannot blow up memory).</summary>
    public const int MaxHitsPerMessage = 50;
    /// <summary>Max characters scanned per message after normalization.</summary>
    public const int MaxTextChars = 100_000;
    public const int SnippetBefore = 24;
    public const int SnippetAfter = 48;

    /// <summary>Empty-result hint text: the search only covers the loaded window.</summary>
    public static string EmptyHint(int loadedCount) => $"仅搜索已加载的 {loadedCount} 条消息";

    public static MessageSearchResult Search(
        IReadOnlyList<CopilotMessage>? messages,
        string? query,
        bool caseSensitive = false)
        => SearchCore(messages, query, caseSensitive, null);

    /// <summary>
    /// Same as <see cref="Search"/> but reuses per-message normalized text from a caller-owned
    /// cache keyed by <see cref="CopilotMessage.Id"/>. An entry is reused only when the message's
    /// current <see cref="CopilotMessage.Content"/> is the exact same string instance (a streaming
    /// append drops the snapshot, so the next read yields a new reference) and the role matches;
    /// otherwise the message is re-normalized and its entry replaced. The cache only accelerates
    /// the scan and can never change the result.
    /// </summary>
    public static MessageSearchResult SearchCached(
        IReadOnlyList<CopilotMessage>? messages,
        string? query,
        IDictionary<string, MessageSearchTextCacheEntry>? cache,
        bool caseSensitive = false)
    {
        PruneCache(cache, messages);
        return SearchCore(messages, query, caseSensitive, cache);
    }

    /// <summary>
    /// Drops cache entries for messages that are no longer in the snapshot (replay truncation,
    /// session reload): stale entries would otherwise pin the old Content strings in memory until
    /// the search bar closes. Safe to call on every search; the cache is only an accelerator.
    /// </summary>
    public static void PruneCache(
        IDictionary<string, MessageSearchTextCacheEntry>? cache,
        IReadOnlyList<CopilotMessage>? messages)
    {
        if (cache == null || cache.Count == 0) return;
        if (messages == null || messages.Count == 0)
        {
            cache.Clear();
            return;
        }
        var live = new HashSet<string>(StringComparer.Ordinal);
        for (var i = 0; i < messages.Count; i++)
        {
            var id = messages[i]?.Id;
            if (!string.IsNullOrEmpty(id)) live.Add(id!);
        }
        List<string>? stale = null;
        foreach (var id in cache.Keys)
        {
            if (!live.Contains(id)) (stale ??= new List<string>()).Add(id);
        }
        if (stale == null) return;
        foreach (var id in stale) cache.Remove(id);
    }

    private static MessageSearchResult SearchCore(
        IReadOnlyList<CopilotMessage>? messages,
        string? query,
        bool caseSensitive,
        IDictionary<string, MessageSearchTextCacheEntry>? cache)
    {
        var tokens = DeduplicateTokens(Tokenize(query), caseSensitive, out var tokensCapped);
        var loadedCount = messages?.Count ?? 0;
        // A query with more than MaxTokens distinct tokens is silently narrowed to the first
        // MaxTokens; surface that through Truncated so the UI can warn about partial matching.
        var truncated = tokensCapped;
        if (messages == null || messages.Count == 0 || tokens.Count == 0)
        {
            return new MessageSearchResult(tokens, Array.Empty<MessageSearchHit>(), loadedCount, 0, truncated);
        }

        var comparison = caseSensitive ? StringComparison.Ordinal : StringComparison.OrdinalIgnoreCase;
        var pending = new List<PendingHit>();
        var searchedCount = 0;

        for (var i = 0; i < messages.Count; i++)
        {
            var message = messages[i];
            if (message == null) continue;
            if (message.Role is not (MessageRole.User or MessageRole.Assistant)) continue;
            var content = message.Content ?? "";
            var id = message.Id;
            string text;
            if (cache != null && !string.IsNullOrEmpty(id)
                && cache.TryGetValue(id, out var cached)
                && cached.Role == message.Role
                && ReferenceEquals(cached.Content, content))
            {
                text = cached.Normalized;
                if (cached.Truncated) truncated = true;
            }
            else
            {
                // Cap the raw input *before* markdown stripping/whitespace collapsing so a huge
                // message cannot make the regex-heavy normalization run over megabytes (the cap
                // must bound work, not just the final string).
                var raw = content;
                var messageTruncated = false;
                if (raw.Length > MaxTextChars)
                {
                    raw = raw[..MaxTextChars];
                    messageTruncated = true;
                }
                text = NormalizeText(raw, message.Role);
                if (text.Length > MaxTextChars)
                {
                    text = text[..MaxTextChars];
                    messageTruncated = true;
                }
                if (cache != null && !string.IsNullOrEmpty(id))
                {
                    cache[id] = new MessageSearchTextCacheEntry(content, message.Role, text, messageTruncated);
                }
                if (messageTruncated) truncated = true;
            }
            if (text.Length == 0) continue;
            searchedCount++;

            if (!ContainsAllTokens(text, tokens, comparison)) continue;

            // Collect occurrences of every token (bounded by MaxHitsPerMessage + 1 each so a
            // pathological repeated character cannot allocate unbounded lists before the merge).
            var found = new List<(int Start, int Length)>();
            foreach (var token in tokens)
            {
                var pos = 0;
                var count = 0;
                while (count <= MaxHitsPerMessage && pos <= text.Length - token.Length)
                {
                    var idx = text.IndexOf(token, pos, comparison);
                    if (idx < 0) break;
                    found.Add((idx, token.Length));
                    count++;
                    pos = idx + token.Length;
                }
            }
            found.Sort(static (a, b) =>
            {
                var byStart = a.Start.CompareTo(b.Start);
                return byStart != 0 ? byStart : b.Length.CompareTo(a.Length);
            });

            var lastEnd = -1;
            var kept = 0;
            foreach (var (start, length) in found)
            {
                if (start < lastEnd) continue; // overlapping occurrence already covered by a longer token
                lastEnd = start + length;
                if (kept == MaxHitsPerMessage)
                {
                    truncated = true;
                    break;
                }
                var (snippet, snippetStart, snippetLength) = MakeSnippet(text, start, length);
                pending.Add(new PendingHit(
                    message.Id, message.Role, i, start, length, snippet, snippetStart, snippetLength));
                kept++;
            }
        }

        if (pending.Count == 0)
        {
            return new MessageSearchResult(tokens, Array.Empty<MessageSearchHit>(), loadedCount, searchedCount, truncated);
        }

        var total = pending.Count;
        var hits = new List<MessageSearchHit>(total);
        for (var i = 0; i < total; i++)
        {
            var p = pending[i];
            hits.Add(new MessageSearchHit(
                p.MessageId, p.Role, p.MessageIndex, i, total,
                p.Start, p.Length, p.Snippet, p.SnippetStart, p.SnippetLength));
        }
        return new MessageSearchResult(tokens, hits, loadedCount, searchedCount, truncated);
    }

    public const int MaxTokens = 16;

    /// <summary>Deduplicates query tokens (so "合同 合同 合同…" doesn't multiply scanning) and caps
    /// the list so a pathological pasted query stays bounded.</summary>
    private static List<string> DeduplicateTokens(List<string> tokens, bool caseSensitive, out bool capped)
    {
        capped = false;
        var seen = new HashSet<string>(caseSensitive ? StringComparer.Ordinal : StringComparer.OrdinalIgnoreCase);
        var result = new List<string>(tokens.Count);
        foreach (var token in tokens)
        {
            if (seen.Add(token))
            {
                if (result.Count >= MaxTokens)
                {
                    capped = true;
                    break;
                }
                result.Add(token);
            }
        }
        return result;
    }

    /// <summary>Whitespace-separated tokens (same splitting rule as <see cref="SessionSearch"/>).</summary>
    public static List<string> Tokenize(string? query)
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

    /// <summary>
    /// Normalized search text for one message: assistant markdown is stripped with
    /// <see cref="MarkdownInline.ToPlainText"/> (mirroring the copy-as-plain-text action), user
    /// text is kept verbatim; whitespace runs are collapsed to single spaces so snippets are
    /// single-line and offsets are stable. Not length-capped: <see cref="Search"/> truncates the
    /// raw content to <see cref="MaxTextChars"/> *before* stripping (which bounds the regex work
    /// but can cut a markdown construct in half at the 100k boundary), so for messages longer
    /// than that the two texts differ only in the tail.
    /// </summary>
    public static string NormalizeSearchText(CopilotMessage message)
        => message == null ? "" : NormalizeText(message.Content ?? "", message.Role);

    private static string NormalizeText(string raw, MessageRole role)
    {
        if (role == MessageRole.Assistant)
        {
            try
            {
                raw = MarkdownInline.ToPlainText(raw);
            }
            catch (Exception)
            {
                // Malformed markdown must never break search; fall back to raw text.
            }
        }
        return CollapseWhitespace(raw);
    }

    private static bool ContainsAllTokens(string text, List<string> tokens, StringComparison comparison)
    {
        foreach (var token in tokens)
        {
            if (text.IndexOf(token, comparison) < 0) return false;
        }
        return true;
    }

    private static string CollapseWhitespace(string text)
    {
        if (text.Length == 0) return "";
        var sb = new System.Text.StringBuilder(text.Length);
        var pendingSpace = false;
        foreach (var ch in text)
        {
            if (char.IsWhiteSpace(ch))
            {
                if (sb.Length > 0) pendingSpace = true;
                continue;
            }
            if (pendingSpace)
            {
                sb.Append(' ');
                pendingSpace = false;
            }
            sb.Append(ch);
        }
        return sb.ToString();
    }

    private static (string Snippet, int HighlightStart, int HighlightLength) MakeSnippet(string text, int start, int length)
    {
        var from = Math.Max(0, start - SnippetBefore);
        var to = Math.Min(text.Length, start + length + SnippetAfter);
        var lead = from > 0 ? 1 : 0;
        var snippet = (from > 0 ? "…" : "") + text[from..to] + (to < text.Length ? "…" : "");
        return (snippet, lead + (start - from), length);
    }

    private readonly record struct PendingHit(
        string MessageId,
        MessageRole Role,
        int MessageIndex,
        int Start,
        int Length,
        string Snippet,
        int SnippetStart,
        int SnippetLength);
}

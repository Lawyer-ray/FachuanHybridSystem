namespace Fachuan.Core;

/// <summary>
/// Streaming text pacing, a 1:1 port of the frontend's
/// <c>frontend/src/features/copilot/lib/smooth-stream.ts</c> (PIT-007):
/// token arrivals from the backend are bursty, so the visible text is a prefix
/// that catches up to the full text in ~30Hz steps instead of jumping whole
/// bursts into the Markdown parser.
///
/// Hard invariant: <see cref="NextStreamCut"/> is always at a code-point
/// boundary and never cuts a table row in half — the returned index is always
/// in <c>[from, full.Length]</c>, so <c>full[..cut]</c> is always a prefix.
/// </summary>
public static class SmoothStream
{
    /// <summary>Minimum code points released per tick.</summary>
    public const int MinStep = 2;

    /// <summary>Release 1/8 of the backlog per tick: more backlog → faster catch-up.</summary>
    public const int BacklogDivisor = 8;

    /// <summary>Jump straight to the end when backlog exceeds this (not worth pacing).</summary>
    public const int JumpBacklog = 2000;

    /// <summary>Disable pacing for very long replies (re-parsing Markdown each tick is too costly).</summary>
    public const int MaxLength = 8000;

    /// <summary>
    /// Advance <paramref name="count"/> code points from <paramref name="from"/>
    /// (UTF-16 index). Surrogate pairs count as one code point and are never split.
    /// </summary>
    public static int AdvanceCodePoints(string text, int from, int count)
    {
        if (count <= 0) return Math.Min(Math.Max(0, from), text.Length);
        var pos = Math.Max(0, from);
        var left = count;
        while (left > 0 && pos < text.Length)
        {
            var code = text[pos];
            var isHigh = code >= 0xD800 && code <= 0xDBFF;
            var next = pos + 1;
            var paired = isHigh && next < text.Length && text[next] >= 0xDC00 && text[next] <= 0xDFFF;
            pos = paired ? pos + 2 : pos + 1;
            left -= 1;
        }
        return pos;
    }

    /// <summary>
    /// Next visible prefix length (UTF-16 index) given the full text and how much
    /// is currently displayed. Step grows with backlog. Cuts landing inside a
    /// table row snap to the row boundary so a half-written table never flashes
    /// as a paragraph.
    /// </summary>
    public static int NextStreamCut(string full, int from)
    {
        var start = Math.Max(0, Math.Min(from, full.Length));
        var backlog = full.Length - start;
        if (backlog <= 0) return full.Length;

        var step = Math.Max(MinStep, (int)Math.Ceiling(backlog / (double)BacklogDivisor));
        var cut = AdvanceCodePoints(full, start, step);
        if (cut >= full.Length) return full.Length;

        var lineStart = full.LastIndexOf('\n', Math.Max(0, cut - 1)) + 1;
        var line = full[lineStart..];
        if (!IsTableRow(line)) return cut;

        var newlineAt = full.IndexOf('\n', lineStart);
        if (newlineAt < 0) return Math.Max(start, lineStart);
        var lineEnd = newlineAt + 1;
        return cut <= lineEnd ? lineEnd : cut;
    }

    /// <summary>True when pacing should be active (frontend SMOOTH_STREAM_MAX_LENGTH guard).</summary>
    public static bool ShouldPace(string full) => full.Length <= MaxLength;

    /// <summary>Length-only pacing check for a streaming message (never materializes the text).</summary>
    public static bool ShouldPace(CopilotMessage message) => message.ContentLength <= MaxLength;

    /// <summary>
    /// Allocation-free twin of <see cref="AdvanceCodePoints(string, int, int)"/> that walks the
    /// message buffer through <see cref="CopilotMessage.ContentCharAt"/>.
    /// </summary>
    public static int AdvanceCodePoints(CopilotMessage message, int from, int count)
    {
        var length = message.ContentLength;
        if (count <= 0) return Math.Min(Math.Max(0, from), length);
        var pos = Math.Max(0, from);
        var left = count;
        while (left > 0 && pos < length)
        {
            var code = message.ContentCharAt(pos);
            var isHigh = code >= 0xD800 && code <= 0xDBFF;
            var next = pos + 1;
            var paired = isHigh && next < length && message.ContentCharAt(next) >= 0xDC00 && message.ContentCharAt(next) <= 0xDFFF;
            pos = paired ? pos + 2 : pos + 1;
            left -= 1;
        }
        return pos;
    }

    /// <summary>
    /// Allocation-free twin of <see cref="NextStreamCut(string, int)"/>: identical cut positions
    /// (code-point safe, table rows snap to line boundaries) but reads the message buffer
    /// directly instead of requiring the UI thread to materialize the whole answer. The text can
    /// grow concurrently (store thread appends): out-of-range reads yield '\0' and simply cut at
    /// the current length.
    /// </summary>
    public static int NextStreamCut(CopilotMessage message, int from)
    {
        var fullLength = message.ContentLength;
        var start = Math.Max(0, Math.Min(from, fullLength));
        var backlog = fullLength - start;
        if (backlog <= 0) return fullLength;

        var step = Math.Max(MinStep, (int)Math.Ceiling(backlog / (double)BacklogDivisor));
        var cut = AdvanceCodePoints(message, start, step);
        var liveLength = message.ContentLength;
        if (cut >= liveLength) return liveLength;

        var lineStart = message.ContentLastIndexOf('\n', Math.Max(0, cut - 1)) + 1;
        if (!IsTableRow(message, lineStart)) return cut;

        var newlineAt = message.ContentIndexOf('\n', lineStart);
        if (newlineAt < 0) return Math.Max(start, lineStart);
        var lineEnd = newlineAt + 1;
        return cut <= lineEnd ? lineEnd : cut;
    }

    /// <summary>
    /// Allocation-free twin of <see cref="NextVisible(string, string)"/>: returns the UTF-16
    /// length the UI should render this tick. Callers then slice only that prefix with
    /// <see cref="CopilotMessage.SnapshotPrefix"/>.
    /// </summary>
    public static int NextVisibleLength(CopilotMessage message, string? displayed)
    {
        displayed ??= "";
        var fullLength = message.ContentLength;
        if (fullLength > MaxLength) return fullLength;
        if (displayed.Length == 0 || message.ContentStartsWith(displayed))
        {
            var backlog = fullLength - displayed.Length;
            if (backlog > JumpBacklog) return fullLength;
            var cut = NextStreamCut(message, displayed.Length);
            return cut <= displayed.Length ? displayed.Length : cut;
        }
        return fullLength;
    }

    /// <summary>
    /// Message-aware <see cref="NextVisible(string, string)"/>: same result as passing
    /// <c>message.Content</c>, but a paced tick that reveals only part of the text slices just
    /// that prefix and never materializes the full answer (audit R1 T4).
    /// </summary>
    public static string NextVisible(CopilotMessage message, string? displayed)
    {
        displayed ??= "";
        var target = NextVisibleLength(message, displayed);
        // target == full length covers every "show the whole text" branch (pacing off, backlog
        // jump, rewritten snapshot), including the shrink case where full is shorter than the
        // previously displayed text.
        if (target >= message.ContentLength) return message.SnapshotPrefix(message.ContentLength);
        if (target <= displayed.Length) return displayed;
        return message.SnapshotPrefix(target);
    }

    private static bool IsTableRow(CopilotMessage message, int lineStart)
    {
        var length = message.ContentLength;
        var i = lineStart;
        while (i < length && (message.ContentCharAt(i) == ' ' || message.ContentCharAt(i) == '\t')) i++;
        return i < length && message.ContentCharAt(i) == '|';
    }

    /// <summary>
    /// Given the currently displayed prefix and the new full text, return the text
    /// the UI should render this tick. Falls back to the full text whenever the
    /// prefix invariant broke (snapshot rewrite) or pacing is off.
    /// </summary>
    public static string NextVisible(string full, string displayed)
    {
        if (!ShouldPace(full)) return full;
        if (displayed.Length == 0 || full.StartsWith(displayed, StringComparison.Ordinal))
        {
            var backlog = full.Length - displayed.Length;
            if (backlog > JumpBacklog) return full;
            var cut = NextStreamCut(full, displayed.Length);
            return cut <= displayed.Length ? displayed : full[..cut];
        }
        return full;
    }

    private static bool IsTableRow(string line)
    {
        var i = 0;
        while (i < line.Length && (line[i] == ' ' || line[i] == '\t')) i++;
        return i < line.Length && line[i] == '|';
    }
}

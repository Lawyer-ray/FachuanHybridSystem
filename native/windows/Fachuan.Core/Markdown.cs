namespace Fachuan.Core;

public sealed record MarkdownListItem(string Text, int Indent = 0, bool? Checked = null);

/// <summary>Column alignment for pipe tables (from the separator row's colons).</summary>
public enum TableAlign { Left, Center, Right }

/// <summary>Block-level Markdown blocks, mirroring the macOS <c>MarkdownBlock</c>.</summary>
public abstract record MarkdownBlock
{
    public sealed record Heading(int Level, string Text) : MarkdownBlock;
    public sealed record Paragraph(string Text) : MarkdownBlock;
    public sealed record Code(string Language, string Text) : MarkdownBlock;
    public sealed record Table(IReadOnlyList<string> Header, IReadOnlyList<IReadOnlyList<string>> Rows,
        IReadOnlyList<TableAlign>? Align = null) : MarkdownBlock;
    public sealed record Bullet(IReadOnlyList<string> Items, IReadOnlyList<MarkdownListItem>? RichItems = null) : MarkdownBlock;
    public sealed record Numbered(IReadOnlyList<string> Items, IReadOnlyList<MarkdownListItem>? RichItems = null, int Start = 1) : MarkdownBlock;
    public sealed record Quote(string Text) : MarkdownBlock;
    public sealed record Divider : MarkdownBlock;
}

/// <summary>
/// Incremental block-level parse cache (mirrors Apple <c>MarkdownBlockCache.swift</c>).
/// During streaming, all blocks before the active trailing block are immutable once the
/// text grows monotonically; callers can keep previously constructed UI nodes for the
/// stable prefix and only rebuild the trailing block.
/// </summary>
public sealed class MarkdownBlockCache
{
    private string _lastText = "";
    private string _lastNorm = "";
    private bool _lastStreaming;
    private IReadOnlyList<MarkdownBlock> _lastBlocks = Array.Empty<MarkdownBlock>();
    private IReadOnlyList<int> _lastStarts = Array.Empty<int>();
    private bool _hasStringState;
    // Message-backed incremental state (audit R1 T4): when the caller passes a CopilotMessage we
    // can trust AppendContent-only growth (ContentResets unchanged, length monotonic) and re-read
    // just the trailing block instead of materializing and re-comparing the whole answer each tick.
    private bool _hasMessageState;
    private long _lastContentVersion = -1;
    private long _lastContentResets = -1;
    private int _lastContentLength = -1;
    private bool _lastTailStable;

    // True when the block starting at `start` begins the document or begins right after a blank
    // line. Such a boundary cannot be invalidated by appending text at the end, because every
    // block before it was already terminated by that blank line (a Table ended by a blank line
    // can no longer absorb later rows, a lookahead-based paragraph/table split only looks inside
    // the tail, etc.). Anything else (e.g. "para\n| a | b |\n|---|---|x" where appending "x"
    // turns a Table back into paragraph text, or a Table that absorbs a trailing "1 |" line)
    // must fall back to a full parse.
    private static bool IsStableBlockStart(string norm, int start)
    {
        if (start <= 0) return true;
        if (start >= norm.Length || norm[start - 1] != '\n') return false;
        // The line that ends right before `start` must be blank (only spaces/tabs).
        var i = start - 2;
        while (i >= 0 && (norm[i] == ' ' || norm[i] == '\t')) i--;
        return i < 0 || norm[i] == '\n';
    }

    /// <summary>
    /// Message-backed streaming parse (audit R1 T4): avoids materializing <c>Content</c> on every
    /// 30Hz tick. Reuses the cached blocks when the message's O(1) <see cref="CopilotMessage.ContentVersion"/>
    /// did not move, and while streaming only re-parses the trailing block from the live buffer
    /// whenever the text grew via <see cref="CopilotMessage.AppendContent"/> alone. Falls back to
    /// the full parse on whole-text rewrites (<see cref="CopilotMessage.ContentResets"/>) and CRLF
    /// content (normalization would shift offsets); the result always equals
    /// <c>Parse(message.Content, streaming)</c>.
    /// </summary>
    public IReadOnlyList<MarkdownBlock> Parse(CopilotMessage message, bool streaming)
    {
        var version = message.ContentVersion;
        var resets = message.ContentResets;
        var length = message.ContentLength;
        if (_hasMessageState && _lastContentVersion == version && _lastStreaming == streaming)
        {
            return _lastBlocks;
        }
        if (streaming && _lastStreaming && _hasMessageState && _lastBlocks.Count > 0
            && _lastStarts.Count == _lastBlocks.Count
            && resets == _lastContentResets
            && length > _lastContentLength
            && _lastTailStable
            && !message.ContentContains('\r'))
        {
            var tailStart = _lastStarts[^1];
            if (tailStart >= 0 && tailStart <= length)
            {
                var tail = message.ContentSlice(tailStart, length - tailStart);
                var parsedTail = MarkdownParser.ParseNormalized(tail, streaming: true);
                if (parsedTail.Blocks.Count > 0)
                {
                    var k = _lastBlocks.Count - 1;
                    var tailLastStart = parsedTail.Starts[^1];
                    // Stability of the new trailing block: if it still starts at the tail start
                    // (single block) the previous stable boundary carries over; otherwise the
                    // blank-line lookback is fully inside the tail slice. Identical to running
                    // IsStableBlockStart over the full normalized text.
                    var nextTailStable = tailLastStart == 0 || IsStableBlockStart(tail, tailLastStart);
                    var combined = new List<MarkdownBlock>(k + parsedTail.Blocks.Count);
                    for (var i = 0; i < k; i++) combined.Add(_lastBlocks[i]);
                    combined.AddRange(parsedTail.Blocks);
                    var starts = new List<int>(k + parsedTail.Starts.Count);
                    for (var i = 0; i < k; i++) starts.Add(_lastStarts[i]);
                    foreach (var st in parsedTail.Starts) starts.Add(tailStart + st);
                    _lastBlocks = combined;
                    _lastStarts = starts;
                    _lastContentVersion = version;
                    _lastContentResets = resets;
                    _lastContentLength = length;
                    _lastTailStable = nextTailStable;
                    _lastStreaming = streaming;
                    // The string cache no longer mirrors the parsed text: force the next string
                    // overload call to re-parse instead of trusting a stale _lastText/_lastNorm.
                    _hasStringState = false;
                    _lastText = "";
                    _lastNorm = "";
                    return _lastBlocks;
                }
            }
        }
        var text = message.Content;
        _hasMessageState = false;
        _hasStringState = false;
        _lastText = "";
        _lastNorm = "";
        var blocks = Parse(text, streaming);
        _hasMessageState = true;
        _lastContentVersion = version;
        _lastContentResets = resets;
        _lastContentLength = text.Length;
        _lastTailStable = _lastBlocks.Count == 0 || _lastStarts.Count != _lastBlocks.Count
            || IsStableBlockStart(_lastNorm, _lastStarts[^1]);
        return blocks;
    }

    public IReadOnlyList<MarkdownBlock> Parse(string text, bool streaming)
    {
        if (_hasStringState && _lastText == text && _lastStreaming == streaming)
        {
            return _lastBlocks;
        }
        if (_hasMessageState)
        {
            _hasMessageState = false;
        }
        var norm = (text ?? "").Replace("\r\n", "\n");
        // Incremental append fast path: while streaming the text only grows at the end, so when
        // the previous trailing block started after a blank line (a stable boundary) every block
        // before it is final and only that tail block can change (grow, gain lines, a streaming
        // table tail gaining a separator). Re-parse from the tail block's start and reuse all
        // earlier block instances — which also makes StablePrefixCount's ReferenceEquals fast
        // path O(1) per prefix block. Any rewrite, shrink, non-prefix edit, streaming flip or
        // unstable boundary falls back to a full parse.
        if (streaming && _lastStreaming && _lastBlocks.Count > 0 && _lastStarts.Count == _lastBlocks.Count
            && norm.Length > _lastNorm.Length
            && norm.AsSpan(0, _lastNorm.Length).SequenceEqual(_lastNorm))
        {
            var k = _lastBlocks.Count - 1;
            var tailStart = _lastStarts[k];
            if (IsStableBlockStart(_lastNorm, tailStart))
            {
                var parsedTail = MarkdownParser.ParseNormalized(norm[tailStart..], streaming: true);
                if (parsedTail.Blocks.Count > 0)
                {
                    var combined = new List<MarkdownBlock>(k + parsedTail.Blocks.Count);
                    for (var i = 0; i < k; i++) combined.Add(_lastBlocks[i]);
                    combined.AddRange(parsedTail.Blocks);
                    var starts = new List<int>(k + parsedTail.Starts.Count);
                    for (var i = 0; i < k; i++) starts.Add(_lastStarts[i]);
                    foreach (var st in parsedTail.Starts) starts.Add(tailStart + st);
                    _lastBlocks = combined;
                    _lastStarts = starts;
                    _lastNorm = norm;
                    _lastText = text ?? "";
                    _lastStreaming = streaming;
                    _hasStringState = true;
                    return _lastBlocks;
                }
            }
        }
        var parsed = MarkdownParser.ParseNormalized(norm, streaming);
        _lastBlocks = parsed.Blocks;
        _lastStarts = parsed.Starts;
        _lastNorm = norm;
        _lastText = text ?? "";
        _lastStreaming = streaming;
        _hasStringState = true;
        return _lastBlocks;
    }

    /// <summary>
    /// Number of leading blocks identical to the previous parse result.
    /// The UI renderer can keep existing visual nodes for indices <c>[0, count)</c>
    /// and only patch/append from <c>count</c> onwards.
    /// </summary>
    public static int StablePrefixCount(IReadOnlyList<MarkdownBlock> previous, IReadOnlyList<MarkdownBlock> current)
    {
        var limit = Math.Min(previous.Count, current.Count);
        var i = 0;
        while (i < limit && BlockEquals(previous[i], current[i])) i++;
        return i;
    }

    public static bool BlockEquals(MarkdownBlock a, MarkdownBlock b)
    {
        if (ReferenceEquals(a, b)) return true;
        if (a.GetType() != b.GetType()) return false;
        return (a, b) switch
        {
            (MarkdownBlock.Heading ha, MarkdownBlock.Heading hb) => ha.Level == hb.Level && ha.Text == hb.Text,
            (MarkdownBlock.Paragraph pa, MarkdownBlock.Paragraph pb) => pa.Text == pb.Text,
            (MarkdownBlock.Code ca, MarkdownBlock.Code cb) => ca.Language == cb.Language && ca.Text == cb.Text,
            (MarkdownBlock.Quote qa, MarkdownBlock.Quote qb) => qa.Text == qb.Text,
            (MarkdownBlock.Divider, MarkdownBlock.Divider) => true,
            (MarkdownBlock.Bullet ba, MarkdownBlock.Bullet bb) => ListEquals(ba.Items, bb.Items) && RichListEquals(ba.RichItems, bb.RichItems),
            (MarkdownBlock.Numbered na, MarkdownBlock.Numbered nb) => na.Start == nb.Start && ListEquals(na.Items, nb.Items) && RichListEquals(na.RichItems, nb.RichItems),
            (MarkdownBlock.Table ta, MarkdownBlock.Table tb) => TableEquals(ta, tb),
            _ => false,
        };
    }

    private static bool ListEquals(IReadOnlyList<string> a, IReadOnlyList<string> b)
    {
        if (a.Count != b.Count) return false;
        for (var i = 0; i < a.Count; i++)
        {
            if (a[i] != b[i]) return false;
        }
        return true;
    }

    private static bool RichListEquals(IReadOnlyList<MarkdownListItem>? a, IReadOnlyList<MarkdownListItem>? b)
    {
        if (a == null && b == null) return true;
        if (a == null || b == null || a.Count != b.Count) return false;
        for (var i = 0; i < a.Count; i++)
        {
            if (a[i] != b[i]) return false;
        }
        return true;
    }

    private static bool TableEquals(MarkdownBlock.Table a, MarkdownBlock.Table b)
    {
        if (!ListEquals(a.Header, b.Header) || a.Rows.Count != b.Rows.Count) return false;
        for (var i = 0; i < a.Rows.Count; i++)
        {
            if (!ListEquals(a.Rows[i], b.Rows[i])) return false;
        }
        var aa = a.Align;
        var ba = b.Align;
        if (aa == null && ba == null) return true;
        if (aa == null || ba == null || aa.Count != ba.Count) return false;
        for (var i = 0; i < aa.Count; i++)
        {
            if (aa[i] != ba[i]) return false;
        }
        return true;
    }
}

/// <summary>
/// Block parser matching <c>FachuanKitUI/MarkdownContentView.swift</c> (headings,
/// fenced code, tables incl. the streaming partial table tail PIT-009, lists,
/// quotes, dividers, paragraphs).
/// </summary>
public static class MarkdownParser
{
    public static IReadOnlyList<MarkdownBlock> Parse(string? text, bool streaming = false)
        => ParseWithStarts(text, streaming).Blocks;

    /// <summary>
    /// Same as <see cref="Parse"/> but also returns each block's starting char offset into the
    /// CRLF-normalized text. <see cref="MarkdownBlockCache"/> uses the last block's offset to
    /// re-parse only the trailing block while a streamed answer grows (pure append).
    /// </summary>
    internal static (IReadOnlyList<MarkdownBlock> Blocks, IReadOnlyList<int> Starts) ParseWithStarts(
        string? text,
        bool streaming = false)
        => ParseNormalized((text ?? "").Replace("\r\n", "\n"), streaming);

    /// <summary>
    /// Core parser over text that is already CRLF-normalized. <see cref="MarkdownBlockCache"/>
    /// calls this directly with a tail sliced from normalized text: running the CRLF replace a
    /// second time would eat a leftover '\r' in "\r\r\n" and make the incremental result differ
    /// from a full parse.
    /// </summary>
    internal static (IReadOnlyList<MarkdownBlock> Blocks, IReadOnlyList<int> Starts) ParseNormalized(
        string norm,
        bool streaming = false)
    {
        var lines = norm.Split('\n');
        var lineStart = new int[lines.Length];
        var running = 0;
        for (var i = 0; i < lines.Length; i++)
        {
            lineStart[i] = running;
            running += lines[i].Length + 1;
        }
        var blocks = new List<MarkdownBlock>();
        var starts = new List<int>();
        var index = 0;

        (string Marker, string Language)? Fence(string line)
        {
            var t = line.Trim();
            if (t.Length < 3 || (t[0] != '`' && t[0] != '~')) return null;
            var ch = t[0];
            var run = 0;
            while (run < t.Length && t[run] == ch) run++;
            if (run < 3) return null;
            var marker = new string(ch, run);
            var rest = t[run..].Trim();
            // Backtick info strings may not contain backticks (CommonMark); tilde info may.
            if (ch == '`' && rest.Contains('`')) return null;
            return (marker, rest);
        }

        static bool IsTableSeparator(string line)
        {
            var t = line.Trim();
            if (!t.Contains('|') || !t.Contains('-')) return false;
            var without = t.Replace("|", "").Replace(" ", "");
            return without.Length > 0 && without.All(c => c == '-' || c == ':');
        }

        static List<string> SplitRow(string line)
        {
            var v = line.Trim();
            if (v.StartsWith('|')) v = v[1..];
            // Only drop the trailing pipe when it is a real delimiter, not an escaped "\|".
            if (v.EndsWith('|') && !v.EndsWith("\\|")) v = v[..^1];
            var cells = new List<string>();
            var current = new System.Text.StringBuilder();
            var codeRun = 0; // >0 = inside a code span opened by that many backticks
            for (var i = 0; i < v.Length; i++)
            {
                var ch = v[i];
                if (ch == '\\' && codeRun == 0 && i + 1 < v.Length && v[i + 1] == '|')
                {
                    current.Append('|');
                    i++;
                    continue;
                }
                if (ch == '`')
                {
                    var run = 1;
                    while (i + run < v.Length && v[i + run] == '`') run++;
                    if (codeRun == 0) codeRun = run;
                    else if (codeRun == run) codeRun = 0;
                    current.Append(v, i, run);
                    i += run - 1;
                    continue;
                }
                if (ch == '|' && codeRun == 0)
                {
                    cells.Add(current.ToString().Trim());
                    current.Clear();
                    continue;
                }
                current.Append(ch);
            }
            cells.Add(current.ToString().Trim());
            return cells;
        }

        static List<TableAlign> ParseAlign(string separatorLine)
        {
            var cells = SplitRow(separatorLine);
            var aligns = new List<TableAlign>(cells.Count);
            foreach (var cell in cells)
            {
                var c = cell.Trim();
                var left = c.StartsWith(':');
                var right = c.EndsWith(':');
                aligns.Add(left && right ? TableAlign.Center : right ? TableAlign.Right : TableAlign.Left);
            }
            return aligns;
        }

        // Precompute the last non-blank line once (O(n)) so the streaming-table tail check is O(1)
        // instead of slicing + scanning the remainder for every blank line (was O(n^2)).
        var lastNonBlank = -1;
        for (var k = 0; k < lines.Length; k++)
        {
            if (lines[k].Trim().Length > 0) lastNonBlank = k;
        }

        bool IsStreamingTableTail(int start)
        {
            if (!streaming || start >= lines.Length) return false;
            var first = lines[start].Trim();
            if (!first.StartsWith('|') || first.Length < 2) return false;
            var cursor = start;
            while (cursor < lines.Length)
            {
                var candidate = lines[cursor].Trim();
                if (candidate.Length == 0)
                {
                    // Trailing blank lines from a final newline can stay; an interior blank ends the block.
                    return lastNonBlank <= cursor;
                }
                if (!candidate.Contains('|')) return false;
                cursor++;
            }
            return true;
        }

        while (index < lines.Length)
        {
            var line = lines[index];
            var trimmed = line.Trim();

            if (trimmed.Length == 0)
            {
                index++;
                continue;
            }

            var blockLine = index;
            void AddBlock(MarkdownBlock block)
            {
                blocks.Add(block);
                starts.Add(lineStart[blockLine]);
            }

            // Fenced code block
            var fence = Fence(line);
            if (fence != null)
            {
                var code = new List<string>();
                index++;
                while (index < lines.Length)
                {
                    var candidate = lines[index].Trim();
                    var closeCh = fence.Value.Marker[0];
                    var closeRun = 0;
                    while (closeRun < candidate.Length && candidate[closeRun] == closeCh) closeRun++;
                    if (closeRun >= fence.Value.Marker.Length && candidate[closeRun..].Trim().Length == 0)
                    {
                        index++;
                        break;
                    }
                    code.Add(lines[index]);
                    index++;
                }
                AddBlock(new MarkdownBlock.Code(fence.Value.Language, string.Join("\n", code)));
                continue;
            }

            // Table: current line has | and next line is a separator
            if (trimmed.Contains('|') && index + 1 < lines.Length && IsTableSeparator(lines[index + 1]))
            {
                var header = SplitRow(line);
                var align = ParseAlign(lines[index + 1]);
                var rows = new List<IReadOnlyList<string>>();
                index += 2;
                while (index < lines.Length)
                {
                    var rowTrimmed = lines[index].Trim();
                    if (rowTrimmed.Length == 0 || !rowTrimmed.Contains('|')) break;
                    rows.Add(SplitRow(lines[index]));
                    index++;
                }
                AddBlock(new MarkdownBlock.Table(header, rows, align));
                continue;
            }

            // Streaming table tail without separator (PIT-009)
            if (IsStreamingTableTail(index))
            {
                var header = SplitRow(line);
                var rows = new List<IReadOnlyList<string>>();
                index++;
                while (index < lines.Length)
                {
                    var rowTrimmed = lines[index].Trim();
                    if (rowTrimmed.Length == 0) break;
                    rows.Add(SplitRow(lines[index]));
                    index++;
                }
                AddBlock(new MarkdownBlock.Table(header, rows));
                continue;
            }

            // Heading
            if (trimmed.StartsWith('#'))
            {
                var hashes = 0;
                while (hashes < trimmed.Length && trimmed[hashes] == '#') hashes++;
                if (hashes is >= 1 and <= 6)
                {
                    var rest = trimmed[hashes..];
                    if (rest.Length == 0 || rest[0] == ' ')
                    {
                        AddBlock(new MarkdownBlock.Heading(hashes, rest.Trim()));
                        index++;
                        continue;
                    }
                }
            }

            // Divider
            if (trimmed is "---" or "***" or "___")
            {
                AddBlock(new MarkdownBlock.Divider());
                index++;
                continue;
            }

            // Quote
            if (trimmed.StartsWith('>'))
            {
                var quote = new List<string>();
                while (index < lines.Length)
                {
                    var candidate = lines[index].Trim();
                    if (!candidate.StartsWith('>')) break;
                    quote.Add(candidate[1..].Trim());
                    index++;
                }
                AddBlock(new MarkdownBlock.Quote(string.Join("\n", quote)));
                continue;
            }

            // Bullet list (-, *, +, with optional leading indentation and [ ]/[x] task checkboxes)
            if (IsBulletLine(line, out _, out _, out _))
            {
                var items = new List<string>();
                var rich = new List<MarkdownListItem>();
                while (index < lines.Length && IsBulletLine(lines[index], out var item, out var indent, out var check))
                {
                    items.Add(item);
                    rich.Add(new MarkdownListItem(item, indent, check));
                    index++;
                }
                AddBlock(new MarkdownBlock.Bullet(items, rich));
                continue;
            }

            // Numbered list (1. / 1), with optional leading indentation)
            if (IsNumberedLine(line, out _, out _, out var firstNumber))
            {
                var items = new List<string>();
                var rich = new List<MarkdownListItem>();
                while (index < lines.Length && IsNumberedLine(lines[index], out var item, out var indent, out _))
                {
                    items.Add(item);
                    rich.Add(new MarkdownListItem(item, indent));
                    index++;
                }
                // Preserve the source start number: blank-line-separated "1./2./3." lists are parsed
                // as separate blocks and must keep their numbers instead of all restarting at 1.
                AddBlock(new MarkdownBlock.Numbered(items, rich, firstNumber));
                continue;
            }

            // Paragraph: accumulate consecutive non-blank lines until a block starter
            {
                var para = new List<string>();
                while (index < lines.Length)
                {
                    var t = lines[index].Trim();
                    if (t.Length == 0) break;
                    if (para.Count > 0 && StartsBlock(lines, index, Fence, IsTableSeparator)) break;
                    para.Add(lines[index]);
                    index++;
                }
                AddBlock(new MarkdownBlock.Paragraph(string.Join("\n", para)));
            }
        }

        return (blocks, starts);
    }

    private static bool StartsBlock(string[] lines, int index, Func<string, (string, string)?> fence, Func<string, bool> tableSep)
    {
        var t = lines[index].Trim();
        if (t.StartsWith("```", StringComparison.Ordinal) || t.StartsWith("~~~", StringComparison.Ordinal)) return true;
        if (t.StartsWith('#')) return true;
        if (t is "---" or "***" or "___") return true;
        if (t.StartsWith('>')) return true;
        if (IsBulletLine(lines[index], out _, out _, out _)) return true;
        if (IsNumberedLine(lines[index], out _, out _, out _)) return true;
        if (t.Contains('|') && index + 1 < lines.Length && tableSep(lines[index + 1])) return true;
        return false;
    }

    private static int LeadingIndentLevel(string rawLine)
    {
        var spaces = 0;
        foreach (var ch in rawLine)
        {
            if (ch == ' ') spaces++;
            else if (ch == '\t') spaces += 2;
            else break;
        }
        return Math.Min(spaces / 2, 4);
    }

    private static bool IsBulletLine(string rawLine, out string item, out int indent, out bool? check)
    {
        item = "";
        indent = LeadingIndentLevel(rawLine);
        check = null;
        var trimmed = rawLine.Trim();
        if (trimmed.Length < 2) return false;
        var c = trimmed[0];
        if (c is not ('-' or '*' or '+')) return false;
        if (trimmed[1] != ' ') return false;
        var body = trimmed[2..].Trim();
        if (body.StartsWith("[ ] ", StringComparison.Ordinal))
        {
            check = false;
            body = body[4..].Trim();
        }
        else if (body.StartsWith("[x] ", StringComparison.OrdinalIgnoreCase))
        {
            check = true;
            body = body[4..].Trim();
        }
        item = body;
        return true;
    }

    private static bool IsNumberedLine(string rawLine, out string item, out int indent, out int startNumber)
    {
        item = "";
        indent = LeadingIndentLevel(rawLine);
        startNumber = 1;
        var trimmed = rawLine.Trim();
        var i = 0;
        while (i < trimmed.Length && char.IsAsciiDigit(trimmed[i])) i++;
        if (i == 0 || i >= trimmed.Length || i > 9) return false;
        if (trimmed[i] != '.' && trimmed[i] != ')') return false;
        if (i + 1 >= trimmed.Length || trimmed[i + 1] != ' ') return false;
        if (int.TryParse(trimmed.AsSpan(0, i), System.Globalization.NumberStyles.None,
                System.Globalization.CultureInfo.InvariantCulture, out var n) && n > 0)
        {
            startNumber = n;
        }
        item = trimmed[(i + 2)..].Trim();
        return true;
    }
}

/// <summary>Inline span kinds for the inline parser.</summary>
public enum InlineStyle
{
    Normal,
    Bold,
    Italic,
    BoldItalic,
    Code,
    Strike,
    Link,
    Citation,
}

public sealed record InlineSpan(string Text, InlineStyle Style, string? Href = null, int? CiteNo = null);

/// <summary>
/// Inline Markdown parser: **bold**, *italic*, `code`, ~~strike~~, [text](url),
/// plus `[Knn]` citation tokens (only when the number is in the known set).
/// Handles CJK punctuation + * edge cases (PIT-008) by treating * runs as
/// delimiters regardless of surrounding characters.
/// </summary>
public static class MarkdownInline
{
    /// <summary>True when the spans can be rendered by a plain TextBlock (empty or single normal text).</summary>
    public static bool IsPlain(IReadOnlyList<InlineSpan> spans) =>
        spans.Count == 0
        || (spans.Count == 1 && spans[0].Style == InlineStyle.Normal && spans[0].CiteNo == null);

    public static IReadOnlyList<InlineSpan> Parse(string? source, IReadOnlySet<int>? knownCitations = null)
    {
        source ??= "";
        var spans = new List<InlineSpan>();
        var sb = new System.Text.StringBuilder();
        var i = 0;
        var n = source.Length;
        var nextCloseBracket = -1;
        var noCloseBracket = false;

        void Flush(InlineStyle style = InlineStyle.Normal)
        {
            if (sb.Length == 0) return;
            spans.Add(new InlineSpan(sb.ToString(), style));
            sb.Clear();
        }

        while (i < n)
        {
            var c = source[i];

            // backslash escape: literal for the next punctuation character
            if (c == '\\' && i + 1 < n && IsEscapable(source[i + 1]))
            {
                sb.Append(source[i + 1]);
                i += 2;
                continue;
            }

            // inline code
            if (c == '`')
            {
                var run = 1;
                while (i + run < n && source[i + run] == '`') run++;
                var marker = new string('`', run);
                var close = source.IndexOf(marker, i + run, StringComparison.Ordinal);
                if (close > i + run)
                {
                    Flush();
                    spans.Add(new InlineSpan(source[(i + run)..close], InlineStyle.Code));
                    i = close + run;
                    continue;
                }
                sb.Append(marker);
                i += run;
                continue;
            }

            // bold / italic with * or _
            // Note: '*' follows PIT-008 (works adjacent to CJK punctuation like **原告：**张三),
            // while '_' enforces ASCII word boundaries so snake_case identifiers (foo_bar_baz)
            // are never mangled into italics.
            if (c is '*' or '_')
            {
                var run = 1;
                while (i + run < n && source[i + run] == c) run++;
                var leftBlocked = c == '_' && i > 0 && char.IsLetterOrDigit(source[i - 1]);
                if (!leftBlocked && run == 3)
                {
                    var marker3 = c == '*' ? "***" : "___";
                    var close3 = source.IndexOf(marker3, i + 3, StringComparison.Ordinal);
                    var rightBlocked3 = close3 >= 0 && c == '_' && close3 + 3 < n && char.IsLetterOrDigit(source[close3 + 3]);
                    if (close3 > i + 3 && !rightBlocked3)
                    {
                        Flush();
                        if (!HasInlineMarkup(source, i + 3, close3))
                        {
                            // Single-span fast path: no inner markup means the recursive parse would
                            // yield exactly one Normal span covering the whole inner text.
                            spans.Add(new InlineSpan(source[(i + 3)..close3], InlineStyle.BoldItalic));
                        }
                        else
                        {
                            var inner = Parse(source[(i + 3)..close3], knownCitations);
                            foreach (var s in inner)
                            {
                                if (s.Style is InlineStyle.Citation or InlineStyle.Link or InlineStyle.Code)
                                    spans.Add(s);
                                else
                                    spans.Add(s with { Style = InlineStyle.BoldItalic });
                            }
                        }
                        i = close3 + 3;
                        continue;
                    }
                }
                if (!leftBlocked && run >= 2)
                {
                    var marker = c == '*' ? "**" : "__";
                    var close = source.IndexOf(marker, i + 2, StringComparison.Ordinal);
                    var rightBlocked = close >= 0 && c == '_' && close + 2 < n && char.IsLetterOrDigit(source[close + 2]);
                    if (close > i + 2 && !rightBlocked)
                    {
                        Flush();
                        if (!HasInlineMarkup(source, i + 2, close))
                        {
                            spans.Add(new InlineSpan(source[(i + 2)..close], InlineStyle.Bold));
                        }
                        else
                        {
                            var inner = Parse(source[(i + 2)..close], knownCitations);
                            foreach (var s in inner)
                            {
                                if (s.Style is InlineStyle.Citation or InlineStyle.Link or InlineStyle.Code)
                                    spans.Add(s);
                                else
                                    spans.Add(s with { Style = s.Style == InlineStyle.Italic ? InlineStyle.BoldItalic : InlineStyle.Bold });
                            }
                        }
                        i = close + 2;
                        continue;
                    }
                }
                if (!leftBlocked && run == 1)
                {
                    var close = source.IndexOf(c, i + 1);
                    var rightBlocked = close >= 0 && c == '_' && close + 1 < n && char.IsLetterOrDigit(source[close + 1]);
                    if (close > i + 1 && !rightBlocked && !char.IsWhiteSpace(source[i + 1]) && !char.IsWhiteSpace(source[close - 1]))
                    {
                        Flush();
                        if (!HasInlineMarkup(source, i + 1, close))
                        {
                            spans.Add(new InlineSpan(source[(i + 1)..close], InlineStyle.Italic));
                        }
                        else
                        {
                            var inner = Parse(source[(i + 1)..close], knownCitations);
                            foreach (var s in inner)
                            {
                                if (s.Style is InlineStyle.Citation or InlineStyle.Link or InlineStyle.Code)
                                    spans.Add(s);
                                else
                                    spans.Add(s with { Style = s.Style == InlineStyle.Bold ? InlineStyle.BoldItalic : InlineStyle.Italic });
                            }
                        }
                        i = close + 1;
                        continue;
                    }
                }
                sb.Append(source, i, run);
                i += run;
                continue;
            }

            // strikethrough
            if (c == '~' && i + 1 < n && source[i + 1] == '~')
            {
                var close = source.IndexOf("~~", i + 2, StringComparison.Ordinal);
                if (close > i + 2)
                {
                    Flush();
                    spans.Add(new InlineSpan(source[(i + 2)..close], InlineStyle.Strike));
                    i = close + 2;
                    continue;
                }
            }

            // link [text](href) — must not be confused with [Knn]
            if (c == '[')
            {
                if (knownCitations != null && i + 2 < n && source[i + 1] == 'K')
                {
                    var j = i + 2;
                    while (j < n && char.IsAsciiDigit(source[j])) j++;
                    if (j > i + 2 && j < n && source[j] == ']'
                        && int.TryParse(source.AsSpan(i + 2, j - i - 2), System.Globalization.NumberStyles.None,
                            System.Globalization.CultureInfo.InvariantCulture, out var num))
                    {
                        // Overflowing or malformed numbers fall through as plain text instead of throwing.
                        if (knownCitations.Contains(num))
                        {
                            Flush();
                            spans.Add(new InlineSpan(source[i..(j + 1)], InlineStyle.Citation, null, num));
                            i = j + 1;
                            continue;
                        }
                    }
                }
                var closeBracket = -1;
                if (!noCloseBracket)
                {
                    if (nextCloseBracket > i)
                    {
                        closeBracket = nextCloseBracket;
                    }
                    else
                    {
                        closeBracket = source.IndexOf(']', i + 1);
                        if (closeBracket < 0) noCloseBracket = true;
                        else nextCloseBracket = closeBracket;
                    }
                }
                if (closeBracket > i + 1 && closeBracket + 1 < n && source[closeBracket + 1] == '(')
                {
                    var closeParen = source.IndexOf(')', closeBracket + 2);
                    if (closeParen > closeBracket + 1)
                    {
                        Flush();
                        spans.Add(new InlineSpan(source[(i + 1)..closeBracket], InlineStyle.Link, source[(closeBracket + 2)..closeParen]));
                        i = closeParen + 1;
                        continue;
                    }
                }
            }

            sb.Append(c);
            i++;
        }
        Flush();
        return spans;
    }

    /// <summary>
    /// True when the slice contains any character the inline parser treats as markup. When false
    /// the recursive <see cref="Parse"/> would return exactly one Normal span covering the whole
    /// slice, so the bold/italic branches can skip it and emit the styled span directly (avoids a
    /// per-span recursive Parse + List/StringBuilder allocation on pathological input).
    /// </summary>
    private static bool HasInlineMarkup(string source, int start, int end)
    {
        for (var k = start; k < end; k++)
        {
            if (source[k] is '\\' or '`' or '*' or '_' or '~' or '[') return true;
        }
        return false;
    }

    private static bool IsEscapable(char c) =>
        c is '\\' or '`' or '*' or '_' or '~' or '[' or ']' or '(' or ')' or '#' or '!' or '|';

    /// <summary>Strip inline markers to plain text.</summary>
    public static string ToPlainText(string markdown)
    {
        var text = markdown;
        text = System.Text.RegularExpressions.Regex.Replace(text, @"(?m)^\s*```.*$", "");
        text = System.Text.RegularExpressions.Regex.Replace(text, @"!\[([^\]]*)\]\([^)]*\)", "$1");
        text = System.Text.RegularExpressions.Regex.Replace(text, @"\[([^\]]+)\]\([^)]*\)", "$1");
        text = System.Text.RegularExpressions.Regex.Replace(text, @"(?m)^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$", "");
        text = text.Replace("|", " ");
        text = System.Text.RegularExpressions.Regex.Replace(text, @"(?m)^\s{0,3}#{1,6}\s+", "");
        text = System.Text.RegularExpressions.Regex.Replace(text, @"(?m)^\s{0,3}>\s?", "");
        text = System.Text.RegularExpressions.Regex.Replace(text, @"(?m)^\s{0,3}[-*+]\s+", "• ");
        text = System.Text.RegularExpressions.Regex.Replace(text, @"\*\*(.+?)\*\*", "$1");
        text = System.Text.RegularExpressions.Regex.Replace(text, @"__(.+?)__", "$1");
        text = System.Text.RegularExpressions.Regex.Replace(text, @"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", "$1");
        text = System.Text.RegularExpressions.Regex.Replace(text, @"~~(.+?)~~", "$1");
        text = text.Replace("`", "");
        text = System.Text.RegularExpressions.Regex.Replace(text, @"\n{3,}", "\n\n");
        return text.Trim();
    }

    public static string TableToTsv(MarkdownBlock.Table table)
    {
        var rows = new List<string> { string.Join("\t", table.Header.Select(EscapeTsv)) };
        rows.AddRange(table.Rows.Select(r => string.Join("\t", r.Select(EscapeTsv))));
        return string.Join("\n", rows);
        static string EscapeTsv(string v) => v.Replace("\t", " ").Replace("\n", " ");
    }
}

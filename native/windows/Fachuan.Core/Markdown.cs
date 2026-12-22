namespace Fachuan.Core;

/// <summary>Block-level Markdown blocks, mirroring the macOS <c>MarkdownBlock</c>.</summary>
public abstract record MarkdownBlock
{
    public sealed record Heading(int Level, string Text) : MarkdownBlock;
    public sealed record Paragraph(string Text) : MarkdownBlock;
    public sealed record Code(string Language, string Text) : MarkdownBlock;
    public sealed record Table(IReadOnlyList<string> Header, IReadOnlyList<IReadOnlyList<string>> Rows) : MarkdownBlock;
    public sealed record Bullet(IReadOnlyList<string> Items) : MarkdownBlock;
    public sealed record Numbered(IReadOnlyList<string> Items) : MarkdownBlock;
    public sealed record Quote(string Text) : MarkdownBlock;
    public sealed record Divider : MarkdownBlock;
}

/// <summary>
/// Block parser matching <c>FachuanKitUI/MarkdownContentView.swift</c> (headings,
/// fenced code, tables incl. the streaming partial table tail PIT-009, lists,
/// quotes, dividers, paragraphs).
/// </summary>
public static class MarkdownParser
{
    public static IReadOnlyList<MarkdownBlock> Parse(string text, bool streaming = false)
    {
        var lines = text.Replace("\r\n", "\n").Split('\n');
        var blocks = new List<MarkdownBlock>();
        var index = 0;

        (string Marker, string Language)? Fence(string line)
        {
            var t = line.Trim();
            if (!t.StartsWith("```", StringComparison.Ordinal) && !t.StartsWith("~~~", StringComparison.Ordinal)) return null;
            var marker = t[..3];
            var rest = t[3..].Trim();
            if (rest.Contains('`') || rest.Contains('~')) return null;
            return (marker, rest);
        }

        static bool IsTableSeparator(string line)
        {
            var t = line.Trim();
            if (!t.Contains('-')) return false;
            var without = t.Replace("|", "").Replace(" ", "");
            return without.Length > 0 && without.All(c => c == '-' || c == ':');
        }

        static List<string> SplitRow(string line)
        {
            var v = line.Trim();
            if (v.StartsWith('|')) v = v[1..];
            if (v.EndsWith('|')) v = v[..^1];
            return v.Split('|').Select(c => c.Trim()).ToList();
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
                    return lines[(cursor + 1)..].All(l => l.Trim().Length == 0);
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

            // Fenced code block
            var fence = Fence(line);
            if (fence != null)
            {
                var start = index;
                var code = new List<string>();
                index++;
                while (index < lines.Length)
                {
                    var candidate = lines[index].Trim();
                    if (candidate.StartsWith(fence.Value.Marker, StringComparison.Ordinal))
                    {
                        var rest = candidate[3..].Trim();
                        if (rest.Length == 0) { index++; break; }
                    }
                    code.Add(lines[index]);
                    index++;
                }
                _ = start;
                blocks.Add(new MarkdownBlock.Code(fence.Value.Language, string.Join("\n", code)));
                continue;
            }

            // Table: current line has | and next line is a separator
            if (trimmed.Contains('|') && index + 1 < lines.Length && IsTableSeparator(lines[index + 1]))
            {
                var header = SplitRow(line);
                var rows = new List<IReadOnlyList<string>>();
                index += 2;
                while (index < lines.Length)
                {
                    var rowTrimmed = lines[index].Trim();
                    if (rowTrimmed.Length == 0 || !rowTrimmed.Contains('|')) break;
                    rows.Add(SplitRow(lines[index]));
                    index++;
                }
                blocks.Add(new MarkdownBlock.Table(header, rows));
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
                blocks.Add(new MarkdownBlock.Table(header, rows));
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
                        blocks.Add(new MarkdownBlock.Heading(hashes, rest.Trim()));
                        index++;
                        continue;
                    }
                }
            }

            // Divider
            if (trimmed is "---" or "***" or "___")
            {
                blocks.Add(new MarkdownBlock.Divider());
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
                blocks.Add(new MarkdownBlock.Quote(string.Join("\n", quote)));
                continue;
            }

            // Bullet list (-, *, +)
            if (IsBulletLine(trimmed, out _))
            {
                var items = new List<string>();
                while (index < lines.Length && IsBulletLine(lines[index].Trim(), out var item))
                {
                    items.Add(item);
                    index++;
                }
                blocks.Add(new MarkdownBlock.Bullet(items));
                continue;
            }

            // Numbered list (1. / 1))
            if (IsNumberedLine(trimmed, out _))
            {
                var items = new List<string>();
                while (index < lines.Length && IsNumberedLine(lines[index].Trim(), out var item))
                {
                    items.Add(item);
                    index++;
                }
                blocks.Add(new MarkdownBlock.Numbered(items));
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
                blocks.Add(new MarkdownBlock.Paragraph(string.Join("\n", para)));
            }
        }

        return blocks;
    }

    private static bool StartsBlock(string[] lines, int index, Func<string, (string, string)?> fence, Func<string, bool> tableSep)
    {
        var t = lines[index].Trim();
        if (t.StartsWith("```", StringComparison.Ordinal) || t.StartsWith("~~~", StringComparison.Ordinal)) return true;
        if (t.StartsWith('#')) return true;
        if (t is "---" or "***" or "___") return true;
        if (t.StartsWith('>')) return true;
        if (IsBulletLine(t, out _)) return true;
        if (IsNumberedLine(t, out _)) return true;
        if (t.Contains('|') && index + 1 < lines.Length && tableSep(lines[index + 1])) return true;
        return false;
    }

    private static bool IsBulletLine(string trimmed, out string item)
    {
        item = "";
        if (trimmed.Length < 2) return false;
        var c = trimmed[0];
        if (c is not ('-' or '*' or '+')) return false;
        if (trimmed[1] != ' ') return false;
        item = trimmed[2..].Trim();
        return true;
    }

    private static bool IsNumberedLine(string trimmed, out string item)
    {
        item = "";
        var i = 0;
        while (i < trimmed.Length && char.IsAsciiDigit(trimmed[i])) i++;
        if (i == 0 || i >= trimmed.Length) return false;
        if (trimmed[i] != '.' && trimmed[i] != ')') return false;
        if (i + 1 >= trimmed.Length || trimmed[i + 1] != ' ') return false;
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
    public static IReadOnlyList<InlineSpan> Parse(string source, IReadOnlySet<int>? knownCitations = null)
    {
        var spans = new List<InlineSpan>();
        var sb = new System.Text.StringBuilder();
        var i = 0;
        var n = source.Length;

        void Flush(InlineStyle style = InlineStyle.Normal)
        {
            if (sb.Length == 0) return;
            spans.Add(new InlineSpan(sb.ToString(), style));
            sb.Clear();
        }

        while (i < n)
        {
            var c = source[i];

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
            if (c is '*' or '_')
            {
                var run = 1;
                while (i + run < n && source[i + run] == c) run++;
                if (run >= 2)
                {
                    var marker = new string(c, 2);
                    var close = source.IndexOf(marker, i + 2, StringComparison.Ordinal);
                    if (close > i + 2)
                    {
                        Flush();
                        var inner = Parse(source[(i + 2)..close], null);
                        foreach (var s in inner)
                        {
                            spans.Add(s with { Style = s.Style == InlineStyle.Italic ? InlineStyle.BoldItalic : InlineStyle.Bold });
                        }
                        i = close + 2;
                        continue;
                    }
                }
                if (run == 1)
                {
                    var close = source.IndexOf(c, i + 1);
                    if (close > i + 1 && !char.IsWhiteSpace(source[i + 1]) && !char.IsWhiteSpace(source[close - 1]))
                    {
                        Flush();
                        var inner = Parse(source[(i + 1)..close], null);
                        foreach (var s in inner)
                        {
                            spans.Add(s with { Style = s.Style == InlineStyle.Bold ? InlineStyle.BoldItalic : InlineStyle.Italic });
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
                    if (j > i + 2 && j < n && source[j] == ']')
                    {
                        var num = int.Parse(source[(i + 2)..j]);
                        if (knownCitations.Contains(num))
                        {
                            Flush();
                            spans.Add(new InlineSpan(source[i..(j + 1)], InlineStyle.Citation, null, num));
                            i = j + 1;
                            continue;
                        }
                    }
                }
                var closeBracket = source.IndexOf(']', i + 1);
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

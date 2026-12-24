namespace Fachuan.Core;

/// <summary>
/// Pure helpers for citation-aware incremental Markdown rendering (cross-platform unit-testable).
/// A citation set change only affects blocks whose inline text contains a known <c>[K&lt;n&gt;]</c>
/// token (see <see cref="MarkdownInline.Parse"/>), so blocks before the first such block can keep
/// their existing UI nodes instead of rebuilding the whole message.
/// </summary>
public static class MarkdownIncremental
{
    /// <summary>Same syntax as the inline parser: '[' 'K' ASCII digits ']' (overflow-safe).</summary>
    public static bool ContainsCitationToken(string text, IReadOnlySet<int>? numbers = null)
    {
        if (string.IsNullOrEmpty(text)) return false;
        for (var i = 0; i + 2 < text.Length; i++)
        {
            if (text[i] != '[' || text[i + 1] != 'K') continue;
            var j = i + 2;
            var value = 0;
            var overflow = false;
            while (j < text.Length && char.IsAsciiDigit(text[j]))
            {
                var digit = text[j] - '0';
                if (value > (int.MaxValue - digit) / 10) overflow = true;
                else value = value * 10 + digit;
                j++;
            }
            if (j > i + 2 && j < text.Length && text[j] == ']' && !overflow
                && (numbers == null || numbers.Contains(value)))
            {
                return true;
            }
            if (j > i + 2) i = j - 1;
        }
        return false;
    }

    public static bool BlockMentionsCitation(MarkdownBlock block, IReadOnlySet<int>? numbers = null) => block switch
    {
        MarkdownBlock.Heading h => ContainsCitationToken(h.Text, numbers),
        MarkdownBlock.Paragraph p => ContainsCitationToken(p.Text, numbers),
        MarkdownBlock.Quote q => ContainsCitationToken(q.Text, numbers),
        MarkdownBlock.Bullet b => ListMentions(b.Items, b.RichItems, numbers),
        MarkdownBlock.Numbered n => ListMentions(n.Items, n.RichItems, numbers),
        MarkdownBlock.Table t => t.Header.Any(c => ContainsCitationToken(c, numbers))
            || t.Rows.Any(r => r.Any(c => ContainsCitationToken(c, numbers))),
        MarkdownBlock.Code => false, // code blocks are not inline-parsed
        MarkdownBlock.Divider => false,
        _ => false,
    };

    /// <summary>Index of the first block mentioning a citation token, or <c>blocks.Count</c>.</summary>
    public static int FirstCitationSensitiveBlock(IReadOnlyList<MarkdownBlock> blocks, IReadOnlySet<int>? numbers = null)
    {
        for (var i = 0; i < blocks.Count; i++)
        {
            if (BlockMentionsCitation(blocks[i], numbers)) return i;
        }
        return blocks.Count;
    }

    /// <summary>
    /// How many leading blocks may keep their existing UI nodes: the stable prefix, truncated at
    /// the first block that could be changed by a citation number appearing/disappearing.
    /// </summary>
    public static int CitationAwareKeepCount(
        IReadOnlyList<MarkdownBlock> previous,
        IReadOnlyList<MarkdownBlock> current,
        IReadOnlySet<int> previousKnown,
        IReadOnlySet<int> currentKnown)
    {
        var prefix = MarkdownBlockCache.StablePrefixCount(previous, current);
        if (previousKnown.SetEquals(currentKnown)) return prefix;
        var changed = new HashSet<int>(currentKnown);
        changed.SymmetricExceptWith(previousKnown);
        return Math.Min(prefix, FirstCitationSensitiveBlock(current, changed));
    }

    private static bool ListMentions(IReadOnlyList<string> items, IReadOnlyList<MarkdownListItem>? rich, IReadOnlySet<int>? numbers)
    {
        foreach (var item in items)
        {
            if (ContainsCitationToken(item, numbers)) return true;
        }
        if (rich != null)
        {
            foreach (var item in rich)
            {
                if (ContainsCitationToken(item.Text, numbers)) return true;
            }
        }
        return false;
    }
}

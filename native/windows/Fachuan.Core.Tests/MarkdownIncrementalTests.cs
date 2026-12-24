using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class MarkdownIncrementalTests
{
    private static IReadOnlyList<MarkdownBlock> Blocks(params MarkdownBlock[] blocks) => blocks;

    [Fact]
    public void ContainsCitationToken_RejectsMalformedAndOverflowTokens()
    {
        Assert.False(MarkdownIncremental.ContainsCitationToken("[K]"));
        Assert.False(MarkdownIncremental.ContainsCitationToken("[Kx]"));
        Assert.False(MarkdownIncremental.ContainsCitationToken("[K1"));
        Assert.False(MarkdownIncremental.ContainsCitationToken("[K99999999999]"));
        Assert.False(MarkdownIncremental.ContainsCitationToken(""));
        Assert.True(MarkdownIncremental.ContainsCitationToken("[K1][K2]", new HashSet<int> { 2 }));
        Assert.False(MarkdownIncremental.ContainsCitationToken("[K1][K2]", new HashSet<int> { 9 }));
        Assert.True(MarkdownIncremental.ContainsCitationToken("**加粗[K1]**", new HashSet<int> { 1 }));
    }

    [Fact]
    public void FirstCitationSensitiveBlock_FindsFirstChangedNumberOrReturnsCount()
    {
        var blocks = Blocks(
            new MarkdownBlock.Heading(1, "标题"),
            new MarkdownBlock.Paragraph("见[K1]"),
            new MarkdownBlock.Code("csharp", "var x = \"[K2]\";"),
            new MarkdownBlock.Table(
                new[] { "列" },
                new IReadOnlyList<string>[] { new[] { "[K2] 单元格" } }));

        // Paragraph cites K1 only; the first K2 hit is the table cell (the Code block is invisible).
        Assert.Equal(3, MarkdownIncremental.FirstCitationSensitiveBlock(blocks, new HashSet<int> { 2 }));
        Assert.Equal(1, MarkdownIncremental.FirstCitationSensitiveBlock(blocks, new HashSet<int> { 1 }));
        // null = any number: the Paragraph's [K1] matches first; Code's [K2] is never seen.
        Assert.Equal(1, MarkdownIncremental.FirstCitationSensitiveBlock(blocks, null));
        Assert.Equal(blocks.Count, MarkdownIncremental.FirstCitationSensitiveBlock(blocks, new HashSet<int> { 9 }));
    }

    [Fact]
    public void BlockMentionsCitation_CoversTableCellsAndRichListItems()
    {
        Assert.True(MarkdownIncremental.BlockMentionsCitation(
            new MarkdownBlock.Bullet(new[] { "普通" }, new[] { new MarkdownListItem("条目 [K3]") })));
        Assert.True(MarkdownIncremental.BlockMentionsCitation(
            new MarkdownBlock.Numbered(new[] { "[K4]" })));
        Assert.True(MarkdownIncremental.BlockMentionsCitation(new MarkdownBlock.Quote("引用[K5]")));
        Assert.True(MarkdownIncremental.BlockMentionsCitation(
            new MarkdownBlock.Table(new[] { "[K6]" }, Array.Empty<IReadOnlyList<string>>())));
        Assert.False(MarkdownIncremental.BlockMentionsCitation(new MarkdownBlock.Code("txt", "[K1]")));
        Assert.False(MarkdownIncremental.BlockMentionsCitation(new MarkdownBlock.Divider()));
    }

    [Fact]
    public void CitationAwareKeepCount_KeepsStablePrefixWhenUnrelatedCitationArrives()
    {
        var current = Blocks(
            new MarkdownBlock.Heading(1, "标题"),
            new MarkdownBlock.Paragraph("没有引用"),
            new MarkdownBlock.Paragraph("结尾"));
        var keep = MarkdownIncremental.CitationAwareKeepCount(
            current, current, new HashSet<int>(), new HashSet<int> { 2 });
        Assert.Equal(3, keep);
    }

    [Fact]
    public void CitationAwareKeepCount_TruncatesAtEarliestCitationBlock()
    {
        var current = Blocks(
            new MarkdownBlock.Heading(1, "标题"),
            new MarkdownBlock.Paragraph("见[K1]"),
            new MarkdownBlock.Paragraph("尾"));
        var keep = MarkdownIncremental.CitationAwareKeepCount(
            current, current, new HashSet<int>(), new HashSet<int> { 1 });
        Assert.Equal(1, keep);
    }

    [Fact]
    public void CitationAwareKeepCount_HandlesRemovedCitation()
    {
        var current = Blocks(
            new MarkdownBlock.Paragraph("前"),
            new MarkdownBlock.Paragraph("见[K1]"));
        var keep = MarkdownIncremental.CitationAwareKeepCount(
            current, current, new HashSet<int> { 1 }, new HashSet<int>());
        Assert.Equal(1, keep);
    }

    [Fact]
    public void CitationAwareKeepCount_FallsBackToStablePrefixWhenTextGrew()
    {
        var previous = Blocks(
            new MarkdownBlock.Heading(1, "标题"),
            new MarkdownBlock.Paragraph("见[K1]"));
        var current = Blocks(
            new MarkdownBlock.Heading(1, "标题"),
            new MarkdownBlock.Paragraph("见[K1] 继续写"),
            new MarkdownBlock.Paragraph("新段"));
        var keep = MarkdownIncremental.CitationAwareKeepCount(
            previous, current, new HashSet<int>(), new HashSet<int> { 1 });
        // Stable prefix is 1 (heading) because paragraph text changed; changed citation sits later.
        Assert.Equal(1, keep);
    }
}

using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class MarkdownEdgeTests
{
    [Fact]
    public void LooseNumberedListKeepsSourceStartNumber()
    {
        var blocks = MarkdownParser.Parse("1. a\n\n2. b\n\n3. c");
        Assert.Equal(3, blocks.Count);
        Assert.Equal(1, Assert.IsType<MarkdownBlock.Numbered>(blocks[0]).Start);
        Assert.Equal(2, Assert.IsType<MarkdownBlock.Numbered>(blocks[1]).Start);
        Assert.Equal(3, Assert.IsType<MarkdownBlock.Numbered>(blocks[2]).Start);
        var b1 = MarkdownParser.Parse("3. c\n4. d");
        Assert.Equal(3, Assert.IsType<MarkdownBlock.Numbered>(Assert.Single(b1)).Start);
        Assert.False(MarkdownBlockCache.BlockEquals(
            MarkdownParser.Parse("1. a")[0], MarkdownParser.Parse("2. a")[0]));
    }

    [Fact]
    public void StreamingTableTailAllowsBlankTailAndStaysBounded()
    {
        var tail = MarkdownParser.Parse("| a | b |\n\n", streaming: true);
        Assert.IsType<MarkdownBlock.Table>(tail[0]);
        var withText = MarkdownParser.Parse("| a | b |\n\nx", streaming: true);
        Assert.Contains(withText, b => b is MarkdownBlock.Paragraph);
        // 8000 repeated table+blank pairs used to be O(n^2) (180ms+); must stay linear.
        var big = string.Concat(Enumerable.Repeat("| a |\n\n", 8000));
        var sw = System.Diagnostics.Stopwatch.StartNew();
        _ = MarkdownParser.Parse(big, streaming: true);
        sw.Stop();
        Assert.True(sw.ElapsedMilliseconds < 500, $"elapsed={sw.ElapsedMilliseconds}ms");
    }

    [Fact]
    public void TripleEmphasisIsBoldItalic()
    {
        var spans = MarkdownInline.Parse("***重点***");
        var span = Assert.Single(spans);
        Assert.Equal("重点", span.Text);
        Assert.Equal(InlineStyle.BoldItalic, span.Style);
        var under = Assert.Single(MarkdownInline.Parse("___重点___"));
        Assert.Equal(InlineStyle.BoldItalic, under.Style);
        // PIT-008 regression: **原告：**张三 stays bold + normal.
        var pit = MarkdownInline.Parse("**原告：**张三");
        Assert.Equal(InlineStyle.Bold, pit[0].Style);
        Assert.Equal("原告：", pit[0].Text);
        Assert.Equal("张三", pit[1].Text);
        // **** is not triple emphasis (no inner content / different run).
        var four = MarkdownInline.Parse("****");
        Assert.DoesNotContain(four, s => s.Style == InlineStyle.BoldItalic);
    }

    [Fact]
    public void EmptyContentIsPlainHostSafe()
    {
        Assert.True(MarkdownInline.IsPlain(MarkdownInline.Parse("")));
        Assert.False(MarkdownInline.IsPlain(MarkdownInline.Parse("**a**")));
        Assert.Equal("", Assert.IsType<MarkdownBlock.Heading>(MarkdownParser.Parse("#")[0]).Text);
        Assert.Equal("", Assert.IsType<MarkdownBlock.Quote>(MarkdownParser.Parse(">")[0]).Text);
        var cell = MarkdownParser.Parse("| 1 | |\n|---|---|\n| 2 | |");
        Assert.Equal(2, Assert.IsType<MarkdownBlock.Table>(cell[0]).Header.Count);
    }

    [Fact]
    public void LongerFenceAndTildeInfoAreSupported()
    {
        var four = MarkdownParser.Parse("````md\n```\ncode\n```\n````\nafter");
        var code = Assert.IsType<MarkdownBlock.Code>(four[0]);
        Assert.Equal("md", code.Language);
        Assert.Contains("```", code.Text);
        Assert.IsType<MarkdownBlock.Paragraph>(four[1]);
        var tilde = MarkdownParser.Parse("~~~a`b\ncode\n~~~");
        Assert.Equal("a`b", Assert.IsType<MarkdownBlock.Code>(tilde[0]).Language);
        // A shorter fence cannot close a longer one.
        var notClosed = MarkdownParser.Parse("````\n```js\nx");
        Assert.Single(notClosed);
    }

    [Fact]
    public void PipeParagraphFollowedByDividerIsNotATable()
    {
        var blocks = MarkdownParser.Parse("原告 | 被告\n---");
        Assert.IsType<MarkdownBlock.Paragraph>(blocks[0]);
        Assert.IsType<MarkdownBlock.Divider>(blocks[1]);
    }

    [Fact]
    public void TableCellsKeepEscapedAndCodeSpanPipes()
    {
        var blocks = MarkdownParser.Parse("| `a|b` | c |\n|---|---|\n| x\\|y | z |");
        var table = Assert.IsType<MarkdownBlock.Table>(blocks[0]);
        Assert.Equal(2, table.Header.Count);
        Assert.Equal("`a|b`", table.Header[0]);
        Assert.Equal("c", table.Header[1]);
        Assert.Equal("x|y", table.Rows[0][0]);
    }

    [Fact]
    public void TableCellsKeepDoubleBacktickCodePipes()
    {
        var blocks = MarkdownParser.Parse("| ``a|b`` | c |\n|---|---|");
        var table = Assert.IsType<MarkdownBlock.Table>(blocks[0]);
        Assert.Equal(2, table.Header.Count);
        Assert.Equal("``a|b``", table.Header[0]);
        var escaped = MarkdownParser.Parse("| `x\\|y` | z |\n|---|---|");
        var t2 = Assert.IsType<MarkdownBlock.Table>(escaped[0]);
        Assert.Equal(2, t2.Header.Count);
        Assert.Equal("`x\\|y`", t2.Header[0]);
    }

    [Fact]
    public void BackslashEscapesAreLiteral()
    {
        var spans = MarkdownInline.Parse("\\*a\\*");
        var span = Assert.Single(spans);
        Assert.Equal("*a*", span.Text);
        Assert.Equal(InlineStyle.Normal, span.Style);
        var slash = Assert.Single(MarkdownInline.Parse("\\\\"));
        Assert.Equal("\\", slash.Text);
        var snake = Assert.Single(MarkdownInline.Parse("foo_bar_baz"));
        Assert.Equal("foo_bar_baz", snake.Text);
    }

    [Fact]
    public void UnmatchedBracketsAreLinearAndNullSafe()
    {
        Assert.Empty(MarkdownInline.Parse(null));
        Assert.Empty(MarkdownParser.Parse((string?)null));
        var brackets = new string('[', 100_000);
        var sw = System.Diagnostics.Stopwatch.StartNew();
        _ = MarkdownInline.Parse(brackets);
        sw.Stop();
        Assert.True(sw.ElapsedMilliseconds < 500, $"elapsed={sw.ElapsedMilliseconds}ms");
    }
}

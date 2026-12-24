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

    [Fact]
    public void InlineSimpleStyledSpansMatchNestedAndEscapedEdges()
    {
        static string Dump(IReadOnlyList<InlineSpan> spans) =>
            string.Join("|", spans.Select(s => $"{s.Style}:{s.Text}"));

        // Simple inner text (fast path) must match the recursive shape exactly.
        Assert.Equal("Bold:原告：|Normal:张三", Dump(MarkdownInline.Parse("**原告：**张三")));
        Assert.Equal("Italic:斜体", Dump(MarkdownInline.Parse("*斜体*")));
        Assert.Equal("BoldItalic:双斜", Dump(MarkdownInline.Parse("***双斜***")));
        Assert.Equal("Bold:粗体", Dump(MarkdownInline.Parse("**粗体**")));

        // Nested / escaped / link / citation still take the recursive branch unchanged.
        Assert.Equal("BoldItalic:a", Dump(MarkdownInline.Parse("**_a_**")));
        Assert.Equal("Bold:a*b", Dump(MarkdownInline.Parse("**a\\*b**")));
        Assert.Equal("Bold:a_b_c", Dump(MarkdownInline.Parse("**a_b_c**")));
        var nested = MarkdownInline.Parse("**a *b* c**");
        Assert.Contains(nested, sp => sp.Style == InlineStyle.BoldItalic && sp.Text == "b");
        var withLink = MarkdownInline.Parse("**a [链接](u) b**");
        Assert.Contains(withLink, sp => sp.Style == InlineStyle.Link && sp.Text == "链接");
        var withCite = MarkdownInline.Parse("**见 [K1] 处**", new HashSet<int> { 1 });
        Assert.Contains(withCite, sp => sp.Style == InlineStyle.Citation && sp.CiteNo == 1);
    }

    [Fact]
    public void InlinePathologicalAlternatingMarkersKeepExactSpanShapeAndStayFast()
    {
        var pathological = string.Concat(Enumerable.Repeat("*a", 50_000)); // 100k chars
        var sw = System.Diagnostics.Stopwatch.StartNew();
        var spans = MarkdownInline.Parse(pathological);
        sw.Stop();
        Assert.Equal(50_000, spans.Count);
        Assert.Equal(InlineStyle.Italic, spans[0].Style);
        Assert.Equal("a", spans[0].Text);
        Assert.Equal(InlineStyle.Normal, spans[1].Style);
        Assert.Equal("a", spans[1].Text);
        Assert.Equal(InlineStyle.Normal, spans[^1].Style);
        Assert.True(sw.ElapsedMilliseconds < 500, $"elapsed={sw.ElapsedMilliseconds}ms");

        // Bold-only pathological input must also stay bounded and exact.
        var bold = string.Concat(Enumerable.Repeat("**a", 25_000));
        var spans2 = MarkdownInline.Parse(bold);
        Assert.All(spans2, sp => Assert.False(string.IsNullOrEmpty(sp.Text)));
    }
}

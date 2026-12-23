using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class MarkdownBlockCacheIncrementalTests
{
    private static void AssertSameBlocks(IReadOnlyList<MarkdownBlock> a, IReadOnlyList<MarkdownBlock> b)
    {
        Assert.Equal(a.Count, b.Count);
        for (var i = 0; i < a.Count; i++)
        {
            Assert.True(MarkdownBlockCache.BlockEquals(a[i], b[i]),
                $"block {i} differs: {a[i]} vs {b[i]}");
        }
    }

    private static void AssertEveryPrefixMatchesFullParse(string document, int step)
    {
        var cache = new MarkdownBlockCache();
        for (var len = 1; len <= document.Length; len += step)
        {
            var prefix = document[..len];
            var incremental = cache.Parse(prefix, streaming: true);
            var full = MarkdownParser.Parse(prefix, streaming: true);
            AssertSameBlocks(full, incremental);
        }
        // Final full text too (covers the last char).
        var finalInc = cache.Parse(document, streaming: true);
        AssertSameBlocks(MarkdownParser.Parse(document, streaming: true), finalInc);
    }

    [Fact]
    public void IncrementalAppend_MatchesFullParseForProseHeadingsQuotesLists()
    {
        var doc = """
            # 标题

            第一段正文，包含 **加粗** 和 `code`。

            第二段第一行
            第二段第二行

            > 引用第一行
            > 引用第二行

            - 项目一
            - 项目二
            - 项目三

            1. 编号一
            2. 编号二

            ---

            最后一段。
            """.Replace("\r\n", "\n");
        AssertEveryPrefixMatchesFullParse(doc, 7);
    }

    [Fact]
    public void IncrementalAppend_MatchesFullParseForFencedCodeAndTables()
    {
        var doc = """
            开头段落。

            | 列A | 列B |
            | --- | ---: |
            | 值1 | 值2 |
            | 值3 | 值4 |

            ```csharp
            var x = 1;
            var y = 2;
            ```

            结尾。
            """.Replace("\r\n", "\n");
        AssertEveryPrefixMatchesFullParse(doc, 5);
    }

    [Fact]
    public void IncrementalAppend_MatchesFullParseForStreamingTableTail()
    {
        // While streaming a table without its separator row, the first line is parsed as a
        // "streaming table tail" (PIT-009); once the separator arrives it becomes a real table.
        var doc = "前言\n\n| 名称 | 数量 |\n| 苹果 | 3 |\n| 香蕉 | 5 |\n| --- | --- |\n| 梨 | 2 |\n\n尾段";
        AssertEveryPrefixMatchesFullParse(doc, 3);
    }

    [Fact]
    public void IncrementalAppend_MatchesFullParseForCrlfText()
    {
        var lf = "第一段\n\n- 甲\n- 乙\n\n```\ncode\n```\n\n第二段";
        var crlf = lf.Replace("\n", "\r\n");
        AssertEveryPrefixMatchesFullParse(crlf, 6);
    }

    [Fact]
    public void IncrementalAppend_ReusesEarlierBlockInstances()
    {
        var cache = new MarkdownBlockCache();
        var first = cache.Parse("段一\n\n段二", streaming: true);
        Assert.Equal(2, first.Count);
        var second = cache.Parse("段一\n\n段二继续", streaming: true);
        Assert.Equal(2, second.Count);
        Assert.Same(first[0], second[0]);          // unchanged prefix block reused
        Assert.NotSame(first[1], second[1]);       // trailing block re-parsed
        Assert.Equal(new MarkdownBlock.Paragraph("段二继续"), second[1]);
    }

    [Fact]
    public void NonPrefixRewrite_FallsBackToFullParse()
    {
        var cache = new MarkdownBlockCache();
        cache.Parse("段一\n\n段二", streaming: true);
        // Rewriting the head (not a pure append) must not reuse stale prefix blocks.
        var rewritten = cache.Parse("段一改\n\n段二", streaming: true);
        AssertSameBlocks(MarkdownParser.Parse("段一改\n\n段二", streaming: true), rewritten);
        Assert.Equal(new MarkdownBlock.Paragraph("段一改"), rewritten[0]);

        // Shrinking also falls back.
        var shrunk = cache.Parse("段一", streaming: true);
        AssertSameBlocks(MarkdownParser.Parse("段一", streaming: true), shrunk);
    }

    [Fact]
    public void StreamingFlagFlip_FallsBackToFullParse()
    {
        var cache = new MarkdownBlockCache();
        cache.Parse("| 列A | 列B |\n| 值1 | 值2 |", streaming: true);
        // Non-streaming parse does not treat a separator-less pipe line as a table tail.
        var final = cache.Parse("| 列A | 列B |\n| 值1 | 值2 |", streaming: false);
        AssertSameBlocks(MarkdownParser.Parse("| 列A | 列B |\n| 值1 | 值2 |", streaming: false), final);
    }

    [Fact]
    public void UnstableBoundary_TableAbsorbingTrailingPipeLineMatchesFullParse()
    {
        // A table row loop absorbs any following line containing '|'. Appending "1 |" after the
        // table's last row must turn into a new row of the same table, not a Paragraph after it.
        var doc = "| 列A | 列B |\n| --- | --- |\n| 值1 | 值2 |\n1 |";
        AssertEveryPrefixMatchesFullParse(doc, 1);
        // Same shape with a quote line that contains '|' (also absorbed as a table row).
        AssertEveryPrefixMatchesFullParse("| a | b |\n|---|---|\n> x |", 1);
        // Paragraph followed by a lookahead table: appending "x" to the separator's tail makes the
        // table invalid, so the whole thing collapses back into one paragraph.
        AssertEveryPrefixMatchesFullParse("para\n| a | b |\n|---|---|x", 1);
    }

    [Fact]
    public void UnstableBoundary_HeadingListWithoutBlankLinesFallsBackSafely()
    {
        // 4096 heading blocks with no blank lines: the tail block's start is not a blank-line
        // boundary, so each append falls back to a full parse (no O(blocks) backtracking).
        var hd = string.Join("\n", Enumerable.Range(0, 4096).Select(i => $"# h{i}")) + "\n";
        var cache = new MarkdownBlockCache();
        var blocks = cache.Parse(hd, streaming: true);
        Assert.Equal(4096, blocks.Count);
        var next = cache.Parse(hd + "x", streaming: true);
        AssertSameBlocks(MarkdownParser.Parse(hd + "x", streaming: true), next);
        // And it stays fast enough to be a non-issue (well under a frame at 30Hz).
        var sw = System.Diagnostics.Stopwatch.StartNew();
        for (var i = 0; i < 10; i++)
        {
            cache.Parse(hd + "x" + new string('y', i), streaming: true);
        }
        Assert.True(sw.ElapsedMilliseconds < 500, $"worst-case fallback took {sw.ElapsedMilliseconds}ms");
    }

    [Fact]
    public void DoubleCarriageReturn_DoubleNormalizationDoesNotDiverge()
    {
        // "\r\r\n" normalizes to "\r\n" (still a CRLF) on a single pass; slicing the normalized
        // tail and normalizing it again would eat the leftover '\r'. The cache must parse the tail
        // as already-normalized text so every prefix matches a full parse.
        AssertEveryPrefixMatchesFullParse("[\r\r\n", 1);
        AssertEveryPrefixMatchesFullParse("para\r\r\n| a | b |\r\r\n|---|---|\r\r\n| 1 | 2 |", 1);
        AssertEveryPrefixMatchesFullParse("# h\r\n\r\nbody\r\r\nmore", 1);
    }

    [Fact]
    public void EmptyAndNull_AreSafe()
    {
        var cache = new MarkdownBlockCache();
        Assert.Empty(cache.Parse("", streaming: true));
        Assert.Empty(cache.Parse("", streaming: false));
        // A doc that starts after an empty state still matches a full parse.
        var blocks = cache.Parse("### 标题", streaming: true);
        AssertSameBlocks(MarkdownParser.Parse("### 标题", streaming: true), blocks);
    }
}

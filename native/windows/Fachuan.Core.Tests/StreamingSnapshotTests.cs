using System.Text;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class StreamingSnapshotTests
{
    private static CopilotMessage Message(string initial = "")
    {
        var m = new CopilotMessage { Role = MessageRole.Assistant, Streaming = true };
        if (initial.Length > 0) m.Content = initial;
        return m;
    }

    // MARK: - CopilotMessage length/version/snapshot APIs

    [Fact]
    public void ContentLength_TracksSetterAndAppendInO1()
    {
        var m = new CopilotMessage();
        Assert.Equal(0, m.ContentLength);
        Assert.Equal("", m.Content);

        m.Content = "你好";
        Assert.Equal(2, m.ContentLength);

        m.AppendContent("世界");
        Assert.Equal("你好世界", m.Content);
        Assert.Equal(4, m.ContentLength);

        m.AppendContent(null);
        m.AppendContent("");
        Assert.Equal(4, m.ContentLength);

        m.Content = "abc";
        Assert.Equal(3, m.ContentLength);
        Assert.Equal("abc", m.Content);
    }

    [Fact]
    public void ContentLength_UpdatesWithoutMaterializingSnapshot()
    {
        var m = new CopilotMessage();
        for (var i = 0; i < 50; i++) m.AppendContent("片段");

        Assert.Equal(100, m.ContentLength);
        Assert.False(m.HasMaterializedContent);

        // A partial prefix snapshot does not poison or materialize the full snapshot either.
        Assert.Equal("片段", m.SnapshotPrefix(2));
        Assert.False(m.HasMaterializedContent);
        Assert.Equal(100, m.ContentLength);
    }

    [Fact]
    public void ContentVersion_BumpsOnEveryMutation_ButNotOnReads()
    {
        var m = new CopilotMessage();
        var v0 = m.ContentVersion;
        m.AppendContent("a");
        var v1 = m.ContentVersion;
        Assert.True(v1 > v0);
        _ = m.Content;
        Assert.Equal(v1, m.ContentVersion);
        m.AppendContent("");
        Assert.Equal(v1, m.ContentVersion);
        m.Content = "b";
        Assert.True(m.ContentVersion > v1);
    }

    [Fact]
    public void ContentResets_CountsOnlyWholeTextRewrites()
    {
        var m = new CopilotMessage();
        var r0 = m.ContentResets;
        m.AppendContent("一");
        m.AppendContent("二");
        Assert.Equal(r0, m.ContentResets);
        m.Content = "重写";
        Assert.Equal(r0 + 1, m.ContentResets);
        m.AppendContent("续");
        Assert.Equal(r0 + 1, m.ContentResets);
        m.Content = null!;
        Assert.Equal(r0 + 2, m.ContentResets);
    }

    [Fact]
    public void SnapshotPrefix_HandlesZeroFullAndOverlong()
    {
        var m = Message("示例文本");
        Assert.Equal("", m.SnapshotPrefix(0));
        Assert.Equal("", m.SnapshotPrefix(-5));
        Assert.Equal("示例", m.SnapshotPrefix(2));
        Assert.Equal("示例文本", m.SnapshotPrefix(4));
        Assert.Equal("示例文本", m.SnapshotPrefix(99));
        Assert.Equal("示例文本", m.Content);
    }

    [Fact]
    public void SnapshotPrefix_MatchesContentAcrossAppendsAndPartialSlices()
    {
        var m = new CopilotMessage();
        var parts = new[] { "第一段。", "\n\n", "第二段 **加粗**。", "\n\n| a | b |\n| - | - |\n| 1 | 2 |" };
        var expected = new StringBuilder();
        foreach (var part in parts)
        {
            m.AppendContent(part);
            expected.Append(part);
            for (var len = 0; len <= expected.Length + 2; len++)
            {
                var want = expected.ToString()[..Math.Min(len, expected.Length)];
                Assert.Equal(want, m.SnapshotPrefix(len));
            }
        }
    }

    [Fact]
    public void SnapshotPrefix_AfterSetterAndAppend_SeedsFromSnapshot()
    {
        var m = Message("前缀");
        m.AppendContent("后缀");
        Assert.Equal("前缀后缀", m.Content);
        Assert.Equal("前缀后", m.SnapshotPrefix(3));
        Assert.Equal("前缀后缀", m.SnapshotPrefix(4));
    }

    [Fact]
    public void ContentStartsWith_MatchesStringStartsWithWithoutMaterializing()
    {
        var m = Message("abc");
        m.AppendContent("中文结尾");
        Assert.True(m.ContentStartsWith(""));
        Assert.True(m.ContentStartsWith("abc"));
        Assert.True(m.ContentStartsWith("abc中文"));
        Assert.False(m.ContentStartsWith("abcd"));
        Assert.False(m.ContentStartsWith("abc中X"));
        Assert.False(m.ContentStartsWith("a much longer prefix than the content"));
        Assert.False(m.HasMaterializedContent);
        Assert.True(m.ContentStartsWith(m.Content));
    }

    [Fact]
    public void ContentCharAt_ReturnsCharOrNulForOutOfRange()
    {
        var m = new CopilotMessage();
        m.AppendContent("a😀b");
        Assert.Equal('a', m.ContentCharAt(0));
        Assert.Equal('\uD83D', m.ContentCharAt(1));
        Assert.Equal('\uDE00', m.ContentCharAt(2));
        Assert.Equal('b', m.ContentCharAt(3));
        Assert.Equal('\0', m.ContentCharAt(-1));
        Assert.Equal('\0', m.ContentCharAt(4));
        Assert.Equal('\0', m.ContentCharAt(999));
    }

    [Fact]
    public void ContentScans_MatchStringOperations()
    {
        var m = new CopilotMessage();
        m.AppendContent("第一行\n| a | b |\n第二行");
        Assert.True(m.ContentContains('\n'));
        Assert.False(m.ContentContains('\r'));
        Assert.Equal(3, m.ContentLastIndexOf('\n', 6));
        Assert.Equal(13, m.ContentLastIndexOf('\n', 99));
        Assert.Equal(3, m.ContentIndexOf('\n', 0));
        Assert.Equal(13, m.ContentIndexOf('\n', 4));
        Assert.Equal(-1, m.ContentIndexOf('\n', 14));
        Assert.Equal("| a |", m.ContentSlice(4, 5));
        Assert.Equal("", m.ContentSlice(99, 5));
        Assert.Equal("", m.ContentSlice(0, 0));
        Assert.Equal("", m.ContentSlice(-1, 5));
        Assert.Equal("第二行", m.ContentSlice(14, 50));
        Assert.False(m.HasMaterializedContent);
    }

    // MARK: - SmoothStream message overloads

    private static void AssertNextVisibleMatchesStringVersion(CopilotMessage message, string displayed)
    {
        var viaString = SmoothStream.NextVisible(message.Content, displayed);
        var viaMessage = SmoothStream.NextVisible(message, displayed);
        Assert.Equal(viaString, viaMessage);
    }

    [Fact]
    public void NextVisible_MessageOverload_MatchesStringOverload()
    {
        var m = Message("第一行文字\n第二行文字还没写完");
        AssertNextVisibleMatchesStringVersion(m, "");
        AssertNextVisibleMatchesStringVersion(m, "第一行");
        AssertNextVisibleMatchesStringVersion(m, "完全不一致的前缀");
        AssertNextVisibleMatchesStringVersion(m, m.Content);

        var longText = new string('x', SmoothStream.MaxLength + 1);
        var longMsg = Message(longText);
        AssertNextVisibleMatchesStringVersion(longMsg, "");
        AssertNextVisibleMatchesStringVersion(longMsg, "xxx");

        var table = Message("前文\n| a | b");
        var tableStart = table.Content.IndexOf('|');
        AssertNextVisibleMatchesStringVersion(table, table.Content[..tableStart]);
    }

    [Fact]
    public void NextVisible_MessageOverload_DoesNotMaterializeFullSnapshotWhenPacing()
    {
        var m = new CopilotMessage();
        for (var i = 0; i < 40; i++) m.AppendContent("长回复片段，");
        var full = m.ContentLength;
        Assert.True(full < SmoothStream.MaxLength);

        var visible = SmoothStream.NextVisible(m, "");
        Assert.True(visible.Length > 0 && visible.Length < full);
        Assert.Equal(full, m.ContentLength);
        Assert.False(m.HasMaterializedContent);

        var next = SmoothStream.NextVisible(m, visible);
        Assert.StartsWith(visible, next, StringComparison.Ordinal);
        Assert.False(m.HasMaterializedContent);
    }

    [Fact]
    public void NextVisible_MessageOverload_ShrinkReturnsFullText()
    {
        var m = Message("完整的短文本");
        var displayed = "一段更长的旧显示内容，不应被保留";
        Assert.Equal(m.Content, SmoothStream.NextVisible(m, displayed));
    }

    [Fact]
    public void NextVisibleLength_ReportsRenderedLength()
    {
        var m = Message(new string('x', 100));
        var len = SmoothStream.NextVisibleLength(m, "");
        Assert.Equal(SmoothStream.NextVisible(m.Content, "").Length, len);
        Assert.Equal(100, SmoothStream.NextVisibleLength(m, m.Content));
    }

    [Theory]
    [InlineData("plain text with no newline")]
    [InlineData("前文\n| a | b |\n正文继续很长很长很长")]
    [InlineData("\U0001F600\U00020BB7 emoji 与生僻字混排\n| c | d |")]
    public void NextStreamCut_MessageOverload_MatchesStringOverloadForEveryFrom(string full)
    {
        var m = Message(full);
        for (var from = 0; from <= full.Length; from++)
        {
            Assert.Equal(SmoothStream.NextStreamCut(full, from), SmoothStream.NextStreamCut(m, from));
        }
    }

    [Fact]
    public void NextStreamCut_MessageOverload_NeverSplitsSurrogatePair()
    {
        var m = new CopilotMessage();
        m.AppendContent("a\U0001F600b\U00020BB7c");
        for (var from = 0; from <= m.ContentLength; from++)
        {
            var cut = SmoothStream.NextStreamCut(m, from);
            if (cut == 0 || cut == m.ContentLength) continue;
            var last = m.ContentCharAt(cut - 1);
            Assert.False(last >= 0xD800 && last <= 0xDBFF);
        }
    }

    [Fact]
    public void AdvanceCodePoints_MessageOverload_MatchesStringOverload()
    {
        var m = Message("a\U0001F600b\U00020BB7c");
        for (var from = 0; from <= m.ContentLength; from++)
        {
            for (var count = 0; count <= 4; count++)
            {
                Assert.Equal(
                    SmoothStream.AdvanceCodePoints(m.Content, from, count),
                    SmoothStream.AdvanceCodePoints(m, from, count));
            }
        }
    }

    // MARK: - MarkdownBlockCache message overload

    private static void AssertSameBlocks(IReadOnlyList<MarkdownBlock> expected, IReadOnlyList<MarkdownBlock> actual)
    {
        Assert.Equal(expected.Count, actual.Count);
        for (var i = 0; i < expected.Count; i++)
        {
            Assert.True(MarkdownBlockCache.BlockEquals(expected[i], actual[i]),
                $"block {i} differs: {expected[i]} vs {actual[i]}");
        }
    }

    [Fact]
    public void MarkdownCache_MessageOverload_MatchesFullParseAtEveryAppend()
    {
        var doc = """
            # 标题

            第一段正文，包含 **加粗** 和 `code`。

            第二段第一行
            第二段第二行

            | 列A | 列B |
            | --- | ---: |
            | 值1 | 值2 |

            ```csharp
            var x = 1;
            ```

            最后一段。
            """.Replace("\r\n", "\n");
        var cache = new MarkdownBlockCache();
        var message = new CopilotMessage { Role = MessageRole.Assistant, Streaming = true };
        for (var i = 0; i < doc.Length; i++)
        {
            message.AppendContent(doc[i].ToString());
            var inc = cache.Parse(message, streaming: true);
            AssertSameBlocks(MarkdownParser.Parse(message.Content, streaming: true), inc);
        }
    }

    [Fact]
    public void MarkdownCache_MessageOverload_UnchangedVersionSkipsReparse()
    {
        var cache = new MarkdownBlockCache();
        var message = Message("第一段\n\n第二段");
        var first = cache.Parse(message, streaming: true);
        var second = cache.Parse(message, streaming: true);
        Assert.Same(first, second);
    }

    [Fact]
    public void MarkdownCache_MessageOverload_RewriteFallsBackToFullParse()
    {
        var cache = new MarkdownBlockCache();
        var message = Message("第一段完整\n\n第二段正在生成");
        cache.Parse(message, streaming: true);
        message.Content = "完全重写\n\n新段落";
        var after = cache.Parse(message, streaming: true);
        AssertSameBlocks(MarkdownParser.Parse("完全重写\n\n新段落", streaming: true), after);
    }

    [Fact]
    public void MarkdownCache_MessageOverload_CrlfFallsBackToFullParse()
    {
        var cache = new MarkdownBlockCache();
        var message = new CopilotMessage { Streaming = true };
        message.AppendContent("第一段\r\n\r\n第二段");
        var first = cache.Parse(message, streaming: true);
        AssertSameBlocks(MarkdownParser.Parse("第一段\r\n\r\n第二段", streaming: true), first);
        message.AppendContent("\r\n\r\n第三段");
        var second = cache.Parse(message, streaming: true);
        AssertSameBlocks(MarkdownParser.Parse(message.Content, streaming: true), second);
    }

    [Fact]
    public void MarkdownCache_MessageOverload_FinishingStreamMatchesNonStreamingParse()
    {
        var cache = new MarkdownBlockCache();
        var message = Message("前言\n\n- 一\n- 二");
        cache.Parse(message, streaming: true);
        message.AppendContent("\n- 三");
        cache.Parse(message, streaming: true);
        var finalParsed = cache.Parse(message, streaming: false);
        AssertSameBlocks(MarkdownParser.Parse(message.Content, streaming: false), finalParsed);
    }

    [Fact]
    public void MarkdownCache_MessageOverload_IncrementalTailDoesNotMaterializeWholeContent()
    {
        var cache = new MarkdownBlockCache();
        var message = new CopilotMessage { Streaming = true };
        message.AppendContent("第一段完整。\n\n");
        message.AppendContent("第二段开始");
        cache.Parse(message, streaming: true); // full parse materializes once
        Assert.True(message.HasMaterializedContent);
        // Further appends invalidate the snapshot; the tail-only fast path must not re-create it.
        for (var i = 0; i < 20; i++) message.AppendContent("继续写。");
        var blocks = cache.Parse(message, streaming: true);
        AssertSameBlocks(MarkdownParser.Parse(message.Content, streaming: true), blocks);
    }

    [Fact]
    public void MarkdownCache_StringAndMessageOverloads_InterleaveWithoutStaleResults()
    {
        var cache = new MarkdownBlockCache();
        var message = Message("第一段\n\n第二段");
        AssertSameBlocks(MarkdownParser.Parse("第一段\n\n第二段", streaming: true), cache.Parse(message, streaming: true));
        // String overload after the message overload must re-parse (not compare against a stale cache).
        AssertSameBlocks(MarkdownParser.Parse("另一份文本\n\n第二段", streaming: true), cache.Parse("另一份文本\n\n第二段", streaming: true));
        message.AppendContent("继续");
        AssertSameBlocks(MarkdownParser.Parse(message.Content, streaming: true), cache.Parse(message, streaming: true));
    }
}

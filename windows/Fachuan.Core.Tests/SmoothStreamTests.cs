using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class SmoothStreamTests
{
    [Fact]
    public void AdvanceCodePoints_ZeroOrNegative_ReturnsFrom()
    {
        Assert.Equal(1, SmoothStream.AdvanceCodePoints("abc", 1, 0));
        Assert.Equal(1, SmoothStream.AdvanceCodePoints("abc", 1, -3));
    }

    [Fact]
    public void AdvanceCodePoints_Ascii_OnePerUnit()
    {
        Assert.Equal(3, SmoothStream.AdvanceCodePoints("abcdef", 0, 3));
        Assert.Equal(4, SmoothStream.AdvanceCodePoints("abcdef", 2, 2));
    }

    [Fact]
    public void AdvanceCodePoints_SurrogatePairs_NotSplit()
    {
        var emoji = "\U0001F600"; // 2 UTF-16 units, 1 code point
        Assert.Equal(2, emoji.Length);
        Assert.Equal(2, SmoothStream.AdvanceCodePoints(emoji, 0, 1));
        Assert.Equal(3, SmoothStream.AdvanceCodePoints("a" + emoji + "b", 1, 1));

        var rare = "\U00020BB7"; // 𠮷
        Assert.Equal(2, rare.Length);
        Assert.Equal(2, SmoothStream.AdvanceCodePoints(rare, 0, 1));
        Assert.Equal(3, SmoothStream.AdvanceCodePoints("x" + rare + "y", 1, 1));
    }

    [Fact]
    public void AdvanceCodePoints_MixedSurrogates_CountedAsCodePoints()
    {
        var text = "\U0001F600\U00020BB7a";
        Assert.Equal(5, text.Length);
        Assert.Equal(4, SmoothStream.AdvanceCodePoints(text, 0, 2));
        Assert.Equal(5, SmoothStream.AdvanceCodePoints(text, 0, 3));
    }

    [Fact]
    public void AdvanceCodePoints_Clamps_ToLength()
    {
        Assert.Equal(2, SmoothStream.AdvanceCodePoints("ab", 0, 99));
        Assert.Equal(2, SmoothStream.AdvanceCodePoints("\U0001F600", 0, 5));
    }

    [Fact]
    public void AdvanceCodePoints_LoneHighSurrogate_AdvancesOne()
    {
        var lone = "\uD800x";
        Assert.Equal(1, SmoothStream.AdvanceCodePoints(lone, 0, 1));
    }

    [Fact]
    public void AdvanceCodePoints_NegativeFrom_TreatedAsZero()
    {
        Assert.Equal(2, SmoothStream.AdvanceCodePoints("abc", -2, 2));
    }

    [Fact]
    public void NextStreamCut_EmptyBacklog_ReturnsLength()
    {
        Assert.Equal(6, SmoothStream.NextStreamCut("abcdef", 6));
        Assert.Equal(6, SmoothStream.NextStreamCut("abcdef", 99));
    }

    [Fact]
    public void NextStreamCut_SmallBacklog_UsesMinStep()
    {
        Assert.Equal(SmoothStream.MinStep, SmoothStream.NextStreamCut("abcdefghij", 0));
    }

    [Fact]
    public void NextStreamCut_LargerBacklog_ReleasesMore()
    {
        var full = new string('x', 400);
        var small = SmoothStream.NextStreamCut(full, 380) - 380;
        var medium = SmoothStream.NextStreamCut(full, 240) - 240;
        var large = SmoothStream.NextStreamCut(full, 80) - 80;
        Assert.True(medium > small);
        Assert.True(large > medium);
    }

    [Fact]
    public void NextStreamCut_StepEqualsCeilBacklogOverDivisor()
    {
        var full = new string('x', 1000);
        const int from = 200;
        var expected = Math.Max(SmoothStream.MinStep,
            (int)Math.Ceiling((full.Length - from) / (double)SmoothStream.BacklogDivisor));
        Assert.Equal(from + expected, SmoothStream.NextStreamCut(full, from));
    }

    [Fact]
    public void NextStreamCut_UnfinishedTableRow_WaitsAtLineStart()
    {
        const string full = "前文\n| a | b";
        var cut = SmoothStream.NextStreamCut(full, 3);
        Assert.Equal(3, cut);
        Assert.Equal("前文\n", full[..cut]);
    }

    [Fact]
    public void NextStreamCut_IndentedTableRow_AlsoRecognized()
    {
        const string full = "正文\n   | 标题";
        var lineStart = full.IndexOf("   |", StringComparison.Ordinal);
        Assert.Equal(lineStart, SmoothStream.NextStreamCut(full, lineStart));
    }

    [Fact]
    public void NextStreamCut_FinishedTableRow_ReleasesWholeLine()
    {
        const string full = "前文\n| a | b |\n后续正文";
        const int lineStart = 3;
        var lineEnd = full.IndexOf('\n', lineStart) + 1;
        Assert.Equal(lineEnd, SmoothStream.NextStreamCut(full, lineStart));
    }

    [Fact]
    public void NextStreamCut_CutInsideTableRow_SnapsToLineEnd()
    {
        var full = "前文\n| a | b |\n" + new string('x', 50);
        var lineEnd = full.IndexOf('\n', 3) + 1;
        Assert.Equal(lineEnd, SmoothStream.NextStreamCut(full, 4));
    }

    [Fact]
    public void NextStreamCut_CutBeyondLineEnd_DoesNotGoBackwards()
    {
        var full = "前文\n| a | b |\n" + new string('x', 400);
        var lineEnd = full.IndexOf('\n', 3) + 1;
        var cut = SmoothStream.NextStreamCut(full, 0);
        Assert.True(cut > lineEnd);
        Assert.True(cut <= full.Length);
    }

    [Fact]
    public void NextStreamCut_NonTableLine_UsesPlainStep()
    {
        const string full = "第一行文字\n第二行文字还没写完";
        var cut = SmoothStream.NextStreamCut(full, 0);
        Assert.True(cut > 0 && cut < full.Length);
    }

    [Theory]
    [InlineData("")]
    [InlineData("plain text with no newline")]
    [InlineData("前文\n| a | b |\n正文继续很长很长很长")]
    [InlineData("\U0001F600\U00020BB7 emoji 与生僻字混排\n| c | d |")]
    public void NextStreamCut_AlwaysInRange_AndPrefixSafe(string full)
    {
        for (var from = 0; from <= full.Length; from++)
        {
            var cut = SmoothStream.NextStreamCut(full, from);
            Assert.InRange(cut, from, full.Length);
            // Shorter prefix must be the start of the longer one (cut never retreats).
            // Ordinal: `from` may sit inside a surrogate pair; culture-aware compare dislikes lone surrogates.
            Assert.True(full[..cut].StartsWith(full[..from], StringComparison.Ordinal));
        }
    }

    [Fact]
    public void NextStreamCut_NeverSplitsSurrogatePair()
    {
        const string full = "a\U0001F600b\U00020BB7c";
        for (var from = 0; from <= full.Length; from++)
        {
            var cut = SmoothStream.NextStreamCut(full, from);
            if (cut == 0 || cut == full.Length) continue;
            var last = full[cut - 1];
            Assert.False(last >= 0xD800 && last <= 0xDBFF);
        }
    }

    [Fact]
    public void NextStreamCut_StallOnlyForUnfinishedTableRow()
    {
        const string full = "正文\n| a | b";
        var lineStart = full.IndexOf('|');
        Assert.Equal(lineStart, SmoothStream.NextStreamCut(full, lineStart));
        Assert.True(SmoothStream.NextStreamCut("普通正文还没完", 0) > 0);
    }

    [Fact]
    public void NextVisible_EmptyDisplayed_StartsPacing()
    {
        // backlog 100 → ceil(100/8) = 13 released this tick
        var full = new string('x', 100);
        var visible = SmoothStream.NextVisible(full, "");
        Assert.Equal(13, visible.Length);
        Assert.StartsWith(visible, full);
    }

    [Fact]
    public void NextVisible_LargeBacklog_JumpsToFull()
    {
        var full = new string('x', 3000);
        Assert.Equal(full, SmoothStream.NextVisible(full, ""));
    }

    [Fact]
    public void NextVisible_TooLongText_ShowsFull()
    {
        var full = new string('x', SmoothStream.MaxLength + 1);
        Assert.Equal(full, SmoothStream.NextVisible(full, ""));
    }

    [Fact]
    public void NextVisible_RewrittenSnapshot_ShowsFull()
    {
        const string full = "completely different text";
        Assert.Equal(full, SmoothStream.NextVisible(full, "completely wrong"));
    }

    [Fact]
    public void NextVisible_FullIsPrefixDisplayed_ShowsFull()
    {
        const string displayed = "abc";
        Assert.Equal(displayed, SmoothStream.NextVisible(displayed, displayed));
    }
}

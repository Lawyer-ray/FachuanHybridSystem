using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class ScrollAnchorTests
{
    private static AnchorRow Row(string key, double top, double height = 100) => new(key, top, height);

    [Fact]
    public void Capture_PicksFirstIntersectingRowAndDelta()
    {
        var rows = new[] { Row("a", 0, 100), Row("b", 114, 80), Row("c", 208, 60) };
        var anchor = ScrollAnchorMath.Capture(rows, 130);
        Assert.NotNull(anchor);
        Assert.Equal("b", anchor!.Value.Key);
        Assert.Equal(1, anchor.Value.Index);
        Assert.Equal(16.0, anchor.Value.Delta);

        // Exactly at a row boundary: the finished row is skipped.
        var atBoundary = ScrollAnchorMath.Capture(rows, 100);
        Assert.Equal("b", atBoundary!.Value.Key);
        Assert.Equal(-14.0, atBoundary.Value.Delta); // sits in the 14px spacing gap
    }

    [Fact]
    public void Resolve_PrependShiftsOffsetByInsertedHeight()
    {
        var before = new[] { Row("a", 0, 100), Row("b", 114, 80), Row("c", 208, 60) };
        var anchor = ScrollAnchorMath.Capture(before, 130)!.Value; // b, delta 16

        var after = new[] { Row("p1", 0, 120), Row("p2", 134, 90), Row("a", 238, 100), Row("b", 352, 80) };
        var resolved = ScrollAnchorMath.Resolve(anchor, after, maxOffset: 1000);
        Assert.Equal(368.0, resolved); // newTop 352 + 16 == old 130 + (238 - 0)
    }

    [Fact]
    public void Resolve_FontOrThemeRewriteUsesFreshRowTop()
    {
        var anchor = new ScrollAnchor("b", 1, 16);
        var after = new[] { Row("a", 0, 140), Row("b", 154, 80) }; // a grew from 100 to 140
        Assert.Equal(170.0, ScrollAnchorMath.Resolve(anchor, after, 500));
    }

    [Fact]
    public void Resolve_ClampsToScrollableRange()
    {
        var anchor = new ScrollAnchor("b", 1, 16);
        var after = new[] { Row("a", 0, 100), Row("b", 114, 80) };
        Assert.Equal(130.0, ScrollAnchorMath.Resolve(anchor, after, 140));
        Assert.Equal(0.0, ScrollAnchorMath.Resolve(new ScrollAnchor("a", 0, -200), after, 140));
        Assert.Equal(0.0, ScrollAnchorMath.Resolve(anchor, after, -5));
    }

    [Fact]
    public void Resolve_RemovedAnchorFallsBackToNearestRow()
    {
        var rows = new[] { Row("a", 0, 100), Row("c", 114, 80), Row("d", 208, 60) };
        // Anchor row "b" (slot 1) was removed: the successor that slid into slot 1 is used.
        Assert.Equal(114.0, ScrollAnchorMath.Resolve(new ScrollAnchor("b", 1, 16), rows, 1000));
        // Anchor at slot 0 removed: the first surviving row slides into slot 0.
        Assert.Equal(0.0, ScrollAnchorMath.Resolve(new ScrollAnchor("gone", 0, 16), rows, 1000));
        // Anchor was the tail and the list shrank: fall back to the last surviving row.
        Assert.Equal(114.0, ScrollAnchorMath.Resolve(new ScrollAnchor("tail", 2, 16), rows[..2], 1000));
        // Fallback is clamped too; empty rows have nothing to anchor to.
        Assert.Equal(100.0, ScrollAnchorMath.Resolve(new ScrollAnchor("b", 1, 16), rows, 100));
        Assert.Null(ScrollAnchorMath.Resolve(new ScrollAnchor("b", 1, 16), Array.Empty<AnchorRow>(), 1000));
        Assert.Null(ScrollAnchorMath.Capture(Array.Empty<AnchorRow>(), 10));
        Assert.Null(ScrollAnchorMath.Capture(new[] { Row("zero", 0, 0) }, 0));
    }
}

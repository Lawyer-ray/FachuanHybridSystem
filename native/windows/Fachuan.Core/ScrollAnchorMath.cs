namespace Fachuan.Core;

/// <summary>One measured transcript row: stable key plus top/height in panel content coordinates.</summary>
public readonly record struct AnchorRow(string Key, double Top, double Height);

/// <summary>
/// A reading anchor: the first row visible at the viewport top, its ordinal slot, and the
/// viewport offset inside that row (<c>Delta = viewportOffset - rowTop</c>, negative in a gap).
/// </summary>
public readonly record struct ScrollAnchor(string Key, int Index, double Delta);

/// <summary>
/// Pure geometry for keeping a non-bottom reading position across a panel rebuild. The Shell
/// measures rows after layout (TransformToVisual(MessagePanel)) and hands the numbers here;
/// keeping the math in Core makes prepend/font-change/clamp/removal invariants unit-testable.
/// </summary>
public static class ScrollAnchorMath
{
    /// <summary>
    /// Captures the first row that intersects the viewport top. Rows with no height are skipped;
    /// returns null when no measured row intersects (empty list or offset past the last row).
    /// </summary>
    public static ScrollAnchor? Capture(IEnumerable<AnchorRow> rows, double viewportOffset)
    {
        if (viewportOffset < 0) viewportOffset = 0;
        var index = 0;
        foreach (var row in rows)
        {
            if (row.Height > 0 && row.Top + row.Height > viewportOffset)
            {
                return new ScrollAnchor(row.Key, index, viewportOffset - row.Top);
            }
            index++;
        }
        return null;
    }

    /// <summary>
    /// Resolves the new viewport offset for a captured anchor against rebuilt rows. Prepending
    /// rows above the anchor raises its top (and the result) by the inserted height; rows whose
    /// height changed (font/theme) use the fresh top. If the anchored row disappeared (removal /
    /// regenerate truncation), falls back to the nearest surviving row at the anchor's old slot
    /// (the successor that slid into it, else the last row). Clamps to [0, maxOffset].
    /// Returns null only when there are no rows to anchor to.
    /// </summary>
    public static double? Resolve(ScrollAnchor anchor, IEnumerable<AnchorRow> rows, double maxOffset)
    {
        var max = Math.Max(0, maxOffset);
        var index = 0;
        double? slotTop = null;
        var lastTop = 0.0;
        foreach (var row in rows)
        {
            if (row.Key == anchor.Key)
            {
                return Math.Clamp(row.Top + anchor.Delta, 0, max);
            }
            if (index == Math.Max(0, anchor.Index)) slotTop = row.Top;
            lastTop = row.Top;
            index++;
        }
        if (index == 0) return null;
        // Anchor row disappeared: use the surviving row at its old ordinal slot (the successor
        // that slid into it), or the last row when the list shrank past the slot; land on its top.
        return Math.Clamp(slotTop ?? lastTop, 0, max);
    }
}

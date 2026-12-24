using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class WindowPlacementTests
{
    private static WindowPlacementState Saved(int x, int y, int w, int h, int dpi = 96, bool max = false) => new()
    {
        X = x,
        Y = y,
        Width = w,
        Height = h,
        Dpi = dpi,
        Maximized = max,
    };

    [Fact]
    public void Restore_NoSaved_CentersDefaultAndScalesWithDpi()
    {
        var work = new PixelRect(0, 0, 1920, 1040);
        var p1 = WindowPlacementEngine.Restore(work, null, 1.0);
        Assert.Equal(new PixelRect(300, 80, 1320, 880), p1.InitialRect);
        Assert.Equal(new PixelRect(300, 80, 1320, 880), p1.FinalRect);
        Assert.Equal(900, p1.MinWidthPx);
        Assert.Equal(620, p1.MinHeightPx);
        Assert.False(p1.Maximize);

        var p2 = WindowPlacementEngine.Restore(work, null, 1.5);
        // Initial probe stays DIP-sized; final scales to the monitor and re-centers.
        Assert.Equal(new PixelRect(300, 80, 1320, 880), p2.InitialRect);
        Assert.Equal(1613, p2.FinalRect.Width);
        Assert.Equal(930, p2.FinalRect.Height);
        Assert.Equal(153, p2.FinalRect.X);
        // y is computed from the pre-minimum height (894) and then clamped, mirroring WindowService.
        Assert.Equal(73, p2.FinalRect.Y);
        Assert.Equal(1350, p2.MinWidthPx);
        Assert.Equal(930, p2.MinHeightPx);
    }

    [Fact]
    public void Restore_SavedSecondaryMonitor_KeepsNegativeOrigin()
    {
        var work = new PixelRect(-1920, 0, 1920, 1040);
        var saved = Saved(-1800, 50, 1200, 800);
        var plan = WindowPlacementEngine.Restore(work, saved, 1.0);
        Assert.Equal(new PixelRect(-1800, 50, 1200, 800), plan.InitialRect);
        Assert.Equal(new PixelRect(-1800, 50, 1200, 800), plan.FinalRect);

        // Secondary display gone: the saved origin is clamped into the primary work area.
        var primary = new PixelRect(0, 0, 1920, 1040);
        var clamped = WindowPlacementEngine.Restore(primary, saved, 1.0);
        Assert.Equal(0, clamped.FinalRect.X);
        Assert.Equal(50, clamped.FinalRect.Y);
    }

    [Fact]
    public void Restore_LegacyDpiIsNotScaled_AndToleranceWindowSkipsRescale()
    {
        var work = new PixelRect(0, 0, 3840, 2160);
        var legacy = Saved(100, 100, 1500, 1000, dpi: 0);
        var planLegacy = WindowPlacementEngine.Restore(work, legacy, 1.5);
        Assert.Equal(1500, planLegacy.FinalRect.Width);
        Assert.Equal(1000, planLegacy.FinalRect.Height);

        var at96 = Saved(100, 100, 1000, 700, dpi: 96);
        var scaled = WindowPlacementEngine.Restore(work, at96, 1.5);
        Assert.Equal(1500, scaled.FinalRect.Width);
        Assert.Equal(1050, scaled.FinalRect.Height);

        var near = WindowPlacementEngine.Restore(work, Saved(100, 100, 1000, 700, dpi: 96), 1.005);
        Assert.Equal(1000, near.FinalRect.Width);
    }

    [Fact]
    public void Restore_OversizedAndTinySaved_ClampedAndMinimumEnforced()
    {
        var work = new PixelRect(0, 0, 1920, 1040);
        var big = WindowPlacementEngine.Restore(work, Saved(500, 500, 5000, 4000), 1.0);
        Assert.Equal(1920, big.FinalRect.Width);
        Assert.Equal(1040, big.FinalRect.Height);
        Assert.InRange(big.FinalRect.X, 0, 0);
        Assert.InRange(big.FinalRect.Y, 0, 0);

        var tiny = WindowPlacementEngine.Restore(work, Saved(200, 100, 200, 100, dpi: 96), 1.25);
        Assert.Equal(1125, tiny.FinalRect.Width);
        Assert.Equal(775, tiny.FinalRect.Height);
        Assert.InRange(tiny.FinalRect.X, 0, work.Width - tiny.FinalRect.Width);
        Assert.InRange(tiny.FinalRect.Y, 0, work.Height - tiny.FinalRect.Height);
    }

    [Fact]
    public void Restore_ZeroSizeMaximizedPlaceholder_StillCarriesFlag()
    {
        // Restore reads geometry only from sized records; WindowService overlays Maximize from the
        // raw state, so a 0x0 placeholder must still report the flag in the engine contract.
        var work = new PixelRect(0, 0, 1920, 1040);
        var placeholder = Saved(0, 0, 0, 0, max: true);
        var plan = WindowPlacementEngine.Restore(work, placeholder, 1.0);
        Assert.Equal(new PixelRect(300, 80, 1320, 880), plan.FinalRect);
        Assert.True(placeholder.Maximized);
        Assert.False(WindowPlacementEngine.Restore(work, Saved(0, 0, 0, 0, max: false), 1.0).Maximize);
    }

    [Fact]
    public void Capture_MatchesModeMatrix()
    {
        var prev = Saved(10, 20, 1000, 700, dpi: 144);
        var max = WindowPlacementEngine.Capture(prev, WindowPlacementMode.Maximized, null, 192);
        Assert.Equal((10, 20, 1000, 700, 144), (max.X, max.Y, max.Width, max.Height, max.Dpi));
        Assert.True(max.Maximized);

        prev.Maximized = true;
        var min = WindowPlacementEngine.Capture(prev, WindowPlacementMode.Minimized, null, 192);
        Assert.True(min.Maximized);
        Assert.Equal(144, min.Dpi);

        var emptyMax = WindowPlacementEngine.Capture(null, WindowPlacementMode.Maximized, null, 120);
        Assert.Equal((0, 0, 0, 0), (emptyMax.X, emptyMax.Y, emptyMax.Width, emptyMax.Height));
        Assert.True(emptyMax.Maximized);

        prev.Maximized = false;
        var restored = WindowPlacementEngine.Capture(prev, WindowPlacementMode.Restored, new PixelRect(1, 2, 3, 4), 96);
        Assert.Equal((1, 2, 3, 4, 96), (restored.X, restored.Y, restored.Width, restored.Height, restored.Dpi));
        Assert.False(restored.Maximized);
    }

    [Fact]
    public void Restore_SmallWorkArea_MinimumNeverExceedsWorkArea()
    {
        // 1280x720 @2.0 → 900/620 DIP minimum would be 1800x1240 > work area; capped to 90% of
        // the work area (1152x648) so the window can still be shrunk on that screen.
        var small = new PixelRect(0, 0, 1280, 720);
        var p1 = WindowPlacementEngine.Restore(small, null, 2.0);
        Assert.Equal(1152, p1.MinWidthPx);
        Assert.Equal(648, p1.MinHeightPx);
        Assert.True(p1.MinWidthPx < small.Width, "must not be pinned to the full work area");
        // Final rect still fits the work area.
        Assert.True(p1.FinalRect.Width <= small.Width);
        Assert.True(p1.FinalRect.Height <= small.Height);

        var laptop = new PixelRect(0, 0, 1366, 728);
        var p2 = WindowPlacementEngine.Restore(laptop, null, 1.5);
        Assert.Equal(1229, p2.MinWidthPx);
        Assert.Equal(655, p2.MinHeightPx);
        // Normal screens keep the DIP minimum unchanged (1350/930 @1.5 on 1920x1040).
        var normal = new PixelRect(0, 0, 1920, 1040);
        var p3 = WindowPlacementEngine.Restore(normal, null, 1.5);
        Assert.Equal(1350, p3.MinWidthPx);
        Assert.Equal(930, p3.MinHeightPx);
        // Direct helper contract.
        Assert.Equal(900, WindowPlacementEngine.MinimumPixels(900, 1.0, 1920));
        Assert.Equal(1152, WindowPlacementEngine.MinimumPixels(900, 2.0, 1280));
        Assert.Equal(648, WindowPlacementEngine.MinimumPixels(620, 2.0, 720));
        // NaN/0/negative scale falls back to 1.0 (NormalizeDpiScale).
        Assert.Equal(900, WindowPlacementEngine.MinimumPixels(900, double.NaN, 1920));
        Assert.Equal(900, WindowPlacementEngine.MinimumPixels(900, 0, 1920));
        Assert.Equal(900, WindowPlacementEngine.MinimumPixels(900, -1, 1920));
        // Degenerate work area still yields a positive minimum (never 0 / negative).
        Assert.Equal(1, WindowPlacementEngine.MinimumPixels(900, 1.0, 0));
    }
}

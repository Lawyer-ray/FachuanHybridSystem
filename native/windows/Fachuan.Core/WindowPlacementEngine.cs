namespace Fachuan.Core;

/// <summary>Persisted window geometry (physical pixels + monitor DPI + Maximized flag).</summary>
public sealed class WindowPlacementState
{
    public int X { get; set; }
    public int Y { get; set; }
    public int Width { get; set; }
    public int Height { get; set; }
    public bool Maximized { get; set; }
    /// <summary>Monitor DPI (96 = 100%) when the restored geometry was captured; 0 for legacy entries.</summary>
    public int Dpi { get; set; }
}

/// <summary>Physical-pixel rectangle (Win32/AppWindow units, can have negative origin on multi-monitor).</summary>
public readonly record struct PixelRect(int X, int Y, int Width, int Height);

/// <summary>How a window was closed; matches the persisted Maximized flag semantics.</summary>
public enum WindowPlacementMode
{
    Restored,
    Maximized,
    Minimized,
}

public readonly record struct PlacementPlan(
    PixelRect InitialRect, PixelRect FinalRect, int MinWidthPx, int MinHeightPx, bool Maximize);

/// <summary>
/// Pure multi-monitor / mixed-DPI window placement math, mirroring native/windows WindowService
/// and cross-platform unit-testable. Restore runs in two phases: InitialRect is computed before
/// the window moves to the target monitor (DPI unknown), FinalRect after GetDpiForWindow reports
/// the target monitor's DPI.
/// </summary>
public static class WindowPlacementEngine
{
    public const int MinWidthDip = 900;
    public const int MinHeightDip = 620;
    public const int DefaultWidthDip = 1320;
    public const int DefaultHeightDip = 880;
    /// <summary>On cramped/high-DPI screens the minimum is also capped to 90% of the work area so
    /// the window can still be shrunk (900x620 DIP at 2x = 1800x1240 on a 1280x720 screen).</summary>
    public const double MinWorkFraction = 0.9;

    /// <summary>DPI scale clamped to the same [0.5, 4.0] range as WindowService.DpiScale.</summary>
    public static double NormalizeDpiScale(double rawScale) =>
        double.IsNaN(rawScale) || rawScale <= 0 ? 1.0 : Math.Clamp(rawScale, 0.5, 4.0);

    /// <summary>Minimum window dimension in physical pixels: the DIP floor scaled by DPI, capped
    /// to <see cref="MinWorkFraction"/> of the work area so it never pins the window to the screen.</summary>
    public static int MinimumPixels(int dip, double scale, int workPx) =>
        Math.Min((int)Math.Round(dip * NormalizeDpiScale(scale)),
                 Math.Max(1, (int)Math.Floor(workPx * MinWorkFraction)));

    public static PlacementPlan Restore(PixelRect work, WindowPlacementState? saved, double dpiScale)
    {
        var scale = NormalizeDpiScale(dpiScale);
        var hasSaved = saved is { Width: > 0, Height: > 0 };
        // Default size is DIP: the initial probe rect is computed at scale 1.0 and only centered
        // on the target work area; the final rect re-scales once the monitor DPI is known.
        var probeW = Math.Min(DefaultWidthDip, (int)(work.Width * 0.84));
        var probeH = Math.Min(DefaultHeightDip, (int)(work.Height * 0.86));
        var probeX = work.X + (work.Width - probeW) / 2;
        var probeY = work.Y + (work.Height - probeH) / 2;

        int w, h, x, y;
        // Phase-1 rect (before the window moves, DPI scale unknown): saved size clamped to the
        // work area / default probe, never DPI-scaled.
        PixelRect initial;
        if (hasSaved)
        {
            var iw = Math.Min(saved!.Width, work.Width);
            var ih = Math.Min(saved.Height, work.Height);
            var ix = Math.Clamp(saved.X, work.X, work.X + Math.Max(0, work.Width - iw));
            var iy = Math.Clamp(saved.Y, work.Y, work.Y + Math.Max(0, work.Height - ih));
            initial = new PixelRect(ix, iy, iw, ih);
            w = iw;
            h = ih;
            x = ix;
            y = iy;
            var savedDpi = saved.Dpi;
            if (savedDpi > 0)
            {
                // <= 0 means a legacy entry captured before DPI was recorded: keep raw size.
                var ratio = scale / (savedDpi / 96.0);
                if (Math.Abs(ratio - 1.0) > 0.01)
                {
                    w = (int)Math.Round(w * ratio);
                    h = (int)Math.Round(h * ratio);
                }
            }
        }
        else
        {
            initial = new PixelRect(probeX, probeY, probeW, probeH);
            w = Math.Min((int)Math.Round(DefaultWidthDip * scale), (int)Math.Round(work.Width * 0.84));
            h = Math.Min((int)Math.Round(DefaultHeightDip * scale), (int)Math.Round(work.Height * 0.86));
            x = work.X + (work.Width - w) / 2;
            y = work.Y + (work.Height - h) / 2;
        }

        // Cap the minimum to 90% of the work area: on small/high-DPI screens (e.g. 1280x720 @2x)
        // an unclamped 900/620 DIP minimum exceeds the work area and blocks any shrinking; capping
        // to the work area itself would still pin the window to the full screen.
        var minW = MinimumPixels(MinWidthDip, scale, work.Width);
        var minH = MinimumPixels(MinHeightDip, scale, work.Height);
        // Always enforce the DIP minimum in physical pixels (unless 90% of the work area is smaller).
        w = Math.Min(Math.Max(w, minW), work.Width);
        h = Math.Min(Math.Max(h, minH), work.Height);
        x = Math.Clamp(x, work.X, work.X + Math.Max(0, work.Width - w));
        y = Math.Clamp(y, work.Y, work.Y + Math.Max(0, work.Height - h));

        var final = new PixelRect(x, y, w, h);
        var maximize = saved?.Maximized == true;
        return new PlacementPlan(initial, final, minW, minH, maximize);
    }

    /// <summary>
    /// Captures the persisted placement. Restored writes the live bounds; maximized/minimized keep
    /// the last restored rect and only update the flag (minimized preserves the previous flag).
    /// </summary>
    public static WindowPlacementState Capture(
        WindowPlacementState? previous, WindowPlacementMode mode, PixelRect? restoredBounds, int dpi)
    {
        if (mode == WindowPlacementMode.Restored && restoredBounds is { } bounds)
        {
            return new WindowPlacementState
            {
                X = bounds.X,
                Y = bounds.Y,
                Width = bounds.Width,
                Height = bounds.Height,
                Dpi = dpi,
                Maximized = false,
            };
        }
        if (previous is { Width: > 0, Height: > 0 } p)
        {
            return new WindowPlacementState
            {
                X = p.X,
                Y = p.Y,
                Width = p.Width,
                Height = p.Height,
                Dpi = p.Dpi > 0 ? p.Dpi : dpi,
                Maximized = mode == WindowPlacementMode.Minimized ? p.Maximized : mode == WindowPlacementMode.Maximized,
            };
        }
        return new WindowPlacementState
        {
            X = 0,
            Y = 0,
            Width = 0,
            Height = 0,
            Dpi = dpi,
            Maximized = mode == WindowPlacementMode.Maximized,
        };
    }
}

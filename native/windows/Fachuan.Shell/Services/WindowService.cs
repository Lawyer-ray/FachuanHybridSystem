using System.Runtime.InteropServices;
using Fachuan.Core;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;

namespace Fachuan.Shell.Services;

/// <summary>
/// Manages Win11 window chrome (Mica/Acrylic backdrop, custom TitleBar, icon,
/// minimum dimensions, multi-monitor placement persistence, and foreground activation).
/// </summary>
public static class WindowService
{
    private const int MinWidth = 900;
    private const int MinHeight = 620;
    private const int SwShow = 5;
    private const int SwRestore = 9;

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool SetForegroundWindow(IntPtr hWnd);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool IsIconic(IntPtr hWnd);

    [DllImport("user32.dll")]
    private static extern uint GetDpiForWindow(IntPtr hWnd);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool IsWindowVisible(IntPtr hWnd);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool FlashWindowEx(ref FlashWInfo pwfi);

    [DllImport("user32.dll")]
    private static extern IntPtr GetForegroundWindow();

    [DllImport("user32.dll")]
    private static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);

    [DllImport("kernel32.dll")]
    private static extern uint GetCurrentThreadId();

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool IsHungAppWindow(IntPtr hWnd);

    private const uint FlashTray = 0x00000002;
    private const uint FlashTimerNoForeground = 0x0000000C;

    [StructLayout(LayoutKind.Sequential)]
    private struct FlashWInfo
    {
        public uint Size;
        public IntPtr Hwnd;
        public uint Flags;
        public uint Count;
        public uint Timeout;
    }

    private static Windows.Graphics.RectInt32 RectOf(PixelRect r) => new(r.X, r.Y, r.Width, r.Height);

    private static double DpiScale(IntPtr hwnd)
    {
        try
        {
            var dpi = hwnd == IntPtr.Zero ? 96u : GetDpiForWindow(hwnd);
            if (dpi == 0) dpi = 96;
            return Math.Clamp(dpi / 96.0, 0.5, 4.0);
        }
        catch (Exception)
        {
            return 1.0;
        }
    }

    /// <summary>Configures icon, backdrop and custom TitleBar. Returns true when a system backdrop (Mica/Acrylic) was applied.</summary>
    public static bool ConfigureChrome(Window window, TitleBar titleBar, ThemeService theme)
    {
        TrySetIcon(window);
        var backdrop = TryEnableBackdrop(window, theme);
        try
        {
            window.ExtendsContentIntoTitleBar = true;
            window.SetTitleBar(titleBar);
            theme.ApplyCaptionButtons();
            AppLogger.Info("window", "Custom TitleBar configured");
        }
        catch (Exception ex)
        {
            AppLogger.Warn("window", $"TitleBar setup failed: {ex.Message}");
        }
        return backdrop;
    }

    public static void RestorePlacement(Window window, AppSettings settings)
    {
        try
        {
            var appWindow = window.AppWindow;
            var hwnd = WinRT.Interop.WindowNative.GetWindowHandle(window);
            WindowPlacementState? saved = settings.WindowPlacement is { Width: > 0, Height: > 0 } p0 ? p0 : null;
            DisplayArea? target = null;
            if (saved != null)
            {
                // Pick the monitor that contains the saved window center so a window last used
                // on a secondary display reopens there instead of being clamped to primary.
                try
                {
                    var center = new Windows.Graphics.PointInt32(saved.X + saved.Width / 2, saved.Y + saved.Height / 2);
                    target = DisplayArea.GetFromPoint(center, DisplayAreaFallback.Nearest);
                }
                catch (Exception)
                {
                    target = null;
                }
            }
            var display = target ?? ResolveFallbackArea(appWindow);
            var area = display.WorkArea;
            var work = new PixelRect(area.X, area.Y, area.Width, area.Height);
            // Phase 1: move with the DPI-agnostic probe/saved rect so GetDpiForWindow reports the
            // target monitor's DPI (multi-monitor mixed-DPI restore needs the real scale).
            if (saved == null)
            {
                // First run / placeholder-only record: no need to probe another monitor first, and
                // the window is already on its target display so the real DPI is available now.
                appWindow.MoveAndResize(RectOf(WindowPlacementEngine.Restore(work, null, DpiScale(hwnd)).FinalRect), display);
            }
            else
            {
                var probe = WindowPlacementEngine.Restore(work, saved, 1.0);
                appWindow.MoveAndResize(RectOf(probe.InitialRect), display);
            }
            var scale = DpiScale(hwnd);
            // Phase 2: re-run with the actual monitor scale (legacy Dpi<=0 entries are not scaled).
            var plan = WindowPlacementEngine.Restore(work, saved, scale) with
            {
                // Zero-size placeholder records (first run closed maximized/minimized) carry only
                // the flag; `saved` filters them out for geometry, so read Maximize from the raw state.
                Maximize = settings.WindowPlacement?.Maximized == true,
            };
            if (saved != null)
            {
                appWindow.MoveAndResize(RectOf(plan.FinalRect), display);
            }
            if (appWindow.Presenter is OverlappedPresenter presenter)
            {
                presenter.PreferredMinimumWidth = plan.MinWidthPx;
                presenter.PreferredMinimumHeight = plan.MinHeightPx;
                if (plan.Maximize) presenter.Maximize();
                TrackMinimumSize(window, hwnd, appWindow, scale);
            }
        }
        catch (Exception ex)
        {
            AppLogger.Warn("window", $"RestorePlacement failed: {ex.GetType().Name}");
        }
    }

    /// <summary>
    /// PreferredMinimum* is expressed in physical pixels, so a window moved to a display with a
    /// different scale keeps a stale DIP floor. Re-apply it when the monitor DPI changes; never
    /// move/resize here to avoid fighting the user's drag.
    /// </summary>
    private static readonly System.Runtime.CompilerServices.ConditionalWeakTable<Window, AppWindowChangedHandler> MinSizeHandlers = new();

    private sealed class AppWindowChangedHandler
    {
        public AppWindow? AppWindow;
        public Windows.Foundation.TypedEventHandler<AppWindow, AppWindowChangedEventArgs>? Handler;
    }

    /// <summary>Detaches the minimum-size AppWindow.Changed subscription added by RestorePlacement.</summary>
    public static void StopTrackingMinimumSize(Window window)
    {
        try
        {
            if (MinSizeHandlers.TryGetValue(window, out var tracked))
            {
                if (tracked.AppWindow != null && tracked.Handler != null)
                {
                    tracked.AppWindow.Changed -= tracked.Handler;
                }
                tracked.AppWindow = null;
                tracked.Handler = null;
                MinSizeHandlers.Remove(window);
            }
        }
        catch (Exception)
        {
        }
    }

    private static void TrackMinimumSize(Window window, IntPtr hwnd, AppWindow appWindow, double initialScale)
    {
        StopTrackingMinimumSize(window); // never stack a second Changed handler on the same window
        var lastScale = initialScale;
        Windows.Foundation.TypedEventHandler<AppWindow, AppWindowChangedEventArgs> handler = (sender, args) =>
        {
            if (!args.DidPositionChange && !args.DidSizeChange && !args.DidPresenterChange) return;
            try
            {
                var next = DpiScale(hwnd);
                if (Math.Abs(next - lastScale) < 0.01) return;
                if (sender.Presenter is OverlappedPresenter p)
                {
                    // Claim the new scale before the setters: if they synchronously raise Changed
                    // again, the early-return guard above stops the recursion. Roll back on failure.
                    var prev = lastScale;
                    lastScale = next;
                    try
                    {
                        // Clamp to the display the window is on now: dragging from a large screen to
                        // a small high-DPI one (e.g. 1280x720 @2x) must not set a minimum larger
                        // than the work area (same rule as WindowPlacementEngine.Restore).
                        var work = ResolveFallbackArea(sender).WorkArea;
                        p.PreferredMinimumWidth = Math.Min((int)Math.Round(MinWidth * next), work.Width);
                        p.PreferredMinimumHeight = Math.Min((int)Math.Round(MinHeight * next), work.Height);
                    }
                    catch (Exception)
                    {
                        lastScale = prev;
                        throw;
                    }
                }
                else
                {
                    lastScale = next;
                }
            }
            catch (Exception ex)
            {
                // Best-effort; stale minimum is cosmetic.
                AppLogger.Warn("window", $"TrackMinimumSize failed: {ex.GetType().Name}");
            }
        };
        appWindow.Changed += handler;
        MinSizeHandlers.Remove(window);
        MinSizeHandlers.Add(window, new AppWindowChangedHandler { AppWindow = appWindow, Handler = handler });
    }

    public static void SavePlacement(Window window, AppSettings settings)
    {
        try
        {
            var appWindow = window.AppWindow;
            var hwnd = WinRT.Interop.WindowNative.GetWindowHandle(window);
            var presenter = appWindow.Presenter as OverlappedPresenter;
            var state = presenter?.State ?? OverlappedPresenterState.Restored;
            var dpi = (int)Math.Round(DpiScale(hwnd) * 96);
            var mode = state switch
            {
                OverlappedPresenterState.Maximized => WindowPlacementMode.Maximized,
                OverlappedPresenterState.Minimized => WindowPlacementMode.Minimized,
                _ => WindowPlacementMode.Restored,
            };
            PixelRect? bounds = null;
            if (state == OverlappedPresenterState.Restored)
            {
                var size = appWindow.Size;
                var pos = appWindow.Position;
                bounds = new PixelRect(pos.X, pos.Y, size.Width, size.Height);
            }
            settings.WindowPlacement = WindowPlacementEngine.Capture(settings.WindowPlacement, mode, bounds, dpi);
            settings.Save();
        }
        catch (Exception)
        {
            // Cosmetic.
        }
    }

    private static DisplayArea ResolveFallbackArea(AppWindow appWindow)
    {
        DisplayArea? area = null;
        try
        {
            area = DisplayArea.GetFromWindowId(appWindow.Id, DisplayAreaFallback.Nearest);
        }
        catch (Exception)
        {
            area = null;
        }
        return area ?? DisplayArea.Primary;
    }

    /// <summary>True when the window's HWND is the current foreground window (used to reconcile
    /// window-active state when Window.Activated does not fire after a redirected activation).</summary>
    public static bool IsForeground(Window window)
    {
        try
        {
            var hwnd = WinRT.Interop.WindowNative.GetWindowHandle(window);
            return hwnd != IntPtr.Zero && GetForegroundWindow() == hwnd;
        }
        catch (Exception)
        {
            return false;
        }
    }

    public static void BringToForeground(Window window)
    {
        try
        {
            var hwnd = WinRT.Interop.WindowNative.GetWindowHandle(window);
            if (hwnd == IntPtr.Zero) return;
            if (!IsWindowVisible(hwnd))
            {
                // Pair with AppWindow.Hide(): AppWindow.Show() restores WinUI's visibility state too.
                try { window.AppWindow.Show(); }
                catch (Exception) { }
                // Show() can fail silently; make sure the window is actually visible before activating.
                if (!IsWindowVisible(hwnd)) ShowWindow(hwnd, SwShow);
            }
            if (IsIconic(hwnd)) ShowWindow(hwnd, SwRestore);
            window.Activate();
            var foreground = SetForegroundWindow(hwnd);
            if (GetForegroundWindow() != hwnd)
            {
                // Foreground lock: briefly share input state with the current foreground thread
                // and retry once (pattern from PowerToys/ManagedCommon WindowHelpers).
                TryAttachForeground(hwnd);
            }
            // Both Activate() and SetForegroundWindow can be refused by the foreground lock;
            // judge by the actual foreground window before flashing the taskbar.
            if (!foreground && GetForegroundWindow() != hwnd)
            {
                // Windows may refuse foreground changes from a background process; fall back to a
                // taskbar flash so the user still notices the redirected activation.
                var info = new FlashWInfo
                {
                    Size = (uint)Marshal.SizeOf<FlashWInfo>(),
                    Hwnd = hwnd,
                    Flags = FlashTray | FlashTimerNoForeground,
                    Count = 0, // ignored with FLASHW_TIMERNOFG
                };
                FlashWindowEx(ref info);
            }
        }
        catch (Exception)
        {
            // Best-effort.
        }
    }

    /// <summary>
    /// Retries SetForegroundWindow after attaching our input queue to the current foreground
    /// thread's queue. Detaches in finally; no-op when already foreground or threads match.
    /// </summary>
    private static void TryAttachForeground(IntPtr hwnd)
    {
        try
        {
            var fg = GetForegroundWindow();
            if (fg == IntPtr.Zero || fg == hwnd) return;
            // Attaching to a hung foreground thread can block our UI thread; skip to the flash fallback.
            if (IsHungAppWindow(fg)) return;
            var ourThread = GetCurrentThreadId();
            // AttachThreadInput only makes sense when we are the UI thread owning hwnd.
            if (GetWindowThreadProcessId(hwnd, out _) != ourThread) return;
            var fgThread = GetWindowThreadProcessId(fg, out _);
            if (fgThread == 0 || fgThread == ourThread) return;
            if (!AttachThreadInput(ourThread, fgThread, true)) return;
            try
            {
                SetForegroundWindow(hwnd);
            }
            finally
            {
                AttachThreadInput(ourThread, fgThread, false);
            }
        }
        catch (Exception)
        {
            // Best-effort; the flash fallback still runs.
        }
    }

    /// <summary>
    /// Windows "Transparency effects" (Settings &gt; Personalization &gt; Colors) and Battery Saver:
    /// when either is off/on, fall back to the opaque theme background instead of Mica/Acrylic.
    /// WIN11-24H2/25H2 (26100+): Energy Saver is 3-state (Off/Standard/HighSavings) and the legacy
    /// EnergySaverStatus reports On only in HighSavings (WindowsAppSDK #6483); Standard therefore
    /// keeps Mica. Accepted trade-off: EnergySaverStatus2 is not in WASDK 1.7 and the new
    /// GUID_ENERGY_SAVER_STATUS is still documented with a placeholder UUID (prerelease).
    /// </summary>
    private static bool IsTransparencyAllowed()
    {
        try
        {
            if (!SystemUi.UiSettings.AdvancedEffectsEnabled) return false;
        }
        catch (Exception)
        {
            // Assume allowed when the API is unavailable.
        }
        try
        {
            if (Windows.System.Power.PowerManager.EnergySaverStatus == Windows.System.Power.EnergySaverStatus.On)
            {
                return false;
            }
        }
        catch (Exception)
        {
        }
        return true;
    }

    /// <summary>Re-evaluates the backdrop after a system transparency / power-saver / contrast change.</summary>
    public static bool RefreshBackdrop(Window window, ThemeService? theme = null) => TryEnableBackdrop(window, theme);

    private static bool TryEnableBackdrop(Window window, ThemeService? theme = null)
    {
        // High contrast themes require an opaque window: never layer Mica/Acrylic under them.
        if (theme?.IsHighContrast == true)
        {
            if (window.SystemBackdrop != null)
            {
                try { window.SystemBackdrop = null; } catch (Exception) { }
            }
            AppLogger.Info("window", "High contrast active; using solid theme background");
            return false;
        }
        if (!IsTransparencyAllowed())
        {
            if (window.SystemBackdrop != null)
            {
                try { window.SystemBackdrop = null; } catch (Exception) { }
            }
            AppLogger.Info("window", "Transparency disabled (effects off / battery saver); using solid theme background");
            return false;
        }
        // MicaBackdrop silently degrades to a solid color on Windows 10 instead of throwing,
        // so probe the controllers first (WinUI-Gallery SampleBuiltInSystemBackdropsWindow).
        try
        {
            if (Microsoft.UI.Composition.SystemBackdrops.MicaController.IsSupported())
            {
                // Idempotent: repeated system events must not rebuild the controller (avoids flicker).
                if (window.SystemBackdrop is MicaBackdrop
                    {
                        Kind: Microsoft.UI.Composition.SystemBackdrops.MicaKind.BaseAlt,
                    })
                {
                    return true;
                }
                window.SystemBackdrop = new MicaBackdrop
                {
                    Kind = Microsoft.UI.Composition.SystemBackdrops.MicaKind.BaseAlt,
                };
                AppLogger.Info("window", "MicaBackdrop (BaseAlt) enabled");
                return true;
            }
        }
        catch (Exception ex)
        {
            AppLogger.Warn("window", $"Mica probe failed ({ex.GetType().Name})");
        }
        try
        {
            if (Microsoft.UI.Composition.SystemBackdrops.DesktopAcrylicController.IsSupported())
            {
                if (window.SystemBackdrop is DesktopAcrylicBackdrop) return true;
                window.SystemBackdrop = new DesktopAcrylicBackdrop();
                AppLogger.Info("window", "DesktopAcrylicBackdrop enabled (Mica unsupported)");
                return true;
            }
        }
        catch (Exception ex)
        {
            AppLogger.Warn("window", $"Acrylic probe failed ({ex.GetType().Name})");
        }
        try
        {
            window.SystemBackdrop = null;
        }
        catch (Exception)
        {
            // Best-effort.
        }
        AppLogger.Info("window", "No system backdrop supported; using solid theme background");
        return false;
    }

    private static void TrySetIcon(Window window)
    {
        try
        {
            var ico = Path.Combine(AppContext.BaseDirectory, "Assets", "Fachuan.ico");
            if (File.Exists(ico))
            {
                window.AppWindow.SetIcon(ico);
            }
        }
        catch (Exception)
        {
        }
    }
}

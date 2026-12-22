using System.Runtime.InteropServices;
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
            var work = display.WorkArea;
            var w = Math.Min(1320, (int)(work.Width * 0.84));
            var h = Math.Min(880, (int)(work.Height * 0.86));
            var x = work.X + (work.Width - w) / 2;
            var y = work.Y + (work.Height - h) / 2;
            // Even Width/Height=0 placeholder records (first run closed maximized) carry the flag.
            var restoreMax = settings.WindowPlacement?.Maximized == true;
            var savedDpi = 0;

            if (saved != null)
            {
                w = Math.Min(saved.Width, work.Width);
                h = Math.Min(saved.Height, work.Height);
                x = Math.Clamp(saved.X, work.X, work.X + Math.Max(0, work.Width - w));
                y = Math.Clamp(saved.Y, work.Y, work.Y + Math.Max(0, work.Height - h));
                // <= 0 means a legacy entry captured before DPI was recorded: keep its raw
                // physical size (do not scale) until the next save stamps the current DPI.
                savedDpi = saved.Dpi;
            }

            // First move so GetDpiForWindow reports the DPI of the target monitor.
            appWindow.MoveAndResize(new Windows.Graphics.RectInt32(x, y, w, h), display);
            var scale = DpiScale(hwnd);
            if (saved != null)
            {
                if (savedDpi > 0)
                {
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
                // Default 1320x880 is expressed in DIP, so scale it to the target monitor's DPI.
                w = Math.Min((int)Math.Round(1320 * scale), (int)Math.Round(work.Width * 0.84));
                h = Math.Min((int)Math.Round(880 * scale), (int)Math.Round(work.Height * 0.86));
                x = work.X + (work.Width - w) / 2;
                y = work.Y + (work.Height - h) / 2;
            }
            // Always enforce the DIP minimum in physical pixels (unless the work area is smaller).
            w = Math.Min(Math.Max(w, (int)Math.Round(MinWidth * scale)), work.Width);
            h = Math.Min(Math.Max(h, (int)Math.Round(MinHeight * scale)), work.Height);
            x = Math.Clamp(x, work.X, work.X + Math.Max(0, work.Width - w));
            y = Math.Clamp(y, work.Y, work.Y + Math.Max(0, work.Height - h));
            appWindow.MoveAndResize(new Windows.Graphics.RectInt32(x, y, w, h), display);
            if (appWindow.Presenter is OverlappedPresenter presenter)
            {
                presenter.PreferredMinimumWidth = (int)Math.Round(MinWidth * scale);
                presenter.PreferredMinimumHeight = (int)Math.Round(MinHeight * scale);
                if (restoreMax) presenter.Maximize();
                TrackMinimumSize(hwnd, appWindow, scale);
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
    private static void TrackMinimumSize(IntPtr hwnd, AppWindow appWindow, double initialScale)
    {
        var lastScale = initialScale;
        appWindow.Changed += (sender, args) =>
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
                        p.PreferredMinimumWidth = (int)Math.Round(MinWidth * next);
                        p.PreferredMinimumHeight = (int)Math.Round(MinHeight * next);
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
            var prev = settings.WindowPlacement;
            if (state == OverlappedPresenterState.Restored)
            {
                var size = appWindow.Size;
                var pos = appWindow.Position;
                settings.WindowPlacement = new WindowPlacementState
                {
                    X = pos.X,
                    Y = pos.Y,
                    Width = size.Width,
                    Height = size.Height,
                    Dpi = dpi,
                    Maximized = false,
                };
            }
            else if (prev is { Width: > 0, Height: > 0 } p)
            {
                // Maximized/minimized AppWindow bounds are not the restored geometry; keep the last
                // restored rect and only update the maximized flag (minimized does not lose it).
                settings.WindowPlacement = new WindowPlacementState
                {
                    X = p.X,
                    Y = p.Y,
                    Width = p.Width,
                    Height = p.Height,
                    Dpi = p.Dpi > 0 ? p.Dpi : dpi,
                    Maximized = state == OverlappedPresenterState.Minimized
                        ? p.Maximized
                        : state == OverlappedPresenterState.Maximized,
                };
            }
            else
            {
                // First run ever closed while maximized/minimized: don't persist those bounds as the
                // restored rect; Width/Height=0 makes RestorePlacement use the centered default size.
                settings.WindowPlacement = new WindowPlacementState
                {
                    X = 0,
                    Y = 0,
                    Width = 0,
                    Height = 0,
                    Dpi = dpi,
                    Maximized = state == OverlappedPresenterState.Maximized,
                };
            }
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
    /// </summary>
    private static bool IsTransparencyAllowed()
    {
        try
        {
            if (!new Windows.UI.ViewManagement.UISettings().AdvancedEffectsEnabled) return false;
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

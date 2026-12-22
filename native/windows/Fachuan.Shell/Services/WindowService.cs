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

    /// <summary>Configures icon, backdrop and custom TitleBar. Returns true when a system backdrop (Mica/Acrylic) was applied.</summary>
    public static bool ConfigureChrome(Window window, TitleBar titleBar, ThemeService theme)
    {
        TrySetIcon(window);
        var backdrop = TryEnableBackdrop(window);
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
            var display = DisplayArea.GetFromWindowId(appWindow.Id, DisplayAreaFallback.Primary);
            var work = display.WorkArea;
            var w = Math.Min(1320, (int)(work.Width * 0.84));
            var h = Math.Min(880, (int)(work.Height * 0.86));
            var x = work.X + (work.Width - w) / 2;
            var y = work.Y + (work.Height - h) / 2;
            var restoreMax = false;

            if (settings.WindowPlacement is { Width: >= MinWidth, Height: >= MinHeight } p)
            {
                w = Math.Min(p.Width, work.Width);
                h = Math.Min(p.Height, work.Height);
                x = Math.Clamp(p.X, work.X, work.X + Math.Max(0, work.Width - w));
                y = Math.Clamp(p.Y, work.Y, work.Y + Math.Max(0, work.Height - h));
                restoreMax = p.Maximized;
            }

            appWindow.MoveAndResize(new Windows.Graphics.RectInt32(x, y, w, h));
            if (appWindow.Presenter is OverlappedPresenter presenter)
            {
                presenter.PreferredMinimumWidth = MinWidth;
                presenter.PreferredMinimumHeight = MinHeight;
                if (restoreMax) presenter.Maximize();
            }
        }
        catch (Exception ex)
        {
            AppLogger.Warn("window", $"RestorePlacement failed: {ex.GetType().Name}");
        }
    }

    public static void SavePlacement(Window window, AppSettings settings)
    {
        try
        {
            var appWindow = window.AppWindow;
            var maximized = appWindow.Presenter is OverlappedPresenter { State: OverlappedPresenterState.Maximized };
            var size = appWindow.Size;
            var pos = appWindow.Position;
            settings.WindowPlacement = new WindowPlacementState
            {
                X = pos.X,
                Y = pos.Y,
                Width = size.Width,
                Height = size.Height,
                Maximized = maximized,
            };
            settings.Save();
        }
        catch (Exception)
        {
            // Cosmetic.
        }
    }

    public static void BringToForeground(Window window)
    {
        try
        {
            var hwnd = WinRT.Interop.WindowNative.GetWindowHandle(window);
            if (hwnd == IntPtr.Zero) return;
            if (IsIconic(hwnd)) ShowWindow(hwnd, SwRestore);
            SetForegroundWindow(hwnd);
            window.Activate();
        }
        catch (Exception)
        {
            // Best-effort.
        }
    }

    private static bool TryEnableBackdrop(Window window)
    {
        // MicaBackdrop silently degrades to a solid color on Windows 10 instead of throwing,
        // so probe the controllers first (WinUI-Gallery SampleBuiltInSystemBackdropsWindow).
        try
        {
            if (Microsoft.UI.Composition.SystemBackdrops.MicaController.IsSupported())
            {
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

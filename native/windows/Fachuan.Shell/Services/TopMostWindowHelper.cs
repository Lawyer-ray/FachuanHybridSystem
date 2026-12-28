using System.Runtime.InteropServices;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;

namespace Fachuan.Shell.Services;

/// <summary>
/// Always-on-top toggle (macOS ⌘P "窗口置顶" equivalent). Applies the state through
/// <c>OverlappedPresenter.IsAlwaysOnTop</c> (WinAppSDK keeps its own restore/z-order bookkeeping),
/// falling back to <c>SetWindowPos(HWND_TOPMOST/HWND_NOTOPMOST)</c> when the window's presenter is
/// not an <see cref="OverlappedPresenter"/>. The state value and its UI strings live in
/// <c>Fachuan.Core.WindowPinState</c>; this helper only applies and reads them.
/// </summary>
public static class TopMostWindowHelper
{
    private const int GwlExStyle = -20;
    private const int WsExTopMost = 0x00000008;
    private const uint SwpNoSize = 0x0001;
    private const uint SwpNoMove = 0x0002;
    private const uint SwpNoActivate = 0x0010;
    private static readonly IntPtr HwndTopMost = new(-1);
    private static readonly IntPtr HwndNoTopMost = new(-2);

    /// <summary>Current always-on-top state; false when the window has no usable HWND yet.</summary>
    public static bool IsAlwaysOnTop(Window window)
    {
        try
        {
            if (window.AppWindow?.Presenter is OverlappedPresenter presenter) return presenter.IsAlwaysOnTop;
            var hwnd = WinRT.Interop.WindowNative.GetWindowHandle(window);
            if (hwnd == IntPtr.Zero) return false;
            return (GetWindowLongW(hwnd, GwlExStyle) & WsExTopMost) != 0;
        }
        catch (Exception ex)
        {
            AppLogger.Warn("window", $"IsAlwaysOnTop failed: {ex.GetType().Name}");
            return false;
        }
    }

    /// <summary>Flips the state and returns the new one (false = not always-on-top).</summary>
    public static bool ToggleAlwaysOnTop(Window window) => SetAlwaysOnTop(window, !IsAlwaysOnTop(window));

    /// <summary>Applies the requested state; returns true when the window ended up in it.</summary>
    public static bool SetAlwaysOnTop(Window window, bool alwaysOnTop)
    {
        try
        {
            if (window.AppWindow?.Presenter is OverlappedPresenter presenter)
            {
                presenter.IsAlwaysOnTop = alwaysOnTop;
                if (presenter.IsAlwaysOnTop == alwaysOnTop)
                {
                    AppLogger.Info("window", $"AlwaysOnTop={(alwaysOnTop ? "on" : "off")} via OverlappedPresenter");
                    return true;
                }
            }
            var hwnd = WinRT.Interop.WindowNative.GetWindowHandle(window);
            if (hwnd == IntPtr.Zero) return false;
            var ok = SetWindowPos(hwnd, alwaysOnTop ? HwndTopMost : HwndNoTopMost, 0, 0, 0, 0, SwpNoMove | SwpNoSize | SwpNoActivate);
            if (!ok)
            {
                AppLogger.Warn("window", $"SetWindowPos topmost failed (win32={Marshal.GetLastWin32Error()})");
                return false;
            }
            AppLogger.Info("window", $"AlwaysOnTop={(alwaysOnTop ? "on" : "off")} via SetWindowPos");
            return true;
        }
        catch (Exception ex)
        {
            AppLogger.Warn("window", $"SetAlwaysOnTop failed: {ex.GetType().Name}");
            return false;
        }
    }

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);

    [DllImport("user32.dll", EntryPoint = "GetWindowLongW", ExactSpelling = true)]
    private static extern int GetWindowLongW(IntPtr hWnd, int nIndex);
}

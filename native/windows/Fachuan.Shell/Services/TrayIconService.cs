using System.Runtime.InteropServices;
using Fachuan.Core;
using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;

namespace Fachuan.Shell.Services;

/// <summary>
/// Minimal zero-dependency tray icon (Shell_NotifyIcon v4 + window subclass + TaskbarCreated
/// rebuild + native context menu). Used for close-to-tray; the owning window hides itself and
/// this service restores it on click. Self-written from Win32 docs / MIT patterns
/// (WinUIEx TrayIcon, H.NotifyIcon, WinForms NotifyIcon, PowerToys) without copying code.
/// </summary>
public sealed class TrayIconService : IDisposable
{
    private const uint NimAdd = 0x0, NimModify = 0x1, NimDelete = 0x2, NimSetFocus = 0x3, NimSetVersion = 0x4;
    private const uint NifMessage = 0x1, NifIcon = 0x2, NifTip = 0x4, NifGuid = 0x20, NifShowTip = 0x80, NifInfo = 0x10;
    private const uint NiifInfo = 0x1, NiifWarning = 0x2;
    private const uint WmNull = 0x0, WmContextMenu = 0x7B, WmLeftButtonDblClk = 0x203, NinSelect = 0x400, NinKeySelect = 0x401, NinBalloonUserClick = 0x405;
    private const uint MfString = 0x0, MfSeparator = 0x800, TpmRightButton = 0x2, TpmNoNotify = 0x80, TpmReturnCmd = 0x100;
    private const uint ImageIcon = 1, LrLoadFromFile = 0x10, SmCxSmIcon = 49u, NotifyVersion4 = 4u;
    private const int MenuOpen = 1, MenuExit = 2;
    private const string Tooltip = "法穿SI Copilot";
    private static readonly Guid IconGuid = new("ee3e7e52-7475-46df-8063-1fb5a51f07b0"); // fixed; shell binds GUID to exe path
    private static readonly nuint SubclassId = (nuint)0xFA01;
    private static readonly uint TaskbarCreatedMessage = RegisterWindowMessageW("TaskbarCreated");
    private static readonly uint CallbackMessage = RegisterWindowMessageW("Fachuan.Shell.TrayIcon.Callback");
    private readonly SubclassProc _subclassProc;
    private readonly Action _open, _exit;
    private readonly DispatcherQueue? _dispatcher;
    private readonly IntPtr _hwnd;
    private IntPtr _hIcon;
    private bool _ownsIcon, _subclassInstalled, _registered, _enabled, _disposed;
    private string? _status;
    private Action? _balloonClick;

    public TrayIconService(Window window, Action open, Action exit)
    {
        _open = open;
        _exit = exit;
        _subclassProc = OnSubclassProc;
        try
        {
            _hwnd = WinRT.Interop.WindowNative.GetWindowHandle(window);
            _dispatcher = window.DispatcherQueue;
            // Icon loading (File.Exists + LoadImageW) is deferred to the first Show() so it does not
            // run before the first frame.
        }
        catch (Exception ex)
        {
            // Keep hwnd/dispatcher zeroed so Show()/EnsureVisible() fail closed (allow close) instead
            // of installing a subclass on a half-initialized service whose clicks go nowhere.
            _hwnd = IntPtr.Zero;
            _dispatcher = null;
            AppLogger.Warn("tray", $"Tray init failed: {ex.GetType().Name}");
        }
    }

    public bool Show()
    {
        if (_disposed || _hwnd == IntPtr.Zero) return false;
        _enabled = true;
        if (_hIcon == IntPtr.Zero) _hIcon = LoadTrayIcon();
        if (!_subclassInstalled && !InstallSubclass()) return false;
        return _registered || TryAddIcon();
    }

    /// <summary>
    /// Called right before hiding the window; false means the tray icon is unavailable, so the
    /// caller must let the window close normally (never hide without a way to restore it).
    /// </summary>
    public bool EnsureVisible() => !_disposed && _hwnd != IntPtr.Zero && (_registered || Show());

    /// <summary>True during Windows shutdown/logoff: AppWindow.Closing must not cancel the close then.</summary>
    public static bool IsSessionShuttingDown()
    {
        try { return GetSystemMetrics(0x2000) != 0; }
        catch (Exception) { return false; }
    }

    public void Dispose()
    {
        if (_disposed) return;
        _disposed = true;
        _balloonClick = null;
        if (_enabled || _registered) RemoveIcon();
        _enabled = false;
        if (_subclassInstalled && _hwnd != IntPtr.Zero)
        {
            try { RemoveWindowSubclass(_hwnd, _subclassProc, SubclassId); } catch (Exception) { }
            _subclassInstalled = false;
        }
        if (_ownsIcon && _hIcon != IntPtr.Zero)
        {
            try { DestroyIcon(_hIcon); } catch (Exception) { }
        }
        _hIcon = IntPtr.Zero;
        _ownsIcon = false;
    }

    private bool InstallSubclass()
    {
        try { _subclassInstalled = SetWindowSubclass(_hwnd, _subclassProc, SubclassId, (nuint)0); }
        catch (Exception ex) { AppLogger.Warn("tray", $"SetWindowSubclass failed: {ex.GetType().Name}"); }
        return _subclassInstalled;
    }

    private bool TryAddIcon()
    {
        if (_disposed || _hwnd == IntPtr.Zero || _hIcon == IntPtr.Zero || CallbackMessage == 0) return false;
        try
        {
            var d = NewData(NifMessage | NifIcon | NifTip | NifShowTip | NifGuid);
            d.uCallbackMessage = CallbackMessage;
            d.hIcon = _hIcon;
            d.szTip = EffectiveTip();
            if (!Shell_NotifyIconW(NimAdd, ref d))
            {
                AppLogger.Warn("tray", "NIM_ADD failed");
                return false;
            }
            var v = NewData(NifGuid);
            v.uVersion = NotifyVersion4; // required after every NIM_ADD
            if (!Shell_NotifyIconW(NimSetVersion, ref v))
            {
                AppLogger.Warn("tray", "NIM_SETVERSION failed");
                RemoveIcon();
                return false;
            }
            _registered = true;
            return true;
        }
        catch (Exception ex)
        {
            AppLogger.Warn("tray", $"TryAddIcon failed: {ex.GetType().Name}");
            RemoveIcon();
            return false;
        }
    }

    private string EffectiveTip()
    {
        var tip = string.IsNullOrWhiteSpace(_status) ? Tooltip : _status!.Trim();
        // NOTIFYICONDATAW.szTip is 128 WCHAR (127 + NUL): cap by UTF-16 length without splitting a
        // surrogate pair / grapheme (a bare [..127] could leave a lone high surrogate).
        return DisplayText.TruncateSafe(tip, 127);
    }

    /// <summary>
    /// Shows a tray balloon (fallback when Windows toast notifications are unavailable/disabled).
    /// Best-effort: returns false when the icon is not registered.
    /// </summary>
    public bool ShowBalloon(string title, string body, Action? onClick = null)
    {
        if (_disposed || _hwnd == IntPtr.Zero || !_registered) return false;
        try
        {
            var d = NewData(NifInfo | NifGuid);
            d.szInfo = TrimTo(body, 255);
            d.szInfoTitle = TrimTo(title, 63);
            d.dwInfoFlags = NiifInfo;
            var ok = Shell_NotifyIconW(NimModify, ref d);
            if (!ok)
            {
                AppLogger.Warn("tray", "NIM_MODIFY balloon failed");
                return false;
            }
            _balloonClick = onClick;
            return true;
        }
        catch (Exception ex)
        {
            AppLogger.Warn("tray", $"Balloon failed: {ex.GetType().Name}");
            return false;
        }
    }

    private static string TrimTo(string? text, int max)
    {
        var t = (text ?? "").Trim();
        return DisplayText.TruncateSafe(t, max);
    }

    /// <summary>Updates the taskbar tooltip (e.g. "正在生成…"); null restores the app name. No icon rebuild.
    /// The status is remembered so a TaskbarCreated re-add restores it instead of resetting to the app name.</summary>
    public void SetStatus(string? text)
    {
        _status = string.IsNullOrWhiteSpace(text) ? null : text!.Trim();
        if (_disposed || _hwnd == IntPtr.Zero || !_registered) return;
        try
        {
            var d = NewData(NifTip | NifShowTip | NifGuid);
            d.szTip = EffectiveTip();
            if (!Shell_NotifyIconW(NimModify, ref d))
            {
                AppLogger.Warn("tray", "NIM_MODIFY tooltip failed");
            }
        }
        catch (Exception ex)
        {
            AppLogger.Warn("tray", $"NIM_MODIFY tooltip failed: {ex.GetType().Name}");
        }
    }

    private void RemoveIcon()
    {
        _registered = false;
        if (_hwnd == IntPtr.Zero) return;
        try
        {
            var d = NewData(NifGuid);
            Shell_NotifyIconW(NimDelete, ref d);
        }
        catch (Exception)
        {
        }
    }

    private NOTIFYICONDATAW NewData(uint flags) => new()
    {
        cbSize = (uint)Marshal.SizeOf<NOTIFYICONDATAW>(),
        hWnd = _hwnd,
        uFlags = flags,
        guidItem = IconGuid,
        szTip = string.Empty,
        szInfo = string.Empty,
        szInfoTitle = string.Empty,
    };

    private IntPtr OnSubclassProc(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam, nuint uIdSubclass, nuint dwRefData)
    {
        if (TaskbarCreatedMessage != 0 && msg == TaskbarCreatedMessage)
        {
            if (_enabled && !_disposed)
            {
                RemoveIcon();
                if (TryAddIcon()) AppLogger.Info("tray", "Tray re-added after TaskbarCreated");
            }
            return DefSubclassProc(hWnd, msg, wParam, lParam);
        }
        if (CallbackMessage != 0 && msg == CallbackMessage)
        {
            switch ((uint)(lParam.ToInt64() & 0xFFFF)) // v4: LOWORD(lParam)=event
            {
                case NinSelect:
                case NinKeySelect:
                case WmLeftButtonDblClk:
                    // Defer like the menu commands: never activate/show windows inside the subclass proc.
                    if (_dispatcher == null || !_dispatcher.TryEnqueue(() =>
                        {
                            if (_disposed) return;
                            try { _open(); }
                            catch (Exception ex) { AppLogger.Warn("tray", $"Open failed: {ex.GetType().Name}"); }
                        }))
                    {
                        AppLogger.Warn("tray", "Left-click open dropped (dispatcher unavailable)");
                    }
                    break;
                case WmContextMenu:
                    ShowContextMenu();
                    break;
                case NinBalloonUserClick:
                {
                    // Balloon fallback click: run the most recent notification's activation route
                    // (same entry as a toast click), never inside the subclass proc.
                    var click = _balloonClick;
                    _balloonClick = null;
                    if (click != null)
                    {
                        if (_dispatcher == null || !_dispatcher.TryEnqueue(() =>
                            {
                                if (_disposed) return;
                                try { click(); }
                                catch (Exception ex) { AppLogger.Warn("tray", $"Balloon click failed: {ex.GetType().Name}"); }
                            }))
                        {
                            AppLogger.Warn("tray", "Balloon click dropped (dispatcher unavailable)");
                        }
                    }
                    break;
                }
            }
            return IntPtr.Zero;
        }
        return DefSubclassProc(hWnd, msg, wParam, lParam);
    }

    private void ShowContextMenu()
    {
        if (_disposed) return;
        var menu = CreatePopupMenu();
        if (menu == IntPtr.Zero) return;
        try
        {
            AppendMenuW(menu, MfString, (nuint)MenuOpen, "打开主窗口");
            AppendMenuW(menu, MfSeparator, (nuint)0, null);
            AppendMenuW(menu, MfString, (nuint)MenuExit, "退出");
            if (!GetCursorPos(out var pt)) { pt.X = 0; pt.Y = 0; }
            SetForegroundWindow(_hwnd); // owner must be foreground before TrackPopupMenuEx
            var cmd = TrackPopupMenuEx(menu, TpmReturnCmd | TpmNoNotify | TpmRightButton, pt.X, pt.Y, _hwnd, IntPtr.Zero);
            PostMessageW(_hwnd, WmNull, IntPtr.Zero, IntPtr.Zero); // required after TrackPopupMenuEx
            // Return keyboard focus to the notification area (Shell_NotifyIcon docs: needed when
            // the user cancels the menu with Esc so focus does not stay on a dead owner window).
            try
            {
                if (_registered)
                {
                    var focusData = NewData(NifGuid);
                    if (!Shell_NotifyIconW(NimSetFocus, ref focusData))
                    {
                        AppLogger.Warn("tray", "NIM_SETFOCUS failed");
                    }
                }
            }
            catch (Exception ex)
            {
                AppLogger.Warn("tray", $"NIM_SETFOCUS failed: {ex.GetType().Name}");
            }
            if (cmd != MenuOpen && cmd != MenuExit) return;
            // Defer out of the subclass proc: Exit disposes the icon and closes the window.
            void Run()
            {
                if (_disposed) return;
                try
                {
                    if (cmd == MenuOpen) _open();
                    else _exit();
                }
                catch (Exception ex)
                {
                    // DispatcherQueue callbacks don't reach Application.UnhandledException.
                    AppLogger.Error("tray", "Menu command failed", ex, includeStack: true);
                }
            }
            if (_dispatcher is null || !_dispatcher.SafeEnqueue(Run)) AppLogger.Warn("tray", "Menu command dropped: no dispatcher");
        }
        finally
        {
            DestroyMenu(menu);
        }
    }

    private IntPtr LoadTrayIcon()
    {
        var path = Path.Combine(AppContext.BaseDirectory, "Assets", "Fachuan.ico");
        if (File.Exists(path))
        {
            try
            {
                // PerMonitorV2: ask for the size matching the window's DPI (falls back to the
                // non-DPI-aware metric when GetDpiForWindow/GetSystemMetricsForDpi is unavailable).
                int size;
                try
                {
                    var dpi = _hwnd != IntPtr.Zero ? GetDpiForWindow(_hwnd) : 0;
                    size = dpi > 0 ? GetSystemMetricsForDpi((int)SmCxSmIcon, dpi) : GetSystemMetrics((int)SmCxSmIcon);
                }
                catch (Exception)
                {
                    size = GetSystemMetrics((int)SmCxSmIcon);
                }
                if (size <= 0) size = 16;
                var h = LoadImageW(IntPtr.Zero, path, ImageIcon, size, size, LrLoadFromFile);
                if (h != IntPtr.Zero)
                {
                    _ownsIcon = true;
                    return h;
                }
            }
            catch (Exception ex)
            {
                AppLogger.Warn("tray", $"LoadImage failed: {ex.GetType().Name}");
            }
        }
        return LoadIconW(IntPtr.Zero, new IntPtr(32512)); // IDI_APPLICATION (shared; do not destroy)
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct NOTIFYICONDATAW
    {
        public uint cbSize;
        public IntPtr hWnd;
        public uint uID, uFlags, uCallbackMessage;
        public IntPtr hIcon;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string szTip;
        public uint dwState, dwStateMask;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 256)] public string szInfo;
        public uint uVersion; // union with uTimeout
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 64)] public string szInfoTitle;
        public uint dwInfoFlags;
        public Guid guidItem;
        public IntPtr hBalloonIcon;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct POINT
    {
        public int X, Y;
    }

    [UnmanagedFunctionPointer(CallingConvention.Winapi)]
    private delegate IntPtr SubclassProc(IntPtr hWnd, uint uMsg, IntPtr wParam, IntPtr lParam, nuint uIdSubclass, nuint dwRefData);

    [DllImport("shell32.dll", CharSet = CharSet.Unicode, EntryPoint = "Shell_NotifyIconW", ExactSpelling = true)]
    private static extern bool Shell_NotifyIconW(uint msg, ref NOTIFYICONDATAW data);
    [DllImport("comctl32.dll")]
    private static extern bool SetWindowSubclass(IntPtr hWnd, SubclassProc proc, nuint id, nuint refData);
    [DllImport("comctl32.dll")]
    private static extern bool RemoveWindowSubclass(IntPtr hWnd, SubclassProc proc, nuint id);
    [DllImport("comctl32.dll")]
    private static extern IntPtr DefSubclassProc(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, EntryPoint = "LoadImageW", ExactSpelling = true)]
    private static extern IntPtr LoadImageW(IntPtr hInst, string name, uint type, int cx, int cy, uint fuLoad);
    [DllImport("user32.dll", EntryPoint = "LoadIconW", ExactSpelling = true)]
    private static extern IntPtr LoadIconW(IntPtr hInst, IntPtr iconName);
    [DllImport("user32.dll", EntryPoint = "DestroyIcon", ExactSpelling = true)]
    private static extern bool DestroyIcon(IntPtr hIcon);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, EntryPoint = "RegisterWindowMessageW", ExactSpelling = true)]
    private static extern uint RegisterWindowMessageW(string name);
    [DllImport("user32.dll", EntryPoint = "GetSystemMetrics", ExactSpelling = true)]
    private static extern int GetSystemMetrics(int index);
    [DllImport("user32.dll", EntryPoint = "GetDpiForWindow", ExactSpelling = true)]
    private static extern uint GetDpiForWindow(IntPtr hWnd);
    [DllImport("user32.dll", EntryPoint = "GetSystemMetricsForDpi", ExactSpelling = true)]
    private static extern int GetSystemMetricsForDpi(int index, uint dpi);
    [DllImport("user32.dll", EntryPoint = "CreatePopupMenu", ExactSpelling = true)]
    private static extern IntPtr CreatePopupMenu();
    [DllImport("user32.dll", CharSet = CharSet.Unicode, EntryPoint = "AppendMenuW", ExactSpelling = true)]
    private static extern bool AppendMenuW(IntPtr menu, uint flags, nuint item, string? text);
    [DllImport("user32.dll", EntryPoint = "TrackPopupMenuEx", ExactSpelling = true)]
    private static extern int TrackPopupMenuEx(IntPtr menu, uint flags, int x, int y, IntPtr hwnd, IntPtr lptpm);
    [DllImport("user32.dll", EntryPoint = "DestroyMenu", ExactSpelling = true)]
    private static extern bool DestroyMenu(IntPtr menu);
    [DllImport("user32.dll", EntryPoint = "GetCursorPos", ExactSpelling = true)]
    private static extern bool GetCursorPos(out POINT pt);
    [DllImport("user32.dll", EntryPoint = "SetForegroundWindow", ExactSpelling = true)]
    private static extern bool SetForegroundWindow(IntPtr hwnd);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, EntryPoint = "PostMessageW", ExactSpelling = true)]
    private static extern bool PostMessageW(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam);
}

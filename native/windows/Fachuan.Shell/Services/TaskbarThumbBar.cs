using System.Runtime.InteropServices;
using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;

namespace Fachuan.Shell.Services;

/// <summary>
/// Taskbar thumbnail toolbar (ITaskbarList3.ThumbBarAddButtons + SetThumbnailTooltip): the two
/// small buttons under the taskbar preview ("新建对话" / "停止生成") plus the preview tooltip.
/// Unpackaged-safe (Win7+ desktop API, no package identity). WinUI 3 has no wrapper, so this
/// uses the same Win32 COM interface Explorer/Edge/Terminal use. Pattern inspired by MIT
/// microsoft-ui-reactor ThumbnailToolbar.cs (per Button: icons native, no code copied).
///
/// Invariants:
/// - Every COM/PInvoke call is inside try/catch; a missing taskbar button or COM failure is a
///   silent no-op (never throws into XAML/Win32 callbacks).
/// - Buttons are added on TaskbarButtonCreated (first time and again after an Explorer restart);
///   later state changes use ThumbBarUpdateButtons.
/// - Hidden buttons use THBF_HIDDEN | THBF_NONINTERACTIVE so "停止生成" is only clickable while
///   streaming.
/// - The subclass id (0xFA02) differs from TrayIconService's (0xFA01); the proc always forwards
///   unknown messages to DefSubclassProc and defers clicks out of the Win32 callback.
/// - The HICON is loaded from Assets\Fachuan.ico at SM_CXICON for the window DPI and destroyed
///   on Dispose (the shell copies the icon when Add/UpdateButtons is called).
/// </summary>
public sealed class TaskbarThumbBar : IDisposable
{
    private const uint WmCommand = 0x0111;
    private const uint ThbnClicked = 0x1800;
    private const uint ImageIcon = 1;
    private const uint LrLoadFromFile = 0x10;
    private const uint SmCxIcon = 11;
    private static readonly nuint SubclassId = (nuint)0xFA02;
    private static readonly uint TaskbarButtonCreated = RegisterWindowMessageW("TaskbarButtonCreated");
    private static readonly int[] ButtonIds = { 0, 1 };
    private static readonly string[] ButtonTips = { "新建对话", "停止生成" };

    private readonly Window _window;
    private readonly IntPtr _hwnd;
    private readonly Action<int> _onClick;
    private readonly SubclassProc _subclassProc;
    private readonly DispatcherQueue? _dispatcher;
    private IntPtr _hIcon;
    private bool _ownsIcon;
    private bool _subclassInstalled;
    private bool _added;
    private bool _streaming;
    private bool _disposed;
    private string? _tooltip;

    public TaskbarThumbBar(Window window, Action<int> onClick)
    {
        _window = window;
        _onClick = onClick;
        _subclassProc = OnSubclassProc;
        try
        {
            _hwnd = WinRT.Interop.WindowNative.GetWindowHandle(window);
            _dispatcher = window.DispatcherQueue;
            _subclassInstalled = SetWindowSubclass(_hwnd, _subclassProc, SubclassId, (nuint)0);
            if (!_subclassInstalled) AppLogger.Warn("thumbbar", "SetWindowSubclass returned false");
        }
        catch (Exception ex)
        {
            _hwnd = IntPtr.Zero;
            _dispatcher = null;
            AppLogger.Warn("thumbbar", $"ThumbBar init failed: {ex.GetType().Name}");
        }
    }

    /// <summary>True once the shell accepted the button set (call again after TaskbarButtonCreated).</summary>
    public bool IsAdded => _added;

    /// <summary>Adds the buttons if not added yet; safe to call before the taskbar button exists.</summary>
    public bool EnsureAdded()
    {
        if (_disposed || _added || _hwnd == IntPtr.Zero) return _added;
        if (_hIcon == IntPtr.Zero) _hIcon = LoadButtonIcon();
        if (_hIcon == IntPtr.Zero) return false;
        _added = TaskbarProgress.SetThumbButtons(_window, ButtonIds, ButtonTips, _hIcon, _hIcon, new[] { true, _streaming }, add: true);
        return _added;
    }

    /// <summary>Shows/hides the "停止生成" button without recomputing anything else.</summary>
    public void SetStreaming(bool streaming)
    {
        if (_disposed) return;
        _streaming = streaming;
        if (!_added || _hIcon == IntPtr.Zero) return;
        TaskbarProgress.SetThumbButtons(_window, ButtonIds, ButtonTips, _hIcon, _hIcon, new[] { true, _streaming }, add: false);
    }

    /// <summary>Taskbar preview tooltip (e.g. "法穿SI Copilot — 会话标题"). Null clears to the default.</summary>
    public void SetTooltip(string? tip)
    {
        if (_disposed) return;
        var normalized = string.IsNullOrWhiteSpace(tip) ? null : tip;
        _tooltip = normalized;
        TaskbarProgress.SetThumbnailTooltip(_window, normalized);
    }

    private IntPtr LoadButtonIcon()
    {
        var path = Path.Combine(AppContext.BaseDirectory, "Assets", "Fachuan.ico");
        if (!File.Exists(path)) return IntPtr.Zero;
        try
        {
            // PerMonitorV2: ask for the DPI-appropriate icon frame (32px @96DPI, 40px @125%, ...);
            // the .ico carries 16/24/32/48/64/128/256 frames.
            int size;
            try
            {
                var dpi = _hwnd != IntPtr.Zero ? GetDpiForWindow(_hwnd) : 0;
                size = dpi > 0 ? GetSystemMetricsForDpi((int)SmCxIcon, dpi) : GetSystemMetrics((int)SmCxIcon);
            }
            catch (Exception)
            {
                size = GetSystemMetrics((int)SmCxIcon);
            }
            if (size <= 0) size = 32;
            var h = LoadImageW(IntPtr.Zero, path, ImageIcon, size, size, LrLoadFromFile);
            if (h != IntPtr.Zero)
            {
                _ownsIcon = true;
                return h;
            }
            AppLogger.Warn("thumbbar", "LoadImage failed");
        }
        catch (Exception ex)
        {
            AppLogger.Warn("thumbbar", $"LoadImage failed: {ex.GetType().Name}");
        }
        return IntPtr.Zero;
    }

    private IntPtr OnSubclassProc(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam, nuint uIdSubclass, nuint dwRefData)
    {
        if (TaskbarButtonCreated != 0 && msg == TaskbarButtonCreated)
        {
            // First time the taskbar button exists (and again after an Explorer restart): the
            // shell forgets thumbnail buttons, so re-add them from the UI thread.
            _added = false;
            if (!_disposed)
            {
                void ReAdd()
                {
                    if (_disposed) return;
                    EnsureAdded();
                    if (!_added)
                    {
                        AppLogger.Warn("thumbbar", "ThumbBar add failed after TaskbarButtonCreated");
                        return;
                    }
                    // EnsureAdded already passed the current streaming flag as visibility; replay
                    // the tooltip because the shell forgets it when the taskbar button is recreated.
                    TaskbarProgress.SetThumbnailTooltip(_window, _tooltip);
                }
                if (_dispatcher is null || !_dispatcher.SafeEnqueue(ReAdd))
                {
                    AppLogger.Warn("thumbbar", "ThumbBar re-add dropped (dispatcher unavailable)");
                }
            }
            return DefSubclassProc(hWnd, msg, wParam, lParam);
        }
        if (msg == WmCommand)
        {
            var raw = wParam.ToInt64();
            var code = (uint)((raw >> 16) & 0xFFFF);
            if (code == ThbnClicked)
            {
                var id = (int)(raw & 0xFFFF);
                if (_dispatcher == null || !_dispatcher.SafeEnqueue(() =>
                    {
                        if (_disposed) return;
                        try { _onClick(id); }
                        catch (Exception ex) { AppLogger.Warn("thumbbar", $"Click failed: {ex.GetType().Name}"); }
                    }))
                {
                    AppLogger.Warn("thumbbar", "ThumbBar click dropped (dispatcher unavailable)");
                }
                return IntPtr.Zero;
            }
        }
        return DefSubclassProc(hWnd, msg, wParam, lParam);
    }

    public void Dispose()
    {
        if (_disposed) return;
        _disposed = true;
        if (_subclassInstalled)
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
        _added = false;
    }

    [UnmanagedFunctionPointer(CallingConvention.Winapi)]
    private delegate IntPtr SubclassProc(IntPtr hWnd, uint uMsg, IntPtr wParam, IntPtr lParam, nuint uIdSubclass, nuint dwRefData);

    [DllImport("comctl32.dll")]
    private static extern bool SetWindowSubclass(IntPtr hWnd, SubclassProc proc, nuint id, nuint refData);
    [DllImport("comctl32.dll")]
    private static extern bool RemoveWindowSubclass(IntPtr hWnd, SubclassProc proc, nuint id);
    [DllImport("comctl32.dll")]
    private static extern IntPtr DefSubclassProc(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, EntryPoint = "LoadImageW", ExactSpelling = true)]
    private static extern IntPtr LoadImageW(IntPtr hInst, string name, uint type, int cx, int cy, uint fuLoad);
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
}

using System.Runtime.InteropServices;
using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;

namespace Fachuan.Shell.Services;

/// <summary>
/// Process-wide hotkey (Win32 <c>RegisterHotKey</c> + HWND subclass) that summons the Quick Ask
/// panel while the app sits in the background. The default gesture is <c>Ctrl+Alt+Space</c>:
/// <c>Alt+Space</c> belongs to the system window menu and can never be registered.
/// Registration is fail-closed — a gesture another process already owns reports
/// <see cref="LastFailureReason"/> and leaves the service unregistered instead of throwing, so the
/// caller can surface a conflict state and offer a different gesture.
/// </summary>
public sealed class GlobalHotKeyService : IDisposable
{
    public const uint ModAlt = 0x0001;
    public const uint ModControl = 0x0002;
    public const uint ModShift = 0x0004;
    public const uint ModWin = 0x0008;

    /// <summary>MOD_NOREPEAT: holding the chord down must not queue repeated WM_HOTKEYs.</summary>
    public const uint ModNoRepeat = 0x4000;

    /// <summary>Default gesture modifiers (Ctrl+Alt+Space).</summary>
    public const uint DefaultModifiers = ModControl | ModAlt | ModNoRepeat;

    /// <summary>Default gesture virtual key (VK_SPACE).</summary>
    public const uint DefaultVirtualKey = VkSpace;

    private const uint VkSpace = 0x20;
    private const uint WmHotKey = 0x0312;
    private const int ErrorHotKeyAlreadyRegistered = 1409;
    private const int HotKeyId = 0x4648; // 'FH' — process-wide, one gesture at a time
    private static readonly nuint SubclassId = (nuint)0xFA03;

    private readonly SubclassProc _subclassProc;
    private readonly DispatcherQueue? _dispatcher;
    private readonly IntPtr _hwnd;
    private uint _modifiers = DefaultModifiers;
    private uint _virtualKey = DefaultVirtualKey;
    private bool _subclassInstalled;
    private bool _registered;
    private bool _disposed;

    /// <summary>Raised on the UI thread when the registered gesture fires. Never raised for stale registrations.</summary>
    public event Action? HotKeyPressed;

    public GlobalHotKeyService(Window window)
    {
        _subclassProc = OnSubclassProc;
        try
        {
            _hwnd = WinRT.Interop.WindowNative.GetWindowHandle(window);
            _dispatcher = window.DispatcherQueue;
        }
        catch (Exception ex)
        {
            // Keep hwnd zeroed so TryRegister fails closed instead of subclassing a half-built service.
            _hwnd = IntPtr.Zero;
            _dispatcher = null;
            AppLogger.Warn("hotkey", $"GlobalHotKey init failed: {ex.GetType().Name}");
        }
    }

    /// <summary>True while the current gesture is held by this process.</summary>
    public bool IsRegistered => _registered;

    /// <summary>Human-readable reason of the last failed attempt; null after a successful one.</summary>
    public string? LastFailureReason { get; private set; }

    /// <summary>The gesture currently requested, as "mod=0x…,vk=0x…" (no user text, log-safe).</summary>
    public string GestureId => $"mod=0x{_modifiers:X4},vk=0x{_virtualKey:X2}";

    /// <summary>
    /// Registers the stored gesture (default Ctrl+Alt+Space on first use). Safe to call repeatedly:
    /// an already-held gesture is released first so a failed re-register never leaves a stale one.
    /// </summary>
    public bool TryRegister()
    {
        if (_disposed || _hwnd == IntPtr.Zero) return Fail("窗口句柄不可用");
        if (_virtualKey == 0) return Fail("未指定热键");
        Unregister();
        if (!_subclassInstalled && !InstallSubclass()) return Fail("窗体消息挂钩失败");
        try
        {
            if (!RegisterHotKey(_hwnd, HotKeyId, _modifiers, _virtualKey))
            {
                var error = Marshal.GetLastWin32Error();
                return Fail(error == ErrorHotKeyAlreadyRegistered
                    ? "热键已被其它程序占用"
                    : $"RegisterHotKey 失败 (win32={error})");
            }
        }
        catch (Exception ex)
        {
            return Fail($"RegisterHotKey 异常 ({ex.GetType().Name})");
        }
        _registered = true;
        LastFailureReason = null;
        AppLogger.Info("hotkey", $"Registered {GestureId}");
        return true;
    }

    /// <summary>
    /// Switches to a new gesture and registers it. On failure the service stays unregistered (never
    /// leaves the previous chord active) and <see cref="LastFailureReason"/> explains why.
    /// </summary>
    public bool SetHotKey(uint modifiers, uint virtualKey)
    {
        _modifiers = modifiers;
        _virtualKey = virtualKey;
        return TryRegister();
    }

    /// <summary>Releases the gesture but keeps the requested one, so <see cref="TryRegister"/> can re-arm it.</summary>
    public void Unregister()
    {
        if (!_registered) return;
        _registered = false;
        try
        {
            if (!UnregisterHotKey(_hwnd, HotKeyId))
            {
                AppLogger.Warn("hotkey", $"UnregisterHotKey failed (win32={Marshal.GetLastWin32Error()})");
            }
        }
        catch (Exception ex)
        {
            AppLogger.Warn("hotkey", $"Unregister failed: {ex.GetType().Name}");
        }
    }

    public void Dispose()
    {
        if (_disposed) return;
        _disposed = true;
        Unregister();
        HotKeyPressed = null;
        if (_subclassInstalled && _hwnd != IntPtr.Zero)
        {
            try { RemoveWindowSubclass(_hwnd, _subclassProc, SubclassId); } catch (Exception) { }
            _subclassInstalled = false;
        }
    }

    private bool Fail(string reason)
    {
        LastFailureReason = reason;
        _registered = false;
        AppLogger.Warn("hotkey", $"Hotkey unavailable ({GestureId}): {reason}");
        return false;
    }

    private bool InstallSubclass()
    {
        try
        {
            _subclassInstalled = SetWindowSubclass(_hwnd, _subclassProc, SubclassId, (nuint)0);
            if (!_subclassInstalled) AppLogger.Warn("hotkey", "SetWindowSubclass returned false");
        }
        catch (Exception ex)
        {
            AppLogger.Warn("hotkey", $"SetWindowSubclass failed: {ex.GetType().Name}");
        }
        return _subclassInstalled;
    }

    private IntPtr OnSubclassProc(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam, nuint uIdSubclass, nuint dwRefData)
    {
        if (msg == WmHotKey && wParam.ToInt64() == HotKeyId)
        {
            // Never run app code (window activation, panel show) inside the subclass proc: defer to
            // the dispatcher like the tray menu commands do.
            if (_disposed) return IntPtr.Zero;
            var handler = HotKeyPressed;
            if (handler != null)
            {
                if (_dispatcher == null || !_dispatcher.SafeEnqueue(() =>
                    {
                        if (_disposed) return;
                        Ui.Guard("hotkey", handler);
                    }))
                {
                    AppLogger.Warn("hotkey", "Hotkey press dropped (dispatcher unavailable)");
                }
            }
            return IntPtr.Zero;
        }
        return DefSubclassProc(hWnd, msg, wParam, lParam);
    }

    [UnmanagedFunctionPointer(CallingConvention.Winapi)]
    private delegate IntPtr SubclassProc(IntPtr hWnd, uint uMsg, IntPtr wParam, IntPtr lParam, nuint uIdSubclass, nuint dwRefData);

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool RegisterHotKey(IntPtr hWnd, int id, uint fsModifiers, uint vk);

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool UnregisterHotKey(IntPtr hWnd, int id);

    [DllImport("comctl32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool SetWindowSubclass(IntPtr hWnd, SubclassProc proc, nuint id, nuint refData);

    [DllImport("comctl32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool RemoveWindowSubclass(IntPtr hWnd, SubclassProc proc, nuint id);

    [DllImport("comctl32.dll")]
    private static extern IntPtr DefSubclassProc(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);
}

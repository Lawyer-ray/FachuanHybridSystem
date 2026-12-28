using System.Runtime.InteropServices;
using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;

namespace Fachuan.Shell.Services;

/// <summary>
/// Session lock awareness (macOS <c>com.apple.screenIsLocked</c> equivalent) for the privacy gates:
/// <c>WTSRegisterSessionNotification</c> + <c>WM_WTSSESSION_CHANGE</c> on the main window. Plain
/// Win32 on purpose — <c>Microsoft.Win32.SystemEvents.SessionSwitch</c> needs an extra package and,
/// in this unpackaged deployment (<c>WindowsPackageType=None</c>), no package identity to lean on.
/// </summary>
public sealed class SessionPrivacyService : IDisposable
{
    private const uint NotifyForThisSession = 0;
    private const uint WmWtsSessionChange = 0x02B1;
    private const int WtsSessionLock = 7;
    private const int WtsSessionUnlock = 8;
    private static readonly nuint SubclassId = (nuint)0xFA04;

    private readonly SubclassProc _subclassProc;
    private readonly DispatcherQueue? _dispatcher;
    private readonly IntPtr _hwnd;
    private bool _subclassInstalled;
    private bool _registered;
    private bool _disposed;

    public SessionPrivacyService(Window window)
    {
        _subclassProc = OnSubclassProc;
        try
        {
            _hwnd = WinRT.Interop.WindowNative.GetWindowHandle(window);
            _dispatcher = window.DispatcherQueue;
        }
        catch (Exception ex)
        {
            // Keep hwnd zeroed so the service reports itself as not monitoring instead of half-wired.
            _hwnd = IntPtr.Zero;
            _dispatcher = null;
            AppLogger.Warn("session", $"SessionPrivacy init failed: {ex.GetType().Name}");
            return;
        }
        if (_hwnd == IntPtr.Zero) return;
        try
        {
            _subclassInstalled = SetWindowSubclass(_hwnd, _subclassProc, SubclassId, (nuint)0);
            if (!_subclassInstalled)
            {
                AppLogger.Warn("session", "SetWindowSubclass returned false");
                return;
            }
            _registered = WTSRegisterSessionNotification(_hwnd, NotifyForThisSession);
            if (!_registered)
            {
                AppLogger.Warn("session", $"WTSRegisterSessionNotification failed (win32={Marshal.GetLastWin32Error()})");
            }
        }
        catch (Exception ex)
        {
            AppLogger.Warn("session", $"Session notification init failed: {ex.GetType().Name}");
        }
    }

    /// <summary>Raised on the UI thread with true on lock and false on unlock; never raised twice for the same state.</summary>
    public event Action<bool>? LockStateChanged;

    /// <summary>True while the interactive session is locked (workstation lock / switch user lock screen).</summary>
    public bool IsLocked { get; private set; }

    /// <summary>True when the session notification is actually registered with WTS.</summary>
    public bool IsMonitoring => _registered;

    public void Dispose()
    {
        if (_disposed) return;
        _disposed = true;
        LockStateChanged = null;
        if (_registered && _hwnd != IntPtr.Zero)
        {
            try
            {
                if (!WTSUnRegisterSessionNotification(_hwnd))
                {
                    AppLogger.Warn("session", $"WTSUnRegisterSessionNotification failed (win32={Marshal.GetLastWin32Error()})");
                }
            }
            catch (Exception) { }
            _registered = false;
        }
        if (_subclassInstalled && _hwnd != IntPtr.Zero)
        {
            try { RemoveWindowSubclass(_hwnd, _subclassProc, SubclassId); } catch (Exception) { }
            _subclassInstalled = false;
        }
    }

    private IntPtr OnSubclassProc(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam, nuint uIdSubclass, nuint dwRefData)
    {
        if (msg != WmWtsSessionChange) return DefSubclassProc(hWnd, msg, wParam, lParam);
        switch ((int)wParam.ToInt64())
        {
            case WtsSessionLock:
                DispatchLockState(true);
                return IntPtr.Zero;
            case WtsSessionUnlock:
                DispatchLockState(false);
                return IntPtr.Zero;
            default:
                // Console connect/disconnect, logon/logoff, remote control: not part of the privacy gate.
                return DefSubclassProc(hWnd, msg, wParam, lParam);
        }
    }

    private void DispatchLockState(bool locked)
    {
        if (_disposed || IsLocked == locked) return;
        // Never raise app events inside the subclass proc: defer to the dispatcher (which also guards
        // the callback, since dispatcher exceptions never reach Application.UnhandledException).
        if (_dispatcher == null || !_dispatcher.SafeEnqueue(() => ApplyLockState(locked)))
        {
            AppLogger.Warn("session", "Lock state change dropped (dispatcher unavailable)");
        }
    }

    private void ApplyLockState(bool locked)
    {
        if (_disposed || IsLocked == locked) return;
        IsLocked = locked;
        AppLogger.Info("session", locked ? "Session locked" : "Session unlocked");
        LockStateChanged?.Invoke(locked);
    }

    [UnmanagedFunctionPointer(CallingConvention.Winapi)]
    private delegate IntPtr SubclassProc(IntPtr hWnd, uint uMsg, IntPtr wParam, IntPtr lParam, nuint uIdSubclass, nuint dwRefData);

    [DllImport("wtsapi32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool WTSRegisterSessionNotification(IntPtr hWnd, uint dwFlags);

    [DllImport("wtsapi32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool WTSUnRegisterSessionNotification(IntPtr hWnd);

    [DllImport("comctl32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool SetWindowSubclass(IntPtr hWnd, SubclassProc proc, nuint id, nuint refData);

    [DllImport("comctl32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool RemoveWindowSubclass(IntPtr hWnd, SubclassProc proc, nuint id);

    [DllImport("comctl32.dll")]
    private static extern IntPtr DefSubclassProc(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);
}

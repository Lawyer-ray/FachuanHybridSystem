using System.Runtime.InteropServices;
using Fachuan.Core;
using Microsoft.UI.Xaml;

namespace Fachuan.Shell.Services;

/// <summary>
/// Screen-sharing stealth shield (macOS <c>sharingType = .none</c> equivalent): drives
/// <c>SetWindowDisplayAffinity</c> per window from the pure <see cref="CaptureProtectionPlan"/>
/// state machine, keeping a ledger of the affinity actually applied to each HWND so the exit /
/// lock / sign-out paths can restore <c>WDA_NONE</c> window by window.
/// Windows has no macOS-style "windows appeared" notification: every window the app shows must be
/// registered here explicitly or it stays capturable while the shield is on.
/// </summary>
public sealed class CaptureProtectionService : IDisposable
{
    private const uint UnsetAffinity = uint.MaxValue;

    // hwnd → affinity currently applied (ledger); UnsetAffinity means registered but never written.
    private readonly Dictionary<IntPtr, uint> _appliedAffinity = new();
    private bool _enabled;
    private bool _privacyShielded;
    private bool _signedOut;
    private bool _terminating;
    private bool _excludeFromCaptureUnsupported;
    private bool _disposed;

    /// <summary>The four inputs of <see cref="CaptureProtectionPlan"/> as currently assembled.</summary>
    public CaptureProtectionConditions Conditions => new(_enabled, _privacyShielded, _signedOut, _terminating);

    /// <summary>User-facing shield switch (not the effective state — see <see cref="IsActive"/>).</summary>
    public bool IsEnabled => _enabled;

    /// <summary>
    /// True only when the shield is really hiding windows: the Core plan is active and
    /// <c>WDA_EXCLUDEFROMCAPTURE</c> is supported by this Windows build (10.0.19041+/Win10 2004+).
    /// </summary>
    public bool IsActive => !_excludeFromCaptureUnsupported && CaptureProtectionPlan.IsActive(Conditions);

    /// <summary>
    /// Adds a window to the ledger and applies the current visibility to it. Call right after the
    /// window's HWND exists (never from a background thread: the affinity call targets the owner thread).
    /// Returns true when the window is now hidden from capture.
    /// </summary>
    public bool RegisterWindow(Window window)
    {
        if (_disposed) return false;
        try
        {
            var hwnd = WinRT.Interop.WindowNative.GetWindowHandle(window);
            if (hwnd == IntPtr.Zero) return false;
            if (!_appliedAffinity.ContainsKey(hwnd)) _appliedAffinity[hwnd] = UnsetAffinity;
            var hidden = CaptureProtectionPlan.WindowVisibility(Conditions) == CaptureWindowVisibility.Hidden;
            return ApplyTo(hwnd, hidden);
        }
        catch (Exception ex)
        {
            AppLogger.Warn("capture", $"RegisterWindow failed: {ex.GetType().Name}");
            return false;
        }
    }

    /// <summary>
    /// Restores <c>WDA_NONE</c> for one window and drops it from the ledger. Call from the window's
    /// closing path, before the HWND is destroyed (a destroyed HWND cannot be restored).
    /// Returns true when <c>WDA_NONE</c> is in place.
    /// </summary>
    public bool UnregisterWindow(Window window)
    {
        try
        {
            var hwnd = WinRT.Interop.WindowNative.GetWindowHandle(window);
            if (hwnd == IntPtr.Zero) return false;
            var restored = ApplyTo(hwnd, false);
            _appliedAffinity.Remove(hwnd);
            return restored;
        }
        catch (Exception ex)
        {
            AppLogger.Warn("capture", $"UnregisterWindow failed: {ex.GetType().Name}");
            return false;
        }
    }

    /// <summary>Turns the shield on/off and re-applies the ledger. Returns the effective state.</summary>
    public bool SetEnabled(bool enabled)
    {
        if (_disposed) return false;
        if (_enabled != enabled) AppLogger.Info("capture", $"Shield {(enabled ? "enabled" : "disabled")}");
        _enabled = enabled;
        ApplyAll();
        return IsActive;
    }

    /// <summary>Privacy lock input: a locked session must never keep hidden windows (Core requires restore).</summary>
    public void SetPrivacyShielded(bool shielded)
    {
        if (_disposed || _privacyShielded == shielded) return;
        _privacyShielded = shielded;
        ApplyAll();
    }

    /// <summary>Sign-out input: the shield must not survive a logout.</summary>
    public void SetSignedOut(bool signedOut)
    {
        if (_disposed || _signedOut == signedOut) return;
        _signedOut = signedOut;
        ApplyAll();
    }

    /// <summary>
    /// Exit path: marks the app as terminating and restores <c>WDA_NONE</c> on every ledger window.
    /// Idempotent; <see cref="Dispose"/> calls it again if the caller forgot.
    /// </summary>
    public void RestoreAll()
    {
        _terminating = true;
        AppLogger.Info("capture", $"Restoring {_appliedAffinity.Count} window(s) to WDA_NONE");
        foreach (var hwnd in _appliedAffinity.Keys.ToArray()) ApplyTo(hwnd, false);
    }

    public void Dispose()
    {
        if (_disposed) return;
        RestoreAll();
        _disposed = true;
        _appliedAffinity.Clear();
    }

    private void ApplyAll()
    {
        var hidden = CaptureProtectionPlan.WindowVisibility(Conditions) == CaptureWindowVisibility.Hidden;
        foreach (var hwnd in _appliedAffinity.Keys.ToArray()) ApplyTo(hwnd, hidden);
    }

    /// <summary>
    /// Writes the requested affinity for one HWND and records it in the ledger. Returns true only
    /// when the window is now actually in the requested protection state.
    /// </summary>
    private bool ApplyTo(IntPtr hwnd, bool wantHidden)
    {
        if (hwnd == IntPtr.Zero) return false;
        var protect = wantHidden && !_excludeFromCaptureUnsupported;
        var affinity = protect
            ? CaptureProtectionPlan.DisplayAffinityExcludeFromCapture
            : CaptureProtectionPlan.DisplayAffinityNone;
        if (_appliedAffinity.TryGetValue(hwnd, out var applied) && applied == affinity) return protect;
        try
        {
            if (!SetWindowDisplayAffinity(hwnd, affinity))
            {
                var error = Marshal.GetLastWin32Error();
                if (protect)
                {
                    // Pre-2004 builds reject WDA_EXCLUDEFROMCAPTURE: log once and fall back to "not
                    // protected" so IsActive never claims a shield that is not there.
                    _excludeFromCaptureUnsupported = true;
                    AppLogger.Warn("capture", $"WDA_EXCLUDEFROMCAPTURE rejected (win32={error}); shield degraded to off");
                }
                else
                {
                    AppLogger.Warn("capture", $"WDA_NONE restore failed (win32={error})");
                }
                return false;
            }
            _appliedAffinity[hwnd] = affinity;
            return protect;
        }
        catch (Exception ex)
        {
            AppLogger.Warn("capture", $"SetWindowDisplayAffinity failed: {ex.GetType().Name}");
            return false;
        }
    }

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool SetWindowDisplayAffinity(IntPtr hwnd, uint affinity);
}

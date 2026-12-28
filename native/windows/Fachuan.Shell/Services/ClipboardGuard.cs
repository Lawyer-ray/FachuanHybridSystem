using System.Runtime.InteropServices;
using Fachuan.Core;

namespace Fachuan.Shell.Services;

/// <summary>
/// Privacy-aware clipboard writer (macOS <c>FachuanPasteboard</c> equivalent). Writes text through
/// plain Win32 clipboard calls so the "keep out of clipboard history / cloud clipboard" markers can
/// be attached as named formats (<c>CanIncludeInClipboardHistory</c> / <c>CanUploadToCloudClipboard</c>
/// with a DWORD 0), and — for highly-sensitive copies — clears the clipboard after
/// <see cref="ClipboardAutoClearPlan.DefaultLifetimeSeconds"/> seconds, but only when
/// <c>GetClipboardSequenceNumber</c> still matches the snapshot taken at write time, so content the
/// user copied in between is never wiped.
/// Windows has no industry-convention invisible beacon like nspasteboard.org: the markers are a
/// courtesy hint only, the auto-clear is the real safeguard.
/// </summary>
public sealed class ClipboardGuard : IDisposable
{
    private const uint CfUnicodeText = 13;
    private const uint GmemMoveable = 0x0002;
    private const int OpenAttempts = 3;
    private const int OpenRetryDelayMs = 10;

    private static readonly uint HistoryExclusionFormat = RegisterClipboardFormatW("CanIncludeInClipboardHistory");
    private static readonly uint CloudClipboardExclusionFormat = RegisterClipboardFormatW("CanUploadToCloudClipboard");

    private readonly object _gate = new();
    private readonly bool _respectHistoryOptOut;
    private readonly System.Threading.TimerCallback _autoClearDue;
    private System.Threading.Timer? _autoClearTimer;
    private ClipboardAutoClearPlan? _pendingAutoClear;
    private long _autoClearArmedAtMs;
    private bool _disposed;

    /// <param name="respectHistoryOptOut">
    /// "Keep out of third-party clipboard history" opt-out (settings). The pure
    /// <see cref="ClipboardWritePlan"/> decides per copy whether the markers are written.
    /// </param>
    public ClipboardGuard(bool respectHistoryOptOut = true)
    {
        _respectHistoryOptOut = respectHistoryOptOut;
        _autoClearDue = _ => OnAutoClearDue();
    }

    /// <summary>Lifetime of a highly-sensitive copy before the auto-clear sweep (Core default 60s).</summary>
    public static int SensitiveLifetimeSeconds => ClipboardAutoClearPlan.DefaultLifetimeSeconds;

    /// <summary>True while a highly-sensitive copy still waits for its auto-clear.</summary>
    public bool HasPendingAutoClear
    {
        get { lock (_gate) { return _pendingAutoClear != null; } }
    }

    /// <summary>Copies plain text; <paramref name="sensitive"/> maps to the highly-sensitive tier (60s auto-clear).</summary>
    public bool CopyText(string text, bool sensitive = false) =>
        CopyText(text, sensitive ? ClipboardSensitivity.HighlySensitive : ClipboardSensitivity.Standard);

    /// <summary>Copies plain text under an explicit <see cref="ClipboardSensitivity"/> tier.</summary>
    public bool CopyText(string text, ClipboardSensitivity sensitivity)
    {
        if (_disposed) return false;
        var plan = new ClipboardWritePlan(sensitivity, _respectHistoryOptOut);
        if (!TryWriteText(text, plan.WritesConcealedMarkers)) return false;
        CancelPendingAutoClear();
        AppLogger.Info("clipboard", $"copy tier={sensitivity} len={text.Length} markers={plan.WritesConcealedMarkers}");
        if (!plan.SchedulesAutoClear) return true;
        // Snapshot after the write: EmptyClipboard and SetClipboardData both bump the sequence number.
        var sequence = ReadSequenceNumber();
        if (sequence == 0)
        {
            AppLogger.Warn("clipboard", "Auto-clear unavailable: clipboard sequence number not readable");
            return true;
        }
        ArmAutoClear(new ClipboardAutoClearPlan(sequence));
        return true;
    }

    /// <summary>
    /// Clears the clipboard when the pending highly-sensitive entry is due and still the one on the
    /// clipboard. Called by the timer and safe to call manually; returns true only when it cleared.
    /// </summary>
    public bool ClearIfUnchanged()
    {
        ClipboardAutoClearPlan? plan;
        long armedAt;
        lock (_gate)
        {
            plan = _pendingAutoClear;
            armedAt = _autoClearArmedAtMs;
        }
        if (plan == null) return false;
        var sequence = ReadSequenceNumber();
        if (sequence == 0)
        {
            // Cannot prove the entry is still ours: never clear blind.
            CancelPendingAutoClear();
            AppLogger.Warn("clipboard", "Auto-clear skipped: sequence number unavailable");
            return false;
        }
        var elapsed = TimeSpan.FromMilliseconds(Environment.TickCount64 - armedAt);
        if (!plan.IsSequenceUnchanged(sequence))
        {
            // The user copied something else since: that newer content owns the clipboard now.
            CancelPendingAutoClear();
            AppLogger.Info("clipboard", "Auto-clear skipped: clipboard overwritten by the user");
            return false;
        }
        if (!plan.ShouldClear(sequence, elapsed)) return false; // early manual call: keep the timer armed
        CancelPendingAutoClear();
        if (!TryEmptyClipboard())
        {
            AppLogger.Warn("clipboard", "Auto-clear failed: clipboard busy");
            return false;
        }
        AppLogger.Info("clipboard", "Highly-sensitive clipboard entry auto-cleared");
        return true;
    }

    /// <summary>Drops the pending highly-sensitive auto-clear (e.g. the user replaced the clipboard themselves).</summary>
    public void CancelPendingAutoClear()
    {
        lock (_gate)
        {
            _pendingAutoClear = null;
            _autoClearArmedAtMs = 0;
            try { _autoClearTimer?.Change(Timeout.Infinite, Timeout.Infinite); } catch (Exception) { }
        }
    }

    public void Dispose()
    {
        if (_disposed) return;
        _disposed = true;
        try
        {
            // No timer can fire after this: if the highly-sensitive entry is still the one on the
            // clipboard, drop it instead of leaving it behind for the rest of the session.
            ClearPendingOnExit();
        }
        catch (Exception ex)
        {
            AppLogger.Warn("clipboard", $"Exit clear failed: {ex.GetType().Name}");
        }
        lock (_gate)
        {
            _pendingAutoClear = null;
            try { _autoClearTimer?.Dispose(); } catch (Exception) { }
            _autoClearTimer = null;
        }
    }

    private void ClearPendingOnExit()
    {
        ClipboardAutoClearPlan? plan;
        lock (_gate) { plan = _pendingAutoClear; }
        if (plan == null) return;
        var sequence = ReadSequenceNumber();
        if (sequence == 0 || !plan.IsSequenceUnchanged(sequence)) return;
        if (TryEmptyClipboard()) AppLogger.Info("clipboard", "Pending highly-sensitive entry cleared on exit");
    }

    private void ArmAutoClear(ClipboardAutoClearPlan plan)
    {
        lock (_gate)
        {
            _pendingAutoClear = plan;
            _autoClearArmedAtMs = Environment.TickCount64;
            // Field-held timer: a local Timer would be collected before it fires. Single-shot
            // (period = Infinite) — ClearIfUnchanged disarms it.
            _autoClearTimer ??= new System.Threading.Timer(_autoClearDue, null, Timeout.Infinite, Timeout.Infinite);
            _autoClearTimer.Change(TimeSpan.FromSeconds(plan.LifetimeSeconds), Timeout.InfiniteTimeSpan);
        }
        AppLogger.Info("clipboard", $"Auto-clear armed ({plan.LifetimeSeconds}s)");
    }

    private void OnAutoClearDue()
    {
        // Thread-pool callback: Application.UnhandledException never sees it, so the guard is here.
        try
        {
            ClearIfUnchanged();
        }
        catch (Exception ex)
        {
            AppLogger.Error("clipboard", "Auto-clear callback failed", ex);
        }
    }

    private static long ReadSequenceNumber()
    {
        try
        {
            return GetClipboardSequenceNumber();
        }
        catch (Exception)
        {
            return 0;
        }
    }

    private static bool TryWriteText(string text, bool writeExclusionMarkers)
    {
        if (!TryOpenClipboard()) return false;
        try
        {
            if (!EmptyClipboard())
            {
                AppLogger.Warn("clipboard", $"EmptyClipboard failed (win32={Marshal.GetLastWin32Error()})");
                return false;
            }
            if (!SetClipboardText(text)) return false;
            if (writeExclusionMarkers)
            {
                SetDwordMarker(HistoryExclusionFormat);
                SetDwordMarker(CloudClipboardExclusionFormat);
            }
            return true;
        }
        finally
        {
            CloseClipboard();
        }
    }

    private static bool SetClipboardText(string text)
    {
        var hGlobal = GlobalAlloc(GmemMoveable, (nuint)((text.Length + 1) * sizeof(char)));
        if (hGlobal == IntPtr.Zero)
        {
            AppLogger.Warn("clipboard", "GlobalAlloc failed for clipboard text");
            return false;
        }
        var buffer = GlobalLock(hGlobal);
        if (buffer == IntPtr.Zero)
        {
            GlobalFree(hGlobal);
            AppLogger.Warn("clipboard", "GlobalLock failed for clipboard text");
            return false;
        }
        try
        {
            if (text.Length > 0) Marshal.Copy(text.ToCharArray(), 0, buffer, text.Length);
            Marshal.WriteInt16(buffer, text.Length * sizeof(char), 0); // UTF-16 NUL terminator
        }
        finally
        {
            GlobalUnlock(hGlobal);
        }
        if (SetClipboardData(CfUnicodeText, hGlobal) == IntPtr.Zero)
        {
            AppLogger.Warn("clipboard", $"SetClipboardData(CF_UNICODETEXT) failed (win32={Marshal.GetLastWin32Error()})");
            GlobalFree(hGlobal);
            return false;
        }
        return true; // the clipboard owns hGlobal now — never free it here
    }

    /// <summary>
    /// Writes a named format carrying a DWORD 0 ("do not keep this entry"). Best effort: when the
    /// format name is unavailable the marker is simply skipped and the auto-clear remains the safeguard.
    /// </summary>
    private static void SetDwordMarker(uint format)
    {
        if (format == 0) return;
        var hGlobal = GlobalAlloc(GmemMoveable, (nuint)sizeof(uint));
        if (hGlobal == IntPtr.Zero) return;
        var buffer = GlobalLock(hGlobal);
        if (buffer == IntPtr.Zero)
        {
            GlobalFree(hGlobal);
            return;
        }
        try
        {
            Marshal.WriteInt32(buffer, 0);
        }
        finally
        {
            GlobalUnlock(hGlobal);
        }
        if (SetClipboardData(format, hGlobal) == IntPtr.Zero) GlobalFree(hGlobal);
    }

    private static bool TryEmptyClipboard()
    {
        if (!TryOpenClipboard()) return false;
        try
        {
            return EmptyClipboard();
        }
        finally
        {
            CloseClipboard();
        }
    }

    private static bool TryOpenClipboard()
    {
        // Another process can hold the clipboard for a few milliseconds; retry briefly (bounded, so a
        // UI-thread copy blocks at most ~20ms) instead of failing the user's copy outright.
        for (var attempt = 0; attempt < OpenAttempts; attempt++)
        {
            if (OpenClipboard(IntPtr.Zero)) return true;
            if (attempt + 1 < OpenAttempts) Thread.Sleep(OpenRetryDelayMs);
        }
        AppLogger.Warn("clipboard", $"OpenClipboard failed (win32={Marshal.GetLastWin32Error()})");
        return false;
    }

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool OpenClipboard(IntPtr hWndNewOwner);

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CloseClipboard();

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool EmptyClipboard();

    [DllImport("user32.dll", SetLastError = true)]
    private static extern IntPtr SetClipboardData(uint uFormat, IntPtr hMem);

    [DllImport("user32.dll")]
    private static extern uint GetClipboardSequenceNumber();

    [DllImport("user32.dll", CharSet = CharSet.Unicode, EntryPoint = "RegisterClipboardFormatW", ExactSpelling = true)]
    private static extern uint RegisterClipboardFormatW(string lpszFormat);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr GlobalAlloc(uint uFlags, nuint dwBytes);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr GlobalLock(IntPtr hMem);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GlobalUnlock(IntPtr hMem);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr GlobalFree(IntPtr hMem);
}

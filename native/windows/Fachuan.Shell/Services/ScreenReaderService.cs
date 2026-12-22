using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Automation.Peers;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;

namespace Fachuan.Shell.Services;

/// <summary>
/// Single application-level Polite live region (the hidden <c>LiveRegion</c> TextBlock in
/// MainWindow). Only stage-level events are announced (stream finished, approval/question dialog,
/// error transition, login failure, settings change); never call from streaming ticks.
/// Duplicate announcements within 1s are dropped and same-frame announcements coalesce; errors go
/// through <see cref="AnnounceError"/> so they are never coalesced away or de-duplicated.
/// Announcements are raised through UIA <c>RaiseNotificationEvent</c> on the focused element's
/// peer (falling back to the hidden region's peer); only when no notification peer is available
/// does the service fall back to the hidden LiveRegion + explicit <c>LiveRegionChanged</c>.
/// </summary>
public static class ScreenReaderService
{
    private const long DedupWindowMs = 1000;
    private const string StatusActivityId = "FachuanStatus";
    private const string ErrorActivityId = "FachuanError";

    private static TextBlock? _region;
    private static DispatcherQueue? _queue;
    private static string _lastText = "";
    private static long _lastAtMs;
    private static string? _pending;
    private static string? _pendingUrgent;
    private static bool _flushScheduled;
    private static bool _retryScheduled;
    private static int _retryAttempts;
    private static DispatcherQueueTimer? _retryTimer;
    private const int MaxRetryAttempts = 30; // ~3s at 100ms: bounded so a never-loaded window drops the message

    /// <summary>Call once from MainWindow after InitializeComponent().</summary>
    public static void Attach(TextBlock region)
    {
        _region = region;
        _queue = region.DispatcherQueue;
        ResetState();
    }

    /// <summary>Call from MainWindow.Closed so the static state never keeps a closed visual tree alive.</summary>
    public static void Detach()
    {
        _region = null;
        _queue = null;
        ResetState();
    }

    private static void ResetState()
    {
        _lastText = "";
        _lastAtMs = 0;
        _pending = null;
        _pendingUrgent = null;
        _flushScheduled = false;
        _retryScheduled = false;
        _retryAttempts = 0;
        try { _retryTimer?.Stop(); } catch (Exception) { }
        _retryTimer = null;
    }

    /// <summary>Announces a status message; null/whitespace is ignored. Safe from any thread.</summary>
    public static void Announce(string? message)
    {
        if (string.IsNullOrWhiteSpace(message) || _region == null || _queue == null) return;
        var text = message.Trim();
        if (!_queue.HasThreadAccess)
        {
            _queue.SafeEnqueue(() => Announce(text));
            return;
        }

        var now = Environment.TickCount64;
        if (text == _lastText && now - _lastAtMs < DedupWindowMs) return;
        // De-dup entry is recorded in Flush only after an announcement actually went out (so a
        // suppressed/dropped status can be re-announced immediately).
        if (_pendingUrgent == null)
        {
            _pending = text;
        }
        ScheduleFlush(DispatcherQueuePriority.Low);
    }

    /// <summary>
    /// Announces an error; urgent announcements bypass the 1s duplicate window and are never
    /// overwritten by a later non-urgent status in the same UI frame.
    /// </summary>
    public static void AnnounceError(string? message)
    {
        if (string.IsNullOrWhiteSpace(message) || _region == null || _queue == null) return;
        var text = message.Trim();
        if (!_queue.HasThreadAccess)
        {
            _queue.SafeEnqueue(() => AnnounceError(text));
            return;
        }

        _pendingUrgent = text;
        ScheduleFlush(DispatcherQueuePriority.Normal);
    }

    private static void ScheduleFlush(DispatcherQueuePriority priority)
    {
        if (_flushScheduled || _queue == null) return;
        _flushScheduled = true;
        if (!_queue.SafeEnqueue(priority, Flush))
        {
            _flushScheduled = false;
        }
    }

    private static AutomationPeer? FindNotificationPeer(TextBlock region)
    {
        // Prefer the currently focused element's existing peer: it is visible, inside the active
        // ContentDialog if any, and avoids the hidden region being treated as offscreen.
        // Only FromElement (never CreatePeerForElement on an arbitrary control).
        if (region.XamlRoot is { } xr
            && FocusManager.GetFocusedElement(xr) is UIElement focused
            && FrameworkElementAutomationPeer.FromElement(focused) is { } focusedPeer)
        {
            return focusedPeer;
        }
        return FrameworkElementAutomationPeer.FromElement(region)
            ?? FrameworkElementAutomationPeer.CreatePeerForElement(region);
    }

    private static bool TryRaiseNotification(TextBlock region, string text, bool urgent)
    {
        var peer = FindNotificationPeer(region);
        if (peer is null) return false;
        peer.RaiseNotificationEvent(
            AutomationNotificationKind.Other,
            urgent ? AutomationNotificationProcessing.ImportantMostRecent
                   : AutomationNotificationProcessing.CurrentThenMostRecent,
            text,
            urgent ? ErrorActivityId : StatusActivityId);
        return true;
    }

    private static bool IsEffectivelyVisible(DependencyObject? element)
    {
        for (var cur = element; cur != null; cur = Microsoft.UI.Xaml.Media.VisualTreeHelper.GetParent(cur))
        {
            if (cur is UIElement ui && ui.Visibility != Visibility.Visible) return false;
        }
        return true;
    }

    private static void Flush()
    {
        _flushScheduled = false;
        var urgent = _pendingUrgent != null;
        var text = _pendingUrgent ?? _pending;
        var region = _region;
        if (region == null || string.IsNullOrEmpty(text)) return;
        if (!region.IsLoaded || region.XamlRoot == null || !IsEffectivelyVisible(region) || region.ActualHeight <= 0)
        {
            // Region not in the tree yet (e.g. window still loading): keep the message and poll up
            // to ~3s, re-queuing only once it is loaded (no unbounded 100ms loop, and a message
            // that never becomes deliverable is dropped rather than stuck forever).
            if (_retryScheduled || _queue == null) return;
            if (++_retryAttempts > MaxRetryAttempts)
            {
                _retryAttempts = 0;
                _pendingUrgent = null;
                _pending = null;
                return;
            }
            _retryScheduled = true;
            if (_retryTimer == null)
            {
                _retryTimer = _queue.CreateTimer();
                _retryTimer.IsRepeating = false;
                _retryTimer.OnTick(_ =>
                {
                    _retryScheduled = false;
                    if (_region is { IsLoaded: true, XamlRoot: not null })
                    {
                        // Do NOT reset _retryAttempts here: the region can be loaded yet still
                        // invisible/zero-height, in which case Flush re-enters the retry branch.
                        // Resetting would turn the bounded 3s retry into an endless 10 Hz loop.
                        ScheduleFlush(DispatcherQueuePriority.Normal);
                    }
                    else if (!string.IsNullOrEmpty(_pendingUrgent ?? _pending))
                    {
                        ScheduleFlush(DispatcherQueuePriority.Normal); // re-enters the bounded retry path
                    }
                });
            }
            _retryTimer.Interval = TimeSpan.FromMilliseconds(100);
            _retryTimer.Stop();
            _retryTimer.Start();
            return;
        }
        _retryAttempts = 0;
        _pendingUrgent = null;
        _pending = null;

        try
        {
            // Exactly one event per flush: notification when possible, LiveRegionChanged only as fallback.
            var notified = false;
            try
            {
                notified = TryRaiseNotification(region, text, urgent);
            }
            catch (Exception ex)
            {
                AppLogger.Warn("a11y", $"Notification raise failed: {ex.GetType().Name}");
            }
            if (notified)
            {
                _lastText = text;
                _lastAtMs = Environment.TickCount64;
                if (AppDiagnostics.Enabled)
                {
                    AppLogger.Info("a11y", $"announce urgent={urgent} channel=notification len={text.Length}");
                }
                return;
            }

            // Different Narrator versions read either Name or Text when the event fires; keep both in sync.
            AutomationProperties.SetName(region, text);
            // Clear first: assigning the same Text is a no-op and would not re-raise the event.
            region.Text = string.Empty;
            region.Text = text;
            // WinUI does not raise LiveRegionChanged by itself for a TextBlock; raise it explicitly.
            var peer = FrameworkElementAutomationPeer.FromElement(region)
                ?? FrameworkElementAutomationPeer.CreatePeerForElement(region);
            peer?.RaiseAutomationEvent(AutomationEvents.LiveRegionChanged);
            if (AppDiagnostics.Enabled)
            {
                AppLogger.Info("a11y", $"announce urgent={urgent} channel=liveregion len={text.Length}");
            }
            _lastText = text;
            _lastAtMs = Environment.TickCount64;
        }
        catch (Exception ex)
        {
            AppLogger.Warn("a11y", $"LiveRegion flush failed: {ex.GetType().Name}");
        }
    }
}

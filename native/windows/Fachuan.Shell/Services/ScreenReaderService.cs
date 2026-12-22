using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;

namespace Fachuan.Shell.Services;

/// <summary>
/// Single application-level Polite live region (the hidden <c>LiveRegion</c> TextBlock in
/// MainWindow). Only stage-level events are announced (stream finished, approval/question dialog,
/// error transition, login failure, settings change); never call from streaming ticks.
/// Duplicate announcements within 1s are dropped and same-frame announcements coalesce.
/// </summary>
public static class ScreenReaderService
{
    private const long DedupWindowMs = 1000;

    private static TextBlock? _region;
    private static DispatcherQueue? _queue;
    private static string _lastText = "";
    private static long _lastAtMs;
    private static string? _pending;
    private static bool _flushScheduled;

    /// <summary>Call once from MainWindow after InitializeComponent().</summary>
    public static void Attach(TextBlock region)
    {
        _region = region;
        _queue = region.DispatcherQueue;
        _lastText = "";
        _lastAtMs = 0;
    }

    /// <summary>Announces a status message; null/whitespace is ignored. Safe from any thread.</summary>
    public static void Announce(string? message)
    {
        if (string.IsNullOrWhiteSpace(message) || _region == null || _queue == null) return;
        var text = message.Trim();
        if (!_queue.HasThreadAccess)
        {
            _queue.TryEnqueue(() => Announce(text));
            return;
        }

        var now = Environment.TickCount64;
        if (text == _lastText && now - _lastAtMs < DedupWindowMs) return;
        _lastText = text;
        _lastAtMs = now;
        _pending = text;
        if (_flushScheduled) return;

        _flushScheduled = true;
        _queue.TryEnqueue(DispatcherQueuePriority.Low, Flush);
    }

    private static void Flush()
    {
        _flushScheduled = false;
        var text = _pending;
        _pending = null;
        var region = _region;
        if (region == null || string.IsNullOrEmpty(text)) return;

        // Clear first: assigning the same Text is a no-op and would not raise LiveRegionChanged.
        region.Text = string.Empty;
        region.Text = text;
        // Different Narrator versions read either Name or Text when the event fires; keep both in sync.
        AutomationProperties.SetName(region, text);
    }
}

using System.Diagnostics;
using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Media;

namespace Fachuan.Shell.Services;

/// <summary>
/// Optional (FACHUAN_DIAG=1 + FACHUAN_FRAME_DIAG=1) in-app frame interval sampler: subscribes
/// CompositionTarget.Rendering, accumulates intervals O(1) per frame (no I/O, no logging), and
/// writes one aggregate "frame.summary" line every 5s (plus on Dispose) with p50/p95/p99/max,
/// jank (&gt;1.5 periods), dropped and hitch (&gt;50ms) counts. Idle gaps (&gt;200ms, e.g. occluded
/// window) are excluded from the interval stats but counted as stale; aggregate logging keeps
/// logging itself from polluting frame times (the line is logged via the UI queue, except on
/// dispose or when no queue is available).
/// </summary>
internal sealed class FrameSampler : IDisposable
{
    private const double IdleGapMs = 200;
    private const double HitchMs = 50;
    private const int SummaryEveryFrames = 300; // ~5s at 60Hz
    private readonly double _periodMs;
    private readonly List<double> _intervals = new(512);
    private long _lastTs;
    private int _frames;
    private int _dropped;
    private int _jank;
    private int _hitch;
    private int _stale;
    private bool _disposed;

    private readonly DispatcherQueue? _queue;

    public FrameSampler(double refreshHz, DispatcherQueue? queue = null)
    {
        _queue = queue;
        _periodMs = refreshHz > 1 ? 1000.0 / refreshHz : 1000.0 / 60.0;
        try
        {
            CompositionTarget.Rendering += OnRendering;
        }
        catch (Exception)
        {
        }
    }

    private void OnRendering(object? sender, object e)
    {
        if (_disposed) return;
        var now = Stopwatch.GetTimestamp();
        if (_lastTs == 0)
        {
            _lastTs = now;
            return;
        }
        var ms = Stopwatch.GetElapsedTime(_lastTs, now).TotalMilliseconds;
        _lastTs = now;
        if (ms <= 0) return;
        if (ms > IdleGapMs)
        {
            _stale++; // >200ms gap (occluded/idle/GC/modal): not a frame interval, but counted
            return;
        }
        _intervals.Add(ms);
        _frames++;
        var periods = (int)Math.Round(ms / _periodMs);
        if (periods > 1) _dropped += periods - 1;
        if (ms > _periodMs * 1.5) _jank++;
        if (ms > HitchMs) _hitch++;
        AppDiagnostics.RecordFrameInterval(ms);
        if (_frames >= SummaryEveryFrames) Flush("window");
    }

    private void Flush(string reason)
    {
        if (_intervals.Count == 0)
        {
            // Gap-only window: no frame stats, but keep a dispose-time line if gaps were seen so
            // the count isn't silently dropped when the window closes while occluded.
            if (reason == "dispose" && _stale > 0)
            {
                try { AppLogger.Info("perf", $"op=frame.summary reason=dispose period_ms={_periodMs:0.0} frames=0 stale={_stale}"); }
                catch (Exception) { }
            }
            _stale = 0;
            return;
        }
        var line = "";
        try
        {
            _intervals.Sort();
            double P(double q) => _intervals[Math.Min(_intervals.Count - 1, (int)Math.Round(q * (_intervals.Count - 1)))];
            line = $"op=frame.summary reason={reason} period_ms={_periodMs:0.0} frames={_frames} " +
                $"p50={P(0.50):0.0} p95={P(0.95):0.0} p99={P(0.99):0.0} max={_intervals[^1]:0.0} " +
                $"jank={_jank} dropped={_dropped} hitch={_hitch} stale={_stale}";
        }
        catch (Exception)
        {
        }
        finally
        {
            _intervals.Clear();
            _frames = 0;
            _dropped = 0;
            _jank = 0;
            _hitch = 0;
            _stale = 0;
        }
        if (line.Length == 0) return;
        // Never do disk I/O inside CompositionTarget.Rendering: enqueue the single log line, and
        // only fall back to synchronous logging when the queue is gone (dispose/close) so the
        // final summary isn't lost.
        if (reason != "dispose" && _queue != null)
        {
            try
            {
                if (_queue.TryEnqueue(() => AppLogger.Info("perf", line))) return;
            }
            catch (Exception)
            {
                // Queue closing: fall through to the synchronous path below.
            }
        }
        try { AppLogger.Info("perf", line); } catch (Exception) { }
    }

    public void Dispose()
    {
        if (_disposed) return;
        _disposed = true;
        try { CompositionTarget.Rendering -= OnRendering; } catch (Exception) { }
        Flush("dispose");
    }
}

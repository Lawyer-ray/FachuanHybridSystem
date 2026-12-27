using System.Diagnostics;
using System.Diagnostics.Metrics;
using System.Diagnostics.Tracing;

namespace Fachuan.Shell.Services;

internal static class AppEvents
{
    public const int StartupCheckpoint = 1001;
}

/// <summary>
/// EventSource provider "Fachuan-Shell" (event id 1001 = startup checkpoint) so
/// <c>dotnet-trace collect --providers Fachuan-Shell:0:5</c> can time startup without code changes.
/// </summary>
[EventSource(Name = "Fachuan-Shell")]
internal sealed class FachuanEventSource : EventSource
{
    public static readonly FachuanEventSource Log = new();

    [Event(AppEvents.StartupCheckpoint, Level = EventLevel.Informational)]
    public void Checkpoint(string name, double elapsedMs, string run)
    {
        if (IsEnabled()) WriteEvent(AppEvents.StartupCheckpoint, name, elapsedMs, run);
    }
}

/// <summary>
/// Diagnostics channels aligned with the startup checkpoints written to shell.log:
/// EventSource (event 1001), Meter "Fachuan.Shell" (startup.checkpoint.ms) and an optional
/// ActivitySource. Every call is a no-op when no listener is attached and never throws.
/// </summary>
internal static class AppDiagnostics
{
    private static readonly string Version =
        Fachuan.Core.AppVersion.Current(typeof(AppDiagnostics).Assembly).ToString();

    public static readonly ActivitySource ActivitySource = new("Fachuan.Shell", Version);
    public static readonly Meter Meter = new("Fachuan.Shell", Version);
    private static readonly Histogram<double> StartupCheckpointMs =
        Meter.CreateHistogram<double>("startup.checkpoint.ms", unit: "ms",
            description: "Elapsed since Program.Main entry at each startup checkpoint");
    private static readonly Histogram<double> ChatRenderMs =
        Meter.CreateHistogram<double>("chat.render.ms", unit: "ms",
            description: "RenderMessages total including layout + scroll");
    private static readonly Histogram<double> StreamPatchMs =
        Meter.CreateHistogram<double>("stream.patch.ms", unit: "ms",
            description: "PatchStreamingBubble managed tick duration");
    private static readonly Histogram<double> FrameIntervalMs =
        Meter.CreateHistogram<double>("frame.interval.ms", unit: "ms",
            description: "CompositionTarget.Rendering interval (when frame diagnostics enabled)");

    public static Activity? StartStartupActivity()
        => ActivitySource.StartActivity("app.startup", ActivityKind.Internal);

#if DEBUG
    // Development-only diagnostics: Release builds compile out the environment read entirely and
    // every hot-path check below folds to a constant false.
    private static readonly bool DiagEnabled = Fachuan.Core.DebugBuildGate.DiagnosticsEnabled(
        Environment.GetEnvironmentVariable("FACHUAN_DIAG"), isDebugBuild: true);
#else
    private static readonly bool DiagEnabled = false;
#endif

    /// <summary>Fast check for call sites that would otherwise compute timestamps/strings.</summary>
    public static bool Enabled => DiagEnabled;

    /// <summary>
    /// Optional opt-in (FACHUAN_DIAG=1) memory/lifecycle snapshot written to shell.log so long-run
    /// leaks (e.g. discarded native subtrees) can be measured instead of guessed. Off by default;
    /// never throws; pool-thread safe.
    /// </summary>
    public static void Memory(string thing, string what, int rows = 0)
    {
        if (!DiagEnabled) return;
        try
        {
            using var p = Process.GetCurrentProcess();
            AppLogger.Info("memory",
                $"thing={thing} what={what} private_mb={p.PrivateMemorySize64 / 1048576} " +
                $"ws_mb={p.WorkingSet64 / 1048576} heap_mb={GC.GetTotalMemory(false) / 1048576} " +
                $"threads={p.Threads.Count} handles={p.HandleCount} rows={rows}");
        }
        catch (Exception)
        {
            // Diagnostics must never affect behaviour.
        }
    }

    /// <summary>
    /// Optional opt-in (FACHUAN_DIAG=1) elapsed-time log for hot paths (stream patch / row diff),
    /// only emitted when a single operation exceeds the given threshold so normal logs stay quiet.
    /// </summary>
    public static void SlowOp(string what, long startTimestamp, double thresholdMs, string extra = "")
    {
        if (!DiagEnabled) return;
        try
        {
            var ms = Stopwatch.GetElapsedTime(startTimestamp).TotalMilliseconds;
            if (ms < thresholdMs) return;
            AppLogger.Info("perf", $"op={what} ms={ms:0.0}" + (extra.Length > 0 ? " " + extra : ""));
        }
        catch (Exception)
        {
        }
    }

    /// <summary>
    /// Records a hot-path duration into the matching Histogram and writes one perf log line only when
    /// the slowMs threshold is exceeded. Off (no timestamps, no strings) unless FACHUAN_DIAG=1.
    /// </summary>
    public static void Perf(string op, long startTimestamp, double slowMs, string fields = "")
    {
        if (!DiagEnabled) return;
        try
        {
            var ms = Stopwatch.GetElapsedTime(startTimestamp).TotalMilliseconds;
            if (op == "chat.render") ChatRenderMs.Record(ms);
            else if (op == "stream.patch") StreamPatchMs.Record(ms);
            if (ms >= slowMs)
            {
                AppLogger.Info("perf", $"op={op} ms={ms:0.0}" + (fields.Length > 0 ? " " + fields : ""));
            }
        }
        catch (Exception)
        {
        }
    }

    /// <summary>Records one frame interval sample (for FrameSampler's aggregate summaries).</summary>
    public static void RecordFrameInterval(double ms)
    {
        if (!DiagEnabled) return;
        try { FrameIntervalMs.Record(ms); } catch (Exception) { }
    }

    public static void Checkpoint(string name, double elapsedMs, string run)
    {
        try
        {
            FachuanEventSource.Log.Checkpoint(name, elapsedMs, run);
            StartupCheckpointMs.Record(elapsedMs, new KeyValuePair<string, object?>("checkpoint", name));
            Activity.Current?.AddEvent(new ActivityEvent(name, tags: new ActivityTagsCollection
            {
                ["checkpoint"] = name,
                ["elapsed_ms"] = elapsedMs,
                ["run"] = run,
            }));
        }
        catch (Exception)
        {
            // Diagnostics must never affect startup or logging.
        }
    }
}

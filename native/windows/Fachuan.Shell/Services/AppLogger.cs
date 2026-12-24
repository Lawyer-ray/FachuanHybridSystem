using System.Globalization;
using Fachuan.Core;

namespace Fachuan.Shell.Services;

/// <summary>
/// Thread-safe, bounded rolling log file under %LOCALAPPDATA%\top.xlaw.fachuan\logs\.
/// Never logs tokens, message content, or user file paths (privacy contract);
/// every line is redacted and single-line sanitized before it is written.
/// </summary>
public static class AppLogger
{
    private const long MaxBytes = 2 * 1024 * 1024; // 2 MiB per file
    private const int MaxArchives = 3;
    private static readonly object Gate = new();

    public static string AppDataDirectory { get; } = Fachuan.Core.AppPaths.DataDirectory;

    public static string LogDirectory { get; } = Path.Combine(AppDataDirectory, "logs");

    public static string LogFilePath { get; } = Path.Combine(LogDirectory, "shell.log");

    /// <summary>Per-launch id (local time + pid, no PII) to align checkpoints across rotated logs/tools.</summary>
    public static string RunId { get; } = $"{DateTime.Now:yyyyMMdd-HHmmss}-{Environment.ProcessId}";

    // Bounded in-memory trail of recent user actions (category + short redacted message) so a crash
    // log can show what the user was doing. Never stores message content/paths/tokens; redacted on
    // write and on dump.
    private static readonly System.Collections.Concurrent.ConcurrentQueue<string> Breadcrumbs = new();
    private const int MaxBreadcrumbs = 30;

    public static void Breadcrumb(string category, string message)
    {
        try
        {
            Breadcrumbs.Enqueue($"{DateTime.Now:HH:mm:ss.fff} [{LogRedaction.SanitizeToken(category)}] {Redact(message)}");
            while (Breadcrumbs.Count > MaxBreadcrumbs && Breadcrumbs.TryDequeue(out _)) { }
        }
        catch (Exception)
        {
            // Diagnostics must never affect behaviour.
        }
    }

    public static string DumpBreadcrumbs()
    {
        try
        {
            return string.Join("\n", Breadcrumbs.ToArray());
        }
        catch (Exception)
        {
            return "";
        }
    }

    public static void Info(string category, string message) => Write("INF", category, message);

    public static void Warn(string category, string message) => Write("WRN", category, message);

    /// <summary>
    /// Writes a startup checkpoint line ([evt=1001] checkpoint=... elapsed_ms=... run=...) and
    /// emits the same fact to EventSource/Meter/Activity. elapsedMs is monotonic since Main entry.
    /// </summary>
    public static void Checkpoint(string name, double elapsedMs, string? extra = null)
    {
        var text = $"checkpoint={name} elapsed_ms={elapsedMs.ToString("F1", CultureInfo.InvariantCulture)} run={RunId}"
                   + (string.IsNullOrEmpty(extra) ? "" : " " + extra);
        Write("INF", "startup", text, AppEvents.StartupCheckpoint);
        AppDiagnostics.Checkpoint(name, elapsedMs, RunId);
    }

    public static void Error(string category, string message, Exception? ex = null, bool includeStack = false)
    {
        var detail = ex == null
            ? message
            : includeStack
                ? $"{message} | {ex.GetType().FullName} (0x{ex.HResult:X8}) | {ex}"
                : $"{message} | {ex.GetType().Name}: {ex.Message}";
        Write("ERR", category, detail);
    }

    /// <summary>
    /// Sanitizes text before logging. The implementation lives in <see cref="LogRedaction"/>
    /// (Fachuan.Core) so the privacy contract has cross-platform unit tests.
    /// </summary>
    public static string Redact(string? text) => LogRedaction.Redact(text);

    /// <summary>
    /// Run a fire-and-forget async operation safely without risking an unhandled
    /// <c>async void</c> crash. Exceptions are logged and optionally forwarded.
    /// </summary>
    public static void RunSafe(Func<Task> action, string category = "ui", Action<Exception>? onError = null)
    {
        _ = ExecuteAsync(action, category, onError);
    }

    private static async Task ExecuteAsync(Func<Task> action, string category, Action<Exception>? onError)
    {
        try
        {
            await action();
        }
        catch (OperationCanceledException)
        {
            // Normal cancellation
        }
        catch (Exception ex)
        {
            Error(category, "Unhandled async task error", ex, includeStack: true);
            try { onError?.Invoke(ex); } catch (Exception) { }
        }
    }

    private static void Write(string level, string category, string message, int eventId = 0)
    {
        lock (Gate)
        {
            try
            {
                Directory.CreateDirectory(LogDirectory);
                RotateIfNeeded();
                var evt = eventId > 0 ? $" [evt={eventId}]" : "";
                var line = $"[{DateTime.Now:yyyy-MM-dd HH:mm:ss.fff}] [{level}] [{LogRedaction.SanitizeToken(category)}]{evt} {Redact(message)}\n";
                File.AppendAllText(LogFilePath, line);
            }
            catch (Exception)
            {
                // Logging must never crash the app.
            }
        }
    }

    private static void RotateIfNeeded()
    {
        try
        {
            if (!File.Exists(LogFilePath)) return;
            var info = new FileInfo(LogFilePath);
            if (info.Length < MaxBytes) return;

            var oldest = Path.Combine(LogDirectory, $"shell.{MaxArchives}.log");
            if (File.Exists(oldest)) File.Delete(oldest);
            for (var i = MaxArchives - 1; i >= 1; i--)
            {
                var src = Path.Combine(LogDirectory, $"shell.{i}.log");
                var dst = Path.Combine(LogDirectory, $"shell.{i + 1}.log");
                if (File.Exists(src)) File.Move(src, dst, overwrite: true);
            }
            File.Move(LogFilePath, Path.Combine(LogDirectory, "shell.1.log"), overwrite: true);
        }
        catch (Exception)
        {
            // Best-effort rotation.
        }
    }
}

using System.Text.RegularExpressions;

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
    private const int MaxMessageChars = 4096;
    private static readonly object Gate = new();

    private static readonly Regex SecretRx = new(
        @"(?i)(bearer\s+[A-Za-z0-9._\-]+|eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+|(?:access_token|refresh_token|password|token)=[^&\s]+)",
        RegexOptions.Compiled, TimeSpan.FromMilliseconds(100));
    private static readonly Regex EmailRx = new(
        @"[A-Za-z0-9._+\-]+(?:@|%40)[A-Za-z0-9.\-]+\.[A-Za-z]{2,}",
        RegexOptions.Compiled, TimeSpan.FromMilliseconds(100));
    private static readonly Regex WinPathRx = new(
        @"(?i)\b[a-z]:\\[^\s""'<>|]+", RegexOptions.Compiled, TimeSpan.FromMilliseconds(100));
    private static readonly Regex UncRx = new(
        @"\\\\[^\s""'<>|]+", RegexOptions.Compiled, TimeSpan.FromMilliseconds(100));
    private static readonly Regex UserSegmentRx = new(
        @"(?i)(?<=[\\/]users[\\/])[^\\/\s""'<>]+", RegexOptions.Compiled, TimeSpan.FromMilliseconds(100));

    public static string AppDataDirectory { get; } = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
        "top.xlaw.fachuan");

    public static string LogDirectory { get; } = Path.Combine(AppDataDirectory, "logs");

    public static string LogFilePath { get; } = Path.Combine(LogDirectory, "shell.log");

    public static void Info(string category, string message) => Write("INF", category, message);

    public static void Warn(string category, string message) => Write("WRN", category, message);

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
    /// Sanitizes text before logging: strips CR/LF (log injection), masks tokens, e-mails and
    /// Windows paths/user names, then truncates to a bounded length. Fails closed on timeout.
    /// </summary>
    public static string Redact(string? text)
    {
        if (string.IsNullOrEmpty(text)) return "";
        try
        {
            var oneLine = text.Replace("\r", " ").Replace("\n", " ");
            oneLine = SecretRx.Replace(oneLine, "%Secret%");
            oneLine = EmailRx.Replace(oneLine, "%Email%");
            oneLine = WinPathRx.Replace(oneLine, "%Path%");
            oneLine = UncRx.Replace(oneLine, "%Path%");
            oneLine = UserSegmentRx.Replace(oneLine, "%User%");
            return oneLine.Length > MaxMessageChars ? oneLine[..MaxMessageChars] + "…" : oneLine;
        }
        catch (RegexMatchTimeoutException)
        {
            return "[redaction timeout: message dropped]";
        }
        catch (Exception)
        {
            return "[redaction error: message dropped]";
        }
    }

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

    private static void Write(string level, string category, string message)
    {
        lock (Gate)
        {
            try
            {
                Directory.CreateDirectory(LogDirectory);
                RotateIfNeeded();
                var line = $"[{DateTime.Now:yyyy-MM-dd HH:mm:ss.fff}] [{level}] [{category}] {Redact(message)}\n";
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

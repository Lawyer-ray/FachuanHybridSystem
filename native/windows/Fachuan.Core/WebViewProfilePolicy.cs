using System.Security.Cryptography;
using System.Text;

namespace Fachuan.Core;

/// <summary>
/// WebView2 user-data-folder policy for the Web tab. The profile is disposable: one fresh
/// directory per app launch under the OS temp root, so cookies/localStorage written by the web
/// origin never persist across restarts (the native AuthManager re-injects DPAPI-stored tokens
/// into the fresh profile on every start). The legacy persistent UDF under the app data root is
/// deleted on upgrade so old token-bearing cookies/localStorage don't remain on disk.
/// </summary>
public static class WebViewProfilePolicy
{
    public const string LegacyFolderName = "webview2";
    public const string EphemeralFolderName = "fachuan-webview2";
    private const string RunPrefix = "run-";

    public static string LegacyUserDataDirectory(string dataDirectory) =>
        Path.Combine(dataDirectory, LegacyFolderName);

    /// <summary>Temp root namespaced by a hash of the data directory so isolated dev instances coexist.</summary>
    public static string EphemeralRoot(string tempPath, string dataDirectory)
    {
        string fullDataDir;
        try { fullDataDir = Path.GetFullPath(dataDirectory); }
        catch (Exception) { fullDataDir = dataDirectory; }
        var hash = SHA256.HashData(Encoding.UTF8.GetBytes(fullDataDir));
        var tag = Convert.ToHexString(hash.AsSpan(0, 8)).ToLowerInvariant();
        return Path.Combine(tempPath, EphemeralFolderName, tag);
    }

    public static string NewRunDirectory(string ephemeralRoot) =>
        Path.Combine(ephemeralRoot, RunPrefix + Environment.ProcessId + "-" + Guid.NewGuid().ToString("N"));

    public static bool IsRunDirectoryName(string name) =>
        name.StartsWith(RunPrefix, StringComparison.Ordinal);

    /// <summary>
    /// Best-effort removal of previous launches' profile directories under <paramref name="ephemeralRoot"/>
    /// (a crashed process can leave its run directory behind). The current launch's directory (if any)
    /// is always preserved. Never throws.
    /// </summary>
    public static void CleanupStaleRuns(string ephemeralRoot, string? keepDirectory)
    {
        try
        {
            if (!Directory.Exists(ephemeralRoot)) return;
            var keep = string.IsNullOrEmpty(keepDirectory) ? null : Path.GetFullPath(keepDirectory);
            foreach (var dir in Directory.EnumerateDirectories(ephemeralRoot, RunPrefix + "*"))
            {
                if (keep != null && string.Equals(Path.GetFullPath(dir), keep, StringComparison.OrdinalIgnoreCase)) continue;
                RemoveDirectory(dir);
            }
        }
        catch (Exception)
        {
            // Best effort: a leftover temp profile is still subject to the OS temp cleanup.
        }
    }

    /// <summary>
    /// Deletes the legacy persistent WebView2 user-data folder (older builds kept cookies and
    /// localStorage tokens there). Best-effort: files still locked by a running WebView2 process
    /// are skipped; never throws.
    /// </summary>
    public static void PurgeLegacyUserData(string legacyDirectory)
    {
        if (string.IsNullOrEmpty(legacyDirectory)) return;
        RemoveDirectory(legacyDirectory);
    }

    /// <summary>Best-effort recursive delete; never throws. Returns true when the directory is gone.</summary>
    public static bool RemoveDirectory(string directory)
    {
        if (string.IsNullOrEmpty(directory)) return true;
        try
        {
            if (Directory.Exists(directory)) Directory.Delete(directory, recursive: true);
            return !Directory.Exists(directory);
        }
        catch (Exception)
        {
            return false;
        }
    }
}

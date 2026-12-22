namespace Fachuan.Core;

/// <summary>
/// Resolves the per-user data root. FACHUAN_DATA_DIR overrides it so development runs and UI
/// acceptance tests never read or overwrite the real settings.json / drafts.json (pattern from
/// FluentTaskScheduler's AppPaths / Zinc's ZINC_CONFIG).
/// </summary>
public static class AppPaths
{
    public const string DataDirVariable = "FACHUAN_DATA_DIR";
    public const string DefaultFolderName = "top.xlaw.fachuan";

    public static string DataDirectory { get; } = ResolveDataDirectory();

    /// <summary>True when FACHUAN_DATA_DIR is set (isolated dev/test instance).</summary>
    public static bool IsIsolated =>
        !string.IsNullOrWhiteSpace(Environment.GetEnvironmentVariable(DataDirVariable));

    private static string ResolveDataDirectory()
    {
        var over = Environment.GetEnvironmentVariable(DataDirVariable);
        if (!string.IsNullOrWhiteSpace(over))
        {
            var trimmed = over.Trim();
            try
            {
                return Path.GetFullPath(trimmed);
            }
            catch (Exception)
            {
                return trimmed;
            }
        }
        return DefaultDataDirectory(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), Path.GetTempPath());
    }

    /// <summary>Pure resolution used by tests: override, else localAppData/top.xlaw.fachuan, else temp fallback.</summary>
    public static string DefaultDataDirectory(string? localAppData, string tempPath)
    {
        var root = string.IsNullOrEmpty(localAppData) ? Path.Combine(tempPath, "fachuan-data") : localAppData;
        return Path.Combine(root!, DefaultFolderName);
    }
}

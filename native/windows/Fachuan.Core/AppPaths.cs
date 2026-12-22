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
        Environment.GetEnvironmentVariable(DataDirVariable) is { Length: > 0 };

    private static string ResolveDataDirectory()
    {
        var over = Environment.GetEnvironmentVariable(DataDirVariable);
        if (!string.IsNullOrWhiteSpace(over)) return over.Trim();
        var root = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        if (string.IsNullOrEmpty(root))
        {
            root = Path.Combine(Path.GetTempPath(), "fachuan-data");
        }
        return Path.Combine(root, DefaultFolderName);
    }
}

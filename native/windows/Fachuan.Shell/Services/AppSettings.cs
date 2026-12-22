using System.Text.Json;

namespace Fachuan.Shell.Services;

public sealed class WindowPlacementState
{
    public int X { get; set; }
    public int Y { get; set; }
    public int Width { get; set; }
    public int Height { get; set; }
    public bool Maximized { get; set; }
    /// <summary>Monitor DPI (96 = 100%) when the restored geometry was captured; 0 for legacy entries.</summary>
    public int Dpi { get; set; }
}

/// <summary>
/// Centralized persisted shell settings stored atomically in
/// %LOCALAPPDATA%\top.xlaw.fachuan\settings.json (with migration from legacy
/// appearance.txt and window.json).
/// </summary>
public sealed class AppSettings
{
    private static readonly JsonSerializerOptions JsonOpts = new()
    {
        WriteIndented = true,
        PropertyNameCaseInsensitive = true,
    };

    private static string SettingsPath => Path.Combine(AppLogger.AppDataDirectory, "settings.json");
    private static string LegacyAppearancePath => Path.Combine(AppLogger.AppDataDirectory, "appearance.txt");
    private static string LegacyPlacementPath => Path.Combine(AppLogger.AppDataDirectory, "window.json");

    public const int DefaultAppearance = 0;
    public const bool DefaultNotificationsEnabled = true;
    public const bool DefaultCloseToTray = true;

    /// <summary>0 = System, 1 = Light, 2 = Dark.</summary>
    public int Appearance { get; set; } = DefaultAppearance;
    public bool NotificationsEnabled { get; set; } = DefaultNotificationsEnabled;
    /// <summary>Hide the window to the tray on close instead of exiting (default on).</summary>
    public bool CloseToTray { get; set; } = DefaultCloseToTray;
    public string? LastServerUrl { get; set; }
    /// <summary>Last selected backend/model/thinking (names only, never secrets).</summary>
    public string? LastBackend { get; set; }
    public string? LastModel { get; set; }
    public string? LastThinking { get; set; }
    /// <summary>Last opened session id; missing/archived sessions fall back to the newest.</summary>
    public string? LastSessionId { get; set; }
    public bool SidebarCollapsed { get; set; }
    /// <summary>Last visible tab ("bot" or "web"); null = default Bot.</summary>
    public string? ActiveTab { get; set; }
    public WindowPlacementState? WindowPlacement { get; set; }

    private static void BackupCorruptSettings(string reason)
    {
        // Keep the broken file for diagnostics instead of silently overwriting it on next Save.
        try
        {
            var backup = SettingsPath + ".corrupt-" + DateTime.Now.ToString("yyyyMMdd-HHmmss");
            File.Move(SettingsPath, backup, overwrite: true);
            AppLogger.Warn("settings", $"Backed up corrupt settings ({reason}) to {Path.GetFileName(backup)}");
        }
        catch (Exception)
        {
            // Best-effort backup.
        }
    }

    /// <summary>Loads settings on a worker thread so the caller can overlap the disk read with XAML parsing.</summary>
    public static Task<AppSettings> LoadAsync() => Task.Run(Load);

    public static AppSettings Load()
    {
        try
        {
            if (File.Exists(SettingsPath))
            {
                var loaded = JsonSerializer.Deserialize<AppSettings>(File.ReadAllText(SettingsPath), JsonOpts);
                if (loaded != null)
                {
                    loaded.Appearance = Math.Clamp(loaded.Appearance, 0, 2);
                    return loaded;
                }
                // JSON literal `null`: keep the file for diagnostics too (next Save would overwrite it).
                BackupCorruptSettings("null payload");
            }
        }
        catch (JsonException ex)
        {
            AppLogger.Warn("settings", $"Failed to parse settings.json: {ex.GetType().Name}");
            BackupCorruptSettings("parse error");
        }
        catch (Exception ex)
        {
            // Transient IO (antivirus/backup holding the file) must never move a good file away.
            AppLogger.Warn("settings", $"Failed to read settings.json: {ex.GetType().Name}");
        }

        // Migrate legacy files if present.
        var migrated = new AppSettings();
        try
        {
            if (File.Exists(LegacyAppearancePath) && int.TryParse(File.ReadAllText(LegacyAppearancePath).Trim(), out var idx))
            {
                migrated.Appearance = Math.Clamp(idx, 0, 2);
            }
            if (File.Exists(LegacyPlacementPath))
            {
                migrated.WindowPlacement = JsonSerializer.Deserialize<WindowPlacementState>(
                    File.ReadAllText(LegacyPlacementPath), JsonOpts);
            }
        }
        catch (Exception)
        {
            // Legacy migration is best-effort.
        }
        return migrated;
    }

    /// <summary>
    /// Restores user preference defaults. Deliberately leaves LastServerUrl, SidebarCollapsed,
    /// ActiveTab and WindowPlacement untouched so "reset" never changes the server address or
    /// moves the window.
    /// </summary>
    public void ResetUserPreferences()
    {
        Appearance = DefaultAppearance;
        NotificationsEnabled = DefaultNotificationsEnabled;
        CloseToTray = DefaultCloseToTray;
    }

    public void Save()
    {
        try
        {
            Directory.CreateDirectory(AppLogger.AppDataDirectory);
            var tmp = SettingsPath + ".tmp";
            File.WriteAllText(tmp, JsonSerializer.Serialize(this, JsonOpts));
            File.Move(tmp, SettingsPath, overwrite: true);
        }
        catch (Exception ex)
        {
            AppLogger.Warn("settings", $"Failed to save settings.json: {ex.GetType().Name}");
        }
    }
}

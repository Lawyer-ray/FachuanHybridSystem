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

    private static AppSettings? TryReadSettingsAfterRetry()
    {
        try
        {
            Thread.Sleep(50);
            if (!File.Exists(SettingsPath)) return null;
            return JsonSerializer.Deserialize<AppSettings>(File.ReadAllText(SettingsPath), JsonOpts);
        }
        catch (Exception)
        {
            return null;
        }
    }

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

    /// <summary>
    /// Clamps hand-edited/corrupt numeric or string fields to sane ranges. Called after Load and
    /// before Save so bad settings.json values never reach window placement / URL / tab logic.
    /// </summary>
    public void Normalize()
    {
        Appearance = Math.Clamp(Appearance, 0, 2);
        if (ActiveTab is not ("bot" or "web")) ActiveTab = null;
        if (LastBackend is { Length: > 128 }) LastBackend = null;
        if (LastModel is { Length: > 256 }) LastModel = null;
        if (LastThinking is { Length: > 128 }) LastThinking = null;
        if (LastSessionId is { Length: > 128 }) LastSessionId = null;
        if (LastServerUrl is { Length: > 2048 }) LastServerUrl = null;
        if (WindowPlacement is { } p)
        {
            p.Width = Math.Clamp(p.Width, 0, 16384);
            p.Height = Math.Clamp(p.Height, 0, 16384);
            p.X = Math.Clamp(p.X, -32768, 32768);
            p.Y = Math.Clamp(p.Y, -32768, 32768);
            p.Dpi = Math.Clamp(p.Dpi, 0, 960);
        }
    }

    /// <summary>Loads settings on a worker thread so the caller can overlap the disk read with XAML parsing.</summary>
    public static Task<AppSettings> LoadAsync() => Task.Run(Load);

    public static AppSettings Load()
    {
        var ioLoadFailed = false;
        try
        {
            if (File.Exists(SettingsPath))
            {
                var loaded = JsonSerializer.Deserialize<AppSettings>(File.ReadAllText(SettingsPath), JsonOpts);
                if (loaded != null)
                {
                    loaded.Normalize();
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
            // Transient IO (antivirus/backup holding the file) must never move a good file away:
            // retry once, and if it still fails fall back to defaults while remembering to keep a
            // backup copy of the unreadable file before the next Save overwrites it.
            AppLogger.Warn("settings", $"Failed to read settings.json: {ex.GetType().Name}");
            var retried = TryReadSettingsAfterRetry();
            if (retried != null)
            {
                retried.Normalize();
                return retried;
            }
            ioLoadFailed = true;
        }

        // Migrate legacy files if present.
        var migrated = new AppSettings { _ioLoadFailed = ioLoadFailed };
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

    // True when settings.json could not be read (IO error): keep a copy before the first overwrite.
    private bool _ioLoadFailed;

    public void Save()
    {
        try
        {
            Normalize();
            Directory.CreateDirectory(AppLogger.AppDataDirectory);
            if (_ioLoadFailed)
            {
                _ioLoadFailed = false;
                if (File.Exists(SettingsPath))
                {
                    var keep = SettingsPath + ".io-failed-" + DateTime.Now.ToString("yyyyMMdd-HHmmss");
                    File.Copy(SettingsPath, keep, overwrite: true);
                    AppLogger.Warn("settings", $"Preserved unreadable settings as {Path.GetFileName(keep)}");
                }
            }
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

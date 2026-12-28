using System.Text.Json;
using Fachuan.Core;

namespace Fachuan.Shell.Services;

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

    /// <summary>Current settings schema version. Missing/0 = pre-versioning file (migrated in Load).</summary>
    public const int CurrentSchemaVersion = SettingsSchema.CurrentVersion;

    /// <summary>Kept without an initializer so a missing field deserializes as 0 (upgrade), never as current.</summary>
    public int SchemaVersion { get; set; }

    internal sealed record SettingsLoadNotice(string Kind, int FutureVersion, string? BackupFileName);

    /// <summary>Set when Load had to back up a corrupt/future settings file; null otherwise (not serialized).</summary>
    internal SettingsLoadNotice? LoadNotice { get; private set; }

    public const int DefaultAppearance = 0;
    public const bool DefaultNotificationsEnabled = true;
    public const bool DefaultCloseToTray = true;
    public const bool DefaultCaptureProtectionEnabled = false;
    public const bool DefaultClipboardGuardEnabled = true;
    public const bool DefaultGlobalHotKeyEnabled = false;
    public const bool DefaultPrivacyShieldOnLock = true;

    /// <summary>0 = System, 1 = Light, 2 = Dark.</summary>
    public int Appearance { get; set; } = DefaultAppearance;
    public bool NotificationsEnabled { get; set; } = DefaultNotificationsEnabled;
    /// <summary>Hide the window to the tray on close instead of exiting (default on).</summary>
    public bool CloseToTray { get; set; } = DefaultCloseToTray;
    /// <summary>屏幕共享隐身（<c>SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)</c>）；默认关闭。</summary>
    public bool CaptureProtectionEnabled { get; set; } = DefaultCaptureProtectionEnabled;
    /// <summary>剪贴板保护：不写入历史、高敏内容自动清空；默认开启。</summary>
    public bool ClipboardGuardEnabled { get; set; } = DefaultClipboardGuardEnabled;
    /// <summary>全局速问热键（Ctrl+Alt+Space）；默认关闭，需用户显式开启。</summary>
    public bool GlobalHotKeyEnabled { get; set; } = DefaultGlobalHotKeyEnabled;
    /// <summary>Windows 锁屏时退出屏幕共享隐身（护盾不残留到锁屏/登录界面）；默认开启。</summary>
    public bool PrivacyShieldOnLock { get; set; } = DefaultPrivacyShieldOnLock;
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

    private static string? BackupSettingsFile(string reason, string tag)
    {
        // Keep the broken/foreign file for diagnostics instead of silently overwriting it on next Save.
        try
        {
            var backup = SettingsPath + "." + tag + "-" + DateTime.Now.ToString("yyyyMMdd-HHmmss-fff");
            File.Move(SettingsPath, backup, overwrite: true);
            AppLogger.Warn("settings", $"Backed up settings ({reason}) to {Path.GetFileName(backup)}");
            return Path.GetFileName(backup);
        }
        catch (Exception)
        {
            // Best-effort backup; caller keeps the unreadable-file marker so Save copies before overwrite.
            return null;
        }
    }

    /// <summary>
    /// Validates a deserialized settings object: backs up files from a newer schema and falls back
    /// to defaults (conservative), upgrades pre-versioning files, and clamps fields.
    /// </summary>
    private static AppSettings? AdoptLoaded(AppSettings? loaded, ref SettingsLoadNotice? notice)
    {
        if (loaded == null) return null;
        if (SettingsSchema.Classify(loaded.SchemaVersion) == SettingsSchema.Verdict.Future)
        {
            var backup = BackupSettingsFile($"future schema v{loaded.SchemaVersion}", $"future-v{loaded.SchemaVersion}");
            notice = new SettingsLoadNotice("future", loaded.SchemaVersion, backup);
            return null; // do not interpret future fields; run with defaults
        }
        if (loaded.SchemaVersion < 0) loaded.SchemaVersion = CurrentSchemaVersion;
        loaded.Normalize();
        return loaded;
    }

    /// <summary>
    /// Clamps hand-edited/corrupt numeric or string fields to sane ranges. Called after Load and
    /// before Save so bad settings.json values never reach window placement / URL / tab logic.
    /// </summary>
    public void Normalize()
    {
        // Version handling happens in AdoptLoaded (load) and Save (stamp): Normalize only clamps.
        // The four privacy flags are booleans: a settings.json without them (older file) keeps the
        // defaults from the property initializers, so there is nothing to clamp here.
        Appearance = Math.Clamp(Appearance, 0, 2);
        if (ActiveTab is not ("bot" or "web")) ActiveTab = null;
        if (LastBackend is { Length: > 128 }) LastBackend = null;
        if (LastModel is { Length: > 256 }) LastModel = null;
        if (LastThinking is { Length: > 128 }) LastThinking = null;
        if (LastSessionId is { Length: > 128 }) LastSessionId = null;
        // Persisted server addresses follow the same deployment policy as the login form and
        // startup env overrides (https or loopback http, no userinfo/query/fragment).
        if (LastServerUrl is { Length: > 2048 } || (!string.IsNullOrEmpty(LastServerUrl) && !DeploymentUrl.IsValid(LastServerUrl)))
        {
            LastServerUrl = null;
        }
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
        SettingsLoadNotice? notice = null;
        try
        {
            if (File.Exists(SettingsPath))
            {
                var loaded = JsonSerializer.Deserialize<AppSettings>(File.ReadAllText(SettingsPath), JsonOpts);
                var adopted = AdoptLoaded(loaded, ref notice);
                if (adopted != null)
                {
                    return adopted;
                }
                if (loaded != null)
                {
                    // Future-schema file was backed up by AdoptLoaded; fall back to defaults.
                    ioLoadFailed = notice?.BackupFileName == null && File.Exists(SettingsPath);
                }
                else
                {
                    // JSON literal `null`: keep the file for diagnostics too (next Save would overwrite it).
                    var bk = BackupSettingsFile("null payload", "corrupt");
                    notice = new SettingsLoadNotice("corrupt", 0, bk);
                    if (bk == null && File.Exists(SettingsPath)) ioLoadFailed = true;
                }
            }
        }
        catch (JsonException ex)
        {
            AppLogger.Warn("settings", $"Failed to parse settings.json: {ex.GetType().Name}");
            var bk = BackupSettingsFile("parse error", "corrupt");
            notice = new SettingsLoadNotice("corrupt", 0, bk);
            // If the backup could not be made, remember to copy before the next Save overwrites it.
            if (bk == null && File.Exists(SettingsPath)) ioLoadFailed = true;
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
                retried = AdoptLoaded(retried, ref notice);
                if (retried != null) return retried;
            }
            ioLoadFailed = true;
        }

        // Migrate legacy files if present.
        var migrated = new AppSettings { _ioLoadFailed = ioLoadFailed, LoadNotice = notice };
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
        migrated.Normalize();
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
        CaptureProtectionEnabled = DefaultCaptureProtectionEnabled;
        ClipboardGuardEnabled = DefaultClipboardGuardEnabled;
        GlobalHotKeyEnabled = DefaultGlobalHotKeyEnabled;
        PrivacyShieldOnLock = DefaultPrivacyShieldOnLock;
    }

    // True when settings.json could not be read (IO error): keep a copy before the first overwrite.
    private bool _ioLoadFailed;

    public void Save()
    {
        try
        {
            Normalize();
            SchemaVersion = CurrentSchemaVersion; // single place that stamps the on-disk version
            Directory.CreateDirectory(AppLogger.AppDataDirectory);
            if (_ioLoadFailed && !File.Exists(SettingsPath))
            {
                _ioLoadFailed = false; // nothing to preserve: the file vanished
            }
            if (_ioLoadFailed)
            {
                var keep = SettingsPath + ".io-failed-" + DateTime.Now.ToString("yyyyMMdd-HHmmss");
                File.Copy(SettingsPath, keep, overwrite: true);
                _ioLoadFailed = false; // only clear after the copy actually succeeded
                AppLogger.Warn("settings", $"Preserved unreadable settings as {Path.GetFileName(keep)}");
            }
            var tmp = SettingsPath + "." + Environment.ProcessId + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                File.WriteAllText(tmp, JsonSerializer.Serialize(this, JsonOpts));
                File.Move(tmp, SettingsPath, overwrite: true);
            }
            catch (Exception)
            {
                try { if (File.Exists(tmp)) File.Delete(tmp); } catch (Exception) { }
                throw;
            }
            // Legacy inputs were folded into settings.json: drop them only after a successful write.
            try { if (File.Exists(LegacyAppearancePath)) File.Delete(LegacyAppearancePath); } catch (Exception) { }
            try { if (File.Exists(LegacyPlacementPath)) File.Delete(LegacyPlacementPath); } catch (Exception) { }
        }
        catch (Exception ex)
        {
            AppLogger.Warn("settings", $"Failed to save settings.json: {ex.GetType().Name}");
        }
    }
}

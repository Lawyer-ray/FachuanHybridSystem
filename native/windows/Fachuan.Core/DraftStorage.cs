using System.Text.Json;

namespace Fachuan.Core;

/// <summary>
/// Persists unsent composer drafts per session (and a fallback key for new sessions)
/// under %LOCALAPPDATA%\top.xlaw.fachuan\drafts.json (or a custom path in tests).
/// Mirrors native/linux/crates/fachuan-core/src/draft_storage.rs.
/// </summary>
public sealed class DraftStorage
{
    public const string NewSessionKey = "__new__";
    private const int MaxEntries = 100;

    private readonly string? _filePath;
    private readonly object _lock = new();
    private Dictionary<string, string> _drafts = new(StringComparer.Ordinal);
    private bool _loaded;

    public DraftStorage(string? filePath = null)
    {
        _filePath = filePath ?? DefaultPath();
    }

    private static string? DefaultPath()
    {
        try
        {
            return Path.Combine(AppPaths.DataDirectory, "drafts.json");
        }
        catch (Exception)
        {
            return null;
        }
    }

    public string Get(string? sessionId)
    {
        var key = KeyFor(sessionId);
        lock (_lock)
        {
            EnsureLoadedLocked();
            return _drafts.TryGetValue(key, out var text) ? text : "";
        }
    }

    public void Set(string? sessionId, string text)
    {
        var key = KeyFor(sessionId);
        lock (_lock)
        {
            EnsureLoadedLocked();
            if (string.IsNullOrWhiteSpace(text))
            {
                if (!_drafts.Remove(key)) return;
            }
            else
            {
                if (_drafts.TryGetValue(key, out var existing) && existing == text) return;
                _drafts[key] = text;
                if (_drafts.Count > MaxEntries)
                {
                    var drop = _drafts.Keys.FirstOrDefault(k => k != key);
                    if (drop != null) _drafts.Remove(drop);
                }
            }
            SaveLocked();
        }
    }

    public void Clear(string? sessionId) => Set(sessionId, "");

    /// <summary>Drops every persisted draft (logout on a shared workstation): file is rewritten
    /// as an empty object so no prior account's unsent text stays on disk or resurfaces later.</summary>
    public void ClearAll()
    {
        lock (_lock)
        {
            // Overwrite without loading: a fresh instance (logout path) has an empty dictionary
            // but the previous account's file is still on disk; SaveLocked must replace it.
            _loaded = true;
            _drafts.Clear();
            SaveLocked();
            DeleteResidueLocked();
        }
    }

    /// <summary>
    /// Best-effort removal of leftovers that may still hold the previous account's text: the
    /// corrupt/read-failure backups (drafts.json.corrupt-*) and orphaned temp files
    /// (drafts.json.&lt;pid&gt;.&lt;guid&gt;.tmp). Only files with this exact prefix are touched.
    /// </summary>
    private void DeleteResidueLocked()
    {
        if (string.IsNullOrEmpty(_filePath)) return;
        try
        {
            var dir = Path.GetDirectoryName(_filePath);
            if (string.IsNullOrEmpty(dir) || !Directory.Exists(dir)) return;
            var name = Path.GetFileName(_filePath);
            foreach (var pattern in new[] { name + ".corrupt-*", name + ".*.tmp" })
            {
                foreach (var file in Directory.EnumerateFiles(dir, pattern))
                {
                    try { File.Delete(file); } catch (Exception) { }
                }
            }
        }
        catch (Exception)
        {
            // Best effort: drafts.json itself is already rewritten as {}.
        }
    }

    private static string KeyFor(string? sessionId) =>
        string.IsNullOrEmpty(sessionId) ? NewSessionKey : sessionId;

    private void EnsureLoadedLocked()
    {
        if (_loaded) return;
        if (string.IsNullOrEmpty(_filePath) || !File.Exists(_filePath))
        {
            _loaded = true;
            return;
        }
        try
        {
            var json = File.ReadAllText(_filePath);
            var parsed = JsonSerializer.Deserialize<Dictionary<string, string>>(json, FachuanJson.Options);
            if (parsed != null)
            {
                _drafts = new Dictionary<string, string>(parsed, StringComparer.Ordinal);
            }
            _loaded = true;
        }
        catch (JsonException)
        {
            // Persistently corrupt JSON: back up the file once and start with an empty dict so later
            // Set() calls don't keep re-reading/throwing or silently destroy it. If the backup
            // itself fails, keep _loaded=false: SaveLocked then retries the backup and refuses to
            // overwrite drafts it never read (same rule as the transient-read-failure path).
            var backedUp = false;
            try
            {
                var backup = _filePath + ".corrupt-" + DateTime.Now.ToString("yyyyMMdd-HHmmss");
                File.Copy(_filePath, backup, overwrite: true);
                backedUp = true;
            }
            catch (Exception)
            {
            }
            _loaded = backedUp;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            // Transient IO failure: keep _loaded=false to retry on the next access (nothing written).
        }
    }

    private void SaveLocked()
    {
        if (string.IsNullOrEmpty(_filePath)) return;
        try
        {
            // Never overwrite an existing file we failed to parse/read: back it up first (once).
            // If the backup itself fails (the same sharing violation / permission problem that
            // blocked the load), skip the write instead of replacing drafts we never read.
            if (!_loaded && File.Exists(_filePath))
            {
                try
                {
                    File.Copy(_filePath, _filePath + ".corrupt-" + DateTime.Now.ToString("yyyyMMdd-HHmmss-fff"), overwrite: true);
                }
                catch (Exception)
                {
                    return;
                }
                _loaded = true;
            }
            var dir = Path.GetDirectoryName(_filePath);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            var tmp = _filePath + "." + Environment.ProcessId + "." + Guid.NewGuid().ToString("N") + ".tmp";
            File.WriteAllText(tmp, JsonSerializer.Serialize(_drafts, FachuanJson.Options));
            File.Move(tmp, _filePath, overwrite: true);
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            // Best-effort persistence.
        }
    }
}

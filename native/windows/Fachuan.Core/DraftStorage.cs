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
            // Persistently corrupt JSON: back up the file once (best-effort) and start with an empty
            // dict so later Set() calls don't keep re-reading/throwing or silently destroy it.
            try
            {
                var backup = _filePath + ".corrupt-" + DateTime.Now.ToString("yyyyMMdd-HHmmss");
                File.Copy(_filePath, backup, overwrite: true);
            }
            catch (Exception)
            {
            }
            _loaded = true;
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
            if (!_loaded && File.Exists(_filePath))
            {
                try
                {
                    File.Copy(_filePath, _filePath + ".corrupt-" + DateTime.Now.ToString("yyyyMMdd-HHmmss-fff"), overwrite: true);
                }
                catch (Exception)
                {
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

using System.Security.Cryptography;
using System.Text.Json;

namespace Fachuan.Core;

/// <summary>
/// Encrypts/decrypts the persisted draft archive. Windows production data is sealed with DPAPI
/// (CurrentUser); non-Windows builds use a passthrough so cross-platform unit tests can exercise
/// the file logic (matching FileCredentialStore's non-Windows degradation).
/// </summary>
internal interface IDraftProtector
{
    byte[] Protect(byte[] plaintext);
    byte[] Unprotect(byte[] payload);
}

internal sealed class DpapiDraftProtector : IDraftProtector
{
    public byte[] Protect(byte[] plaintext)
    {
        if (!OperatingSystem.IsWindows()) throw new PlatformNotSupportedException("DPAPI is Windows-only");
        return ProtectedData.Protect(plaintext, null, DataProtectionScope.CurrentUser);
    }

    public byte[] Unprotect(byte[] payload)
    {
        if (!OperatingSystem.IsWindows()) throw new PlatformNotSupportedException("DPAPI is Windows-only");
        return ProtectedData.Unprotect(payload, null, DataProtectionScope.CurrentUser);
    }
}

internal sealed class PassthroughDraftProtector : IDraftProtector
{
    public byte[] Protect(byte[] plaintext) => plaintext;
    public byte[] Unprotect(byte[] payload) => payload;
}

/// <summary>
/// Persists unsent composer drafts per session (and a fallback key for new sessions)
/// under %LOCALAPPDATA%\top.xlaw.fachuan\drafts.json (or a custom path in tests).
/// Mirrors native/linux/crates/fachuan-core/src/draft_storage.rs.
/// On Windows the archive and every corrupt backup are DPAPI (CurrentUser) encrypted; a legacy
/// plaintext archive from an older build is migrated in place on first load.
/// </summary>
public sealed class DraftStorage
{
    public const string NewSessionKey = "__new__";
    private const int MaxEntries = 100;

    private readonly string? _filePath;
    private readonly IDraftProtector _protector;
    private readonly object _lock = new();
    private Dictionary<string, string> _drafts = new(StringComparer.Ordinal);
    private bool _loaded;

    public DraftStorage(string? filePath = null)
        : this(filePath, DefaultProtector())
    {
    }

    internal DraftStorage(string? filePath, IDraftProtector protector)
    {
        _filePath = filePath ?? DefaultPath();
        _protector = protector;
    }

    private static IDraftProtector DefaultProtector() =>
        OperatingSystem.IsWindows() ? new DpapiDraftProtector() : new PassthroughDraftProtector();

    /// <summary>Test seam: the protector chosen for production data on this OS.</summary>
    internal static IDraftProtector DefaultProtectorForTests() => DefaultProtector();

    /// <summary>Test seam: decrypts an archive written by the default protector (DPAPI on Windows,
    /// passthrough elsewhere) so cross-platform assertions don't assume plaintext on disk.</summary>
    internal static string ReadDecryptedArchive(string filePath) =>
        System.Text.Encoding.UTF8.GetString(DefaultProtector().Unprotect(File.ReadAllBytes(filePath)));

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
    /// as an empty encrypted object so no prior account's unsent text stays on disk or resurfaces later.</summary>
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
            // Best effort: drafts.json itself is already rewritten as an encrypted empty object.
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
            var raw = File.ReadAllBytes(_filePath);
            var json = _protector.Unprotect(raw);
            var parsed = JsonSerializer.Deserialize<Dictionary<string, string>>(json, FachuanJson.Options);
            if (parsed != null)
            {
                _drafts = new Dictionary<string, string>(parsed, StringComparer.Ordinal);
            }
            _loaded = true;
        }
        catch (CryptographicException)
        {
            // DPAPI rejects foreign/legacy bytes. An older build stored drafts.json as plaintext
            // JSON: migrate it in place (rewrite encrypted) so drafts survive without leaving the
            // plaintext copy on disk. Anything else is treated like corrupt JSON (encrypted backup).
            if (!TryMigrateLegacyPlaintextLocked())
            {
                _loaded = BackupCorruptLocked(".corrupt-" + DateTime.Now.ToString("yyyyMMdd-HHmmss"));
            }
        }
        catch (JsonException)
        {
            // Persistently corrupt JSON: back up the file once (encrypted) and start with an empty
            // dict so later Set() calls don't keep re-reading/throwing or silently destroy it. If
            // the backup itself fails, keep _loaded=false: SaveLocked then retries the backup and
            // refuses to overwrite drafts it never read (same rule as the transient-read path).
            _loaded = BackupCorruptLocked(".corrupt-" + DateTime.Now.ToString("yyyyMMdd-HHmmss"));
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            // Transient IO failure: keep _loaded=false to retry on the next access (nothing written).
        }
    }

    /// <summary>
    /// Pre-DPAPI Windows builds wrote drafts.json as plaintext JSON. When Unprotect rejects the
    /// file, try parsing it as a legacy draft map and rewrite it through the protector immediately.
    /// Returns false when the bytes are not a legacy draft map (caller backs them up as corrupt).
    /// </summary>
    private bool TryMigrateLegacyPlaintextLocked()
    {
        if (string.IsNullOrEmpty(_filePath)) return false;
        Dictionary<string, string>? parsed;
        try
        {
            var legacy = File.ReadAllBytes(_filePath);
            parsed = JsonSerializer.Deserialize<Dictionary<string, string>>(legacy, FachuanJson.Options);
        }
        catch (Exception)
        {
            return false;
        }
        if (parsed == null) return false;
        _drafts = new Dictionary<string, string>(parsed, StringComparer.Ordinal);
        _loaded = true;
        if (!TryWriteLocked())
        {
            // Fail closed: never leave the legacy plaintext archive behind if the encrypted
            // rewrite failed (the in-memory copy stays usable and the next flush retries).
            try { File.Delete(_filePath); } catch (Exception) { }
        }
        return true;
    }

    /// <summary>
    /// Writes a backup of the current on-disk file that is never plaintext: bytes that already
    /// decrypt through the protector (validly sealed but corrupt JSON) are copied verbatim; any
    /// other bytes (legacy plaintext, unreadable garbage) are sealed through the protector first.
    /// Returns false when the backup could not be written.
    /// </summary>
    private bool BackupCorruptLocked(string suffix)
    {
        if (string.IsNullOrEmpty(_filePath)) return false;
        try
        {
            var raw = File.ReadAllBytes(_filePath);
            byte[] backupBytes;
            try
            {
                _ = _protector.Unprotect(raw);
                backupBytes = raw; // already ciphertext: keep the recoverable archive as-is
            }
            catch (Exception)
            {
                backupBytes = _protector.Protect(raw); // legacy plaintext/garbage: seal it
            }
            File.WriteAllBytes(_filePath + suffix, backupBytes);
            return true;
        }
        catch (Exception)
        {
            return false;
        }
    }

    /// <summary>Serializes + protects + atomically replaces the archive. Returns false on failure
    /// (callers keep the in-memory dictionary and never write plaintext as a fallback).</summary>
    private bool TryWriteLocked()
    {
        if (string.IsNullOrEmpty(_filePath)) return false;
        try
        {
            var dir = Path.GetDirectoryName(_filePath);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            var payload = _protector.Protect(JsonSerializer.SerializeToUtf8Bytes(_drafts, FachuanJson.Options));
            var tmp = _filePath + "." + Environment.ProcessId + "." + Guid.NewGuid().ToString("N") + ".tmp";
            File.WriteAllBytes(tmp, payload);
            File.Move(tmp, _filePath, overwrite: true);
            return true;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or CryptographicException or NotSupportedException)
        {
            return false;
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
                if (!BackupCorruptLocked(".corrupt-" + DateTime.Now.ToString("yyyyMMdd-HHmmss-fff"))) return;
                _loaded = true;
            }
            TryWriteLocked();
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            // Best-effort persistence.
        }
    }
}

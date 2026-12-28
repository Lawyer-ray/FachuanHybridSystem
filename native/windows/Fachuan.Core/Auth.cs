using System.Net.Http.Headers;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace Fachuan.Core;

/// <summary>
/// What <see cref="ApiClient"/> needs from the auth layer.
/// </summary>
public interface ITokenStore
{
    Task<string?> AccessTokenAsync(CancellationToken ct = default);
    Task<TokenPair> RefreshTokensAsync(CancellationToken ct = default);
}

/// <summary>
/// Persistent credential storage. Production: DPAPI-encrypted file; tests: memory.
/// Save implementations must update any in-memory copy before writing to disk: the app treats
/// Save as best-effort so a failed write never blocks login/refresh.
/// </summary>
public interface ICredentialStore
{
    TokenPair? Load();
    void Save(TokenPair tokens);
    void Clear();
}

/// <summary>
/// DPAPI-protected file store (Windows) with an in-process memory cache.
/// Non-Windows or when protection fails, degrades to memory only.
/// </summary>
public sealed class FileCredentialStore : ICredentialStore
{
    public const string ProductionBaseUrl = "https://app.xlaw.top/api/v1";

    private readonly string _account;
    private readonly string? _filePath;
    private readonly object _lock = new();
    private TokenPair? _memory;

    public FileCredentialStore(string baseUrl, string? rootDir = null)
    {
        _account = AccountFor(baseUrl);
        try
        {
            var root = rootDir ?? CredentialDirectory(AppPaths.DataDirectory);
            if (OperatingSystem.IsWindows() && !string.IsNullOrEmpty(root))
            {
                Directory.CreateDirectory(root);
                _filePath = Path.Combine(root, FileNameFor(_account));
            }
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            _filePath = null;
        }
    }

    // Test seam: production only sets _filePath on Windows; cross-platform tests need a real file.
    internal static FileCredentialStore ForPath(string account, string filePath) => new(account, filePath, true);

    private FileCredentialStore(string account, string filePath, bool _)
    {
        _account = account;
        _filePath = filePath;
    }

    public string Account => _account;

    /// <summary>Default credentials root for a given data directory (AppPaths.DataDirectory).</summary>
    public static string CredentialDirectory(string dataDirectory) => Path.Combine(dataDirectory, "credentials");

    public static string AccountFor(string baseUrl) =>
        baseUrl == ProductionBaseUrl ? "tokens" : $"tokens:{baseUrl}";

    private static string FileNameFor(string account)
    {
        // Base URLs contain ':' and '/', not valid on Windows file names.
        var bytes = Encoding.UTF8.GetBytes(account);
        var hash = SHA256.HashData(bytes);
        return "tokens-" + Convert.ToHexString(hash).ToLowerInvariant() + ".bin";
    }

    private bool _diskClearFailed;

    public TokenPair? Load()
    {
        lock (_lock)
        {
            if (_memory != null) return Clone(_memory);
            // A failed Clear() must not be undone by reading the leftover file back this session.
            if (_diskClearFailed) return null;
            if (_filePath == null) return null;
            // ...or by a later process: a persisted clear-failed sentinel suppresses the leftover
            // file across restarts until a new Save() replaces it.
            if (CredentialClearGuard.ShouldDiscard(_filePath))
            {
                _diskClearFailed = true;
                return null;
            }
            if (!File.Exists(_filePath)) return null;
            try
            {
                var raw = File.ReadAllBytes(_filePath);
                var json = OperatingSystem.IsWindows()
                    ? ProtectedData.Unprotect(raw, null, DataProtectionScope.CurrentUser)
                    : raw;
                var pair = JsonSerializer.Deserialize<TokenPair>(json, FachuanJson.Options);
                if (pair == null) return null;
                _memory = pair;
                return Clone(pair);
            }
            catch (Exception e) when (e is IOException or CryptographicException or JsonException or UnauthorizedAccessException)
            {
                return null;
            }
        }
    }

    public void Save(TokenPair tokens)
    {
        lock (_lock)
        {
            _memory = Clone(tokens);
            _diskClearFailed = false;
            if (_filePath == null) return;
            try
            {
                var json = JsonSerializer.SerializeToUtf8Bytes(tokens, FachuanJson.Options);
                var data = OperatingSystem.IsWindows()
                    ? ProtectedData.Protect(json, null, DataProtectionScope.CurrentUser)
                    : json;
                var tmp = _filePath + "." + Environment.ProcessId + "." + Guid.NewGuid().ToString("N") + ".tmp";
                File.WriteAllBytes(tmp, data);
                File.Move(tmp, _filePath, overwrite: true);
                CredentialClearGuard.ClearOnSave(_filePath);
            }
            catch (Exception e) when (e is IOException or CryptographicException or UnauthorizedAccessException)
            {
                // Keep the in-memory copy; persistence failure must not break the app.
            }
        }
    }

    public void Clear()
    {
        lock (_lock)
        {
            _memory = null;
            if (_filePath == null) return;
            try
            {
                // No File.Exists gate: it swallows UnauthorizedAccessException and returns false on
                // an ACL-denied path, which would make Clear() look successful and skip the
                // sentinel while the credential file is still on disk. Delete unconditionally and
                // treat a still-present file as a failure.
                File.Delete(_filePath);
                if (File.Exists(_filePath))
                {
                    throw new IOException("credential file still present after delete");
                }
                _diskClearFailed = false;
            }
            catch (DirectoryNotFoundException)
            {
                // The credentials directory was already removed (or replaced by a file): the
                // credential file cannot exist, so the clear succeeded — do not report Storage
                // or leave a sentinel behind.
                _diskClearFailed = false;
            }
            catch (Exception e)
            {
                // Security-critical: a leftover credential file would silently restore the session
                // on the next launch. Surface the failure so LogoutAsync reports Storage and the
                // Shell can warn the user; block Load() from reading it back this session, and
                // persist a sentinel so a later process also ignores it until the next Save().
                _diskClearFailed = true;
                CredentialClearGuard.WriteSentinel(_filePath);
                throw new IOException("credential file delete failed", e);
            }
        }
    }

    private static TokenPair Clone(TokenPair pair) => new() { Access = pair.Access, Refresh = pair.Refresh };
}

/// <summary>
/// Cross-process guard for a failed credential-file delete. Clear() records the leftover file's
/// SHA-256 (or "*" when unreadable) in a sibling ".clear-failed" sentinel; Load() in any later
/// process discards the leftover (deletes file + sentinel, returns null) instead of silently
/// restoring the logged-out session. A successful Save() writes a different file and removes the
/// sentinel, so a new login is never suppressed by a stale marker.
/// </summary>
internal static class CredentialClearGuard
{
    public const string Suffix = ".clear-failed";
    public const string UnknownFingerprint = "*";
    public const string MissingFingerprint = "missing";

    public static string SentinelPath(string filePath) => filePath + Suffix;

    public static void WriteSentinel(string filePath)
    {
        try
        {
            string fingerprint;
            try
            {
                fingerprint = File.Exists(filePath)
                    ? Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(filePath)))
                    : MissingFingerprint;
            }
            catch (Exception)
            {
                fingerprint = UnknownFingerprint;
            }
            File.WriteAllText(SentinelPath(filePath), fingerprint);
        }
        catch (Exception)
        {
            // Best effort: the Shell warning remains the fallback when even the sentinel cannot
            // be written (e.g. the whole directory is read-only).
        }
    }

    /// <summary>
    /// True when the credential file must be ignored (leftover from a failed Clear()). Deletes a
    /// stale sentinel when the file changed (a newer Save() happened); fails closed on any error.
    /// </summary>
    public static bool ShouldDiscard(string filePath)
    {
        var sentinel = SentinelPath(filePath);
        try
        {
            if (!File.Exists(sentinel)) return false;
            var recorded = File.ReadAllText(sentinel).Trim();
            var fileExists = File.Exists(filePath);
            bool discard;
            if (recorded == MissingFingerprint || recorded.Length == 0)
            {
                // Interrupted sentinel write (or file reappeared after a failed clear): fail closed
                // whenever a credential file is present.
                discard = fileExists;
            }
            else if (recorded == UnknownFingerprint)
            {
                // Fingerprint unreadable at clear time: a file written after the sentinel is a
                // newer Save(); one at/before the sentinel is the leftover.
                discard = fileExists && File.GetLastWriteTimeUtc(filePath) <= File.GetLastWriteTimeUtc(sentinel);
            }
            else if (!fileExists)
            {
                discard = false;
            }
            else
            {
                try
                {
                    var current = Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(filePath)));
                    if (string.Equals(recorded, current, StringComparison.OrdinalIgnoreCase))
                    {
                        discard = true;
                    }
                    else if (IsHexFingerprint(recorded))
                    {
                        // A well-formed hash that no longer matches: a Save() wrote a new credential
                        // and could not remove the sentinel. Let the new credential through.
                        discard = false;
                    }
                    else
                    {
                        // Truncated / garbage sentinel (partial write, full disk): fail closed, the
                        // same as an unreadable sentinel, so a leftover can never auto-restore.
                        discard = true;
                    }
                }
                catch (Exception)
                {
                    discard = true; // leftover unreadable: fail closed, never auto-restore
                }
            }
            // Delete the credential FIRST: if it is still locked (the usual reason Clear failed),
            // the sentinel must stay so the next process tries again. Deleting the sentinel first
            // would leave "no sentinel + leftover file" and the next Load would silently restore it.
            if (discard && !TryDelete(filePath)) return true; // keep the sentinel for the next Load
            TryDelete(sentinel);
            return discard;
        }
        catch (Exception)
        {
            return true; // unreadable sentinel: fail closed
        }
    }

    private static bool IsHexFingerprint(string value)
    {
        if (value.Length != 64) return false;
        foreach (var ch in value)
        {
            if (!Uri.IsHexDigit(ch)) return false;
        }
        return true;
    }

    public static void ClearOnSave(string filePath) => TryDelete(SentinelPath(filePath));

    /// <summary>Best-effort delete; returns false when the file still exists afterwards (e.g. a
    /// Windows sharing violation), which tells ShouldDiscard to keep the sentinel in place.</summary>
    private static bool TryDelete(string path)
    {
        try
        {
            if (!File.Exists(path)) return true;
            File.Delete(path);
            return !File.Exists(path);
        }
        catch (Exception)
        {
            return false;
        }
    }
}

/// <summary>Auth generation snapshot used to fence out-of-band token candidates.</summary>
public readonly record struct TokenGeneration(long Epoch, long WriteGeneration);

/// <summary>
/// The single token source and single flight refresh authority.
/// </summary>
public sealed class AuthManager : ITokenStore, IDisposable
{
    private readonly string _baseUrl;
    private readonly ICredentialStore _store;
    private readonly HttpClient _http;
    private readonly bool _ownsHttp;
    private readonly SemaphoreSlim _refreshGate = new(1, 1);
    private readonly object _stateLock = new();

    private long _epoch;
    private long _refreshAttempt;
    // Incremented under _stateLock on every token-store write (login/save/refresh/logout).
    // Fences out-of-band candidates (Web tokenUpdate) captured before a newer write landed.
    private long _writeGeneration;
    private FachuanException? _lastRefreshError;

    public event Action<TokenPair?>? TokenChanged;

    public AuthManager(string baseUrl, ICredentialStore? store = null, HttpClient? http = null)
    {
        _baseUrl = baseUrl.TrimEnd('/');
        _store = store ?? new FileCredentialStore(_baseUrl);
        _ownsHttp = http == null;
        _http = http ?? FachuanHttp.CreateClient(TimeSpan.FromSeconds(60));
    }

    public void Dispose()
    {
        if (_ownsHttp) _http.Dispose();
        // SemaphoreSlim holds no unmanaged resource unless AvailableWaitHandle was used, and
        // disposing it turns an in-flight refresh's Release() into ObjectDisposedException.
    }

    public string BaseUrl => _baseUrl;

    public ITokenStore TokenStore => this;

    // MARK: - Session lifecycle

    public async Task<LawyerUser> LoginAsync(string username, string password, CancellationToken ct = default)
    {
        using var body = new HttpRequestMessage(HttpMethod.Post, _baseUrl + "/token/pair")
        {
            Content = JsonContent(new { username, password }),
        };
        using var resp = await SendAsync(body, ct);
        if (resp.StatusCode == System.Net.HttpStatusCode.Unauthorized)
        {
            throw FachuanException.Unauthorized();
        }
        if (!resp.IsSuccessStatusCode)
        {
            throw FachuanException.Http((int)resp.StatusCode);
        }
        var pair = await ReadJsonAsync<TokenPair>(resp, ct) ?? throw FachuanException.InvalidResponse("token/pair 响应为空");
        if (string.IsNullOrEmpty(pair.Access))
        {
            throw FachuanException.InvalidResponse("token/pair 缺少 access");
        }
        pair.Refresh ??= "";
        SaveAndNotify(pair);

        LawyerUser? user = null;
        try
        {
            user = await FetchMeAsync(ct);
        }
        catch (FachuanException)
        {
            // Profile lookup failure does not block login.
        }
        return user ?? new LawyerUser { Username = username };
    }

    public async Task<LawyerUser?> RestoreSessionAsync(CancellationToken ct = default)
    {
        var tokens = _store.Load();
        if (tokens == null) return null;
        if (string.IsNullOrEmpty(tokens.Access) && string.IsNullOrEmpty(tokens.Refresh)) return null;
        if (string.IsNullOrEmpty(tokens.Access) || IsTokenExpired(tokens.Access))
        {
            try
            {
                tokens = await RefreshTokensAsync(ct);
            }
            catch (FachuanException)
            {
                return null;
            }
        }
        try
        {
            return await FetchMeAsync(ct);
        }
        catch (FachuanException e) when (e.Kind == ErrorKind.Unauthorized)
        {
            try
            {
                await RefreshTokensAsync(ct);
                return await FetchMeAsync(ct);
            }
            catch (FachuanException)
            {
                return null;
            }
        }
        catch (FachuanException)
        {
            return null;
        }
    }

    public Task LogoutAsync()
    {
        // Commit epoch bump + store clear + notification atomically with respect to a concurrent
        // refresh/login commit, so a late refresh Save can never resurrect tokens after logout
        // (and subscribers never see pair-after-null out of order). Handlers must not call back
        // into AuthManager synchronously (they enqueue to the UI thread).
        FachuanException? clearError;
        lock (_stateLock)
        {
            _epoch = unchecked(_epoch + 1);
            _writeGeneration = unchecked(_writeGeneration + 1);
            _lastRefreshError = null; // stale errors from the previous session must not leak into waiters
            clearError = TryStore(_store.Clear);
            Notify(null);
        }
        if (clearError != null)
        {
            // Return a faulted task (not a synchronous throw) so callers that capture the Task
            // before awaiting still observe it through await/Task.WhenAll.
            return Task.FromException(clearError);
        }
        return Task.CompletedTask;
    }

    public Task SaveTokensAsync(TokenPair tokens)
    {
        SaveAndNotify(tokens);
        return Task.CompletedTask;
    }

    /// <summary>
    /// Generation-checked save for token candidates captured externally and verified
    /// asynchronously (e.g. the Web bridge <c>tokenUpdate</c> after <c>GET /organization/me</c>).
    /// Call <see cref="CaptureTokenGeneration"/> BEFORE starting the async verification; the
    /// candidate is dropped when any token write (logout/login, a completed refresh, another
    /// tokenUpdate) happened in between, so a late older candidate can never overwrite a fresher
    /// pair that already landed. Returns true only when the stored pair changed and
    /// <see cref="TokenChanged"/> was raised; replaying the identical candidate is a no-op
    /// (false, no event).
    /// </summary>
    public bool SaveTokensIfNewer(TokenPair candidate, TokenGeneration observed)
    {
        lock (_stateLock)
        {
            if (_epoch != observed.Epoch || _writeGeneration != observed.WriteGeneration) return false;
            var current = _store.Load();
            if (current != null
                && string.Equals(current.Access, candidate.Access, StringComparison.Ordinal)
                && string.Equals(current.Refresh, candidate.Refresh, StringComparison.Ordinal))
            {
                return false;
            }
            _writeGeneration = unchecked(_writeGeneration + 1);
            _lastRefreshError = null;
            _ = TryStore(() => _store.Save(candidate));
            Notify(candidate);
            return true;
        }
    }

    /// <summary>
    /// Snapshot of the auth write generation to pair with an out-of-band candidate; pass the
    /// result to <see cref="SaveTokensIfNewer"/>. Taken under the same lock as every token write.
    /// </summary>
    public TokenGeneration CaptureTokenGeneration()
    {
        lock (_stateLock) return new TokenGeneration(_epoch, _writeGeneration);
    }

    /// <summary>
    /// Verifies a candidate token pair from the Web bridge without persisting it or touching the
    /// current session: GET /organization/me with the candidate access token. Returns null when
    /// the server rejects the token (401), throws on network/HTTP failures so the caller can keep
    /// the existing account intact. Deliberately does not refresh the candidate: rotating its
    /// refresh token would invalidate the pair the web page is currently holding.
    /// </summary>
    public async Task<LawyerUser?> VerifyTokensAsync(TokenPair candidate, CancellationToken ct = default)
    {
        if (string.IsNullOrEmpty(candidate.Access)) return null;
        try
        {
            return await FetchMeWithAccessAsync(candidate.Access, ct);
        }
        catch (FachuanException e) when (e.Kind == ErrorKind.Unauthorized)
        {
            return null;
        }
    }

    public Task<TokenPair?> CurrentTokensAsync() => Task.FromResult(_store.Load());

    /// <summary>The stored refresh token, if any, without touching the network.</summary>
    public string? RefreshToken()
    {
        var pair = _store.Load();
        return string.IsNullOrEmpty(pair?.Refresh) ? null : pair!.Refresh;
    }

    public async Task<string?> AccessTokenAsync(CancellationToken ct = default)
    {
        var tokens = _store.Load();
        if (tokens == null) return null;
        if (IsTokenExpired(tokens.Access))
        {
            try
            {
                var refreshed = await RefreshTokensAsync(ct);
                return refreshed.Access;
            }
            catch (FachuanException)
            {
                return null;
            }
        }
        return tokens.Access;
    }

    // MARK: - Single-flight refresh

    public async Task<TokenPair> RefreshTokensAsync(CancellationToken ct = default)
    {
        var joinEpoch = Epoch();
        var joinAttempt = RefreshAttempt();
        var observed = _store.Load() ?? throw FachuanException.Unauthorized();
        if (string.IsNullOrEmpty(observed.Refresh)) throw FachuanException.Unauthorized();

        await _refreshGate.WaitAsync(ct);
        try
        {
            // Snapshot epoch ONCE and use it for both the pre-check and the commit: reading it
            // again after Load() let a logout that happened in between slip past the commit check.
            var startEpoch = Epoch();
            if (startEpoch != joinEpoch)
            {
                // A logout or login happened while we waited. If the waiting refresh itself failed
                // with a stored error (e.g. 401), surface that instead of a misleading "cancelled".
                var prior = LastRefreshError();
                if (prior != null) throw prior;
                if (_store.Load() is { } after && !string.IsNullOrEmpty(after.Access)) return after;
                throw FachuanException.Cancelled();
            }
            var current = _store.Load() ?? throw FachuanException.Unauthorized();
            if (string.IsNullOrEmpty(current.Refresh)) throw FachuanException.Unauthorized();
            if (current.Refresh != observed.Refresh)
            {
                // Another caller rotated the pair while we waited.
                if (string.IsNullOrEmpty(current.Access)) throw FachuanException.Unauthorized();
                return current;
            }
            if (RefreshAttempt() != joinAttempt)
            {
                // Another caller finished a refresh while we waited. If it failed, surface the same
                // error to every waiter; if it succeeded (even without rotating the refresh token)
                // reuse the new pair instead of issuing a second refresh request.
                var last = LastRefreshError();
                if (last != null) throw last;
                if (!string.IsNullOrEmpty(current.Access)) return current;
            }

            TokenPair? refreshed;
            try
            {
                refreshed = await RequestRefreshAsync(current.Refresh, ct);
            }
            catch (FachuanException e)
            {
                lock (_stateLock)
                {
                    // Only record the error for waiters of THIS epoch: a login/logout that happened
                    // while the request was in flight supersedes it.
                    if (_epoch == startEpoch)
                    {
                        RecordRefreshResult(e);
                        if (e.Kind == ErrorKind.Unauthorized && _store.Load() is { } now && now.Refresh == observed.Refresh)
                        {
                            _epoch = unchecked(_epoch + 1);
                            _writeGeneration = unchecked(_writeGeneration + 1);
                            _ = TryStore(_store.Clear); // token already rejected server-side: keep Unauthorized
                            Notify(null);
                        }
                    }
                }
                throw;
            }

            var pair = refreshed ?? throw FachuanException.InvalidResponse("token/refresh 响应为空");
            if (string.IsNullOrEmpty(pair.Access))
            {
                RecordRefreshResult(FachuanException.InvalidResponse("token/refresh 缺少 access"));
                throw FachuanException.InvalidResponse("token/refresh 缺少 access");
            }
            if (string.IsNullOrEmpty(pair.Refresh)) pair.Refresh = current.Refresh;
            lock (_stateLock)
            {
                // Commit under the same lock LogoutAsync uses: either logout wins (epoch changed →
                // discard the refreshed pair without saving) or this commit wins and a later
                // logout clears it afterwards.
                if (_epoch != startEpoch) throw FachuanException.Cancelled();
                _writeGeneration = unchecked(_writeGeneration + 1);
                // Best-effort persistence: FileCredentialStore updates its in-memory copy first, so
                // the refreshed pair stays usable for this session even if the disk write failed.
                _ = TryStore(() => _store.Save(pair));
                RecordRefreshResult(null);
                Notify(pair);
            }
            return pair;
        }
        finally
        {
            _refreshGate.Release();
        }
    }

    private async Task<TokenPair?> RequestRefreshAsync(string refresh, CancellationToken ct)
    {
        using var req = new HttpRequestMessage(HttpMethod.Post, _baseUrl + "/token/refresh")
        {
            Content = JsonContent(new { refresh }),
        };
        using var resp = await SendAsync(req, ct);
        if (resp.StatusCode == System.Net.HttpStatusCode.Unauthorized)
        {
            throw FachuanException.Unauthorized();
        }
        if (!resp.IsSuccessStatusCode)
        {
            throw FachuanException.Http((int)resp.StatusCode);
        }
        return await ReadJsonAsync<TokenPair>(resp, ct);
    }

    private async Task<LawyerUser?> FetchMeAsync(CancellationToken ct)
    {
        var access = await AccessTokenAsync(ct);
        return await FetchMeWithAccessAsync(access, ct);
    }

    private async Task<LawyerUser?> FetchMeWithAccessAsync(string? access, CancellationToken ct)
    {
        using var req = new HttpRequestMessage(HttpMethod.Get, _baseUrl + "/organization/me");
        if (!string.IsNullOrEmpty(access))
        {
            req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", access);
        }
        using var resp = await SendAsync(req, ct);
        if (resp.StatusCode == System.Net.HttpStatusCode.Unauthorized)
        {
            throw FachuanException.Unauthorized();
        }
        if (!resp.IsSuccessStatusCode)
        {
            throw FachuanException.Http((int)resp.StatusCode);
        }
        return await ReadJsonAsync<LawyerUser>(resp, ct);
    }

    // MARK: - Internals

    private async Task<HttpResponseMessage> SendAsync(HttpRequestMessage req, CancellationToken ct)
    {
        try
        {
            return await _http.SendAsync(req, HttpCompletionOption.ResponseContentRead, ct);
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested)
        {
            throw;
        }
        catch (ObjectDisposedException)
        {
            // Client disposed while a request was in flight (logout/close): callers catch FachuanException.
            throw FachuanException.Cancelled();
        }
        catch (Exception e) when (e is HttpRequestException or TaskCanceledException)
        {
            throw FachuanException.Network(e.Message);
        }
    }

    private static StringContent JsonContent(object body)
    {
        var json = JsonSerializer.Serialize(body, FachuanJson.Options);
        return new StringContent(json, Encoding.UTF8, "application/json");
    }

    private static async Task<T?> ReadJsonAsync<T>(HttpResponseMessage resp, CancellationToken ct) where T : class
    {
        string text;
        try
        {
            text = await resp.Content.ReadAsStringAsync(ct);
        }
        catch (ObjectDisposedException)
        {
            throw FachuanException.Cancelled();
        }
        try
        {
            return JsonSerializer.Deserialize<T>(text, FachuanJson.Options);
        }
        catch (JsonException)
        {
            throw FachuanException.InvalidResponse("响应不是合法 JSON");
        }
    }

    private void SaveAndNotify(TokenPair pair)
    {
        lock (_stateLock)
        {
            _epoch = unchecked(_epoch + 1);
            _writeGeneration = unchecked(_writeGeneration + 1);
            _lastRefreshError = null;
            _ = TryStore(() => _store.Save(pair)); // persist best-effort; Never leave subscribers stale
            Notify(pair);
        }
    }

    private static FachuanException? TryStore(Action action)
    {
        try
        {
            action();
            return null;
        }
        catch (Exception)
        {
            return FachuanException.Storage();
        }
    }

    private void Notify(TokenPair? pair)
    {
        var handlers = TokenChanged;
        if (handlers == null) return;
        foreach (var handler in handlers.GetInvocationList())
        {
            try
            {
                ((Action<TokenPair?>)handler)(pair == null ? null : new TokenPair { Access = pair.Access, Refresh = pair.Refresh });
            }
            catch (Exception)
            {
                // Listener failures must not break auth.
            }
        }
    }

    private long Epoch()
    {
        lock (_stateLock) return _epoch;
    }

    private long RefreshAttempt()
    {
        lock (_stateLock) return _refreshAttempt;
    }

    private FachuanException? LastRefreshError()
    {
        lock (_stateLock) return _lastRefreshError;
    }

    private void RecordRefreshResult(FachuanException? error)
    {
        lock (_stateLock)
        {
            _refreshAttempt = unchecked(_refreshAttempt + 1);
            _lastRefreshError = error;
        }
    }

    // MARK: - JWT expiry (unsigned base64url peek)

    public static double? TokenExpiration(string token)
    {
        try
        {
            var parts = token.Split('.');
            if (parts.Length < 2) return null;
            var payload = Base64UrlDecode(parts[1]);
            using var doc = JsonDocument.Parse(payload);
            if (doc.RootElement.TryGetProperty("exp", out var exp) && exp.ValueKind == JsonValueKind.Number)
            {
                return exp.GetDouble();
            }
            return null;
        }
        catch (Exception e) when (e is FormatException or JsonException or ArgumentException)
        {
            return null;
        }
    }

    public static bool IsTokenExpiredAt(string token, double nowSecs)
    {
        var exp = TokenExpiration(token);
        if (exp == null) return true;
        return nowSecs >= (exp.Value - 30);
    }

    public static bool IsTokenExpired(string token) =>
        IsTokenExpiredAt(token, DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0);

    private static byte[] Base64UrlDecode(string input)
    {
        var s = input.Replace('-', '+').Replace('_', '/');
        switch (s.Length % 4)
        {
            case 2: s += "=="; break;
            case 3: s += "="; break;
        }
        return Convert.FromBase64String(s);
    }
}

using System.Net;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class AuthTests
{
    private static string Jwt(long exp) =>
        "header." + Convert.ToBase64String(System.Text.Encoding.UTF8.GetBytes($"{{\"exp\":{exp}}}"))
            .TrimEnd('=').Replace('+', '-').Replace('/', '_') + ".sig";

    [Fact]
    public async Task LoginStoresTokensAndNotifies()
    {
        var store = new MemoryCredentialStore();
        var http = new FakeHttp((req, _) => req.RequestUri!.AbsolutePath switch
        {
            "/api/v1/token/pair" => FakeHttp.Json(200, "{\"access\":\"a1\",\"refresh\":\"r1\"}"),
            "/api/v1/organization/me" => FakeHttp.Json(200, "{\"id\":1,\"username\":\"u1\"}"),
            _ => FakeHttp.Json(404, "{}"),
        });
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(http));
        TokenPair? notified = null;
        auth.TokenChanged += pair => notified = pair;

        var user = await auth.LoginAsync("u1", "pw");
        Assert.Equal("u1", user.Username);
        Assert.Equal("a1", store.Load()!.Access);
        Assert.Equal("r1", store.Load()!.Refresh);
        Assert.NotNull(notified);
        Assert.Equal("a1", notified!.Access);
    }

    [Fact]
    public async Task Login401ThrowsUnauthorized()
    {
        var http = new FakeHttp((req, _) => FakeHttp.Json(401, "{}"));
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(), new HttpClient(http));
        var ex = await Assert.ThrowsAsync<FachuanException>(() => auth.LoginAsync("u1", "bad"));
        Assert.Equal(ErrorKind.Unauthorized, ex.Kind);
    }

    [Fact]
    public async Task SingleFlightRefreshOnlySendsOneRequest()
    {
        long exp = DateTimeOffset.UtcNow.ToUnixTimeSeconds() + 3600;
        var store = new MemoryCredentialStore();
        store.Save(new TokenPair { Access = Jwt(exp), Refresh = "r1" });
        var refreshCount = 0;
        var gate = new TaskCompletionSource();
        var http = new FakeHttp(async (req, _) =>
        {
            if (req.RequestUri!.AbsolutePath.EndsWith("/token/refresh"))
            {
                Interlocked.Increment(ref refreshCount);
                await gate.Task;
                return FakeHttp.Json(200, $"{{\"access\":\"{Jwt(exp)}\",\"refresh\":\"r2\"}}");
            }
            return FakeHttp.Json(404, "{}");
        });
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(http));

        var tasks = Enumerable.Range(0, 5).Select(_ => auth.RefreshTokensAsync()).ToArray();
        await Task.Delay(50);
        gate.SetResult();
        var results = await Task.WhenAll(tasks);

        Assert.Equal(1, refreshCount);
        Assert.All(results, pair => Assert.Equal("r2", pair.Refresh));
        Assert.Equal("r2", store.Load()!.Refresh);
    }

    [Fact]
    public async Task RefreshRotationDuringWaitReturnsCurrentPairWithoutSecondRequest()
    {
        long exp = DateTimeOffset.UtcNow.ToUnixTimeSeconds() + 3600;
        var store = new MemoryCredentialStore();
        store.Save(new TokenPair { Access = Jwt(exp), Refresh = "r1" });
        var refreshCount = 0;
        var gate = new TaskCompletionSource();
        var http = new FakeHttp(async (req, _) =>
        {
            if (req.RequestUri!.AbsolutePath.EndsWith("/token/refresh"))
            {
                Interlocked.Increment(ref refreshCount);
                await gate.Task;
                return FakeHttp.Json(200, $"{{\"access\":\"{Jwt(exp)}\",\"refresh\":\"r2\"}}");
            }
            return FakeHttp.Json(404, "{}");
        });
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(http));

        var first = auth.RefreshTokensAsync();
        await Task.Delay(50);
        var second = auth.RefreshTokensAsync();
        await Task.Delay(50);
        // Simulate another caller (e.g. webview bridge) having saved rotated tokens.
        store.Save(new TokenPair { Access = Jwt(exp + 1), Refresh = "r2" });
        gate.SetResult();
        var firstResult = await first;
        var secondResult = await second;

        Assert.Equal("r2", firstResult.Refresh);
        Assert.Equal("r2", secondResult.Refresh);
        // The waiting caller observed r1 before the gate and returned the rotated
        // pair directly without sending a second refresh request.
        Assert.Equal(1, refreshCount);
    }

    [Fact]
    public async Task SingleFlight_NonRotatingRefresh_StillSendsOneRequest()
    {
        // Server returns the SAME refresh token (no rotation): waiting callers must still reuse the
        // result instead of issuing a second refresh request.
        long exp = DateTimeOffset.UtcNow.ToUnixTimeSeconds() + 3600;
        var store = new MemoryCredentialStore();
        store.Save(new TokenPair { Access = Jwt(exp - 10), Refresh = "r1" });
        var refreshCount = 0;
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var http = new FakeHttp(async (req, _) =>
        {
            if (req.RequestUri!.AbsolutePath.EndsWith("/token/refresh"))
            {
                Interlocked.Increment(ref refreshCount);
                await gate.Task;
                return FakeHttp.Json(200, $"{{\"access\":\"{Jwt(exp)}\",\"refresh\":\"r1\"}}");
            }
            return FakeHttp.Json(404, "{}");
        });
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(http));
        var tasks = Enumerable.Range(0, 4).Select(_ => auth.RefreshTokensAsync()).ToArray();
        await Task.Delay(50);
        gate.SetResult();
        var results = await Task.WhenAll(tasks);
        Assert.Equal(1, refreshCount);
        Assert.All(results, p => Assert.Equal("r1", p.Refresh));
    }

    [Fact]
    public async Task LogoutAndRefreshCommit_AreOrdered_TokenNeverResurrects()
    {
        // True interleaving: async HTTP gate lets the refresh reach Save, which signals and blocks;
        // LogoutAsync then blocks on _stateLock until Save is released. After both finish the store
        // must be empty and the last notification null.
        long exp = DateTimeOffset.UtcNow.ToUnixTimeSeconds() + 3600;
        var store = new SlowSaveCredentialStore();
        store.Save(new TokenPair { Access = Jwt(exp - 10), Refresh = "r1" });
        var httpGate = new TaskCompletionSource<HttpResponseMessage>(TaskCreationOptions.RunContinuationsAsynchronously);
        var http = new FakeHttp((req, _) =>
            req.RequestUri!.AbsolutePath.EndsWith("/token/refresh")
                ? httpGate.Task
                : Task.FromResult(FakeHttp.Json(404, "{}")));
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(http));
        var pairs = new List<TokenPair?>();
        auth.TokenChanged += pair => { lock (pairs) pairs.Add(pair); };
        store.BlockNextSave();
        var refresh = auth.RefreshTokensAsync();
        Assert.False(refresh.IsCompleted);
        httpGate.SetResult(FakeHttp.Json(200, $"{{\"access\":\"{Jwt(exp)}\",\"refresh\":\"r2\"}}"));
        await store.SaveEntered.WaitAsync(TimeSpan.FromSeconds(5));
        var logoutStarted = new ManualResetEventSlim(false);
        var logout = Task.Factory.StartNew(async () =>
        {
            logoutStarted.Set();
            await auth.LogoutAsync();
        }, CancellationToken.None, TaskCreationOptions.LongRunning, TaskScheduler.Default).Unwrap();
        Assert.True(logoutStarted.Wait(TimeSpan.FromSeconds(2)), "logout thread did not start");
        await Task.Delay(100);
        Assert.False(logout.IsCompleted, "LogoutAsync should block on _stateLock while Save is in progress");
        Assert.True(store.ReleaseSave(), "save gate was not armed");
        await logout.WaitAsync(TimeSpan.FromSeconds(5));
        try { await refresh.WaitAsync(TimeSpan.FromSeconds(5)); } catch (FachuanException) { }
        Assert.Null(store.Load());
        Assert.NotEmpty(pairs);
        Assert.Null(pairs[^1]);
    }

    private sealed class SlowSaveCredentialStore : ICredentialStore
    {
        private readonly MemoryCredentialStore _inner = new();
        private readonly object _gate = new();
        private TaskCompletionSource _saveEntered = NewSignal();
        private ManualResetEventSlim? _saveGate;
        private static TaskCompletionSource NewSignal() => new(TaskCreationOptions.RunContinuationsAsynchronously);
        public Task SaveEntered { get { lock (_gate) return _saveEntered.Task; } }
        public void BlockNextSave()
        {
            lock (_gate) { _saveGate = new ManualResetEventSlim(false); _saveEntered = NewSignal(); }
        }
        public bool ReleaseSave()
        {
            lock (_gate)
            {
                if (_saveGate is not { } gate) return false;
                _saveGate = null;
                gate.Set();
                return true;
            }
        }
        public TokenPair? Load() => _inner.Load();
        public void Save(TokenPair tokens)
        {
            ManualResetEventSlim? gate;
            TaskCompletionSource entered;
            lock (_gate) { gate = _saveGate; entered = _saveEntered; }
            if (gate != null)
            {
                entered.TrySetResult();
                _ = gate.Wait(TimeSpan.FromSeconds(5)); // bounded: a regression fails fast instead of hanging
            }
            _inner.Save(tokens);
        }
        public void Clear() => _inner.Clear();
    }

    [Fact]
    public async Task SaveFailure_DoesNotBlockLoginOrNotification()
    {
        var store = new ThrowingCredentialStore { ThrowOnSave = true };
        var http = new FakeHttp((req, _) => req.RequestUri!.AbsolutePath switch
        {
            "/api/v1/token/pair" => FakeHttp.Json(200, "{\"access\":\"a1\",\"refresh\":\"r1\"}"),
            "/api/v1/organization/me" => FakeHttp.Json(200, "{\"id\":1,\"username\":\"u1\"}"),
            _ => FakeHttp.Json(404, "{}"),
        });
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(http));
        TokenPair? notified = null;
        auth.TokenChanged += p => notified = p;
        var user = await auth.LoginAsync("u1", "pw");
        Assert.Equal("u1", user.Username);
        Assert.Equal("a1", notified?.Access);
    }

    [Fact]
    public async Task Logout_ClearFailure_StillNotifiesNullAndSurfacesStorageError()
    {
        var store = new ThrowingCredentialStore { ThrowOnClear = true };
        store.Seed(new TokenPair { Access = "a", Refresh = "r" });
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var pairs = new List<TokenPair?>();
        auth.TokenChanged += p => pairs.Add(p);
        var ex = await Assert.ThrowsAsync<FachuanException>(() => auth.LogoutAsync());
        Assert.Equal(ErrorKind.Storage, ex.Kind);
        Assert.Contains(pairs, p => p == null);
    }

    [Fact]
    public async Task UnauthorizedClearFailure_StillNotifiesNullAndKeepsUnauthorized()
    {
        long exp = DateTimeOffset.UtcNow.ToUnixTimeSeconds() + 3600;
        var store = new ThrowingCredentialStore { ThrowOnClear = true };
        store.Seed(new TokenPair { Access = Jwt(exp - 10), Refresh = "r1" });
        var http = new FakeHttp((_, _) => FakeHttp.Json(401, "{}"));
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(http));
        var pairs = new List<TokenPair?>();
        auth.TokenChanged += p => pairs.Add(p);
        var ex = await Assert.ThrowsAsync<FachuanException>(() => auth.RefreshTokensAsync());
        Assert.Equal(ErrorKind.Unauthorized, ex.Kind);
        Assert.Contains(pairs, p => p == null);
    }

    private sealed class ThrowingCredentialStore : ICredentialStore
    {
        private TokenPair? _pair;
        public bool ThrowOnSave { get; set; }
        public bool ThrowOnClear { get; set; }
        public void Seed(TokenPair pair) => _pair = new TokenPair { Access = pair.Access, Refresh = pair.Refresh };
        public TokenPair? Load() => _pair;
        public void Save(TokenPair tokens)
        {
            if (ThrowOnSave) throw new IOException("disk full");
            _pair = new TokenPair { Access = tokens.Access, Refresh = tokens.Refresh };
        }
        public void Clear()
        {
            if (ThrowOnClear) throw new IOException("locked");
            _pair = null;
        }
    }

    [Fact]
    public async Task Concurrent401Refresh_WaitersReceiveUnauthorized()
    {
        long exp = DateTimeOffset.UtcNow.ToUnixTimeSeconds() + 3600;
        var store = new MemoryCredentialStore();
        store.Save(new TokenPair { Access = Jwt(exp - 10), Refresh = "r1" });
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var http = new FakeHttp(async (req, _) =>
        {
            await gate.Task;
            return FakeHttp.Json(401, "{}");
        });
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(http));
        var tasks = Enumerable.Range(0, 4).Select(_ => auth.RefreshTokensAsync()).ToArray();
        await Task.Delay(50);
        gate.SetResult();
        var kinds = new List<ErrorKind>();
        foreach (var t in tasks)
        {
            try { await t; } catch (FachuanException e) { kinds.Add(e.Kind); }
        }
        Assert.DoesNotContain(ErrorKind.Cancelled, kinds);
        Assert.All(kinds, k => Assert.Equal(ErrorKind.Unauthorized, k));
    }

    [Fact]
    public async Task UnauthorizedRefreshClearsStoreOnlyWhenSameRefresh()
    {
        long exp = DateTimeOffset.UtcNow.ToUnixTimeSeconds() + 3600;
        var store = new MemoryCredentialStore();
        store.Save(new TokenPair { Access = Jwt(exp), Refresh = "r1" });
        var http = new FakeHttp((req, _) => FakeHttp.Json(401, "{}"));
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(http));
        await Assert.ThrowsAsync<FachuanException>(() => auth.RefreshTokensAsync());
        Assert.Null(store.Load());
    }

    [Fact]
    public void TokenExpiryUses30SecondSkew()
    {
        long now = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
        Assert.True(AuthManager.IsTokenExpiredAt(Jwt(now + 10), now));
        Assert.False(AuthManager.IsTokenExpiredAt(Jwt(now + 120), now));
        Assert.True(AuthManager.IsTokenExpiredAt("not-a-jwt", now));
    }

    [Fact]
    public async Task ApiClientRefreshesAndReplaysOnceOn401()
    {
        long exp = DateTimeOffset.UtcNow.ToUnixTimeSeconds() + 3600;
        var store = new MemoryCredentialStore();
        store.Save(new TokenPair { Access = Jwt(exp), Refresh = "r1" });
        var authCalls = 0;
        var http = new FakeHttp((req, _) =>
        {
            if (req.RequestUri!.AbsolutePath.EndsWith("/agent/sessions"))
            {
                authCalls++;
                if (authCalls == 1) return FakeHttp.Json(401, "{}");
                return FakeHttp.Json(200, "[]");
            }
            if (req.RequestUri.AbsolutePath.EndsWith("/token/refresh"))
            {
                return FakeHttp.Json(200, $"{{\"access\":\"{Jwt(exp)}\",\"refresh\":\"r2\"}}");
            }
            return FakeHttp.Json(404, "{}");
        });
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(http));
        var client = new ApiClient("http://x/api/v1", auth, new HttpClient(http));

        var sessions = await client.GetAsync<List<AgentSession>>("agent/sessions");
        Assert.NotNull(sessions);
        Assert.Equal(2, authCalls);
        Assert.Equal("r2", store.Load()!.Refresh);
    }

    [Fact]
    public async Task ApiClientSecond401ThrowsUnauthorized()
    {
        long exp = DateTimeOffset.UtcNow.ToUnixTimeSeconds() + 3600;
        var store = new MemoryCredentialStore();
        store.Save(new TokenPair { Access = Jwt(exp), Refresh = "r1" });
        var http = new FakeHttp((req, _) =>
        {
            if (req.RequestUri!.AbsolutePath.EndsWith("/agent/sessions")) return FakeHttp.Json(401, "{}");
            if (req.RequestUri.AbsolutePath.EndsWith("/token/refresh"))
                return FakeHttp.Json(200, $"{{\"access\":\"{Jwt(exp)}\",\"refresh\":\"r2\"}}");
            return FakeHttp.Json(404, "{}");
        });
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(http));
        var client = new ApiClient("http://x/api/v1", auth, new HttpClient(http));
        var ex = await Assert.ThrowsAsync<FachuanException>(() => client.GetAsync<List<AgentSession>>("agent/sessions"));
        Assert.Equal(ErrorKind.Unauthorized, ex.Kind);
    }

    [Fact]
    public void ErrorMessageNeverIncludesResponseBody()
    {
        var ex = FachuanException.Http(500, "secret business payload");
        Assert.DoesNotContain("secret", ex.Message);
        Assert.Contains("500", ex.Message);
    }

    [Fact]
    public void AccountNameFollowsBaseUrlRule()
    {
        Assert.Equal("tokens", FileCredentialStore.AccountFor("https://app.xlaw.top/api/v1"));
        Assert.Equal("tokens:http://127.0.0.1:8002/api/v1", FileCredentialStore.AccountFor("http://127.0.0.1:8002/api/v1"));
    }

    [Fact]
    public async Task LogoutDuringInFlightRefresh_DoesNotResurrectTokens()
    {
        var store = new MemoryCredentialStore();
        store.Save(new TokenPair { Access = Jwt(1), Refresh = "r1" });
        var gate = new TaskCompletionSource<HttpResponseMessage>(TaskCreationOptions.RunContinuationsAsynchronously);
        var http = new FakeHttp((req, _) =>
            req.RequestUri!.AbsolutePath == "/api/v1/token/refresh"
                ? gate.Task
                : Task.FromResult(FakeHttp.Json(404, "{}")));
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(http));
        var pairs = new List<TokenPair?>();
        auth.TokenChanged += pair => pairs.Add(pair);
        var refresh = auth.RefreshTokensAsync();
        await Task.Delay(30);
        await auth.LogoutAsync();
        gate.TrySetResult(FakeHttp.Json(200, "{\"access\":\"a2\",\"refresh\":\"r2\"}"));
        var ex = await Assert.ThrowsAsync<FachuanException>(() => refresh);
        Assert.Equal(ErrorKind.Cancelled, ex.Kind);
        Assert.Null(store.Load());
        Assert.Contains(pairs, p => p == null);
        Assert.DoesNotContain(pairs, p => p?.Refresh == "r2");
    }

    [Fact]
    public async Task RestoreSession_ExpiredAccessRefreshes_AndRetriesOn401()
    {
        var store = new MemoryCredentialStore();
        store.Save(new TokenPair { Access = Jwt(1), Refresh = "r1" });
        var future = Jwt(DateTimeOffset.UtcNow.AddHours(1).ToUnixTimeSeconds());
        var refreshCalls = 0;
        var http = new FakeHttp((req, _) =>
        {
            if (req.RequestUri!.AbsolutePath == "/api/v1/token/refresh")
            {
                refreshCalls++;
                return FakeHttp.Json(200, $"{{\"access\":\"{future}\",\"refresh\":\"r2\"}}");
            }
            if (req.RequestUri!.AbsolutePath == "/api/v1/organization/me")
            {
                return FakeHttp.Json(200, "{\"id\":1,\"username\":\"u1\"}");
            }
            return FakeHttp.Json(404, "{}");
        });
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(http));
        var user = await auth.RestoreSessionAsync();
        Assert.Equal("u1", user!.Username);
        Assert.Equal("r2", store.Load()!.Refresh);
        Assert.Equal(1, refreshCalls);

        // Fresh access token but /me returns 401 once -> one refresh + retry succeeds.
        store.Save(new TokenPair { Access = future, Refresh = "r2" });
        var retryMe = 0;
        var http2 = new FakeHttp((req, _) =>
        {
            if (req.RequestUri!.AbsolutePath == "/api/v1/token/refresh")
            {
                return FakeHttp.Json(200, $"{{\"access\":\"{future}\",\"refresh\":\"r3\"}}");
            }
            if (req.RequestUri!.AbsolutePath == "/api/v1/organization/me")
            {
                return retryMe++ == 0 ? FakeHttp.Json(401, "{}") : FakeHttp.Json(200, "{\"id\":1,\"username\":\"u1\"}");
            }
            return FakeHttp.Json(404, "{}");
        });
        var auth2 = new AuthManager("http://x/api/v1", store, new HttpClient(http2));
        var user2 = await auth2.RestoreSessionAsync();
        Assert.Equal("u1", user2!.Username);
        Assert.Equal("r3", store.Load()!.Refresh);

        // /me 500 -> null; expired access + refresh 500 -> AccessTokenAsync null without clearing store.
        store.Save(new TokenPair { Access = Jwt(1), Refresh = "r3" });
        var http3 = new FakeHttp((req, _) => req.RequestUri!.AbsolutePath == "/api/v1/token/refresh"
            ? FakeHttp.Json(500, "{}")
            : FakeHttp.Json(500, "{}"));
        var auth3 = new AuthManager("http://x/api/v1", store, new HttpClient(http3));
        Assert.Null(await auth3.RestoreSessionAsync());
        Assert.Null(await auth3.AccessTokenAsync());
        Assert.NotNull(store.Load());
    }

    [Fact]
    public async Task ApiClient_SanitizeFilename_BuildUrl_AndUpload401Replay()
    {
        Assert.Equal("a__X: y___b.pdf", ApiClient.SanitizeFilename("a\r\nX: y\"/\\b.pdf"));
        Assert.Equal("file", ApiClient.SanitizeFilename("  "));
        // Control + Unicode format (bidi override / zero-width) chars are dropped so a name cannot
        // visually disguise its extension ("合同\u202Egnp.exe" must not keep U+202E).
        var disguised = ApiClient.SanitizeFilename("合同\u202Egnp.exe");
        Assert.Equal("合同gnp.exe", disguised);
        Assert.True(disguised.IndexOf('\u202E') < 0);
        Assert.Equal("ab.pdf", ApiClient.SanitizeFilename("a\u0007b\u200B.pdf"));

        var store = new MemoryCredentialStore();
        store.Save(new TokenPair { Access = Jwt(DateTimeOffset.UtcNow.AddHours(1).ToUnixTimeSeconds()), Refresh = "r1" });
        var uploads = 0;
        string? secondAuth = null;
        var handler = new FakeHttp((req, _) =>
        {
            if (req.RequestUri!.AbsolutePath == "/api/v1/agent/sessions/s-1/attachments")
            {
                uploads++;
                if (uploads == 2) secondAuth = req.Headers.Authorization?.ToString();
                return uploads == 1
                    ? FakeHttp.Json(401, "{}")
                    : FakeHttp.Json(200, "{\"attachment_id\":\"att-1\",\"filename\":\"a.pdf\",\"size\":3,\"mime\":\"application/pdf\"}");
            }
            if (req.RequestUri!.AbsolutePath == "/api/v1/token/refresh")
            {
                return FakeHttp.Json(200, $"{{\"access\":\"{Jwt(DateTimeOffset.UtcNow.AddHours(1).ToUnixTimeSeconds())}\",\"refresh\":\"r2\"}}");
            }
            return FakeHttp.Json(404, "{}");
        });
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(handler));
        using var api = new ApiClient("http://x/api/v1", new TokenStoreAdapter(auth), new HttpClient(handler));
        var url = api.BuildUrl("/agent/sessions", new Dictionary<string, string> { ["q"] = "a b&c", ["empty"] = "", ["中文"] = "x" });
        Assert.Equal("http://x/api/v1/agent/sessions?q=a%20b%26c&%E4%B8%AD%E6%96%87=x", url.AbsoluteUri);

        var receipt = await api.UploadAsync<AttachmentReceipt>("/agent/sessions/s-1/attachments", "a.pdf", "application/pdf", new byte[] { 1, 2, 3 });
        Assert.NotNull(receipt);
        Assert.Equal("att-1", receipt!.AttachmentId);
        Assert.Equal(2, uploads);
        Assert.NotNull(secondAuth);
        Assert.StartsWith("Bearer ", secondAuth);

        // 204 empty body -> null.
        var http204 = new FakeHttp((_, _) => new HttpResponseMessage(HttpStatusCode.NoContent));
        using var api204 = new ApiClient("http://x/api/v1", new TokenStoreAdapter(auth), new HttpClient(http204));
        Assert.Null(await api204.GetAsync<AttachmentReceipt>("/x"));
    }

    [Fact]
    public async Task VerifyTokensAsync_ChecksCandidateWithoutPersistingOrRefreshing()
    {
        var store = new MemoryCredentialStore();
        store.Save(new TokenPair { Access = "current-access", Refresh = "current-refresh" });
        string? seenAuth = null;
        var refreshCalls = 0;
        var http = new FakeHttp((req, _) =>
        {
            if (req.RequestUri!.AbsolutePath == "/api/v1/token/refresh")
            {
                refreshCalls++;
                return FakeHttp.Json(500, "{}");
            }
            if (req.RequestUri!.AbsolutePath == "/api/v1/organization/me")
            {
                seenAuth = req.Headers.Authorization?.ToString();
                if (seenAuth == "Bearer candidate-access")
                    return FakeHttp.Json(200, "{\"id\":8,\"username\":\"u2\",\"is_active\":true}");
                if (seenAuth == "Bearer rejected-access")
                    return FakeHttp.Json(401, "{}");
                if (seenAuth == "Bearer broken-access")
                    return FakeHttp.Json(500, "{}");
            }
            return FakeHttp.Json(404, "{}");
        });
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(http));

        var verified = await auth.VerifyTokensAsync(new TokenPair { Access = "candidate-access", Refresh = "candidate-refresh" });
        Assert.NotNull(verified);
        Assert.Equal(8, verified!.Id);
        Assert.Equal("u2", verified.Username);
        // The stored pair and refresh counter must be untouched by verification.
        Assert.Equal("current-access", store.Load()!.Access);
        Assert.Equal("current-refresh", store.Load()!.Refresh);
        Assert.Equal(0, refreshCalls);

        // 401 -> null (candidate rejected); other HTTP errors surface as FachuanException.
        Assert.Null(await auth.VerifyTokensAsync(new TokenPair { Access = "rejected-access", Refresh = "r" }));
        var ex = await Assert.ThrowsAsync<FachuanException>(() =>
            auth.VerifyTokensAsync(new TokenPair { Access = "broken-access", Refresh = "r" }));
        Assert.Equal(ErrorKind.Http, ex.Kind);
        Assert.Equal("current-access", store.Load()!.Access);
    }

    [Fact]
    public async Task SaveTokensIfNewer_StaleCandidateAfterRefreshRotation_IsRejected()
    {
        long exp = DateTimeOffset.UtcNow.ToUnixTimeSeconds() + 3600;
        var store = new MemoryCredentialStore();
        store.Save(new TokenPair { Access = Jwt(exp), Refresh = "r1" });
        var http = new FakeHttp((req, _) =>
        {
            if (req.RequestUri!.AbsolutePath == "/api/v1/token/refresh")
                return FakeHttp.Json(200, $"{{\"access\":\"{Jwt(exp + 1)}\",\"refresh\":\"r2\"}}");
            return FakeHttp.Json(404, "{}");
        });
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(http));

        // Web tokenUpdate candidate captured before the native refresh.
        var observed = auth.CaptureTokenGeneration();
        var staleCandidate = new TokenPair { Access = Jwt(exp - 1), Refresh = "r1" };

        var refreshed = await auth.RefreshTokensAsync();
        Assert.Equal("r2", refreshed.Refresh);
        var pairs = new List<TokenPair?>();
        auth.TokenChanged += p => pairs.Add(p);

        var saved = auth.SaveTokensIfNewer(staleCandidate, observed);

        Assert.False(saved);
        Assert.Equal("r2", store.Load()!.Refresh);
        Assert.Equal(Jwt(exp + 1), store.Load()!.Access);
        Assert.Empty(pairs);
    }

    [Fact]
    public async Task SaveTokensIfNewer_LateCandidateAfterLogout_IsRejected()
    {
        var store = new MemoryCredentialStore();
        store.Save(new TokenPair { Access = "a1", Refresh = "r1" });
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var observed = auth.CaptureTokenGeneration();
        await auth.LogoutAsync();
        var pairs = new List<TokenPair?>();
        auth.TokenChanged += p => pairs.Add(p);

        var saved = auth.SaveTokensIfNewer(new TokenPair { Access = "a2", Refresh = "r2" }, observed);

        Assert.False(saved);
        Assert.Null(store.Load());
        Assert.Empty(pairs);
    }

    [Fact]
    public void SaveTokensIfNewer_FreshCandidate_SavesAndNotifiesOnce()
    {
        var store = new MemoryCredentialStore();
        store.Save(new TokenPair { Access = "a1", Refresh = "r1" });
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var pairs = new List<TokenPair?>();
        auth.TokenChanged += p => pairs.Add(p);

        var observed = auth.CaptureTokenGeneration();
        var candidate = new TokenPair { Access = "a2", Refresh = "r2" };
        Assert.True(auth.SaveTokensIfNewer(candidate, observed));
        Assert.Equal("a2", store.Load()!.Access);
        Assert.Equal("r2", store.Load()!.Refresh);
        Assert.Single(pairs);
        Assert.Equal("a2", pairs[0]!.Access);

        // Replaying the exact same candidate is idempotent: no second event, still false.
        Assert.False(auth.SaveTokensIfNewer(candidate, observed));
        Assert.Single(pairs);
    }

    [Fact]
    public void SaveTokensIfNewer_OutOfOrderCandidates_LateOlderCandidateIsRejected()
    {
        var store = new MemoryCredentialStore();
        store.Save(new TokenPair { Access = "a0", Refresh = "r0" });
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var observed = auth.CaptureTokenGeneration();

        // Two tokenUpdate verifications captured the same generation and return out of order:
        // candidate B (newer) saves first, so the late older candidate A must not overwrite it.
        Assert.True(auth.SaveTokensIfNewer(new TokenPair { Access = "aB", Refresh = "rB" }, observed));
        Assert.False(auth.SaveTokensIfNewer(new TokenPair { Access = "aA", Refresh = "rA" }, observed));
        Assert.Equal("aB", store.Load()!.Access);
        Assert.Equal("rB", store.Load()!.Refresh);

        // A fresh capture can still update the pair, and any candidate from an older generation
        // stays rejected afterwards.
        var next = auth.CaptureTokenGeneration();
        Assert.True(auth.SaveTokensIfNewer(new TokenPair { Access = "aC", Refresh = "rC" }, next));
        Assert.False(auth.SaveTokensIfNewer(new TokenPair { Access = "aB-old", Refresh = "rB" }, observed));
        Assert.False(auth.SaveTokensIfNewer(new TokenPair { Access = "aB-old2", Refresh = "rB" }, next));
        Assert.Equal("aC", store.Load()!.Access);
        Assert.Equal("rC", store.Load()!.Refresh);
    }

    [Fact]
    public async Task SaveTokensIfNewer_CandidateRejectedAfterAnotherAccountSeed()
    {
        var store = new MemoryCredentialStore();
        store.Save(new TokenPair { Access = "a1", Refresh = "r1" });
        var auth = new AuthManager("http://x/api/v1", store, new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var observed = auth.CaptureTokenGeneration();

        // A different account's tokens are seeded via the unconditional path (bumps epoch).
        await auth.SaveTokensAsync(new TokenPair { Access = "other-a", Refresh = "other-r" });

        Assert.False(auth.SaveTokensIfNewer(new TokenPair { Access = "a2", Refresh = "r2" }, observed));
        Assert.Equal("other-a", store.Load()!.Access);
        Assert.Equal("other-r", store.Load()!.Refresh);
    }

    private sealed class TokenStoreAdapter : ITokenStore
    {
        private readonly AuthManager _auth;
        public TokenStoreAdapter(AuthManager auth) { _auth = auth; }
        public Task<string?> AccessTokenAsync(CancellationToken ct = default) => _auth.AccessTokenAsync(ct);
        public Task<TokenPair> RefreshTokensAsync(CancellationToken ct = default) => _auth.RefreshTokensAsync(ct);
    }
}

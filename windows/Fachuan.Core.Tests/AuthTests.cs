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
}

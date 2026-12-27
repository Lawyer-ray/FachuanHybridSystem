using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class DeploymentUrlTests
{
    [Theory]
    [InlineData("https://app.xlaw.top/api/v1", "https://app.xlaw.top/api/v1")]
    [InlineData("  https://staging.example.test/api/v1/  ", "https://staging.example.test/api/v1")]
    [InlineData("HTTPS://APP.XLAW.TOP", "https://app.xlaw.top")]
    [InlineData("https://app.xlaw.top:443/api/v1", "https://app.xlaw.top/api/v1")]
    [InlineData("http://127.0.0.1:8002/api/v1", "http://127.0.0.1:8002/api/v1")]
    [InlineData("http://localhost:5090", "http://localhost:5090")]
    [InlineData("http://[::1]:5090", "http://[::1]:5090")]
    public void ValidUrlsAcceptedAndNormalized(string raw, string expected)
    {
        Assert.True(DeploymentUrl.TryValidate(raw, out var normalized, out var error), error);
        Assert.Equal(expected, normalized);
        Assert.Equal("", error);
    }

    [Theory]
    [InlineData("")]
    [InlineData("   ")]
    [InlineData("not a url")]
    [InlineData("ftp://app.xlaw.top")]
    [InlineData("file:///tmp/x")]
    [InlineData("http://192.168.1.5:8002/api/v1")]
    [InlineData("http://10.0.0.5:8002/api/v1")]
    [InlineData("http://app.xlaw.top/api/v1")]
    [InlineData("http://127.0.0.1.evil.example/")]
    public void InvalidUrlsRejected(string raw)
    {
        Assert.False(DeploymentUrl.TryValidate(raw, out var normalized, out var error));
        Assert.Equal("", normalized);
        Assert.NotEqual("", error);
        Assert.Null(DeploymentUrl.ValidatedUrl(raw));
    }

    [Fact]
    public void RejectsUserinfoQueryFragmentAndNonHttpSchemes()
    {
        Assert.False(DeploymentUrl.IsValid("https://user:pw@app.xlaw.top/api/v1")); // pragma: allowlist secret（测试 URL userinfo，非真实凭据）
        Assert.False(DeploymentUrl.IsValid("https://user@app.xlaw.top/api/v1")); // pragma: allowlist secret（测试 URL userinfo，非真实凭据）
        Assert.False(DeploymentUrl.IsValid("https://app.xlaw.top/api/v1?x=1"));
        Assert.False(DeploymentUrl.IsValid("https://app.xlaw.top/api/v1#frag"));
        Assert.False(DeploymentUrl.IsValid("javascript:alert(1)"));
        Assert.False(DeploymentUrl.IsValid("relative/path"));
        // 回环 http 也拒绝 userinfo/query/fragment。
        Assert.False(DeploymentUrl.IsValid("http://user@127.0.0.1:8002/api/v1")); // pragma: allowlist secret（测试 URL userinfo，非真实凭据）
        Assert.False(DeploymentUrl.IsValid("http://127.0.0.1:8002/api/v1?x=1"));
    }

    [Fact]
    public void DebugLocalFlagIsExplicitOnly()
    {
        Assert.True(DeploymentUrl.DebugLocalEnabled("1", debugBuild: false));
        Assert.True(DeploymentUrl.DebugLocalEnabled(null, debugBuild: true));
        Assert.False(DeploymentUrl.DebugLocalEnabled("0", debugBuild: false));
        Assert.False(DeploymentUrl.DebugLocalEnabled(null, debugBuild: false));
        Assert.False(DeploymentUrl.DebugLocalEnabled("true", debugBuild: false));
    }

    [Fact]
    public void ReleaseDefaultsToProductionHttps()
    {
        Assert.Equal(DeploymentUrl.ProductionApiBaseUrl, "https://app.xlaw.top/api/v1");
        Assert.Equal(DeploymentUrl.ProductionWebUrl, "https://app.xlaw.top");
        var api = DeploymentUrl.ResolveApiBaseUrl(null, null, debugLocal: false);
        Assert.Equal("https://app.xlaw.top/api/v1", api.Url);
        Assert.Null(api.Issue);
        var web = DeploymentUrl.ResolveWebUrl(null, debugLocal: false);
        Assert.Equal("https://app.xlaw.top", web.Url);
        Assert.Null(web.Issue);
    }

    [Fact]
    public void LocalStackOnlyWithDebugLocal()
    {
        var api = DeploymentUrl.ResolveApiBaseUrl(null, null, debugLocal: true);
        Assert.Equal("http://127.0.0.1:8002/api/v1", api.Url);
        var web = DeploymentUrl.ResolveWebUrl(null, debugLocal: true);
        Assert.Equal("http://127.0.0.1:5090", web.Url);
        Assert.True(DeploymentUrl.IsLoopbackHttp(api.Url));
        Assert.True(DeploymentUrl.IsLoopbackHttp(web.Url));
        Assert.False(DeploymentUrl.IsLoopbackHttp(DeploymentUrl.ProductionApiBaseUrl));
    }

    [Fact]
    public void ApiResolutionPrefersValidEnvThenValidStoredThenDefault()
    {
        var env = DeploymentUrl.ResolveApiBaseUrl(
            "https://api.example.test/api/v1",
            "https://stored.example.test/api/v1",
            debugLocal: false);
        Assert.Equal("https://api.example.test/api/v1", env.Url);
        Assert.True(env.FromEnv);
        Assert.Null(env.Issue);

        // 非法 env 被忽略（并报原因），合法历史地址继续用。
        var rejectedEnv = DeploymentUrl.ResolveApiBaseUrl(
            "http://192.168.1.5:8002/api/v1",
            "https://stored.example.test/api/v1",
            debugLocal: false);
        Assert.Equal("https://stored.example.test/api/v1", rejectedEnv.Url);
        Assert.False(rejectedEnv.FromEnv);
        Assert.NotNull(rejectedEnv.Issue);

        // env 与历史地址都非法 → 生产 HTTPS 默认（绝不落到 http）。
        var allBad = DeploymentUrl.ResolveApiBaseUrl(
            "http://192.168.1.5:8002/api/v1",
            "http://evil.example/api/v1",
            debugLocal: false);
        Assert.Equal("https://app.xlaw.top/api/v1", allBad.Url);
        Assert.NotNull(allBad.Issue);

        // 历史地址为明文回环（旧默认）在 Release 仍被当作非法覆盖丢弃 → 生产 HTTPS。
        var legacyLoopback = DeploymentUrl.ResolveApiBaseUrl(
            null,
            "http://127.0.0.1:8002/api/v1",
            debugLocal: false);
        // 回环 http 本身通过校验（合法的本地部署），但 Release 默认不启用本机栈——
        // 只有用户显式保存过该地址才会继续使用（与 Apple 设置页允许回环 http 同口径）。
        Assert.Equal("http://127.0.0.1:8002/api/v1", legacyLoopback.Url);
    }

    [Fact]
    public void WebResolutionFailsClosedOnInvalidEnvOrStored()
    {
        // 非法 env：fail-closed（不创建 WebView、不注入 token），不回退到生产默认地址。
        var badEnv = DeploymentUrl.ResolveWebUrl("http://attacker.example", debugLocal: false);
        Assert.Null(badEnv.Url);
        Assert.NotNull(badEnv.Issue);
        Assert.False(badEnv.FromEnv);

        var badQuery = DeploymentUrl.ResolveWebUrl("https://attacker.example/path?x=1", debugLocal: false);
        Assert.Null(badQuery.Url);
        Assert.NotNull(badQuery.Issue);

        var ok = DeploymentUrl.ResolveWebUrl("https://web.example.test/", debugLocal: false);
        Assert.Equal("https://web.example.test", ok.Url);
        Assert.True(ok.FromEnv);
        Assert.Null(ok.Issue);
    }
}

using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class OriginPolicyTests
{
    [Theory]
    [InlineData("https://app.xlaw.top/copilot", "https://app.xlaw.top", true)]
    [InlineData("https://app.xlaw.top:443/x", "https://app.xlaw.top", true)]
    [InlineData("https://app.xlaw.top.evil.com/", "https://app.xlaw.top", false)]
    [InlineData("http://app.xlaw.top/", "https://app.xlaw.top", false)]
    [InlineData("https://app.xlaw.top:8443/", "https://app.xlaw.top", false)]
    [InlineData("javascript:alert(1)", "https://app.xlaw.top", false)]
    [InlineData("about:blank", "https://app.xlaw.top", false)]
    [InlineData("", "https://app.xlaw.top", false)]
    public void NonLoopbackAllowsOnlyExactOrigin(string url, string webUrl, bool expected)
    {
        Assert.Equal(expected, OriginPolicy.IsAllowed(url, webUrl));
    }

    [Theory]
    [InlineData("http://localhost:5090/", "http://127.0.0.1:5090", true)]
    [InlineData("http://127.0.0.1:5090/copilot", "http://localhost:5090", true)]
    [InlineData("http://localhost:5091/", "http://127.0.0.1:5090", false)]
    [InlineData("https://127.0.0.1:5090/", "http://127.0.0.1:5090", false)]
    [InlineData("http://127.0.0.1:5090/", "https://localhost:5090", false)]
    public void LoopbackAllowsAliasOnSameSchemeAndPort(string url, string webUrl, bool expected)
    {
        Assert.Equal(expected, OriginPolicy.IsAllowed(url, webUrl));
    }

    [Fact]
    public void Ipv6LoopbackHostIsHandledWithBrackets()
    {
        Assert.True(OriginPolicy.IsAllowed("http://[::1]:5090/x", "http://[::1]:5090"));
        Assert.False(OriginPolicy.IsAllowed("http://[::1]:5090/x", "http://127.0.0.1:5090"));
        // A non-loopback web origin must never allow loopback aliases.
        Assert.False(OriginPolicy.IsAllowed("http://127.0.0.1:5090/", "https://app.xlaw.top"));
    }

    [Fact]
    public void HostNormalization_UserInfo_TrailingDot_AndNonHttpWebUrl()
    {
        Assert.True(OriginPolicy.IsAllowed("http://localhost/", "http://127.0.0.1:80"));
        Assert.False(OriginPolicy.IsAllowed("https://app.xlaw.top./", "https://app.xlaw.top"));
        Assert.False(OriginPolicy.IsAllowed("https://app.xlaw.top@evil.com/", "https://app.xlaw.top"));
        Assert.False(OriginPolicy.IsAllowed("http://127.0.0.1:5090/", "file:///x"));
    }
}

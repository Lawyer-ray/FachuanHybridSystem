using System.Text.Json;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class WebBridgeTests
{
    [Fact]
    public void JsStringLiteral_RoundTripsAndEscapesLineBreaks()
    {
        var input = "a\"b\\c\nline</script>\u2028end";
        var literal = WebBridge.JsStringLiteral(input);
        Assert.DoesNotContain("\n", literal);
        Assert.DoesNotContain("\u2028", literal);
        using var doc = JsonDocument.Parse(literal);
        Assert.Equal(input, doc.RootElement.GetString());
    }

    [Fact]
    public void BootstrapScript_ReplacesBothPlaceholdersAndKeepsHooks()
    {
        const string apiBase = "http://127.0.0.1:8002/api/v1";
        var script = WebBridge.BootstrapScript(apiBase);
        Assert.DoesNotContain("__API_BASE_LITERAL__", script);
        Assert.Contains("'api_base_url'", script);
        Assert.Contains("window.top !== window", script);
        Assert.Contains("window.__fachuanResolveRefresh", script);
        Assert.Contains("type: 'refresh'", script);
        Assert.Contains("15000", script);
        Assert.Contains("AbortError", script);
        Assert.Contains("nativeAuth", script);
    }

    [Fact]
    public void BootstrapScript_MaliciousApiBaseStaysInsideLiteral()
    {
        const string apiBase = "http://x/\");globalThis.__pwn=1;//\nnext";
        var script = WebBridge.BootstrapScript(apiBase);
        // The payload only survives inside an escaped JSON string literal: both placeholders use
        // the same literal, and the raw quote/newline sequences never appear unescaped.
        var literal = WebBridge.JsStringLiteral(apiBase);
        Assert.DoesNotContain("__API_BASE_LITERAL__", script);
        Assert.Contains(literal, script);
        Assert.DoesNotContain("\nnext", script);
        Assert.DoesNotContain("\");globalThis", script);
    }

    [Fact]
    public void Parse_RefreshNumberAndStringIds()
    {
        Assert.Equal("7", WebBridgeProtocol.Parse("{\"type\":\"refresh\",\"id\":7}").RefreshIdLiteral);

        var raw = "{\"type\":\"refresh\",\"id\":\"a\\\"b\\nc\"}";
        var parsed = WebBridgeProtocol.Parse(raw);
        Assert.Equal(WebBridgeMessageKind.Refresh, parsed.Kind);
        Assert.NotNull(parsed.RefreshIdLiteral);
        using var doc = JsonDocument.Parse(parsed.RefreshIdLiteral!);
        Assert.Equal("a\"b\nc", doc.RootElement.GetString());
        Assert.True(WebBridgeProtocol.IsRefreshMessage(raw));
    }

    [Fact]
    public void Parse_TokenUpdateLogoutAndInvalid()
    {
        var update = WebBridgeProtocol.Parse("{\"type\":\"tokenUpdate\",\"access\":\"a\",\"refresh\":\"r\"}");
        Assert.Equal(WebBridgeMessageKind.TokenUpdate, update.Kind);
        Assert.Equal("a", update.Access);
        Assert.Equal("r", update.Refresh);

        Assert.Equal(WebBridgeMessageKind.Invalid,
            WebBridgeProtocol.Parse("{\"type\":\"tokenUpdate\",\"access\":\"a\"}").Kind);
        Assert.Equal(WebBridgeMessageKind.Logout, WebBridgeProtocol.Parse("{\"type\":\"logout\"}").Kind);
        Assert.Equal(WebBridgeMessageKind.Invalid, WebBridgeProtocol.Parse("not json").Kind);
        Assert.Equal(WebBridgeMessageKind.Invalid, WebBridgeProtocol.Parse("null").Kind);
        Assert.Equal(WebBridgeMessageKind.Invalid, WebBridgeProtocol.Parse("[]").Kind);
        Assert.Equal(WebBridgeMessageKind.Invalid, WebBridgeProtocol.Parse("{\"type\":\"other\"}").Kind);
        Assert.Equal(WebBridgeMessageKind.Invalid, WebBridgeProtocol.Parse(null).Kind);
        Assert.Equal(WebBridgeMessageKind.Invalid, WebBridgeProtocol.Parse("{\"type\":\"refresh\"}").Kind);
    }

    [Fact]
    public void ResolveRefreshScript_HandlesPayloadAndNull()
    {
        var ok = WebBridgeProtocol.ResolveRefreshScript("7", new TokenPair { Access = "a", Refresh = "r" });
        Assert.StartsWith("window.__fachuanResolveRefresh(7, {", ok);
        Assert.Contains("\"access\":\"a\"", ok);
        Assert.Contains("\"refresh\":\"r\"", ok);
        Assert.EndsWith("});", ok);

        Assert.Equal("window.__fachuanResolveRefresh(\"x\", null);",
            WebBridgeProtocol.ResolveRefreshScript("\"x\"", null));
    }

    [Fact]
    public void MessageTypeAndRefreshIdEdgeCases()
    {
        Assert.Equal("logout", WebBridgeProtocol.MessageType("{\"type\":\"logout\"}"));
        Assert.Null(WebBridgeProtocol.MessageType(null));
        Assert.Null(WebBridgeProtocol.MessageType(""));
        Assert.Null(WebBridgeProtocol.MessageType("[]"));
        Assert.Null(WebBridgeProtocol.MessageType("not json"));
        Assert.Null(WebBridgeProtocol.MessageType("null"));
        Assert.Null(WebBridgeProtocol.MessageType("{\"type\":123}"));
        Assert.Null(WebBridgeProtocol.MessageType("{\"type\":true}"));
        Assert.Null(WebBridgeProtocol.MessageType("{\"type\":null}"));

        Assert.Equal(WebBridgeMessageKind.Invalid, WebBridgeProtocol.Parse("{\"type\":\"refresh\",\"id\":1.5}").Kind);
        Assert.Equal(WebBridgeMessageKind.Invalid, WebBridgeProtocol.Parse("{\"type\":\"refresh\",\"id\":true}").Kind);
        Assert.Equal(WebBridgeMessageKind.Invalid, WebBridgeProtocol.Parse("{\"type\":\"refresh\",\"id\":\"\"}").Kind);
        Assert.Equal(WebBridgeMessageKind.Invalid, WebBridgeProtocol.Parse("{\"type\":\"refresh\",\"id\":null}").Kind);
        Assert.Equal(WebBridgeMessageKind.Invalid, WebBridgeProtocol.Parse("{\"type\":\"refresh\",\"id\":9223372036854775808}").Kind);
        Assert.Equal("-9223372036854775808",
            WebBridgeProtocol.Parse("{\"type\":\"refresh\",\"id\":-9223372036854775808}").RefreshIdLiteral);
        // Large integer ids keep an exact decimal literal.
        Assert.Equal("9007199254740993",
            WebBridgeProtocol.Parse("{\"type\":\"refresh\",\"id\":9007199254740993}").RefreshIdLiteral);

        var tokens = new TokenPair { Access = "a\"\n</script>\u2028", Refresh = "r\\q" };
        var script = WebBridgeProtocol.ResolveRefreshScript("\"x\"", tokens);
        const string prefix = "window.__fachuanResolveRefresh(\"x\", ";
        Assert.StartsWith(prefix, script);
        Assert.EndsWith(");", script);
        Assert.DoesNotContain("\n", script);
        Assert.DoesNotContain("\u2028", script);
        Assert.DoesNotContain("</script>", script, StringComparison.OrdinalIgnoreCase);
        var payload = script.Substring(prefix.Length, script.Length - prefix.Length - 2);
        using var doc = JsonDocument.Parse(payload);
        Assert.Equal(tokens.Access, doc.RootElement.GetProperty("access").GetString());
        Assert.Equal(tokens.Refresh, doc.RootElement.GetProperty("refresh").GetString());
        Assert.Equal("window.__fachuanResolveRefresh(7, null);",
            WebBridgeProtocol.ResolveRefreshScript("7", null));
    }
}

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
        Assert.Contains("refreshResult", script);
        Assert.Contains("isTrusted", script);
        Assert.Contains("crypto.getRandomValues", script);
        Assert.DoesNotContain("__fachuanResolveRefresh", script);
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
    public void SplitFlagScript_SetsTheSplitMarkerOnTheMainFrameOnly()
    {
        var script = WebBridge.SplitFlagScript();
        // 标记名只有一处拼写（NativeBridgeProtocol.SplitLayoutFlag），按裸 JS 标识符内插。
        Assert.Contains("window.__FACHUAN_NATIVE_SPLIT__ = true", script);
        Assert.Contains("'fachuan:native-split'", script);
        // 只主框架写标记（iframe 不能自称并排态）。
        Assert.Contains("window.top !== window", script);
        // 脚本不内插外部输入：每次调用结果完全一致，不存在可注入的占位符/字面量。
        Assert.Equal(script, WebBridge.SplitFlagScript());
        Assert.DoesNotContain("__API_BASE_LITERAL__", script);
        Assert.DoesNotContain("</script", script, StringComparison.OrdinalIgnoreCase);
        // 内插到 JS 代码里的常量必须是合法标识符，否则脚本语法直接碎。
        Assert.Matches("^[A-Za-z_$][A-Za-z0-9_$]*$", NativeBridgeProtocol.SplitLayoutFlag);
        // 并排标记不进入 bootstrap：旧页面不自动进入并排态，v1 行为一字不变。
        Assert.DoesNotContain("__FACHUAN_NATIVE_SPLIT__", WebBridge.BootstrapScript("http://127.0.0.1:8002/api/v1"));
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
    public void RefreshResultMessageJson_HandlesPayloadAndNull()
    {
        var ok = WebBridgeProtocol.RefreshResultMessageJson("7", new TokenPair { Access = "a", Refresh = "r" });
        Assert.Contains("\"type\":\"refreshResult\"", ok);
        Assert.Contains("\"id\":7", ok);
        Assert.Contains("\"access\":\"a\"", ok);
        Assert.Contains("\"refresh\":\"r\"", ok);
        using (var doc = JsonDocument.Parse(ok))
        {
            Assert.Equal("refreshResult", doc.RootElement.GetProperty("type").GetString());
            Assert.Equal("a", doc.RootElement.GetProperty("payload").GetProperty("access").GetString());
        }

        var none = WebBridgeProtocol.RefreshResultMessageJson("\"x\"", null);
        using var doc2 = JsonDocument.Parse(none);
        Assert.Equal(JsonValueKind.Null, doc2.RootElement.GetProperty("payload").ValueKind);
        Assert.Equal("x", doc2.RootElement.GetProperty("id").GetString());
    }

    [Fact]
    public void TokenAndIdLengthAndCharsAreValidated()
    {
        var big = new string('a', WebBridgeProtocol.MaxTokenLength + 1);
        Assert.Equal(WebBridgeMessageKind.Invalid,
            WebBridgeProtocol.Parse($"{{\"type\":\"tokenUpdate\",\"access\":\"{big}\",\"refresh\":\"r\"}}").Kind);
        Assert.Equal(WebBridgeMessageKind.Invalid,
            WebBridgeProtocol.Parse("{\"type\":\"tokenUpdate\",\"access\":\"a;b\",\"refresh\":\"r\"}").Kind);
        Assert.Equal(WebBridgeMessageKind.Invalid,
            WebBridgeProtocol.Parse("{\"type\":\"tokenUpdate\",\"access\":\"a\b\",\"refresh\":\"r\"}").Kind);
        var longId = new string('x', WebBridgeProtocol.MaxIdLength + 1);
        Assert.Equal(WebBridgeMessageKind.Invalid,
            WebBridgeProtocol.Parse($"{{\"type\":\"refresh\",\"id\":\"{longId}\"}}").Kind);
        Assert.Equal(WebBridgeMessageKind.TokenUpdate,
            WebBridgeProtocol.Parse("{\"type\":\"tokenUpdate\",\"access\":\"eyJ.a-b_c\",\"refresh\":\"r1\"}").Kind);
    }

    [Fact]
    public void LoneSurrogateJson_IsInvalidNotThrow()
    {
        const string raw = "{\"type\":\"refresh\",\"id\":\"\\ud800\"}";
        Assert.Equal(WebBridgeMessageKind.Invalid, WebBridgeProtocol.Parse(raw).Kind);
        Assert.Equal("refresh", WebBridgeProtocol.MessageType(raw)); // type itself is valid
        Assert.Null(WebBridgeProtocol.MessageType("{\"type\":\"\\ud800\"}"));
        const string raw2 = "{\"type\":\"tokenUpdate\",\"access\":\"\\ud800\",\"refresh\":\"r\"}";
        Assert.Equal(WebBridgeMessageKind.Invalid, WebBridgeProtocol.Parse(raw2).Kind);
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
        var message = WebBridgeProtocol.RefreshResultMessageJson("\"x\"", tokens);
        Assert.DoesNotContain("\n", message);
        Assert.DoesNotContain("\u2028", message);
        Assert.DoesNotContain("</script>", message, StringComparison.OrdinalIgnoreCase);
        using var doc = JsonDocument.Parse(message);
        var payload = doc.RootElement.GetProperty("payload");
        Assert.Equal(tokens.Access, payload.GetProperty("access").GetString());
        Assert.Equal(tokens.Refresh, payload.GetProperty("refresh").GetString());
        using var doc2 = JsonDocument.Parse(WebBridgeProtocol.RefreshResultMessageJson("7", null));
        Assert.Equal(7, doc2.RootElement.GetProperty("id").GetInt64());
        Assert.Equal(JsonValueKind.Null, doc2.RootElement.GetProperty("payload").ValueKind);
    }
}

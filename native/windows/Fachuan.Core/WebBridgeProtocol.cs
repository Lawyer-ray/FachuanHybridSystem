using System.Globalization;
using System.Text.Json;

namespace Fachuan.Core;

public enum WebBridgeMessageKind
{
    Invalid,
    Refresh,
    TokenUpdate,
    Logout,
}

/// <summary>Parsed web→native bridge message (pure data, no UI/WebView2 dependency).</summary>
public sealed record WebBridgeMessage(
    WebBridgeMessageKind Kind,
    string? RefreshIdLiteral = null,
    string? Access = null,
    string? Refresh = null);

/// <summary>
/// Parses the JSON messages posted by the WebView2 frontend and builds the JS used to answer a
/// refresh request. Mirrors the contract in native/windows/CONTRACT.md section 5.
/// Every external string that reaches a script must go through <see cref="WebBridge.JsStringLiteral"/>.
/// </summary>
public static class WebBridgeProtocol
{
    public const int MaxTokenLength = 8192;
    public const int MaxIdLength = 256;

    /// <summary>JWT-ish token sanity: bounded length, visible ASCII without cookie separators.</summary>
    private static bool ValidToken(string? s) =>
        s is { Length: > 0 and <= MaxTokenLength }
        && s.All(c => c > 0x20 && c < 0x7F && c != ';' && c != ',');

    public static string? MessageType(string? rawJson)
    {
        if (string.IsNullOrEmpty(rawJson)) return null;
        try
        {
            using var doc = JsonDocument.Parse(rawJson);
            var root = doc.RootElement;
            return root.ValueKind == JsonValueKind.Object
                && root.TryGetProperty("type", out var t)
                && t.ValueKind == JsonValueKind.String
                ? t.GetString()
                : null;
        }
        catch (JsonException)
        {
            return null;
        }
        catch (ArgumentException)
        {
            return null;
        }
        catch (InvalidOperationException)
        {
            // Lone surrogate string in raw JSON: JsonDocument parses, GetString throws.
            return null;
        }
    }

    public static WebBridgeMessage Parse(string? rawJson)
    {
        if (string.IsNullOrEmpty(rawJson)) return new WebBridgeMessage(WebBridgeMessageKind.Invalid);
        try
        {
            using var doc = JsonDocument.Parse(rawJson);
            var root = doc.RootElement;
            if (root.ValueKind != JsonValueKind.Object) return new WebBridgeMessage(WebBridgeMessageKind.Invalid);
            var type = root.TryGetProperty("type", out var t) && t.ValueKind == JsonValueKind.String ? t.GetString() : null;
            switch (type)
            {
                case "refresh":
                {
                    var idLiteral = RefreshIdLiteral(root);
                    return idLiteral == null
                        ? new WebBridgeMessage(WebBridgeMessageKind.Invalid)
                        : new WebBridgeMessage(WebBridgeMessageKind.Refresh, RefreshIdLiteral: idLiteral);
                }
                case "tokenUpdate":
                {
                    var access = root.TryGetProperty("access", out var a) && a.ValueKind == JsonValueKind.String ? a.GetString() : null;
                    var refresh = root.TryGetProperty("refresh", out var r) && r.ValueKind == JsonValueKind.String ? r.GetString() : null;
                    if (!ValidToken(access) || !ValidToken(refresh))
                    {
                        return new WebBridgeMessage(WebBridgeMessageKind.Invalid);
                    }
                    return new WebBridgeMessage(WebBridgeMessageKind.TokenUpdate, Access: access, Refresh: refresh);
                }
                case "logout":
                    return new WebBridgeMessage(WebBridgeMessageKind.Logout);
                default:
                    return new WebBridgeMessage(WebBridgeMessageKind.Invalid);
            }
        }
        catch (JsonException)
        {
            return new WebBridgeMessage(WebBridgeMessageKind.Invalid);
        }
        catch (ArgumentException)
        {
            return new WebBridgeMessage(WebBridgeMessageKind.Invalid);
        }
        catch (InvalidOperationException)
        {
            // JsonDocument accepts lone surrogates in raw JSON but GetString() throws for them.
            return new WebBridgeMessage(WebBridgeMessageKind.Invalid);
        }
    }

    public static bool IsRefreshMessage(string? rawJson) => Parse(rawJson).Kind == WebBridgeMessageKind.Refresh;

    /// <summary>
    /// Returns a JS literal for a refresh id (number → decimal, non-empty string → escaped string),
    /// or null when the id is missing/unsupported (the caller then skips the callback).
    /// </summary>
    public static string? RefreshIdLiteral(JsonElement root)
    {
        if (root.ValueKind != JsonValueKind.Object || !root.TryGetProperty("id", out var idEl)) return null;
        if (idEl.ValueKind == JsonValueKind.Number && idEl.TryGetInt64(out var numId))
        {
            return numId.ToString(CultureInfo.InvariantCulture);
        }
        if (idEl.ValueKind == JsonValueKind.String)
        {
            var s = idEl.GetString();
            if (s is { Length: > 0 and <= MaxIdLength }) return WebBridge.JsStringLiteral(s);
        }
        return null;
    }

    /// <summary>
    /// JSON payload posted to the page (via CoreWebView2.PostWebMessageAsJson) to resolve a pending
    /// frontend refresh promise: {type:'refreshResult', id, payload|null}. The bootstrap script
    /// listens for it inside its own closure instead of exposing a global resolver function.
    /// </summary>
    public static string RefreshResultMessageJson(string idLiteral, TokenPair? tokens)
    {
        var payload = tokens == null
            ? "null"
            : JsonSerializer.Serialize(new { access = tokens.Access, refresh = tokens.Refresh });
        // idLiteral is already a JSON literal (decimal or JsStringLiteral-escaped string).
        return $"{{\"type\":\"refreshResult\",\"id\":{idLiteral},\"payload\":{payload}}}";
    }
}

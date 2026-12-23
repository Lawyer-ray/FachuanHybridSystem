namespace Fachuan.Core;

/// <summary>
/// WebView2 origin allow-list used for navigation, new-window, frame and web-message source
/// checks. Pure Uri logic so it is cross-platform unit-testable (mirrors the Apple/Linux
/// origin policy tests).
/// </summary>
public static class OriginPolicy
{
    /// <summary>
    /// True when <paramref name="url"/> is an http(s) URL on the configured web origin, or the
    /// loopback alias (127.0.0.1 / localhost) on the same scheme and port when the web URL is
    /// itself loopback.
    /// </summary>
    public static bool IsAllowed(string? url, string? webUrl)
    {
        if (string.IsNullOrWhiteSpace(url) || string.IsNullOrWhiteSpace(webUrl)) return false;
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri)) return false;
        if (uri.Scheme != Uri.UriSchemeHttp && uri.Scheme != Uri.UriSchemeHttps) return false;
        if (!Uri.TryCreate(webUrl, UriKind.Absolute, out var web)) return false;
        if (web.Scheme != Uri.UriSchemeHttp && web.Scheme != Uri.UriSchemeHttps) return false;
        if (SameOrigin(uri, web)) return true;
        return IsLoopback(web.Host)
            && uri.Scheme == web.Scheme
            && uri.Port == web.Port
            && IsLoopbackAlias(uri.Host);
    }

    public static bool SameOrigin(Uri a, Uri b) =>
        a.Scheme == b.Scheme
        && string.Equals(a.Host, b.Host, StringComparison.OrdinalIgnoreCase)
        && a.Port == b.Port;

    /// <summary>True for 127.0.0.1 / localhost / ::1 (also used for the plain-http warning).</summary>
    public static bool IsLoopbackHost(string? host) => !string.IsNullOrEmpty(host) && IsLoopback(host!);

    /// <summary>Host name as returned by <see cref="Uri.Host"/> (IPv6 keeps its brackets).</summary>

    private static bool IsLoopback(string host) =>
        host.Equals("127.0.0.1", StringComparison.OrdinalIgnoreCase)
        || host.Equals("localhost", StringComparison.OrdinalIgnoreCase)
        || host.Equals("::1", StringComparison.OrdinalIgnoreCase)
        || host.Equals("[::1]", StringComparison.OrdinalIgnoreCase);

    /// <summary>Only the two IPv4 aliases are accepted across loopback hosts (not ::1).</summary>
    private static bool IsLoopbackAlias(string host) =>
        host.Equals("127.0.0.1", StringComparison.OrdinalIgnoreCase)
        || host.Equals("localhost", StringComparison.OrdinalIgnoreCase);
}

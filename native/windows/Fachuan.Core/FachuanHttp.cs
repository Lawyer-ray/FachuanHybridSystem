using System.Net;

namespace Fachuan.Core;

/// <summary>
/// Shared HTTP client factory for Fachuan.Core.
/// Uses <see cref="SocketsHttpHandler"/> with connection pooling and a smart proxy:
/// enterprise Windows proxies / PAC scripts are honoured for remote hosts, while
/// loopback and private LAN hosts bypass the system proxy (matching repo rules).
/// </summary>
public static class FachuanHttp
{
    public static HttpClient CreateClient(TimeSpan timeout)
    {
        var handler = new SocketsHttpHandler
        {
            PooledConnectionLifetime = TimeSpan.FromMinutes(10),
            PooledConnectionIdleTimeout = TimeSpan.FromMinutes(2),
            AutomaticDecompression = DecompressionMethods.GZip | DecompressionMethods.Deflate,
            UseProxy = true,
            Proxy = new LoopbackBypassProxy(HttpClient.DefaultProxy),
        };
        return new HttpClient(handler, disposeHandler: true)
        {
            Timeout = timeout,
        };
    }

    /// <summary>
    /// Returns true if the target host is loopback or a private RFC1918/link-local address
    /// that should bypass system proxies (e.g. local Clash / corporate proxy).
    /// </summary>
    public static bool ShouldBypassProxy(Uri destination)
    {
        if (destination.IsLoopback) return true;
        var host = destination.Host;
        if (string.Equals(host, "localhost", StringComparison.OrdinalIgnoreCase)
            || host.EndsWith(".local", StringComparison.OrdinalIgnoreCase))
        {
            return true;
        }
        if (IPAddress.TryParse(host, out var ip))
        {
            if (IPAddress.IsLoopback(ip)) return true;
            if (ip.AddressFamily == System.Net.Sockets.AddressFamily.InterNetwork)
            {
                var bytes = ip.GetAddressBytes();
                // 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16
                if (bytes[0] == 10) return true;
                if (bytes[0] == 172 && bytes[1] >= 16 && bytes[1] <= 31) return true;
                if (bytes[0] == 192 && bytes[1] == 168) return true;
                if (bytes[0] == 169 && bytes[1] == 254) return true;
            }
        }
        return false;
    }

    private sealed class LoopbackBypassProxy : IWebProxy
    {
        private readonly IWebProxy _inner;

        public LoopbackBypassProxy(IWebProxy inner) => _inner = inner;

        public ICredentials? Credentials
        {
            get => _inner.Credentials;
            set => _inner.Credentials = value;
        }

        public Uri? GetProxy(Uri destination) =>
            ShouldBypassProxy(destination) ? destination : _inner.GetProxy(destination);

        public bool IsBypassed(Uri host) =>
            ShouldBypassProxy(host) || _inner.IsBypassed(host);
    }
}

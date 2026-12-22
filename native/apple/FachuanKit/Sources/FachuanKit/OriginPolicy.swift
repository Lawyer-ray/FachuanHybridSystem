import Foundation

/// 页面 origin 判定（WebView 注入白名单的唯一判据）：scheme + host + 归一化端口。
///
/// 白名单 = Web 入口自身 origin；只有入口本身是回环地址时才额外放行 `127.0.0.1` / `localhost`
/// （本地联调）。生产入口是 https 公网域名，绝不放行本机端口。
public enum OriginPolicy {
    /// 归一化端口：`WKSecurityOrigin.port` 是非可选 Int（默认端口给 0 或 80/443），
    /// `URL.port` 对默认端口给 nil（或显式 80/443）——两者必须映射到同一个 key。
    public static func normalizedPort(scheme: String, port: Int?) -> Int? {
        guard let port, port != 0 else { return nil }
        if scheme == "http" && port == 80 { return nil }
        if scheme == "https" && port == 443 { return nil }
        return port
    }

    public static func key(scheme: String?, host: String?, port: Int?) -> String? {
        guard let scheme = scheme?.lowercased(), scheme == "http" || scheme == "https",
              let host = host?.lowercased(), !host.isEmpty else { return nil }
        if let port = normalizedPort(scheme: scheme, port: port) {
            return "\(scheme)://\(host):\(port)"
        }
        return "\(scheme)://\(host)"
    }

    public static func key(of url: URL) -> String? {
        key(scheme: url.scheme, host: url.host, port: url.port)
    }

    /// 仅放行本站发起的 Cloudflare Access 登录跳转，不扩大原生桥的 origin 白名单。
    public static func isAccessLogin(_ url: URL, for site: URL) -> Bool {
        guard site.scheme == "https", let siteHost = site.host?.lowercased(),
              url.scheme == "https", url.port == nil || url.port == 443,
              url.user == nil, url.password == nil,
              url.host?.lowercased().hasSuffix(".cloudflareaccess.com") == true else { return false }
        return url.path.lowercased() == "/cdn-cgi/access/login/\(siteHost)"
    }

    public static func isSiteAccessCookie(_ cookie: HTTPCookie, for site: URL) -> Bool {
        guard site.scheme == "https", cookie.isSecure, cookie.name == "CF_Authorization",
              cookie.domain.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: ".")) == site.host?.lowercased(),
              cookie.path == "/", !cookie.value.isEmpty else { return false }
        return cookie.expiresDate.map { $0 > Date() } ?? true
    }

    public static func isLoopback(_ url: URL) -> Bool {
        guard let host = url.host?.lowercased() else { return false }
        return host == "127.0.0.1" || host == "localhost" || host == "::1"
    }

    public static func allowedOrigins(for webURL: URL) -> Set<String> {
        var allowed: Set<String> = []
        if let own = key(of: webURL) { allowed.insert(own) }
        if isLoopback(webURL), let scheme = webURL.scheme?.lowercased() {
            let port = webURL.port ?? (scheme == "https" ? 443 : 80)
            if let alias = key(scheme: scheme, host: "127.0.0.1", port: port) {
                allowed.insert(alias)
            }
            if let alias = key(scheme: scheme, host: "localhost", port: port) {
                allowed.insert(alias)
            }
        }
        return allowed
    }

    public static func isAllowed(_ url: URL, allowed: Set<String>) -> Bool {
        guard let key = key(of: url) else { return false }
        return allowed.contains(key)
    }
}

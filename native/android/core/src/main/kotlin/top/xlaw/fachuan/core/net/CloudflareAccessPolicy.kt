package top.xlaw.fachuan.core.net

import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.Response

/**
 * Cloudflare Access 门禁判定与 Cookie 策略（与 Apple `OriginPolicy.swift` 同口径）。
 *
 * - 只认 HTTPS 站点跳转到 `https://<team>.cloudflareaccess.com/cdn-cgi/access/login/<siteHost>`；
 * - Cookie 只认站点精确域上的 `CF_Authorization`；
 * - 绝不把凭证或桥能力扩展到网关域或其它第三方域。
 */
object CloudflareAccessPolicy {
    const val ACCESS_COOKIE_NAME = "CF_Authorization"
    private const val CF_ACCESS_SUFFIX = ".cloudflareaccess.com"
    private const val ACCESS_LOGIN_PREFIX = "/cdn-cgi/access/login/"

    fun originOf(url: String): String? = url.toHttpUrlOrNull()?.let(::originOf)

    fun originOf(url: HttpUrl): String? {
        val scheme = url.scheme.lowercase()
        if (scheme != "http" && scheme != "https") return null
        if (url.username.isNotEmpty() || url.password.isNotEmpty()) return null
        val host = url.host.lowercase()
        if (host.isEmpty()) return null
        val defaultPort = if (scheme == "https") 443 else 80
        return if (url.port == defaultPort) "$scheme://$host" else "$scheme://$host:${url.port}"
    }

    fun isSameSiteHttps(url: HttpUrl, site: HttpUrl): Boolean = site.isHttps &&
        url.isHttps &&
        url.username.isEmpty() &&
        url.password.isEmpty() &&
        url.host.equals(site.host, ignoreCase = true) &&
        url.port == site.port

    /** 仅放行本站发起的 Cloudflare Access 登录跳转，不扩大原生桥的 origin 白名单。 */
    fun isAccessLogin(targetUrl: String, siteUrl: String): Boolean {
        val target = targetUrl.toHttpUrlOrNull() ?: return false
        val site = siteUrl.toHttpUrlOrNull() ?: return false
        return isAccessLogin(target, site)
    }

    fun isAccessLogin(target: HttpUrl, site: HttpUrl): Boolean {
        if (!site.isHttps || !target.isHttps) return false
        if (target.port != 443) return false
        if (target.username.isNotEmpty() || target.password.isNotEmpty()) return false
        val targetHost = target.host.lowercase()
        if (!targetHost.endsWith(CF_ACCESS_SUFFIX) || targetHost.length <= CF_ACCESS_SUFFIX.length) return false
        val siteHost = site.host.lowercase()
        return target.encodedPath.lowercase() == "$ACCESS_LOGIN_PREFIX$siteHost"
    }

    /** 判断一次 HTTP 响应是否被 Cloudflare Access 拦截（支持未跟随重定向和已跟随重定向两种链路）。 */
    fun isAccessChallenge(response: Response, siteUrl: String): Boolean {
        val site = siteUrl.toHttpUrlOrNull() ?: return false
        if (!site.isHttps) return false

        var current: Response? = response
        while (current != null) {
            if (isAccessLogin(current.request.url, site)) return true
            if (current.code in 300..399) {
                val location = current.header("Location")
                val target = location?.let { current.request.url.resolve(it) }
                if (target != null && isAccessLogin(target, site)) return true
            }
            current = current.priorResponse
        }
        return false
    }

    /** 从 Android `CookieManager.getCookie(...)` 返回的请求头串中提取 `CF_Authorization`。 */
    fun extractAccessCookie(cookieHeader: String?): String? {
        if (cookieHeader.isNullOrBlank()) return null
        for (part in cookieHeader.split(';')) {
            val idx = part.indexOf('=')
            if (idx <= 0) continue
            val name = part.substring(0, idx).trim()
            if (name == ACCESS_COOKIE_NAME) {
                val value = part.substring(idx + 1).trim()
                if (value.isNotEmpty()) return value
            }
        }
        return null
    }

    /**
     * 独立验证页导航决策：只允许本站 HTTPS 与首次由本站跳入的那一个 `*.cloudflareaccess.com` 网关。
     * 返回 `(allowed, discoveredGatewayOrigin)`。
     */
    fun decideVerificationNavigation(
        targetUrl: String,
        siteUrl: String,
        currentGatewayOrigin: String?,
    ): Pair<Boolean, String?> {
        val target = targetUrl.toHttpUrlOrNull() ?: return false to currentGatewayOrigin
        val site = siteUrl.toHttpUrlOrNull() ?: return false to currentGatewayOrigin
        if (!target.isHttps || !site.isHttps) return false to currentGatewayOrigin
        val targetOrigin = originOf(target) ?: return false to currentGatewayOrigin
        val siteOrigin = originOf(site) ?: return false to currentGatewayOrigin
        if (targetOrigin == siteOrigin) return true to currentGatewayOrigin
        if (currentGatewayOrigin == null && isAccessLogin(target, site)) {
            return true to targetOrigin
        }
        if (currentGatewayOrigin != null && targetOrigin == currentGatewayOrigin) {
            return true to currentGatewayOrigin
        }
        return false to currentGatewayOrigin
    }

    /** 验证页是否已经完成跳转并回到受保护原站业务路径（非 `/cdn-cgi/`）。 */
    fun isReturnedToProtectedSite(pageUrl: String, siteUrl: String): Boolean {
        val page = pageUrl.toHttpUrlOrNull() ?: return false
        val site = siteUrl.toHttpUrlOrNull() ?: return false
        if (!isSameSiteHttps(page, site)) return false
        return !page.encodedPath.lowercase().startsWith("/cdn-cgi/")
    }
}

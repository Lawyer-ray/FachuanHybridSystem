package top.xlaw.fachuan.data.net

import android.webkit.CookieManager
import okhttp3.Cookie
import okhttp3.CookieJar
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import top.xlaw.fachuan.core.net.CloudflareAccessPolicy

/** 隔离 Android `CookieManager` 以便单测纯 JVM 校验。 */
interface SiteCookieStore {
    fun getCookieHeader(url: String): String?
    fun setCookie(url: String, setCookieHeader: String)
    fun flush()
}

object AndroidWebViewCookieStore : SiteCookieStore {
    override fun getCookieHeader(url: String): String? = runCatching {
        CookieManager.getInstance().getCookie(url)
    }.getOrNull()

    override fun setCookie(url: String, setCookieHeader: String) {
        runCatching { CookieManager.getInstance().setCookie(url, setCookieHeader) }
    }

    override fun flush() {
        runCatching { CookieManager.getInstance().flush() }
    }
}

/**
 * 与 Android WebView `CookieManager` 共享站点级 Cloudflare Access Cookie（`CF_Authorization`）。
 *
 * 安全约束（与 Apple `OriginPolicy.isSiteAccessCookie` 同口径）：
 * - 仅对配置站点的同源 HTTPS 请求附带 `CF_Authorization`，绝不向 HTTP 或其他域泄露；
 * - 仅保存配置站点返回的 `Secure` `CF_Authorization` Cookie 并立即落盘（供后台 WorkManager 法院短信同步复用）。
 */
class WebViewCookieJar(siteUrl: String, private val cookieStore: SiteCookieStore = AndroidWebViewCookieStore) :
    CookieJar {
    private val siteHttpUrl: HttpUrl? = siteUrl.toHttpUrlOrNull()

    fun hasAccessCookie(): Boolean {
        val site = siteHttpUrl ?: return false
        if (!site.isHttps) return false
        val header = cookieStore.getCookieHeader(site.toString())
        return CloudflareAccessPolicy.extractAccessCookie(header) != null
    }

    override fun loadForRequest(url: HttpUrl): List<Cookie> {
        val site = siteHttpUrl ?: return emptyList()
        if (!CloudflareAccessPolicy.isSameSiteHttps(url, site)) return emptyList()
        val header = cookieStore.getCookieHeader(url.toString())
        val token = CloudflareAccessPolicy.extractAccessCookie(header) ?: return emptyList()
        return listOf(
            Cookie.Builder()
                .name(CloudflareAccessPolicy.ACCESS_COOKIE_NAME)
                .value(token)
                .domain(url.host)
                .path("/")
                .secure()
                .httpOnly()
                .build(),
        )
    }

    override fun saveFromResponse(url: HttpUrl, cookies: List<Cookie>) {
        val site = siteHttpUrl ?: return
        if (!CloudflareAccessPolicy.isSameSiteHttps(url, site)) return
        var wrote = false
        for (cookie in cookies) {
            if (cookie.name != CloudflareAccessPolicy.ACCESS_COOKIE_NAME) continue
            if (!cookie.secure || cookie.value.isEmpty()) continue
            if (!cookie.hostOnly && !url.host.equals(cookie.domain, ignoreCase = true)) continue
            cookieStore.setCookie(url.toString(), cookie.toString())
            wrote = true
        }
        if (wrote) cookieStore.flush()
    }
}

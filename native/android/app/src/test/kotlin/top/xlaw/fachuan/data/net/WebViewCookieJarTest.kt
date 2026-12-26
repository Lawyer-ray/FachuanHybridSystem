package top.xlaw.fachuan.data.net

import okhttp3.Cookie
import okhttp3.HttpUrl.Companion.toHttpUrl
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class WebViewCookieJarTest {
    private class FakeCookieStore : SiteCookieStore {
        val headers = mutableMapOf<String, String>()
        var flushCount = 0

        override fun getCookieHeader(url: String): String? {
            val host = url.toHttpUrl().host
            return headers[host]
        }

        override fun setCookie(url: String, setCookieHeader: String) {
            val host = url.toHttpUrl().host
            val pair = setCookieHeader.substringBefore(';')
            headers[host] = pair
        }

        override fun flush() {
            flushCount += 1
        }
    }

    @Test
    fun `loads CF_Authorization only for same-site https requests`() {
        val store = FakeCookieStore()
        store.headers["app.xlaw.top"] = "CF_AppSession=1; CF_Authorization=cf-jwt-token"
        val jar = WebViewCookieJar("https://app.xlaw.top", store)

        assertTrue(jar.hasAccessCookie())

        val sameSite = jar.loadForRequest("https://app.xlaw.top/api/v1/token/pair".toHttpUrl())
        assertEquals(1, sameSite.size)
        assertEquals("CF_Authorization", sameSite.first().name)
        assertEquals("cf-jwt-token", sameSite.first().value)

        // 不向 HTTP 或其他域泄露
        assertTrue(jar.loadForRequest("http://app.xlaw.top/api/v1/token/pair".toHttpUrl()).isEmpty())
        assertTrue(jar.loadForRequest("https://other.xlaw.top/api/v1/token/pair".toHttpUrl()).isEmpty())
    }

    @Test
    fun `saves only secure CF_Authorization for same-site https responses`() {
        val store = FakeCookieStore()
        val jar = WebViewCookieJar("https://app.xlaw.top", store)
        assertFalse(jar.hasAccessCookie())

        val cfCookie = Cookie.Builder()
            .name("CF_Authorization")
            .value("fresh-cf-token")
            .domain("app.xlaw.top")
            .path("/")
            .secure()
            .httpOnly()
            .build()
        val otherCookie = Cookie.Builder()
            .name("sessionid")
            .value("ignored")
            .domain("app.xlaw.top")
            .path("/")
            .secure()
            .build()

        jar.saveFromResponse("https://app.xlaw.top/api/v1/health".toHttpUrl(), listOf(cfCookie, otherCookie))
        assertTrue(jar.hasAccessCookie())
        assertEquals(1, store.flushCount)
        assertEquals(
            "fresh-cf-token",
            jar.loadForRequest("https://app.xlaw.top/api/v1/health".toHttpUrl()).first().value,
        )
    }
}

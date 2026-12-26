package top.xlaw.fachuan.core.net

import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CloudflareAccessPolicyTest {
    private val site = "https://app.xlaw.top"
    private val apiSite = "https://app.xlaw.top/api/v1"

    @Test
    fun `matches valid cloudflare access login redirect and rejects spoofing`() {
        val valid = "https://purple-lake-5b0b.cloudflareaccess.com/cdn-cgi/access/login/app.xlaw.top?kid=abc"
        assertTrue(CloudflareAccessPolicy.isAccessLogin(valid, site))
        assertTrue(CloudflareAccessPolicy.isAccessLogin(valid, apiSite))

        assertFalse(
            CloudflareAccessPolicy.isAccessLogin(
                "http://purple-lake-5b0b.cloudflareaccess.com/cdn-cgi/access/login/app.xlaw.top",
                site,
            ),
        )
        assertFalse(
            CloudflareAccessPolicy.isAccessLogin(
                "https://purple-lake-5b0b.cloudflareaccess.com:8443/cdn-cgi/access/login/app.xlaw.top",
                site,
            ),
        )
        assertFalse(
            CloudflareAccessPolicy.isAccessLogin(
                "https://purple-lake-5b0b.cloudflareaccess.com/cdn-cgi/access/login/other.xlaw.top",
                site,
            ),
        )
        assertFalse(
            CloudflareAccessPolicy.isAccessLogin(
                "https://cloudflareaccess.com/cdn-cgi/access/login/app.xlaw.top",
                site,
            ),
        )
        assertFalse(
            CloudflareAccessPolicy.isAccessLogin(
                "https://evil.cloudflareaccess.com.example.com/cdn-cgi/access/login/app.xlaw.top",
                site,
            ),
        )
        assertFalse(CloudflareAccessPolicy.isAccessLogin(valid, "http://127.0.0.1:8002/api/v1"))
    }

    @Test
    fun `detects 302 access challenge response without following redirects`() {
        val req = Request.Builder().url("https://app.xlaw.top/api/v1/token/pair").build()
        val res = Response.Builder()
            .request(req)
            .protocol(Protocol.HTTP_2)
            .code(302)
            .message("Found")
            .header(
                "Location",
                "https://purple-lake-5b0b.cloudflareaccess.com/cdn-cgi/access/login/app.xlaw.top?redirect_url=%2Fapi",
            )
            .body("".toResponseBody())
            .build()

        assertTrue(CloudflareAccessPolicy.isAccessChallenge(res, apiSite))
    }

    @Test
    fun `ignores non-access 302 redirects`() {
        val req = Request.Builder().url("https://app.xlaw.top/api/v1/health").build()
        val res = Response.Builder()
            .request(req)
            .protocol(Protocol.HTTP_2)
            .code(302)
            .message("Found")
            .header("Location", "https://app.xlaw.top/api/v1/health/")
            .body("".toResponseBody())
            .build()

        assertFalse(CloudflareAccessPolicy.isAccessChallenge(res, apiSite))
    }

    @Test
    fun `extracts CF_Authorization cookie value`() {
        assertEquals(
            "jwt-part-1.jwt-part-2",
            CloudflareAccessPolicy.extractAccessCookie(
                "CF_AppSession=abc; CF_Authorization=jwt-part-1.jwt-part-2; other=1",
            ),
        )
        assertNull(CloudflareAccessPolicy.extractAccessCookie("CF_AppSession=abc; CF_Authorization="))
        assertNull(CloudflareAccessPolicy.extractAccessCookie(null))
    }

    @Test
    fun `verification navigation locks to site and single discovered gateway`() {
        val gatewayLogin = "https://purple-lake-5b0b.cloudflareaccess.com/cdn-cgi/access/login/app.xlaw.top?kid=1"
        val (allow1, gw1) = CloudflareAccessPolicy.decideVerificationNavigation(gatewayLogin, site, null)
        assertTrue(allow1)
        assertEquals("https://purple-lake-5b0b.cloudflareaccess.com", gw1)

        val verifyCode = "https://purple-lake-5b0b.cloudflareaccess.com/cdn-cgi/access/verify-code/app.xlaw.top"
        val (allow2, gw2) = CloudflareAccessPolicy.decideVerificationNavigation(verifyCode, site, gw1)
        assertTrue(allow2)
        assertEquals(gw1, gw2)

        val otherGateway = "https://other.cloudflareaccess.com/cdn-cgi/access/login/app.xlaw.top"
        val (allow3, _) = CloudflareAccessPolicy.decideVerificationNavigation(otherGateway, site, gw1)
        assertFalse(allow3)

        val returnUrl = "https://app.xlaw.top/"
        val (allow4, _) = CloudflareAccessPolicy.decideVerificationNavigation(returnUrl, site, gw1)
        assertTrue(allow4)
        assertTrue(CloudflareAccessPolicy.isReturnedToProtectedSite(returnUrl, site))
        assertFalse(
            CloudflareAccessPolicy.isReturnedToProtectedSite("https://app.xlaw.top/cdn-cgi/access/authorized", site),
        )
    }

    @Test
    fun `error copy formats access verification required cleanly`() {
        assertEquals(
            ErrorCopy.ACCESS_VERIFICATION_REQUIRED,
            ErrorCopy.forLogin(ApiError.AccessVerificationRequired),
        )
        assertEquals(
            ErrorCopy.ACCESS_VERIFICATION_REQUIRED,
            ErrorCopy.forSession(ApiError.AccessVerificationRequired),
        )
    }
}

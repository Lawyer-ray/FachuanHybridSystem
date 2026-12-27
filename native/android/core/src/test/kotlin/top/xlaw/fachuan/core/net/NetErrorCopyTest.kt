package top.xlaw.fachuan.core.net

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.RegisterResponse

class NetErrorCopyTest {
    @Test
    fun login401IsCredentialErrorNotSessionExpired() {
        val e = ApiError.Http(401, """{"detail":"找不到指定凭据对应的有效用户"}""")
        assertEquals("用户名或密码错误", ErrorCopy.forLogin(e))
    }

    @Test
    fun session401StillMeansExpired() {
        assertEquals("登录已失效，请重新登录", ErrorCopy.forSession(ApiError.Http(401, "")))
        assertEquals("登录已失效，请重新登录", ErrorCopy.forSession(ApiError.Unauthorized))
    }

    @Test
    fun loginTransportFailureIsNetworkCopy() {
        assertEquals("网络连接失败，请稍后重试", ErrorCopy.forLogin(ApiError.Transport(java.io.IOException("x"))))
    }

    @Test
    fun networkFailureWithDraftKeptReusesSessionNetworkCopy() {
        assertEquals(
            "网络连接失败，请稍后重试，草稿已保留",
            ErrorCopy.NETWORK_FAILED_DRAFT_KEPT,
        )
        assertTrue(
            ErrorCopy.NETWORK_FAILED_DRAFT_KEPT.startsWith(
                ErrorCopy.forSession(ApiError.Transport(java.io.IOException("x"))),
            ),
        )
    }

    @Test
    fun login429WithRetryAfterCarriesSeconds() {
        assertEquals("请求过于频繁，请 7 秒后重试", ErrorCopy.forLogin(ApiError.Http(429, "", 7)))
        assertEquals("请求过于频繁，请稍后重试", ErrorCopy.forLogin(ApiError.Http(429, "")))
    }

    @Test
    fun registerSuccessApprovalNotice() {
        val out = ErrorCopy.classifyRegister(
            RegisterResponse(success = true, requiresApproval = true, message = "注册成功，请等待管理员审批后登录"),
        )
        assertTrue(out is ErrorCopy.RegisterOutcome.Ok)
        assertEquals("注册成功，请等待管理员审批后登录", (out as ErrorCopy.RegisterOutcome.Ok).notice)
        assertTrue(out.requiresApproval)
    }

    @Test
    fun registerHttp200SuccessFalseIsRejectedWithServerMessage() {
        val out = ErrorCopy.classifyRegister(
            RegisterResponse(success = false, requiresApproval = true, message = "注册信息无效或用户名已存在"),
        )
        assertTrue(out is ErrorCopy.RegisterOutcome.Rejected)
        assertEquals("注册信息无效或用户名已存在", (out as ErrorCopy.RegisterOutcome.Rejected).message)
    }

    @Test
    fun registerRejectedBlankMessageFallsBack() {
        val out = ErrorCopy.classifyRegister(RegisterResponse(success = false, message = ""))
        assertEquals("注册失败", (out as ErrorCopy.RegisterOutcome.Rejected).message)
    }
}

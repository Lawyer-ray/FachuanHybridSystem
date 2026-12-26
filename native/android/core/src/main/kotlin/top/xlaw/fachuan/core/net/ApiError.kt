package top.xlaw.fachuan.core.net

/** 统一的 API 错误（不携带响应体原文以外的东西；不记 token 与正文）。 */
sealed class ApiError(message: String) : Exception(message) {
    /** HTTP 非 2xx（body 已截断到安全长度，调用方不要原样回显给律师）。 */
    class Http(val status: Int, val body: String, val retryAfterSeconds: Int? = null) : ApiError("HTTP $status")

    /** 401 且刷新后仍失败；应触发登录失效。 */
    data object Unauthorized : ApiError("unauthorized")

    /** 被公网网关（Cloudflare Access）拦截，需先在独立无桥页面完成访问验证。 */
    data object AccessVerificationRequired : ApiError("access verification required")

    /** 网络/传输失败（超时、断网、DNS 等）。 */
    class Transport(cause: Throwable) : ApiError(cause.message ?: "network error")

    /** 响应无法解码。 */
    class Decode(cause: Throwable) : ApiError("invalid response")

    /** 请求被取消（用户停止 / 切换账号）。 */
    data object Cancelled : ApiError("cancelled")
}

inline fun <T> runApiCatching(block: () -> T): T {
    try {
        return block()
    } catch (e: ApiError) {
        throw e
    } catch (e: kotlinx.coroutines.CancellationException) {
        throw ApiError.Cancelled
    } catch (e: java.io.IOException) {
        throw ApiError.Transport(e)
    }
}

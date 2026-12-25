package top.xlaw.fachuan.core.net

import top.xlaw.fachuan.core.model.RegisterResponse

/**
 * 用户可见文案（纯函数，JVM 单测覆盖）。
 *
 * 契约（与 Apple `AppModel.describe` / `CopilotStore.errorMessage(for:)` 同口径）：
 * - 登录 `POST /token/pair` 返回 401 是**账号或密码错误**，不是「登录已失效」——
 *   后者只适用于已登录后的 `ApiError.Unauthorized`（刷新也失败、被 401 拒绝）。
 * - 注册接口用 HTTP 200 + `success=false` 表示业务失败（用户名已存在 / 密码不合规），
 *   必须把 `message` 原样展示给用户，不能当成注册成功。
 */
object ErrorCopy {
    const val LOGIN_FAILED = "用户名或密码错误"
    const val LOGIN_EXPIRED = "登录已失效，请重新登录"
    const val NETWORK_FAILED = "网络连接失败，请稍后重试"
    const val RATE_LIMITED = "请求过于频繁，请稍后重试"

    /** 登录接口错误（`token/pair` 的 401 就是凭据错误，不当成「登录失效」）。 */
    fun forLogin(error: Throwable): String = when (error) {
        is ApiError.Http -> when {
            error.status == 401 -> LOGIN_FAILED

            error.status == 429 && error.retryAfterSeconds != null ->
                "请求过于频繁，请 ${error.retryAfterSeconds} 秒后重试"

            error.status == 429 -> RATE_LIMITED

            else -> "登录失败（${error.status}）"
        }

        is ApiError.Unauthorized -> LOGIN_FAILED

        is ApiError.Transport -> NETWORK_FAILED

        is ApiError.Decode -> "服务端返回无法解析"

        is ApiError.Cancelled -> "已取消"

        else -> error.message ?: "登录失败"
    }

    /** 已登录态业务/流式错误（401 刷新也失败才是「登录已失效」）。 */
    fun forSession(error: Throwable): String = when (error) {
        is ApiError.Http -> when {
            error.status == 401 -> LOGIN_EXPIRED

            error.status == 429 && error.retryAfterSeconds != null ->
                "请求过于频繁，请 ${error.retryAfterSeconds} 秒后重试"

            error.status == 429 -> RATE_LIMITED

            else -> "请求失败（${error.status}）"
        }

        is ApiError.Unauthorized -> LOGIN_EXPIRED

        is ApiError.Transport -> NETWORK_FAILED

        is ApiError.Decode -> "服务端返回无法解析"

        is ApiError.Cancelled -> "已取消"

        else -> error.message ?: "操作失败"
    }

    /**
     * 注册结果判定：
     * - `success=true` → 成功，提示用 `message`（或按 `requires_approval` 兜底）；
     * - `success=false` → 业务拒绝，`message` 是后端给用户的拒绝原因（如「用户名至少3个字符」
     *   「注册信息无效或用户名已存在」「密码不符合安全要求：…」），必须作为错误展示。
     */
    sealed class RegisterOutcome {
        data class Ok(val requiresApproval: Boolean, val notice: String) : RegisterOutcome()
        data class Rejected(val message: String) : RegisterOutcome()
    }

    fun classifyRegister(resp: RegisterResponse): RegisterOutcome = if (resp.success) {
        val fallback =
            if (resp.requiresApproval) "注册申请已提交，待管理员审核通过后可登录" else "注册成功，请登录"
        RegisterOutcome.Ok(resp.requiresApproval, resp.message.ifBlank { fallback })
    } else {
        RegisterOutcome.Rejected(resp.message.ifBlank { "注册失败" })
    }
}

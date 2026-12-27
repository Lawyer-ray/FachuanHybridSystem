package top.xlaw.fachuan.core.net

import top.xlaw.fachuan.core.model.AgentStreamEvent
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
    const val ACCESS_VERIFICATION_REQUIRED = "请先完成 Cloudflare 访问验证，再返回操作"
    const val NETWORK_FAILED = "网络连接失败，请稍后重试"

    /** 创建会话前（Creating）网络不可用：明确告知网络原因并说明草稿已保留，不误导为「未确认会话是否已创建」。 */
    const val NETWORK_FAILED_DRAFT_KEPT = "$NETWORK_FAILED，草稿已保留"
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

        is ApiError.AccessVerificationRequired -> ACCESS_VERIFICATION_REQUIRED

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

        is ApiError.AccessVerificationRequired -> ACCESS_VERIFICATION_REQUIRED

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

    /** 流内 `error` 事件的通用中文兜底（未知/英文原文/空文案都不得原样透传）。 */
    const val STREAM_FAILED = "请求失败"

    /**
     * 流内 `error` 事件的用户可见文案：
     * - 稳定错误码优先（后端 `errors.ERROR_CODES` + 重生成/运行期专用码），永远给中文；
     * - 未知码退回服务端 `message`，但仅当它像一句给人看的中文（含 CJK）；
     *   纯英文/空串/与 code 同值（如 `unknown`、`Exceeded maximum output retries`）一律走中文兜底。
     */
    fun streamErrorText(event: AgentStreamEvent): String {
        val code = event.code?.trim()?.lowercase().orEmpty()
        val stable = stableStreamError(code)
        if (stable != null) return stable
        val message = event.message?.trim().orEmpty()
        if (isHumanReadableMessage(message, code)) return message
        return STREAM_FAILED
    }

    private fun stableStreamError(code: String): String? = when (code) {
        "duplicate_message" -> "该提问已提交，正在核对已有结果。"

        "rate_limited", "quota_exceeded" -> "当前使用人数较多，请稍后重试。"

        "turn_still_running" -> "上一轮仍在后台继续跑，请稍候再发，或刷新该会话查看结果。"

        "backend_unavailable" -> "Agent 运行时不可用，请联系管理员（详见服务端日志）"

        "context_overflow" -> "上下文已超出模型窗口，请先压缩上下文或新开会话"

        "auth_failed" -> "无法为当前用户签发工具访问凭证，请联系管理员"

        "capability_unsupported" -> "当前后端不支持该能力，请换一栏或改用支持的后端"

        "upstream_timeout" -> "上游模型响应超时，请稍后重试"

        "tool_args_invalid" -> "工具调用参数不合法，已回给模型重试"

        "session_not_found" -> "会话不存在或已删除，请刷新会话列表"

        "too_many_agents" -> "一次同时问的 agent 太多，请减少后重试"

        "backend_error" -> "模型服务异常，请稍后重试"

        "output_retries_exceeded" -> "模型多次尝试仍未产出有效回答，请稍后重试或换个问法"

        "tool_error" -> "工具调用失败，请稍后重试"

        "stream_failed" -> "流处理异常，请稍后重试"

        "pi_error" -> "模型调用失败，请稍后重试"

        "session_not_live" -> "本轮已结束，无法继续写入"

        "regenerate_multi_lane" -> "重生成一次只能跑一栏，请点具体那一栏"

        "regenerate_bad_mode" -> "不支持的重生成模式"

        "regenerate_target_missing" -> "找不到这条消息或它对应的提问"

        "regenerate_synthesis" -> "综合结论请在综合工具条里点「重新生成」"

        "regenerate_target_invalid" -> "续写需要一条已有正文的回答"

        // 后端 `AgentError` 的兜底码（`message` 常为 unknown / 英文原文）
        "unknown" -> "请求失败，请稍后重试"

        else -> null
    }

    /**
     * 上游 `message` 是否可直接给律师看：
     * - 必须含至少一个 CJK 字符（英文报错/码串/空串都不算人话）；
     * - 与 `code` 同值或明确是英文异常名时也拒绝。
     */
    internal fun isHumanReadableMessage(message: String, code: String): Boolean {
        if (message.isEmpty()) return false
        if (code.isNotEmpty() && message.equals(code, ignoreCase = true)) return false
        if (message.lowercase() == "unknown") return false
        return CJK.containsMatchIn(message)
    }

    private val CJK = Regex("[\\u4e00-\\u9fa5]")

    /** 手动压缩上下文的错误文案（409 回答中 / 400 后端不支持有专门说明）。 */
    fun compactError(error: Throwable): String = when (error) {
        is ApiError.Http -> when (error.status) {
            409 -> "当前会话正在回答中，请等本轮结束后再压缩上下文"
            400 -> "当前后端不支持压缩上下文"
            else -> forSession(error)
        }

        else -> forSession(error)
    }
}

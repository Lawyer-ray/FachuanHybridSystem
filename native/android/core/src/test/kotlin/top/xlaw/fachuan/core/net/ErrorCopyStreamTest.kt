package top.xlaw.fachuan.core.net

import org.junit.Assert.assertEquals
import org.junit.Test
import top.xlaw.fachuan.core.model.AgentStreamEvent

class ErrorCopyStreamTest {
    @Test
    fun streamErrorCodesUseStableCopy() {
        assertEquals(
            "该提问已提交，正在核对已有结果。",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "duplicate_message", message = "服务端原文")),
        )
        assertEquals(
            "当前使用人数较多，请稍后重试。",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "rate_limited")),
        )
        assertEquals(
            "当前使用人数较多，请稍后重试。",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "quota_exceeded")),
        )
        assertEquals(
            "上一轮仍在后台继续跑，请稍候再发，或刷新该会话查看结果。",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "turn_still_running")),
        )
        assertEquals(
            "Agent 运行时不可用，请联系管理员（详见服务端日志）",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "backend_unavailable")),
        )
        assertEquals(
            "上下文已超出模型窗口，请先压缩上下文或新开会话",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "context_overflow")),
        )
        assertEquals(
            "无法为当前用户签发工具访问凭证，请联系管理员",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "auth_failed")),
        )
    }

    @Test
    fun unknownCodeFallsBackToServerMessage() {
        assertEquals(
            "模型路由失败",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "other_code", message = "模型路由失败")),
        )
        assertEquals(
            "模型路由失败",
            ErrorCopy.streamErrorText(AgentStreamEvent(message = "模型路由失败")),
        )
    }

    @Test
    fun blankMessageFallsBackToGenericFailure() {
        assertEquals("请求失败", ErrorCopy.streamErrorText(AgentStreamEvent(code = "other_code", message = "")))
        assertEquals("请求失败", ErrorCopy.streamErrorText(AgentStreamEvent(type = "error")))
    }

    @Test
    fun compactBusyAndUnsupportedHaveDedicatedCopy() {
        assertEquals(
            "当前会话正在回答中，请等本轮结束后再压缩上下文",
            ErrorCopy.compactError(ApiError.Http(409, "")),
        )
        assertEquals("当前后端不支持压缩上下文", ErrorCopy.compactError(ApiError.Http(400, "")))
    }

    @Test
    fun compactOtherErrorsUseSessionCopy() {
        assertEquals(
            ErrorCopy.forSession(ApiError.Http(500, "")),
            ErrorCopy.compactError(ApiError.Http(500, "")),
        )
        assertEquals("登录已失效，请重新登录", ErrorCopy.compactError(ApiError.Unauthorized))
        assertEquals(
            "网络连接失败，请稍后重试",
            ErrorCopy.compactError(ApiError.Transport(java.io.IOException("x"))),
        )
    }
}

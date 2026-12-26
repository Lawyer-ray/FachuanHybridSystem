package top.xlaw.fachuan.core.net

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.AgentStreamEvent

/**
 * F-01 真实失败文案：稳定码永远给中文，未知/英文/空文案不得原样透传给律师。
 * 既有 `ErrorCopyStreamTest` 的断言仍须同时成立（见该文件）。
 */
class ErrorCopyStreamTextTest {
    @Test
    fun unknownAndBackendCodesMapToChineseCopy() {
        assertEquals("请求失败，请稍后重试", ErrorCopy.streamErrorText(AgentStreamEvent(code = "unknown")))
        assertEquals(
            "请求失败，请稍后重试",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "unknown", message = "unknown")),
        )
        assertEquals(
            "请求失败，请稍后重试",
            ErrorCopy.streamErrorText(
                AgentStreamEvent(code = "unknown", message = "Exceeded maximum output retries (1)"),
            ),
        )
        assertEquals(
            "模型服务异常，请稍后重试",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "backend_error", message = "backend_error")),
        )
        assertEquals(
            "模型多次尝试仍未产出有效回答，请稍后重试或换个问法",
            ErrorCopy.streamErrorText(
                AgentStreamEvent(
                    code = "output_retries_exceeded",
                    message = "Exceeded maximum output retries (1)",
                ),
            ),
        )
        assertEquals(
            "工具调用失败，请稍后重试",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "tool_error", message = "tool_error")),
        )
    }

    @Test
    fun regeneratedDedicatedCodesNeverLeakBackendStrings() {
        assertEquals(
            "重生成一次只能跑一栏，请点具体那一栏",
            ErrorCopy.streamErrorText(
                AgentStreamEvent(code = "regenerate_multi_lane", message = "regenerate_multi_lane"),
            ),
        )
        assertEquals(
            "找不到这条消息或它对应的提问",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "regenerate_target_missing")),
        )
        assertEquals(
            "综合结论请在综合工具条里点「重新生成」",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "regenerate_synthesis")),
        )
        assertEquals(
            "续写需要一条已有正文的回答",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "regenerate_target_invalid")),
        )
        assertEquals(
            "本轮已结束，无法继续写入",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "session_not_live")),
        )
        assertEquals(
            "模型调用失败，请稍后重试",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "pi_error")),
        )
        assertEquals(
            "流处理异常，请稍后重试",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "stream_failed")),
        )
        assertEquals(
            "不支持的重生成模式",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "regenerate_bad_mode")),
        )
    }

    @Test
    fun backendErrorRegistryCodesUseChineseCopy() {
        assertEquals(
            "当前后端不支持该能力，请换一栏或改用支持的后端",
            ErrorCopy.streamErrorText(
                AgentStreamEvent(code = "capability_unsupported", message = "capability_unsupported"),
            ),
        )
        assertEquals(
            "上游模型响应超时，请稍后重试",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "upstream_timeout", message = "upstream_timeout")),
        )
        assertEquals(
            "工具调用参数不合法，已回给模型重试",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "tool_args_invalid")),
        )
        assertEquals(
            "会话不存在或已删除，请刷新会话列表",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "session_not_found")),
        )
        assertEquals(
            "一次同时问的 agent 太多，请减少后重试",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "too_many_agents", message = "too_many_agents")),
        )
    }

    @Test
    fun codeIsCaseInsensitiveAndTrimmed() {
        assertEquals(
            "当前使用人数较多，请稍后重试。",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "  RATE_LIMITED ", message = "whatever")),
        )
        assertEquals(
            "请求失败，请稍后重试",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "UNKNOWN")),
        )
    }

    @Test
    fun unknownCodePassesThroughChineseServerMessageOnly() {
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
    fun unknownCodeRejectsEnglishAndCodeLikeMessages() {
        assertFalse(
            "英文原文不得透传",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "weird_code", message = "Exceeded maximum retries"))
                .contains("Exceeded"),
        )
        assertEquals(
            "请求失败",
            ErrorCopy.streamErrorText(
                AgentStreamEvent(code = "weird_code", message = "Exceeded maximum output retries (1)"),
            ),
        )
        assertEquals(
            "请求失败",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "weird_code", message = "weird_code")),
        )
        assertEquals(
            "请求失败",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "weird_code", message = "unknown")),
        )
        assertEquals(
            "请求失败",
            ErrorCopy.streamErrorText(AgentStreamEvent(code = "weird_code", message = "")),
        )
        assertEquals(
            "请求失败",
            ErrorCopy.streamErrorText(AgentStreamEvent(type = "error")),
        )
    }

    @Test
    fun humanReadableCheckRequiresCjk() {
        assertTrue(ErrorCopy.isHumanReadableMessage("模型路由失败", "other"))
        assertTrue(ErrorCopy.isHumanReadableMessage("上游超时，请重试", ""))
        assertFalse(ErrorCopy.isHumanReadableMessage("timeout", "timeout"))
        assertFalse(ErrorCopy.isHumanReadableMessage("unknown", "unknown"))
        assertFalse(ErrorCopy.isHumanReadableMessage("", "code"))
        assertFalse(ErrorCopy.isHumanReadableMessage("   ", "code"))
    }
}

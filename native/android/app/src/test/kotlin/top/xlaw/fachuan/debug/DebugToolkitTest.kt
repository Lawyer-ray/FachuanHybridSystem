package top.xlaw.fachuan.debug

import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Request
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.data.AppConfig
import top.xlaw.fachuan.store.BotUiState

class DebugToolkitTest {
    @Test
    fun `parser parses valid debug commands and rejects invalid inputs`() {
        assertEquals(
            DebugCommand.Login("alice", "s3cret"),
            DebugCommandParser.parse("login", mapOf("user" to "alice", "pass" to "s3cret")),
        )
        assertNull(DebugCommandParser.parse("login", mapOf("user" to "alice")))
        assertEquals(DebugCommand.Logout, DebugCommandParser.parse("logout", emptyMap()))
        assertEquals(
            DebugCommand.SetEnv(preset = "lan", lanHost = "192.168.1.10", restart = false),
            DebugCommandParser.parse(
                "set_env",
                mapOf("preset" to "lan", "host" to "192.168.1.10", "restart" to "false"),
            ),
        )
        assertEquals(DebugCommand.Nav("scope"), DebugCommandParser.parse("nav", mapOf("target" to "SCOPE")))
        assertEquals(
            DebugCommand.DeepLink("fachuan://case/42"),
            DebugCommandParser.parse("deeplink", mapOf("uri" to "fachuan://case/42")),
        )
        assertNull(DebugCommandParser.parse("deeplink", mapOf("uri" to "https://evil.example")))
        assertEquals(DebugCommand.Theme("dark"), DebugCommandParser.parse("theme", mapOf("mode" to "dark")))
        assertNull(DebugCommandParser.parse("theme", mapOf("mode" to "neon")))
        assertEquals(DebugCommand.Mock("approval"), DebugCommandParser.parse("mock", mapOf("kind" to "approval")))
        assertEquals(DebugCommand.ExpireToken, DebugCommandParser.parse("expire_token", emptyMap()))
        assertEquals(DebugCommand.ClearCache("all"), DebugCommandParser.parse("clear_cache", emptyMap()))
        assertEquals(DebugCommand.Hud(true), DebugCommandParser.parse("hud", mapOf("visible" to "true")))
        assertEquals(DebugCommand.Hud(false), DebugCommandParser.parse("hud", mapOf("visible" to "false")))
        assertEquals(DebugCommand.DumpState, DebugCommandParser.parse("dump_state", emptyMap()))
        assertNull(DebugCommandParser.parse("unknown_cmd", emptyMap()))
    }

    @Test
    fun `env preset resolves local emulator prod and lan hosts`() {
        assertEquals(DebugEnvStore.LOCAL_API to DebugEnvStore.LOCAL_WEB, DebugEnvStore.resolvePreset("local"))
        assertEquals(DebugEnvStore.EMULATOR_API to DebugEnvStore.EMULATOR_WEB, DebugEnvStore.resolvePreset("avd"))
        assertEquals(DebugEnvStore.PROD_API to DebugEnvStore.PROD_WEB, DebugEnvStore.resolvePreset("prod"))
        assertEquals(
            "http://192.168.1.50:8002/api/v1" to "http://192.168.1.50:5090",
            DebugEnvStore.resolvePreset("lan", "http://192.168.1.50/"),
        )
        assertNull(DebugEnvStore.resolvePreset("lan", "   "))
    }

    @Test
    fun `mock injector adds and clears only debug-mock items while preserving real messages`() {
        val realMessage = CopilotMessage(id = "real-1", role = ChatRole.User, content = "真实业务消息")
        var state = BotUiState(messages = listOf(realMessage))

        state = DebugMockInjector.apply(state, "approval")
        state = DebugMockInjector.apply(state, "question")
        state = DebugMockInjector.apply(state, "stream_error")
        state = DebugMockInjector.apply(state, "context_high")
        state = DebugMockInjector.apply(state, "offline")

        assertEquals(1, state.approvals.size)
        assertEquals(1, state.questions.size)
        assertEquals(2, state.messages.size)
        assertEquals(88, state.contextUsage?.percent)
        assertTrue(state.offline)

        state = DebugMockInjector.apply(state, "clear")
        assertTrue(state.approvals.isEmpty())
        assertTrue(state.questions.isEmpty())
        assertEquals(listOf(realMessage), state.messages)
        assertFalse(state.offline)
        assertNull(state.errorMessage)
    }

    @Test
    fun `net inspector detects sse streams and redacts sensitive query parameters`() {
        val sseReq = Request.Builder()
            .url("http://127.0.0.1:8002/api/v1/agent/sessions/s1/stream")
            .header("Accept", "text/event-stream")
            .build()
        val jsonReq = Request.Builder()
            .url("http://127.0.0.1:8002/api/v1/agent/sessions?limit=50&ticket=secret123&token=jwt456")
            .build()

        assertTrue(DebugNetInspector.isSseRequest(sseReq))
        assertFalse(DebugNetInspector.isSseRequest(jsonReq))

        val redacted = DebugNetInspector.redactUrlPath(
            "http://127.0.0.1:8002/api/v1/download?limit=50&ticket=one-time-secret&token=jwt-secret&safe=1".toHttpUrl(),
        )
        assertEquals("/api/v1/download?limit=50&ticket=***&token=***&safe=1", redacted)
        assertFalse(redacted.contains("one-time-secret"))
        assertFalse(redacted.contains("jwt-secret"))
    }

    @Test
    fun `diagnostic formatter never leaks message text or credentials`() {
        val secretBody = "高度机密当事人真实姓名与合同金额"
        val state = BotUiState(
            messages = listOf(CopilotMessage(id = "m1", role = ChatRole.User, content = secretBody)),
            errorMessage = "secret-error-detail",
        )
        val shell = DebugShellSnapshot(
            selectedTab = "bot",
            twoPane = true,
            drawerOpen = false,
            widthDp = 1100,
            heightDp = 687,
            isLandscape = true,
            webViewVersion = "133.0.0",
        )
        val json = DebugDiagnosticFormatter.format(AppConfig.fromBuildConfig(), state, shell)
        assertTrue(json.contains("\"twoPane\":true"))
        assertTrue(json.contains("\"widthDp\":1100"))
        assertTrue(json.contains("\"messageCount\":1"))
        assertFalse(json.contains(secretBody))
        assertFalse(json.contains("secret-error-detail"))
    }
}

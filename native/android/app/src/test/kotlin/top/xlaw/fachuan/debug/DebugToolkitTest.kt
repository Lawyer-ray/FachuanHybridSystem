package top.xlaw.fachuan.debug

import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Request
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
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
        assertEquals(DebugCommand.WebReload, DebugCommandParser.parse("web_reload", emptyMap()))
        assertEquals(DebugCommand.WebProbe, DebugCommandParser.parse("web_probe", emptyMap()))
        assertEquals(DebugCommand.DumpState, DebugCommandParser.parse("dump_state", emptyMap()))
        assertEquals(DebugCommand.UiTree, DebugCommandParser.parse("ui_tree", emptyMap()))
        assertEquals(
            DebugCommand.TapTag(query = "bot.composer.input", performClick = false),
            DebugCommandParser.parse("tap_tag", mapOf("query" to "bot.composer.input")),
        )
        assertEquals(
            DebugCommand.TapTag(query = "shell.settings", performClick = true),
            DebugCommandParser.parse("tap", mapOf("target" to "shell.settings", "click" to "true")),
        )
        assertNull(DebugCommandParser.parse("tap_tag", emptyMap()))
        assertEquals(DebugCommand.Jank(reset = false), DebugCommandParser.parse("jank", emptyMap()))
        assertEquals(DebugCommand.Jank(reset = true), DebugCommandParser.parse("jank", mapOf("reset" to "true")))
        assertNull(DebugCommandParser.parse("unknown_cmd", emptyMap()))
    }

    @Test
    fun `set_env keeps default restart true and delays restart to deliver sync ack (N-R9-01)`() {
        // 不传 restart 时默认仍为 true（wifi set_env preset=lan host=... 仍重启生效）
        assertEquals(
            DebugCommand.SetEnv(preset = "lan", lanHost = "192.168.1.10", restart = true),
            DebugCommandParser.parse("set_env", mapOf("preset" to "lan", "host" to "192.168.1.10")),
        )
        // 回执先返回、进程重启延后：延迟窗口须 >0 且小于 emitAndAwait 的 3.5s 超时
        assertTrue(SET_ENV_RESTART_DELAY_MS > 0L)
        assertTrue(SET_ENV_RESTART_DELAY_MS < 3_500L)
    }

    @Test
    fun `auth guard classifies every high-risk command and keeps only read-only ones token-free`() {
        // 安全审计 C-02：写状态 / 驱动界面 / 注入内容 / 可点击指令一律高危
        val highRisk = listOf(
            DebugCommand.SetEnv(preset = "lan", lanHost = "10.0.0.1"),
            DebugCommand.Login("u", "p"),
            DebugCommand.Logout,
            DebugCommand.ClearCache("all"),
            DebugCommand.Nav("debug"),
            DebugCommand.DeepLink("fachuan://case/42"),
            DebugCommand.Share("text"),
            DebugCommand.Theme("dark"),
            DebugCommand.Mock("approval"),
            DebugCommand.ExpireToken,
            DebugCommand.Hud(true),
            DebugCommand.WebReload,
            DebugCommand.TapTag("approval.approve", performClick = true),
            DebugCommand.Jank(reset = true),
        )
        highRisk.forEach { assertTrue("应判高危: $it", DebugAuthGuard.isHighRisk(it)) }

        // 只读白名单：仅返回状态 / 坐标 / 视口，不改变应用状态
        val readOnly = listOf(
            DebugCommand.DumpState,
            DebugCommand.UiTree,
            DebugCommand.WebProbe,
            DebugCommand.TapTag("bot.composer.input", performClick = false),
            DebugCommand.Jank(reset = false),
        )
        readOnly.forEach { assertFalse("应保持只读免 token: $it", DebugAuthGuard.isHighRisk(it)) }

        assertTrue(DebugAuthGuard.verifyToken("sample-debug-token-01", "sample-debug-token-01"))
        assertTrue(DebugAuthGuard.verifyToken("  sample-debug-token-01 \n", "sample-debug-token-01"))
        assertFalse(DebugAuthGuard.verifyToken(null, "sample-debug-token-01"))
        assertFalse(DebugAuthGuard.verifyToken("", "sample-debug-token-01"))
        assertFalse(DebugAuthGuard.verifyToken("wrong-token", "sample-debug-token-01"))
    }

    @Test
    fun `external broadcast rejects high-risk commands without token and accepts with matching token`() {
        val expected = "expected-debug-token-01"
        val highRisk = listOf(
            DebugCommand.TapTag("approval.approve", performClick = true),
            DebugCommand.Mock("approval"),
            DebugCommand.Share("draft"),
            DebugCommand.DeepLink("fachuan://case/42"),
            DebugCommand.ExpireToken,
            DebugCommand.Nav("settings"),
        )
        highRisk.forEach { command ->
            assertFalse(DebugAuthGuard.authorize(command, null, expected))
            assertFalse(DebugAuthGuard.authorize(command, "wrong-token", expected))
            assertTrue(DebugAuthGuard.authorize(command, expected, expected))
        }
        // 只读指令广播入口免 token
        listOf(DebugCommand.DumpState, DebugCommand.UiTree, DebugCommand.WebProbe).forEach { command ->
            assertTrue(DebugAuthGuard.authorize(command, null, expected))
        }
        // tap_tag 只有 click=true 需要 token
        assertTrue(
            DebugAuthGuard.authorize(DebugCommand.TapTag("bot.composer.send", performClick = false), null, expected),
        )
    }

    @Test
    fun `deeplink entry requires token even for commands that are read-only over broadcast`() {
        val expected = "expected-debug-token-01"
        val entry = DebugAuthGuard.Entry.DEEP_LINK
        listOf(
            DebugCommand.Nav("scope"),
            DebugCommand.Mock("approval"),
            DebugCommand.Mock("clear"),
            DebugCommand.DumpState,
            DebugCommand.TapTag("bot.composer.input", performClick = false),
            DebugCommand.Jank(reset = false),
        ).forEach { command ->
            assertTrue(DebugAuthGuard.requiresToken(command, entry))
            assertFalse(DebugAuthGuard.authorize(command, null, expected, entry))
            assertTrue(DebugAuthGuard.authorize(command, expected, expected, entry))
        }
        // 广播入口仍需区分高危/只读
        assertFalse(DebugAuthGuard.requiresToken(DebugCommand.DumpState, DebugAuthGuard.Entry.BROADCAST))
        assertTrue(DebugAuthGuard.requiresToken(DebugCommand.Mock("approval"), DebugAuthGuard.Entry.BROADCAST))
    }

    @Test
    fun `tap tag matching only allows exact test tag so fuzzy click cannot hit neighboring nodes`() {
        assertEquals(0, DebugUiTreeInspector.exactTagMatchScore("approval.approve", "approval.approve"))
        assertNull(DebugUiTreeInspector.exactTagMatchScore("approval.approve", "approval"))
        assertNull(DebugUiTreeInspector.exactTagMatchScore("approval.approve", "app"))
        assertNull(DebugUiTreeInspector.exactTagMatchScore("shell/approval.approve", "approval.approve"))
        assertNull(DebugUiTreeInspector.exactTagMatchScore("", ""))
        assertNull(DebugUiTreeInspector.exactTagMatchScore("", "approval"))
    }

    @Test
    fun `preserveDebugMocks retains injected mock items across session switch and history load`() {
        var previous = BotUiState()
        previous = DebugMockInjector.apply(previous, "approval")
        previous = DebugMockInjector.apply(previous, "question")
        previous = DebugMockInjector.apply(previous, "stream_error")

        val realMsg = CopilotMessage(id = "real-42", role = ChatRole.Assistant, content = "真实历史消息")
        val nextReset = BotUiState(
            currentSessionId = "s-real",
            messages = listOf(realMsg),
            approvals = emptyList(),
            questions = emptyList(),
            errorMessage = null,
        )

        val merged = preserveDebugMocksInternal(previous, nextReset)
        assertEquals(1, merged.approvals.size)
        assertEquals(1, merged.questions.size)
        assertEquals(2, merged.messages.size)
        assertTrue(merged.messages.any { it.id == "real-42" })
        assertTrue(merged.messages.any { it.id.startsWith(DebugMockInjector.MOCK_PREFIX) })
        assertEquals(previous.errorMessage, merged.errorMessage)
    }

    @Test
    fun `web probe unquotes evaluateJavascript json payload cleanly`() {
        assertEquals("{\"mounted\":false}", DebugWebProbeFormatter.unquoteJsJson(null))
        assertEquals("{\"mounted\":false}", DebugWebProbeFormatter.unquoteJsJson("null"))
        assertEquals(
            "{\"mounted\":true,\"innerWidth\":1137,\"dark\":true}",
            DebugWebProbeFormatter.unquoteJsJson(
                "\"{\\\"mounted\\\":true,\\\"innerWidth\\\":1137,\\\"dark\\\":true}\"",
            ),
        )
    }

    @Test
    fun `env preset resolves local emulator and lan but never product domain`() {
        assertEquals(DebugEnvStore.LOCAL_API to DebugEnvStore.LOCAL_WEB, DebugEnvStore.resolvePreset("local"))
        assertEquals(DebugEnvStore.EMULATOR_API to DebugEnvStore.EMULATOR_WEB, DebugEnvStore.resolvePreset("avd"))
        // C-15：Debug 包禁止连生产域，prod/release 预设已移除。
        assertNull(DebugEnvStore.resolvePreset("prod"))
        assertNull(DebugEnvStore.resolvePreset("release"))
        assertEquals(
            "http://192.168.1.50:8002/api/v1" to "http://192.168.1.50:5090",
            DebugEnvStore.resolvePreset("lan", "http://192.168.1.50/"),
        )
        assertNull(DebugEnvStore.resolvePreset("lan", "   "))
        // C-05：LAN 预设只允许私网/回环主机，公网域名/公网 IP 直接拒绝。
        assertNull(DebugEnvStore.resolvePreset("lan", "app.xlaw.top"))
        assertNull(DebugEnvStore.resolvePreset("lan", "8.8.8.8"))
    }

    @Test
    fun `override validation rejects plaintext public http and bad url shapes`() {
        // 合法：回环 http、模拟器网关 http、RFC1918 私网 http。
        assertNull(DebugEnvStore.validateOverride(DebugEnvStore.LOCAL_API, DebugEnvStore.LOCAL_WEB))
        assertNull(DebugEnvStore.validateOverride(DebugEnvStore.EMULATOR_API, DebugEnvStore.EMULATOR_WEB))
        assertNull(DebugEnvStore.validateOverride("http://192.168.1.50:8002/api/v1", "http://192.168.1.50:5090"))
        assertNull(DebugEnvStore.validateOverride("http://10.0.0.5:8002/api/v1", "http://172.16.1.2:5090"))

        // C-15：Debug 包禁止连接生产域（即使 HTTPS 也拒绝），防止真实账号 token 落到联调包/调试桥。
        assertNotNull(DebugEnvStore.validateOverride(DebugEnvStore.PROD_API, DebugEnvStore.PROD_WEB))
        assertNotNull(DebugEnvStore.validateOverride(DebugEnvStore.PROD_API, DebugEnvStore.LOCAL_WEB))
        assertNotNull(DebugEnvStore.validateOverride(DebugEnvStore.LOCAL_API, DebugEnvStore.PROD_WEB))
        assertNotNull(DebugEnvStore.validateOverride("https://APP.xlaw.top./api/v1", "https://app.xlaw.top"))
        assertNotNull(DebugEnvStore.validateOverride("https://app.xlaw.top/api/v1", "http://127.0.0.1:5090"))

        // 拒绝：公网明文 http（API 或 Web 任一）、userinfo、query/fragment、非 http(s) scheme、空 host。
        assertNotNull(DebugEnvStore.validateOverride("http://app.xlaw.top/api/v1", DebugEnvStore.PROD_WEB))
        assertNotNull(DebugEnvStore.validateOverride(DebugEnvStore.PROD_API, "http://app.xlaw.top"))
        assertNotNull(DebugEnvStore.validateOverride("http://8.8.8.8:8002/api/v1", "https://app.xlaw.top"))
        // 形似内网前缀的普通域名不是内网地址，同样按公网明文 http 拒绝。
        assertNotNull(
            DebugEnvStore.validateOverride(
                "http://127.evil.example:8002/api/v1",
                "https://app.xlaw.top",
            ),
        )
        assertNotNull(DebugEnvStore.validateOverride("http://fc-host.example:8002/api/v1", "https://app.xlaw.top"))
        assertNotNull(
            DebugEnvStore.validateOverride(
                "https://user:pw@app.xlaw.top/api/v1", // pragma: allowlist secret（测试 URL userinfo，非真实凭据）
                DebugEnvStore.PROD_WEB,
            ),
        )
        assertNotNull(DebugEnvStore.validateOverride("https://app.xlaw.top/api/v1?x=1", DebugEnvStore.PROD_WEB))
        assertNotNull(DebugEnvStore.validateOverride("https://app.xlaw.top/api/v1#f", DebugEnvStore.PROD_WEB))
        assertNotNull(DebugEnvStore.validateOverride("ftp://app.xlaw.top", DebugEnvStore.PROD_WEB))
        assertNotNull(DebugEnvStore.validateOverride("", DebugEnvStore.PROD_WEB))
        assertNotNull(DebugEnvStore.validateOverride("https://app.xlaw.top/api/v1", "not a url"))
    }

    @Test
    fun `decide set env returns success without issue when validation passes`() {
        // N-R8-02 回归：validateOverride 通过返回 null 时，issue 必须为 null（此前 elvis 把它改写为「无效环境参数」→ 恒 invalid_env）。
        val local = DebugEnvStore.decideSetEnv(
            preset = "local",
            lanHost = null,
            apiBaseUrl = null,
            webBaseUrl = null,
        )
        assertEquals(DebugEnvStore.LOCAL_API to DebugEnvStore.LOCAL_WEB, local.resolved)
        assertNull(local.issue)

        val pair = DebugEnvStore.decideSetEnv(
            preset = null,
            lanHost = null,
            apiBaseUrl = "http://10.0.0.5:8002/api/v1",
            webBaseUrl = "http://10.0.0.5:5090",
        )
        assertEquals("http://10.0.0.5:8002/api/v1" to "http://10.0.0.5:5090", pair.resolved)
        assertNull(pair.issue)

        val lan = DebugEnvStore.decideSetEnv(
            preset = "lan",
            lanHost = "192.168.1.10",
            apiBaseUrl = null,
            webBaseUrl = null,
        )
        assertEquals("http://192.168.1.10:8002/api/v1" to "http://192.168.1.10:5090", lan.resolved)
        assertNull(lan.issue)

        // 任何成功决策都必须满足 succeeded=true（旧实现在这里恒 false，导致 set_env 恒报 invalid_env）。
        listOf(local, pair, lan).forEach { decision ->
            assertNotNull(decision.resolved)
            assertTrue(decision.resolved != null && decision.issue == null)
            assertTrue(decision.succeeded)
        }
    }

    @Test
    fun `decide set env rejects missing pair and invalid urls with non null issue`() {
        // api 单传（无 web、无 preset）→ 解析失败
        val apiOnly = DebugEnvStore.decideSetEnv(
            preset = null,
            lanHost = null,
            apiBaseUrl = DebugEnvStore.LOCAL_API,
            webBaseUrl = null,
        )
        assertNull(apiOnly.resolved)
        assertNotNull(apiOnly.issue)
        assertFalse(apiOnly.succeeded)

        val webOnly = DebugEnvStore.decideSetEnv(
            preset = null,
            lanHost = null,
            apiBaseUrl = null,
            webBaseUrl = DebugEnvStore.LOCAL_WEB,
        )
        assertNull(webOnly.resolved)
        assertNotNull(webOnly.issue)

        // 非法 URL（公网明文 http）→ 已解析但校验失败，issue 非空
        val badHttp = DebugEnvStore.decideSetEnv(
            preset = null,
            lanHost = null,
            apiBaseUrl = "http://8.8.8.8:8002/api/v1",
            webBaseUrl = "http://8.8.8.8:5090",
        )
        assertNotNull(badHttp.resolved)
        assertNotNull(badHttp.issue)
        assertFalse(badHttp.succeeded)

        // 生产域 / 已移除 preset / LAN 公网主机 → 失败且 issue 非空
        val prodPreset = DebugEnvStore.decideSetEnv("prod", null, null, null)
        assertNull(prodPreset.resolved)
        assertNotNull(prodPreset.issue)

        val prodPair = DebugEnvStore.decideSetEnv(
            preset = null,
            lanHost = null,
            apiBaseUrl = DebugEnvStore.PROD_API,
            webBaseUrl = DebugEnvStore.PROD_WEB,
        )
        assertNotNull(prodPair.issue)

        val badLan = DebugEnvStore.decideSetEnv("lan", "8.8.8.8", null, null)
        assertNull(badLan.resolved)
        assertNotNull(badLan.issue)
    }

    @Test
    fun `stale invalid override falls back to build config defaults`() {
        val fallback = AppConfig(apiBaseUrl = DebugEnvStore.LOCAL_API, webBaseUrl = DebugEnvStore.LOCAL_WEB)
        // 历史遗留的明文公网覆盖被忽略（fail-closed）→ 回落默认配置。
        assertEquals(
            fallback,
            DebugEnvStore.resolveOverride("http://app.xlaw.top/api/v1", "http://app.xlaw.top", fallback),
        )
        assertEquals(
            fallback,
            DebugEnvStore.resolveOverride("https://app.xlaw.top/api/v1", "https://app.xlaw.top?x=1", fallback),
        )
        // C-15：历史遗留的生产域覆写（即使 HTTPS 合法形状）也必须忽略并回落本地默认，不能再把 Debug 包指向线上。
        assertEquals(
            fallback,
            DebugEnvStore.resolveOverride(DebugEnvStore.PROD_API, DebugEnvStore.PROD_WEB, fallback),
        )
        // 缺失任一项也不采用。
        assertEquals(fallback, DebugEnvStore.resolveOverride(null, DebugEnvStore.PROD_WEB, fallback))
        // 合法覆写生效并去掉尾斜杠。
        assertEquals(
            AppConfig(apiBaseUrl = DebugEnvStore.LOCAL_API, webBaseUrl = DebugEnvStore.LOCAL_WEB),
            DebugEnvStore.resolveOverride("${DebugEnvStore.LOCAL_API}/", "${DebugEnvStore.LOCAL_WEB}/", fallback),
        )
    }

    @Test
    fun `debug network security config keeps cleartext off globally and only allows loopback`() {
        val xml = java.io.File("src/debug/res/xml/network_security_config.xml").readText()
        assertTrue(xml.contains("""<base-config cleartextTrafficPermitted="false" />"""))
        assertTrue(xml.contains("""<domain-config cleartextTrafficPermitted="true">"""))
        assertTrue(xml.contains(">127.0.0.1</domain>"))
        assertTrue(xml.contains(">localhost</domain>"))
        assertTrue(xml.contains(">10.0.2.2</domain>"))
        assertFalse(xml.contains("""<base-config cleartextTrafficPermitted="true" />"""))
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
        // 真机 R2 N-08：clear 必须同时重置 contextUsage（清后不能仍显示模拟 88%/96% 徽标）
        assertNull(state.contextUsage)
    }

    @Test
    fun `mock injector clear resets critical context usage too`() {
        var state = BotUiState()
        state = DebugMockInjector.apply(state, "context_critical")
        assertEquals(96, state.contextUsage?.percent)
        state = DebugMockInjector.apply(state, "clear")
        assertNull(state.contextUsage)
    }

    @Test
    fun `net inspector tracks sse timeline detects loopback and redacts query params`() {
        DebugNetInspector.clear()
        val sseReq = Request.Builder()
            .url("http://127.0.0.1:8002/api/v1/agent/sessions/s1/stream")
            .header("Accept", "text/event-stream")
            .build()
        val jsonReq = Request.Builder()
            .url("http://127.0.0.1:8002/api/v1/agent/sessions?limit=50&ticket=secret123&token=jwt456")
            .build()

        assertTrue(DebugNetInspector.isSseRequest(sseReq))
        assertFalse(DebugNetInspector.isSseRequest(jsonReq))
        assertTrue(DebugNetInspector.isLoopbackHost("127.0.0.1"))
        assertTrue(DebugNetInspector.isLoopbackHost("localhost"))
        assertFalse(DebugNetInspector.isLoopbackHost("app.xlaw.top"))

        val redacted = DebugNetInspector.redactUrlPath(
            "http://127.0.0.1:8002/api/v1/download?limit=50&ticket=one-time-secret&token=jwt-secret&safe=1".toHttpUrl(),
        )
        assertEquals("/api/v1/download?limit=50&ticket=***&token=***&safe=1", redacted)
        assertFalse(redacted.contains("one-time-secret"))
        assertFalse(redacted.contains("jwt-secret"))

        DebugNetInspector.onSseStart("run-1")
        DebugNetInspector.onSseEvent("run-1", "delta")
        DebugNetInspector.onSseEvent("run-1", "delta")
        DebugNetInspector.onSseEvent("run-1", "done")
        DebugNetInspector.onSseEnd("run-1", "completed")

        val sse = DebugNetInspector.sseRecords.value.first()
        assertEquals("run-1", sse.runId)
        assertEquals(3, sse.frameCount)
        assertEquals(2, sse.eventCounts["delta"])
        assertEquals(1, sse.eventCounts["done"])
        assertEquals("completed", sse.status)
        DebugNetInspector.clear()
    }

    @Test
    fun `web inspector strips query strings and caps ring buffer`() {
        DebugWebInspector.clear()
        DebugWebInspector.record("error", "main code=-6 127.0.0.1/api?ticket=secret999", isError = true)
        val first = DebugWebInspector.records.value.first()
        assertEquals("error", first.kind)
        assertEquals("main code=-6 127.0.0.1/api", first.detail)
        assertFalse(first.detail.contains("secret999"))
        assertTrue(first.isError)
        DebugWebInspector.clear()
    }

    @Test
    fun `jank tracker buckets janky frames by ui state and resets cleanly`() {
        DebugJankTracker.setRefreshRateForTest(60f)
        DebugJankTracker.reset()
        DebugJankTracker.recordFrame(10_000_000L, "bot/2P")
        DebugJankTracker.recordFrame(24_000_000L, "bot/2P/SSE")
        DebugJankTracker.recordFrame(750_000_000L, "bot/2P/Drawer")

        val summary = DebugJankTracker.summary.value
        assertEquals(3L, summary.totalFrames)
        assertEquals(2L, summary.jankyFrames)
        assertEquals(1L, summary.frozenFrames)
        assertEquals(750, summary.worstFrameMs)
        assertEquals(1L, summary.stateJanks["bot/2P/SSE"])
        assertEquals(1L, summary.stateJanks["bot/2P/Drawer"])
        assertTrue(DebugJankTracker.formatJson().contains("\"bot/2P/SSE\":1"))

        DebugJankTracker.reset()
        assertEquals(0L, DebugJankTracker.summary.value.totalFrames)
        assertEquals(60f, DebugJankTracker.summary.value.refreshRateHz)
    }

    @Test
    fun `jankThresholdFollowsRefreshRate`() {
        assertEquals(16_666_667L, jankThresholdNsForRefreshRate(60f))
        assertEquals(8_333_333L, jankThresholdNsForRefreshRate(120f))
        assertEquals(DebugJankTracker.DEFAULT_JANK_THRESHOLD_NS, jankThresholdNsForRefreshRate(0f))
        assertEquals(DebugJankTracker.DEFAULT_JANK_THRESHOLD_NS, jankThresholdNsForRefreshRate(-1f))
        assertEquals(DebugJankTracker.DEFAULT_JANK_THRESHOLD_NS, jankThresholdNsForRefreshRate(Float.NaN))

        DebugJankTracker.setRefreshRateForTest(120f)
        DebugJankTracker.reset()
        DebugJankTracker.recordFrame(10_000_000L, "bot/2P/SSE")
        var summary = DebugJankTracker.summary.value
        assertEquals(1L, summary.totalFrames)
        assertEquals(1L, summary.jankyFrames)
        assertEquals(1L, summary.stateJanks["bot/2P/SSE"])
        assertEquals(120f, summary.refreshRateHz)
        assertEquals(8.33, summary.jankThresholdMs, 0.01)

        DebugJankTracker.setRefreshRateForTest(60f)
        DebugJankTracker.reset()
        assertEquals(60f, DebugJankTracker.summary.value.refreshRateHz)
        DebugJankTracker.recordFrame(10_000_000L, "bot/2P/SSE")
        summary = DebugJankTracker.summary.value
        assertEquals(1L, summary.totalFrames)
        assertEquals(0L, summary.jankyFrames)
        assertEquals(16.67, summary.jankThresholdMs, 0.01)

        DebugJankTracker.recordFrame(10_000_000L, "bot/2P/SSE", thresholdNs = jankThresholdNsForRefreshRate(120f))
        summary = DebugJankTracker.summary.value
        assertEquals(2L, summary.totalFrames)
        assertEquals(1L, summary.jankyFrames)
        assertEquals(1L, summary.stateJanks["bot/2P/SSE"])

        val json = DebugJankTracker.formatJson()
        assertTrue(json.contains("\"refreshRateHz\":60.0"))
        assertTrue(json.contains("\"jankThresholdMs\":16.67"))

        DebugJankTracker.setRefreshRateForTest(120f)
        val json120 = DebugJankTracker.formatJson()
        assertTrue(json120.contains("\"refreshRateHz\":120.0"))
        assertTrue(json120.contains("\"jankThresholdMs\":8.33"))

        DebugJankTracker.setRefreshRateForTest(60f)
        DebugJankTracker.reset()
    }

    @Test
    fun `display change updates jank refresh rate and threshold live without clearing counts`() {
        DebugJankTracker.setRefreshRateForTest(120f)
        DebugJankTracker.reset()
        var summary = DebugJankTracker.summary.value
        assertEquals(120f, summary.refreshRateHz)
        assertEquals(8.33, summary.jankThresholdMs, 0.01)

        DebugJankTracker.recordFrame(10_000_000L, "bot/2P/SSE")
        summary = DebugJankTracker.summary.value
        assertEquals(1L, summary.totalFrames)
        assertEquals(1L, summary.jankyFrames)

        DebugJankTracker.onRefreshRateChanged(60f)
        summary = DebugJankTracker.summary.value
        assertEquals(60f, summary.refreshRateHz)
        assertEquals(16.67, summary.jankThresholdMs, 0.01)
        assertEquals(1L, summary.totalFrames)
        assertEquals(1L, summary.jankyFrames)

        DebugJankTracker.recordFrame(10_000_000L, "bot/2P/SSE")
        summary = DebugJankTracker.summary.value
        assertEquals(2L, summary.totalFrames)
        assertEquals(1L, summary.jankyFrames)

        DebugJankTracker.onRefreshRateChanged(0f)
        DebugJankTracker.onRefreshRateChanged(-1f)
        DebugJankTracker.onRefreshRateChanged(Float.NaN)
        summary = DebugJankTracker.summary.value
        assertEquals(60f, summary.refreshRateHz)
        assertEquals(16.67, summary.jankThresholdMs, 0.01)

        DebugJankTracker.onRefreshRateChanged(120f)
        summary = DebugJankTracker.summary.value
        assertEquals(120f, summary.refreshRateHz)
        assertEquals(8.33, summary.jankThresholdMs, 0.01)
        DebugJankTracker.recordFrame(10_000_000L, "bot/2P/SSE")
        assertEquals(2L, DebugJankTracker.summary.value.jankyFrames)

        val json = DebugJankTracker.formatJson()
        assertTrue(json.contains("\"refreshRateHz\":120.0"))
        assertTrue(json.contains("\"jankThresholdMs\":8.33"))

        DebugJankTracker.setRefreshRateForTest(60f)
        DebugJankTracker.reset()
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
        assertTrue(json.contains("\"jankTotalFrames\":"))
        assertFalse(json.contains(secretBody))
        assertFalse(json.contains("secret-error-detail"))
    }
}

package top.xlaw.fachuan.ui.web

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.store.WebRefreshResult
import java.io.ByteArrayInputStream
import java.io.IOException
import java.io.InputStream

/**
 * Web Tab 生命周期 / 状态恢复 / refresh 缓冲 / 下载限额纯逻辑单测
 * （对应 QUALITY §3 生命周期、§1#10 配置重建丢状态、D-34 refresh 丢事件、§4 下载双拷贝与 data URI OOM）。
 */
class WebUiPolicyTest {
    // ── 生命周期 ─────────────────────────────────────────────────────────

    @Test
    fun webViewActiveOnlyWhenResumedAndVisible() {
        assertTrue(WebViewLifecyclePolicy.shouldRemainActive(lifecycleResumed = true, tabVisible = true))
        assertFalse(WebViewLifecyclePolicy.shouldRemainActive(lifecycleResumed = true, tabVisible = false))
        assertFalse(WebViewLifecyclePolicy.shouldRemainActive(lifecycleResumed = false, tabVisible = true))
        assertFalse(WebViewLifecyclePolicy.shouldRemainActive(lifecycleResumed = false, tabVisible = false))
    }

    @Test
    fun globalTimersPausedOnlyWhenHostResumedAndTabHidden() {
        assertTrue(WebViewLifecyclePolicy.shouldPauseGlobalTimers(hostResumed = true, tabVisible = false))
        assertFalse(WebViewLifecyclePolicy.shouldPauseGlobalTimers(hostResumed = true, tabVisible = true))
        // 宿主 onPause（后台/AccessVerificationActivity 置顶）不全局暂停计时器，避免卡住验证页
        assertFalse(WebViewLifecyclePolicy.shouldPauseGlobalTimers(hostResumed = false, tabVisible = false))
        assertFalse(WebViewLifecyclePolicy.shouldPauseGlobalTimers(hostResumed = false, tabVisible = true))
    }

    @Test
    fun saveStateBudgetIsBounded() {
        assertTrue(WebViewLifecyclePolicy.SAVE_STATE_MAX_BYTES in 1..(1024 * 1024))
        assertFalse(WebViewLifecyclePolicy.SAVE_FORWARD_STATE)
    }

    // ── 初始 URL 恢复（白名单校验）────────────────────────────────────────

    @Test
    fun resolveInitialUrlKeepsAllowedSpaRoute() {
        val allowed = { url: String -> url.startsWith("https://app.xlaw.top") }
        val resolved = WebViewLifecyclePolicy.resolveInitialUrl(
            webUrl = "https://app.xlaw.top/",
            lastUrl = "https://app.xlaw.top/projects/477/cases/515",
            isAllowedOrigin = allowed,
        )
        assertEquals("https://app.xlaw.top/projects/477/cases/515", resolved)
    }

    @Test
    fun resolveInitialUrlFallsBackWhenLastUrlBlankOrOutsideAllowlist() {
        val allowed = { url: String -> url.startsWith("https://app.xlaw.top") }
        assertEquals(
            "https://app.xlaw.top/",
            WebViewLifecyclePolicy.resolveInitialUrl("https://app.xlaw.top/", null, allowed),
        )
        assertEquals(
            "https://app.xlaw.top/",
            WebViewLifecyclePolicy.resolveInitialUrl("https://app.xlaw.top/", "   ", allowed),
        )
        assertEquals(
            "https://app.xlaw.top/",
            WebViewLifecyclePolicy.resolveInitialUrl("https://app.xlaw.top/", "https://evil.example/steal", allowed),
        )
    }

    // ── refresh 结果缓冲（D-34）─────────────────────────────────────────

    private fun res(id: String, ok: Boolean = true) = WebRefreshResult(
        id = id,
        access = if (ok) "a" else null,
        refresh = if (ok) "r" else null,
        error = if (ok) null else "e",
    )

    @Test
    fun refreshBufferDeliversImmediatelyWhenReady() {
        val buffer = WebRefreshBuffer()
        val delivered = mutableListOf<WebRefreshResult>()
        buffer.markReady { delivered += it }
        assertTrue(buffer.offer(res("r1")) { delivered += it })
        assertEquals(listOf("r1"), delivered.map { it.id })
        assertEquals(0, buffer.pendingCount)
    }

    @Test
    fun refreshBufferQueuesWhileNotReadyThenReplaysFifoOnReady() {
        val buffer = WebRefreshBuffer()
        val delivered = mutableListOf<WebRefreshResult>()
        assertFalse(buffer.offer(res("r1")) { delivered += it })
        assertFalse(buffer.offer(res("r2")) { delivered += it })
        assertTrue(delivered.isEmpty())
        assertEquals(2, buffer.pendingCount)

        buffer.markReady { delivered += it }
        assertEquals(listOf("r1", "r2"), delivered.map { it.id })
        assertEquals(0, buffer.pendingCount)
        assertTrue(buffer.isReady)
    }

    @Test
    fun refreshBufferDropsOldestWhenFullAndRequeuesAfterNotReady() {
        val buffer = WebRefreshBuffer(maxPending = 2)
        val delivered = mutableListOf<String>()
        repeat(3) { i -> buffer.offer(res("r$i")) { delivered += it.id } }
        assertEquals(2, buffer.pendingCount)
        buffer.markReady { delivered += it.id }
        // 最旧的 r0 被丢弃，只重放 r1/r2
        assertEquals(listOf("r1", "r2"), delivered)

        // 页面跳转后重新进入排队态
        buffer.markNotReady()
        delivered.clear()
        assertFalse(buffer.offer(res("r3")) { delivered += it.id })
        assertTrue(delivered.isEmpty())
        buffer.markReady { delivered += it.id }
        assertEquals(listOf("r3"), delivered)
    }

    // ── 下载限额与流式读取 ───────────────────────────────────────────────

    @Test
    fun base64EstimateIsThreeQuartersOfPayload() {
        assertEquals(0L, WebDownloadPolicy.estimateBase64DecodedBytes(0))
        assertEquals(0L, WebDownloadPolicy.estimateBase64DecodedBytes(3))
        assertEquals(3L, WebDownloadPolicy.estimateBase64DecodedBytes(4))
        assertEquals(6L, WebDownloadPolicy.estimateBase64DecodedBytes(8))
        assertEquals(300L, WebDownloadPolicy.estimateBase64DecodedBytes(400))
    }

    @Test
    fun dataUriRejectsOversizedPayloadBeforeDecoding() {
        assertFalse(WebDownloadPolicy.dataUriExceedsLimit("abc", isBase64 = false, maxBytes = 100))
        // 非 base64：原文长度超过上限即拒绝
        assertTrue(WebDownloadPolicy.dataUriExceedsLimit("x".repeat(101), isBase64 = false, maxBytes = 100))
        // base64：3/4 上界超过上限即拒绝（原文可小于上限，但解码后必然超限）
        val b64 = "A".repeat(140) // 估算 105 > 100
        assertTrue(WebDownloadPolicy.dataUriExceedsLimit(b64, isBase64 = true, maxBytes = 100))
        val ok = "A".repeat(132) // 估算 99 <= 100
        assertFalse(WebDownloadPolicy.dataUriExceedsLimit(ok, isBase64 = true, maxBytes = 100))
    }

    @Test
    fun readStreamCappedUsesExactAllocationWhenLengthKnown() {
        val payload = ByteArray(1024) { it.toByte() }
        val bytes = WebDownloadPolicy.readStreamCapped(
            ByteArrayInputStream(payload),
            expectedBytes = 1024,
            maxBytes = 4096,
        )
        assertEquals(payload.toList(), bytes!!.toList())
    }

    @Test
    fun readStreamCappedHandlesShorterThanDeclaredLength() {
        val payload = byteArrayOf(1, 2, 3)
        val bytes = WebDownloadPolicy.readStreamCapped(
            ByteArrayInputStream(payload),
            expectedBytes = 10,
            maxBytes = 4096,
        )
        assertEquals(listOf<Byte>(1, 2, 3), bytes!!.toList())
    }

    @Test
    fun readStreamCappedHandlesLongerThanDeclaredLength() {
        val payload = ByteArray(200) { it.toByte() }
        val bytes = WebDownloadPolicy.readStreamCapped(
            ByteArrayInputStream(payload),
            expectedBytes = 50,
            maxBytes = 4096,
        )
        assertEquals(payload.toList(), bytes!!.toList())
    }

    @Test
    fun readStreamCappedRejectsOverLimitAndUnknownLength() {
        val payload = ByteArray(500) { 7 }
        assertNull(
            WebDownloadPolicy.readStreamCapped(ByteArrayInputStream(payload), expectedBytes = null, maxBytes = 400),
        )
        assertNull(
            WebDownloadPolicy.readStreamCapped(ByteArrayInputStream(payload), expectedBytes = 500, maxBytes = 400),
        )
        val exact = WebDownloadPolicy.readStreamCapped(
            ByteArrayInputStream(payload),
            expectedBytes = 500,
            maxBytes = 500,
        )
        assertEquals(500, exact!!.size)
    }

    @Test
    fun readStreamCappedSwallowsIoError() {
        val failing = object : InputStream() {
            override fun read(): Int = throw IOException("boom")

            override fun read(b: ByteArray, off: Int, len: Int): Int = throw IOException("boom")
        }
        assertNull(WebDownloadPolicy.readStreamCapped(failing, expectedBytes = null, maxBytes = 1024))
        assertNull(WebDownloadPolicy.readStreamCapped(failing, expectedBytes = 10, maxBytes = 1024))
    }

    // ── refreshResolveScript 生成 ────────────────────────────────────────

    @Test
    fun refreshResolveScriptEscapesIdAndBuildsOkOrErrorPayload() {
        val ok = refreshResolveScript("r1\"x", "access-1", "refresh-1")
        assertTrue(ok.startsWith("window.__fachuanNativeRefreshResolve(\"r1\\\"x\", "))
        assertTrue(ok.contains("\"ok\":true"))
        assertTrue(ok.contains("\"access\":\"access-1\""))
        assertTrue(ok.contains("\"refresh\":\"refresh-1\""))

        val failed = refreshResolveScript("r2", null, "refresh-1", error = "boom")
        assertTrue(failed.contains("\"ok\":false"))
        assertTrue(failed.contains("\"error\":\"boom\""))

        // access/refresh 任一为空按失败处理（与 store 口径一致）
        val partial = refreshResolveScript("r3", "only-access", null)
        assertTrue(partial.contains("\"ok\":false"))
        assertTrue(partial.contains("refresh failed"))
    }
}

package top.xlaw.fachuan.ui.web

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class WebBridgeControllerTest {

    private val origin = "https://app.xlaw.top"
    private val tokenUpdate = "{\"type\":\"tokenUpdate\",\"access\":\"access-1\",\"refresh\":\"refresh-1\"}"

    private class Recorder {
        val tokenUpdates = mutableListOf<Pair<String, String>>()
        var logoutCount = 0
        val refreshIds = mutableListOf<String>()
        val downloads = mutableListOf<DownloadEnvelope>()

        fun createController(allowedOrigins: Set<String> = setOf("https://app.xlaw.top")): WebBridgeController =
            WebBridgeController(
                allowedOrigins = allowedOrigins,
                onTokenUpdate = { access, refresh -> tokenUpdates.add(access to refresh) },
                onLogout = { logoutCount += 1 },
                onRefreshRequest = { id -> refreshIds.add(id) },
                onDownload = { envelope -> downloads.add(envelope) },
            )
    }

    @Test
    fun rejectsCrossOriginAuthMessage() {
        val recorder = Recorder()
        val controller = recorder.createController()
        assertFalse(controller.handleAuthMessage(tokenUpdate, true, "https://evil.example", TYPE_STRING))
        assertFalse(controller.handleAuthMessage(tokenUpdate, true, "$origin.evil.example", TYPE_STRING))
        assertFalse(controller.handleAuthMessage(tokenUpdate, true, "https://app.xlaw.top:8443", TYPE_STRING))
        assertFalse(controller.handleAuthMessage(tokenUpdate, true, "http://app.xlaw.top", TYPE_STRING))
        assertTrue(recorder.tokenUpdates.isEmpty())
    }

    @Test
    fun rejectsNonMainFrameAuthMessage() {
        val recorder = Recorder()
        val controller = recorder.createController()
        assertFalse(controller.handleAuthMessage(tokenUpdate, false, origin, TYPE_STRING))
        assertTrue(recorder.tokenUpdates.isEmpty())
    }

    @Test
    fun rejectsWrongMessageType() {
        val recorder = Recorder()
        val controller = recorder.createController()
        assertFalse(controller.handleAuthMessage(tokenUpdate, true, origin, TYPE_ARRAY_BUFFER))
        val raw = encodeDownloadEnvelope("a.txt", "text/plain", byteArrayOf(1))
        assertFalse(controller.handleDownloadMessage(raw, true, origin, TYPE_STRING))
        assertTrue(recorder.tokenUpdates.isEmpty())
        assertTrue(recorder.downloads.isEmpty())
    }

    @Test
    fun dispatchesTokenUpdateRefreshLogoutAndReady() {
        val recorder = Recorder()
        val controller = recorder.createController()
        assertTrue(controller.handleAuthMessage(tokenUpdate, true, origin, TYPE_STRING))
        assertEquals(listOf("access-1" to "refresh-1"), recorder.tokenUpdates)
        assertTrue(recorder.logoutCount == 0)

        assertTrue(
            controller.handleAuthMessage("{\"type\":\"refresh\",\"id\":\"r1-abc\"}", true, origin, TYPE_STRING),
        )
        assertEquals(listOf("r1-abc"), recorder.refreshIds)

        assertTrue(controller.handleAuthMessage("{\"type\":\"logout\"}", true, origin, TYPE_STRING))
        assertEquals(1, recorder.logoutCount)

        assertTrue(controller.handleAuthMessage("{\"type\":\"ready\"}", true, origin, TYPE_STRING))
        assertEquals(1, recorder.logoutCount)
    }

    @Test
    fun rejectsTokenUpdateWithEmptyFieldsAndRefreshWithoutId() {
        val recorder = Recorder()
        val controller = recorder.createController()
        assertFalse(
            controller.handleAuthMessage(
                "{\"type\":\"tokenUpdate\",\"access\":\"\",\"refresh\":\"r\"}",
                true,
                origin,
                TYPE_STRING,
            ),
        )
        assertFalse(
            controller.handleAuthMessage(
                "{\"type\":\"tokenUpdate\",\"access\":\"a\"}",
                true,
                origin,
                TYPE_STRING,
            ),
        )
        assertFalse(controller.handleAuthMessage("{\"type\":\"refresh\"}", true, origin, TYPE_STRING))
        assertFalse(controller.handleAuthMessage("{\"type\":\"unknown\"}", true, origin, TYPE_STRING))
        assertTrue(recorder.tokenUpdates.isEmpty())
        assertTrue(recorder.refreshIds.isEmpty())
        assertTrue(recorder.logoutCount == 0)
    }

    @Test
    fun acceptsValidDownloadEnvelope() {
        val recorder = Recorder()
        val controller = recorder.createController()
        val envelope = DownloadEnvelope("导出.txt", "text/plain", byteArrayOf(1, 2, 3))
        val raw = encodeDownloadEnvelope(envelope.filename, envelope.mime, envelope.bytes)
        assertTrue(controller.handleDownloadMessage(raw, true, origin, TYPE_ARRAY_BUFFER))
        assertEquals(1, recorder.downloads.size)
        assertEquals(envelope, recorder.downloads.single())
    }

    @Test
    fun rejectsInvalidDownloadMessage() {
        val recorder = Recorder()
        val controller = recorder.createController()
        val raw = encodeDownloadEnvelope("a.txt", "text/plain", byteArrayOf(1))
        assertFalse(controller.handleDownloadMessage(raw, false, origin, TYPE_ARRAY_BUFFER))
        assertFalse(controller.handleDownloadMessage(raw, true, "https://evil.example", TYPE_ARRAY_BUFFER))
        assertFalse(controller.handleDownloadMessage(byteArrayOf(1, 2), true, origin, TYPE_ARRAY_BUFFER))
        val tampered = raw.copyOf()
        tampered[tampered.lastIndex] = 9
        val headerLen = ((tampered[0].toInt() and 0xFF) shl 24) or
            ((tampered[1].toInt() and 0xFF) shl 16) or
            ((tampered[2].toInt() and 0xFF) shl 8) or
            (tampered[3].toInt() and 0xFF)
        tampered[4 + headerLen - 1] = 'x'.code.toByte()
        assertFalse(controller.handleDownloadMessage(tampered, true, origin, TYPE_ARRAY_BUFFER))
        assertTrue(recorder.downloads.isEmpty())
    }

    @Test
    fun normalizesAllowedOriginsAndSourceOrigins() {
        val recorder = Recorder()
        val controller = recorder.createController(setOf("HTTPS://App.Xlaw.Top:443/", "http://127.0.0.1:5090"))
        assertTrue(controller.handleAuthMessage("{\"type\":\"logout\"}", true, "https://app.xlaw.top", TYPE_STRING))
        assertTrue(controller.handleAuthMessage("{\"type\":\"logout\"}", true, "https://app.xlaw.top/", TYPE_STRING))
        assertTrue(
            controller.handleAuthMessage(
                "{\"type\":\"logout\"}",
                true,
                "http://127.0.0.1:5090/some/path",
                TYPE_STRING,
            ),
        )
        assertFalse(controller.handleAuthMessage("{\"type\":\"logout\"}", true, "https://evil.example", TYPE_STRING))
        assertFalse(controller.handleAuthMessage("{\"type\":\"logout\"}", true, "null", TYPE_STRING))
        assertEquals(3, recorder.logoutCount)
    }

    @Test
    fun normalizeOriginRejectsMalformedOrigins() {
        assertEquals(null, normalizeOrigin(""))
        assertEquals(null, normalizeOrigin("null"))
        assertEquals(null, normalizeOrigin("file:///tmp/a.html"))
        assertEquals(null, normalizeOrigin("https://user@app.xlaw.top")) // privacy-allow 测试样例 userinfo
        assertEquals("https://app.xlaw.top", normalizeOrigin("https://APP.xlaw.top:443/path?q=1#frag"))
        assertEquals("http://10.0.2.2:5090", normalizeOrigin("http://10.0.2.2:5090/"))
        assertEquals("http://[::1]:5090", normalizeOrigin("http://[::1]:5090/"))
        assertEquals(null, normalizeOrigin("http://127.0.0.1:99999"))
    }
}

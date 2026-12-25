package top.xlaw.fachuan.ui.web

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class WebBridgeCodecTest {

    @Test
    fun bootstrapScriptStartsWithMainFrameGuardAndWiresBridgeContract() {
        val script = bootstrapScript("https://app.xlaw.top/api/v1", "access-token", "refresh-token")
        val body = script.substringAfter("(function () {").trimStart()
        assertTrue(body.startsWith("if (window !== window.top) return;"))
        assertTrue(script.contains("localStorage.setItem('api_base_url', \"https://app.xlaw.top/api/v1\")"))
        assertTrue(script.contains("localStorage.setItem('access_token', a)"))
        assertTrue(script.contains("localStorage.setItem('refresh_token', r)"))
        assertTrue(script.contains("window.webkit.messageHandlers.nativeAuth"))
        assertTrue(script.contains("window.nativeAuth.postMessage(JSON.stringify(msg))"))
        assertTrue(script.contains("window.__fachuanFetchPatched"))
        assertTrue(script.contains("window.__fachuanNativeRefreshResolve"))
        assertTrue(script.contains("'/token/refresh'"))
        assertTrue(script.contains("parsed.origin === location.origin"))
        assertTrue(script.contains("window.nativeAuth.postMessage(JSON.stringify({ type: 'refresh', id: id }))"))
        assertTrue(script.contains("new Response(JSON.stringify({ access: payload.access, refresh: payload.refresh })"))
        assertTrue(
            script.contains("if (!window.nativeAuth || typeof window.nativeAuth.postMessage !== 'function') return;"),
        )
    }

    @Test
    fun bootstrapScriptEscapesQuotesAndNewlines() {
        val script = bootstrapScript(
            apiBaseUrl = "https://app.xlaw.top/api/v1",
            accessToken = "a\"b\nc\\d",
            refreshToken = "r\t\"x\"",
        )
        assertTrue(script.contains("\"a\\\"b\\nc\\\\d\""))
        assertTrue(script.contains("\"r\\t\\\"x\\\"\""))
        assertFalse(script.contains("access-token-raw"))
    }

    @Test
    fun bootstrapScriptClearsTokensWhenEitherIsEmpty() {
        val script = bootstrapScript("https://app.xlaw.top/api/v1", "", "refresh-token")
        assertTrue(script.contains("var a = \"\", r = \"refresh-token\";"))
        assertTrue(script.contains("localStorage.removeItem('access_token')"))
        assertTrue(script.contains("localStorage.removeItem('refresh_token')"))
    }

    @Test
    fun tokenInjectionScriptWritesEscapedTokensOrRemovesEmptyKeys() {
        val write = tokenInjectionScript("a\"b\n", "r\\x")
        assertTrue(write.contains("localStorage.setItem('access_token', \"a\\\"b\\n\");"))
        assertTrue(write.contains("localStorage.setItem('refresh_token', \"r\\\\x\");"))
        assertFalse(write.contains("removeItem('access_token')"))

        val clear = tokenInjectionScript("", "")
        assertTrue(clear.contains("localStorage.removeItem('access_token');"))
        assertTrue(clear.contains("localStorage.removeItem('refresh_token');"))
        assertFalse(clear.contains("setItem('access_token'"))
        assertFalse(clear.contains("setItem('refresh_token'"))

        val partial = tokenInjectionScript("only-access", "")
        assertTrue(partial.contains("localStorage.setItem('access_token', \"only-access\");"))
        assertTrue(partial.contains("localStorage.removeItem('refresh_token');"))
    }

    @Test
    fun themeScriptGuardsMainFrameAndGeneratesDarkOrLightBranch() {
        val dark = themeScript(true)
        val darkBody = dark.substringAfter("(function () {").trimStart()
        assertTrue(darkBody.startsWith("if (window !== window.top) return;"))
        assertTrue(dark.contains("var root = document.documentElement;"))
        assertTrue(dark.contains("if (!root) return;"))
        assertTrue(dark.contains("if (true)"))
        assertTrue(dark.contains("classList.add('dark')"))
        assertTrue(dark.contains("colorScheme = 'dark'"))

        val light = themeScript(false)
        assertTrue(light.contains("if (window !== window.top) return;"))
        assertTrue(light.contains("if (false)"))
        assertTrue(light.contains("classList.remove('dark')"))
        assertTrue(light.contains("colorScheme = 'light'"))
    }

    @Test
    fun downloadEnvelopeRoundTripsChineseFilename() {
        val bytes = byteArrayOf(0x50, 0x4B, 0x03, 0x04, 0, 1, 2, 127, -1)
        val mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        val raw = encodeDownloadEnvelope("证据清单（终版）.docx", mime, bytes)
        val headerLen = ((raw[0].toInt() and 0xFF) shl 24) or
            ((raw[1].toInt() and 0xFF) shl 16) or
            ((raw[2].toInt() and 0xFF) shl 8) or
            (raw[3].toInt() and 0xFF)
        assertTrue(headerLen in 1..65536)
        assertEquals(4 + headerLen + bytes.size, raw.size)
        assertTrue(String(raw, 4, headerLen, Charsets.UTF_8).contains("\"size\":${bytes.size}"))

        val decoded = decodeDownloadEnvelope(raw)
        assertNotNull(decoded)
        assertEquals("证据清单（终版）.docx", decoded!!.filename)
        assertEquals(mime, decoded.mime)
        assertArrayEquals(bytes, decoded.bytes)
        assertEquals(DownloadEnvelope("证据清单（终版）.docx", mime, bytes.copyOf()), decoded)
        assertEquals(
            DownloadEnvelope("证据清单（终版）.docx", mime, bytes.copyOf()).hashCode(),
            decoded.hashCode(),
        )
        assertFalse(decoded.equals("not-an-envelope"))
    }

    @Test
    fun decodeRejectsBadHeaderLength() {
        assertNull(decodeDownloadEnvelope(byteArrayOf(1, 2, 3)))
        assertNull(decodeDownloadEnvelope(byteArrayOf(0, 0, 0, 0, 123)))
        assertNull(decodeDownloadEnvelope(byteArrayOf(0, 1, 0, 1, 123)))
        val raw = encodeDownloadEnvelope("a.txt", "text/plain", byteArrayOf(1))
        raw[3] = 0
        assertNull(decodeDownloadEnvelope(raw))
        val truncated = encodeDownloadEnvelope("a.txt", "text/plain", byteArrayOf(1)).copyOf(4)
        assertNull(decodeDownloadEnvelope(truncated))
    }

    @Test
    fun decodeRejectsSizeMismatch() {
        val raw = encodeDownloadEnvelope("a.txt", "text/plain", byteArrayOf(1, 2, 3))
        val headerLen = ((raw[0].toInt() and 0xFF) shl 24) or
            ((raw[1].toInt() and 0xFF) shl 16) or
            ((raw[2].toInt() and 0xFF) shl 8) or
            (raw[3].toInt() and 0xFF)
        val header = String(raw, 4, headerLen, Charsets.UTF_8)
        val tamperedHeader = header.replace("\"size\":3", "\"size\":4").toByteArray(Charsets.UTF_8)
        assertEquals(headerLen, tamperedHeader.size)
        val tampered = raw.copyOf()
        System.arraycopy(tamperedHeader, 0, tampered, 4, headerLen)
        assertNull(decodeDownloadEnvelope(tampered))
    }

    @Test
    fun decodeRejectsOversizedDownload() {
        val header = "{\"filename\":\"big.bin\",\"mime\":\"application/octet-stream\"," +
            "\"size\":${MAX_DOWNLOAD_BYTES + 1}}"
        assertRejectedHeader(header)
    }

    @Test
    fun decodeRejectsMalformedHeaderAndUnsafeFilenames() {
        assertRejectedHeader("not json")
        assertRejectedHeader("{\"filename\":\"\",\"mime\":\"text/plain\",\"size\":1}")
        assertRejectedHeader("{\"filename\":\"/etc/passwd\",\"mime\":\"text/plain\",\"size\":1}")
        assertRejectedHeader("{\"filename\":\"a\\\\b.txt\",\"mime\":\"text/plain\",\"size\":1}")
        assertRejectedHeader("{\"filename\":\"..\",\"mime\":\"text/plain\",\"size\":1}")
        assertRejectedHeader("{\"filename\":\"\\u0000\\u0007\",\"mime\":\"text/plain\",\"size\":1}")
        assertRejectedHeader("{\"filename\":\"a.txt\",\"mime\":\"text/plain\"}")
        assertRejectedHeader("{\"filename\":\"a.txt\",\"mime\":\"text/plain\",\"size\":1.5}")

        val ok = decodeDownloadEnvelope(
            envelopeWithHeader("{\"filename\":\"\\u0007a.txt\",\"mime\":\"text/plain\",\"size\":1}"),
        )
        assertNotNull(ok)
        assertEquals("a.txt", ok!!.filename)
        assertArrayEquals(byteArrayOf(1), ok.bytes)
    }

    private fun assertRejectedHeader(headerJson: String, body: ByteArray = byteArrayOf(1)) {
        assertNull(decodeDownloadEnvelope(envelopeWithHeader(headerJson, body)))
    }

    @Test
    fun parseAuthBridgeMessageAcceptsOnlyAllowedTypes() {
        assertEquals(
            AuthBridgeMessage(type = "tokenUpdate", access = "a", refresh = "r"),
            parseAuthBridgeMessage("{\"type\":\"tokenUpdate\",\"access\":\"a\",\"refresh\":\"r\"}"),
        )
        assertEquals(
            AuthBridgeMessage(type = "logout"),
            parseAuthBridgeMessage("{\"type\":\"logout\"}"),
        )
        assertEquals(
            AuthBridgeMessage(type = "refresh", id = "r1-abc"),
            parseAuthBridgeMessage("{\"type\":\"refresh\",\"id\":\"r1-abc\"}"),
        )
        assertEquals(
            AuthBridgeMessage(type = "refresh", id = "42"),
            parseAuthBridgeMessage("{\"type\":\"refresh\",\"id\":42}"),
        )
        assertEquals(
            AuthBridgeMessage(type = "ready"),
            parseAuthBridgeMessage("{\"type\":\"ready\"}"),
        )
        assertNull(parseAuthBridgeMessage("{\"type\":\"download\"}"))
        assertNull(parseAuthBridgeMessage("{\"type\":\"tokenUpdate\""))
        assertNull(parseAuthBridgeMessage("[]"))
        assertNull(parseAuthBridgeMessage("{\"access\":\"a\"}"))
        assertNull(parseAuthBridgeMessage(""))
    }

    @Test
    fun refreshResultJsonEscapesFields() {
        assertEquals(
            "{\"ok\":true,\"access\":\"a\\\"b\",\"refresh\":\"c\\nd\"}",
            refreshResultJson(ok = true, access = "a\"b", refresh = "c\nd"),
        )
        assertEquals(
            "{\"ok\":false,\"error\":\"boom \\\"x\\\"\"}",
            refreshResultJson(ok = false, error = "boom \"x\""),
        )
        assertEquals("{\"ok\":false}", refreshResultJson(ok = false))
        assertEquals("\"r\\\"1\\n\"", jsStringLiteral("r\"1\n"))
    }

    private fun envelopeWithHeader(headerJson: String, body: ByteArray = byteArrayOf(1)): ByteArray {
        val header = headerJson.toByteArray(Charsets.UTF_8)
        val raw = ByteArray(4 + header.size + body.size)
        raw[0] = ((header.size ushr 24) and 0xFF).toByte()
        raw[1] = ((header.size ushr 16) and 0xFF).toByte()
        raw[2] = ((header.size ushr 8) and 0xFF).toByte()
        raw[3] = (header.size and 0xFF).toByte()
        System.arraycopy(header, 0, raw, 4, header.size)
        System.arraycopy(body, 0, raw, 4 + header.size, body.size)
        return raw
    }
}

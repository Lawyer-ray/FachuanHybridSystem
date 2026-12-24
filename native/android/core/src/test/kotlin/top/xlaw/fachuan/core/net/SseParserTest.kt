package top.xlaw.fachuan.core.net

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.SSEFrame

class SseParserTest {
    private fun parseAll(chunks: List<String>): List<SSEFrame> {
        val frames = mutableListOf<SSEFrame>()
        val parser = SseParser { frames.add(it) }
        for (chunk in chunks) parser.feed(chunk)
        parser.finish()
        return frames
    }

    @Test
    fun parsesSimpleFramesWithIds() {
        val frames = parseAll(
            listOf(
                "id: 42\ndata: {\"type\":\"delta\",\"content\":\"你好\"}\n\n" +
                    "id: 43\ndata: {\"type\":\"done\",\"session_id\":\"s1\",\"finish_reason\":\"ok\",\"message_id\":9}\n\n",
            ),
        )
        assertEquals(2, frames.size)
        assertEquals(42L, frames[0].id)
        assertEquals("delta", frames[0].event.type)
        assertEquals("你好", frames[0].event.content)
        assertEquals(43L, frames[1].id)
        assertEquals("done", frames[1].event.type)
        assertEquals(9, frames[1].event.messageId)
    }

    @Test
    fun splitsMultiByteUtf8AcrossChunks() {
        val payload = "data: {\"type\":\"delta\",\"content\":\"法穿\"}\n\n".toByteArray(Charsets.UTF_8)
        val frames = mutableListOf<SSEFrame>()
        val parser = SseParser { frames.add(it) }
        // 逐字节喂入：每个中文字符都会被劈开
        for (b in payload) parser.feed(byteArrayOf(b))
        parser.finish()
        assertEquals(1, frames.size)
        assertEquals("法穿", frames[0].event.content)
    }

    @Test
    fun handlesCrlfAndBomAndComments() {
        val frames = parseAll(
            listOf(
                "\uFEFF: keepalive\r\n" +
                    "id: 7\r\n" +
                    "data: {\"type\":\"meta\",\"session_id\":\"s1\",\"agents\":[\"pi\"]}\r\n\r\n",
            ),
        )
        assertEquals(1, frames.size)
        assertEquals(7L, frames[0].id)
        assertEquals(listOf("pi"), frames[0].event.agents)
    }

    @Test
    fun joinsMultiLineDataAndSkipsBadFrames() {
        val frames = parseAll(
            listOf(
                "data: {\"type\":\"delta\",\n" +
                    "data: \"content\":\"a\"}\n\n" +
                    "data: not-json\n\n" +
                    "data: {\"type\":\"some_future_type\",\"x\":1}\n\n",
            ),
        )
        assertEquals(2, frames.size)
        assertEquals("a", frames[0].event.content)
        assertEquals("unknown", frames[1].event.type)
    }

    @Test
    fun flushesTrailingFrameAtEof() {
        val frames = parseAll(listOf("id: 5\ndata: {\"type\":\"error\",\"message\":\"boom\",\"code\":\"x\"}"))
        assertEquals(1, frames.size)
        assertEquals(5L, frames[0].id)
        assertEquals("boom", frames[0].event.message)
    }

    @Test
    fun ignoresNonNumericId() {
        val frames = parseAll(listOf("id: abc\ndata: {\"type\":\"delta\",\"content\":\"x\"}\n\n"))
        assertEquals(1, frames.size)
        assertNull(frames[0].id)
        assertTrue(frames[0].event.content == "x")
    }
}

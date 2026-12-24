package top.xlaw.fachuan.push

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PushPayloadParserTest {
    @Test
    fun parsesKnownKinds() {
        val raw = """{"v":1,"kind":"approval_pending","session_id":"s-1","ts":1700000000}""".toByteArray()
        val p = PushPayloadParser.parse(raw)
        assertEquals(PushKind.ApprovalPending, p?.notifyKind)
        assertEquals("s-1", p?.sessionId)
        val done = PushPayloadParser.parse("""{"kind":"task_done","session_id":"s-2"}""".toByteArray())
        assertEquals(PushKind.TaskDone, done?.notifyKind)
        val failed = PushPayloadParser.parse("""{"kind":"task_failed","session_id":"s-3"}""".toByteArray())
        assertEquals(PushKind.TaskFailed, failed?.notifyKind)
    }

    @Test
    fun rejectsUnknownKindAndMissingSession() {
        assertNull(PushPayloadParser.parse("""{"kind":"question_pending","session_id":"s"}""".toByteArray()))
        assertNull(PushPayloadParser.parse("""{"kind":"task_done","session_id":""}""".toByteArray()))
        assertNull(PushPayloadParser.parse("not json".toByteArray()))
        assertNull(PushPayloadParser.parse(ByteArray(0)))
        assertNull(PushPayloadParser.parse(ByteArray(PushPayloadParser.MAX_BYTES + 1) { 1 }))
    }

    @Test
    fun ignoresUnknownFieldsAndMissingOptionalFields() {
        val p = PushPayloadParser.parse(
            """{"kind":"task_done","session_id":"s","extra":"ignored","title":"secret"}""".toByteArray(),
        )
        assertEquals(PushKind.TaskDone, p?.notifyKind)
        assertEquals(1, p?.v)
        assertEquals(0L, p?.ts)
    }

    @Test
    fun payloadHasNoTitleOrBodyField() {
        // 编译期结构保证：PushPayload 只有 v/kind/session_id/ts 四个字段
        val p = PushPayloadParser.parse("""{"kind":"approval_pending","session_id":"s"}""".toByteArray())
        assertEquals(PushPayload(v = 1, kind = "approval_pending", sessionId = "s", ts = 0), p)
    }
}

package top.xlaw.fachuan.core.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class StreamFlushPolicyTest {
    @Test
    fun shortContentKeepsBaseWindow() {
        assertEquals(33L, StreamFlushPolicy.deltaFlushWindowMs(0))
        assertEquals(33L, StreamFlushPolicy.deltaFlushWindowMs(1))
        assertEquals(33L, StreamFlushPolicy.deltaFlushWindowMs(999))
    }

    @Test
    fun mediumContentWidensWindow() {
        assertEquals(70L, StreamFlushPolicy.deltaFlushWindowMs(1_000))
        assertEquals(70L, StreamFlushPolicy.deltaFlushWindowMs(2_500))
        assertEquals(70L, StreamFlushPolicy.deltaFlushWindowMs(3_999))
    }

    @Test
    fun longContentUsesWidestWindow() {
        assertEquals(120L, StreamFlushPolicy.deltaFlushWindowMs(4_000))
        assertEquals(120L, StreamFlushPolicy.deltaFlushWindowMs(20_000))
    }

    @Test
    fun negativeLengthFallsBackToBaseWindow() {
        assertEquals(StreamFlushPolicy.BASE_WINDOW_MS, StreamFlushPolicy.deltaFlushWindowMs(-1))
    }

    @Test
    fun windowIsMonotonicNonDecreasingAcrossLengths() {
        var previous = StreamFlushPolicy.deltaFlushWindowMs(0)
        val samples = listOf(0, 100, 999, 1_000, 1_001, 3_999, 4_000, 10_000, 100_000)
        for (length in samples) {
            val current = StreamFlushPolicy.deltaFlushWindowMs(length)
            assertTrue("window must not shrink at length=$length", current >= previous)
            assertTrue("window must stay within [33, 120]", current in 33L..120L)
            previous = current
        }
    }

    @Test
    fun thresholdsStayOrdered() {
        // 分段边界保持严格有序，避免未来调参把区间写反。
        assertTrue(StreamFlushPolicy.SHORT_CONTENT_LIMIT < StreamFlushPolicy.LONG_CONTENT_LIMIT)
        assertTrue(StreamFlushPolicy.BASE_WINDOW_MS < StreamFlushPolicy.MEDIUM_WINDOW_MS)
        assertTrue(StreamFlushPolicy.MEDIUM_WINDOW_MS < StreamFlushPolicy.LONG_WINDOW_MS)
    }

    @Test
    fun trackerAccumulatesPerLaneAndWidensWindowMonotonically() {
        val tracker = StreamFlushWindowTracker()
        var window = tracker.recordChunk("", 900)
        assertEquals(33L, window)
        assertEquals(900, tracker.laneLength(""))
        // 跨过 1k 门槛 → 中等窗口
        window = tracker.recordChunk("", 200)
        assertEquals(70L, window)
        assertEquals(1_100, tracker.laneLength(""))
        // 跨过 4k 门槛 → 最宽窗口
        window = tracker.recordChunk("", 3_000)
        assertEquals(120L, window)
        // 另一栏独立计数
        assertEquals(33L, tracker.recordChunk("agent-b", 100))
        assertEquals(100, tracker.laneLength("agent-b"))
    }

    @Test
    fun trackerTreatsNegativeChunkLengthAsZero() {
        val tracker = StreamFlushWindowTracker()
        assertEquals(33L, tracker.recordChunk("", -5))
        assertEquals(0, tracker.laneLength(""))
    }

    @Test
    fun trackerResetClearsAllLanes() {
        val tracker = StreamFlushWindowTracker()
        tracker.recordChunk("", 5_000)
        tracker.reset()
        assertEquals(0, tracker.laneLength(""))
        assertEquals(33L, tracker.recordChunk("", 10))
    }
}

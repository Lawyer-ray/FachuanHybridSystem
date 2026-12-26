package top.xlaw.fachuan.core.model

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ContextUsageTest {
    @Test
    fun keepsRoundedPercentForSuccess() {
        assertEquals(50, ContextUsage(used = 50, total = 100).percent)
        assertNull(ContextUsage(used = 1, total = 0).percent)
        assertNull(ContextUsage(used = null, total = 100).percent)
    }

    @Test
    fun tokenDetailTextNeedsPositiveTotal() {
        assertEquals("120 / 1000 tokens", ContextUsage(used = 120, total = 1000).tokenDetailText)
        assertNull(ContextUsage(used = 120, total = 0).tokenDetailText)
        assertNull(ContextUsage(used = 120, total = null).tokenDetailText)
        assertNull(ContextUsage(used = null, total = 100).tokenDetailText)
    }

    @Test
    fun percentLabelShowsSubOnePercentAndRounds() {
        assertEquals("<1%", ContextUsage(used = 1, total = 1000).percentLabel)
        assertEquals("<1%", ContextUsage(used = 9, total = 1000).percentLabel)
        assertEquals("0%", ContextUsage(used = 0, total = 1000).percentLabel)
        assertEquals("1%", ContextUsage(used = 1, total = 100).percentLabel)
        assertEquals("33%", ContextUsage(used = 1, total = 3).percentLabel)
        assertEquals("67%", ContextUsage(used = 2, total = 3).percentLabel)
        assertNull(ContextUsage(used = 1, total = 0).percentLabel)
        assertNull(ContextUsage(used = 1, total = null).percentLabel)
    }
}

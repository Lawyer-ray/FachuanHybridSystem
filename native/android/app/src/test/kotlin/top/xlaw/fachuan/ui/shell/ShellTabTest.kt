package top.xlaw.fachuan.ui.shell

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ShellTabTest {
    @Test
    fun hasTwoTabs() {
        assertEquals(2, ShellTab.values().size)
        assertTrue(ShellTab.values().map { it.name }.containsAll(listOf("Bot", "Web")))
    }
}

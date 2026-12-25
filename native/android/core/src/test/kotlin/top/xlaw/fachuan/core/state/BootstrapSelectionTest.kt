package top.xlaw.fachuan.core.state

import org.junit.Assert.assertEquals
import org.junit.Test
import top.xlaw.fachuan.core.model.DraftKey
import top.xlaw.fachuan.core.model.SessionScope

class BootstrapSelectionTest {
    private val account = "acct-1"
    private val chatLocal = DraftKey.local(account, SessionScope.chat, "l1")

    @Test
    fun withoutLastKeyPicksFirstSession() {
        val choice = BootstrapSelection.choose(null, emptySet(), listOf("s-1", "s-2"))
        assertEquals(BootstrapSelection.Choice.Session("s-1"), choice)
    }

    @Test
    fun withoutLastKeyAndNoSessionsKeepsNewDraft() {
        assertEquals(BootstrapSelection.Choice.None, BootstrapSelection.choose(null, emptySet(), emptyList()))
    }

    @Test
    fun lastLocalDraftThatStillExistsIsRestored() {
        val choice = BootstrapSelection.choose(chatLocal, setOf(chatLocal), listOf("s-1"))
        assertEquals(BootstrapSelection.Choice.LocalDraft(chatLocal), choice)
    }

    @Test
    fun lastLocalDraftThatIsGoneFallsBackToFirstSession() {
        val gone = DraftKey.local(account, SessionScope.chat, "stale")
        val choice = BootstrapSelection.choose(gone, setOf(chatLocal), listOf("s-1"))
        assertEquals(BootstrapSelection.Choice.Session("s-1"), choice)
    }

    @Test
    fun lastSessionThatStillExistsIsRestored() {
        val key = DraftKey.session(account, "s-2", SessionScope.chat)
        val choice = BootstrapSelection.choose(key, emptySet(), listOf("s-1", "s-2"))
        assertEquals(BootstrapSelection.Choice.Session("s-2"), choice)
    }

    @Test
    fun lastSessionThatIsGoneFallsBackToFirstSession() {
        val key = DraftKey.session(account, "gone", SessionScope.chat)
        val choice = BootstrapSelection.choose(key, emptySet(), listOf("s-1"))
        assertEquals(BootstrapSelection.Choice.Session("s-1"), choice)
    }

    @Test
    fun staleLastKeyWithNoSessionsYieldsNone() {
        val key = DraftKey.session(account, "gone", SessionScope.chat)
        assertEquals(BootstrapSelection.Choice.None, BootstrapSelection.choose(key, emptySet(), emptyList()))
    }
}

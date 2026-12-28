package top.xlaw.fachuan.core.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.AgentSession

/** 会话置顶/归档组织策略（L4 本地元数据）：排序、过滤、当前会话保留、切换与编解码。 */
class SessionOrganizationPolicyTest {
    private fun session(id: String) = AgentSession(sessionId = id, title = "t-$id")

    private val sessions = listOf(session("a"), session("b"), session("c"), session("d"), session("e"))

    @Test
    fun emptySetsReturnOriginalListUnchanged() {
        assertTrue(organizeSessions(sessions, emptySet(), emptySet(), showArchived = false) === sessions)
    }

    @Test
    fun pinnedSessionsGoFirstPreservingRelativeOrder() {
        val out =
            organizeSessions(sessions, pinnedIds = setOf("d", "b"), archivedIds = emptySet(), showArchived = false)
        assertEquals(listOf("b", "d", "a", "c", "e"), out.map { it.sessionId })
    }

    @Test
    fun archivedSessionsHiddenByDefault() {
        val out = organizeSessions(sessions, pinnedIds = emptySet(), archivedIds = setOf("c"), showArchived = false)
        assertEquals(listOf("a", "b", "d", "e"), out.map { it.sessionId })
    }

    @Test
    fun archivedSessionsShownAtTheEndWhenShowArchived() {
        val out = organizeSessions(
            sessions,
            pinnedIds = setOf("e"),
            archivedIds = setOf("c", "a"),
            showArchived = true,
        )
        assertEquals(listOf("e", "b", "d", "a", "c"), out.map { it.sessionId })
    }

    @Test
    fun keepIdRetainsArchivedCurrentSessionEvenWhenHidden() {
        val out = organizeSessions(
            sessions,
            pinnedIds = emptySet(),
            archivedIds = setOf("a", "c"),
            showArchived = false,
            keepId = "c",
        )
        assertEquals(listOf("b", "d", "e", "c"), out.map { it.sessionId })
    }

    @Test
    fun keepIdOfNonArchivedSessionChangesNothing() {
        val out = organizeSessions(
            sessions,
            pinnedIds = emptySet(),
            archivedIds = setOf("c"),
            showArchived = false,
            keepId = "a",
        )
        assertEquals(listOf("a", "b", "d", "e"), out.map { it.sessionId })
    }

    @Test
    fun pinnedAndArchivedBothPresentIsArchivedWins() {
        val out = organizeSessions(
            sessions,
            pinnedIds = setOf("b"),
            archivedIds = setOf("b"),
            showArchived = true,
        )
        assertEquals(listOf("a", "c", "d", "e", "b"), out.map { it.sessionId })
    }

    @Test
    fun allArchivedHiddenYieldsEmptyWithoutKeepId() {
        val ids = sessions.map { it.sessionId }.toSet()
        assertTrue(organizeSessions(sessions, emptySet(), ids, showArchived = false).isEmpty())
        assertEquals(sessions, organizeSessions(sessions, emptySet(), ids, showArchived = true))
    }

    @Test
    fun isPinnedAndIsArchivedHelpers() {
        assertTrue(isSessionPinned("a", listOf("a", "b")))
        assertFalse(isSessionPinned("c", listOf("a", "b")))
        assertTrue(isSessionArchived("c", listOf("c")))
        assertFalse(isSessionArchived("a", listOf("c")))
    }

    @Test
    fun togglePinAddsAndRemoves() {
        val added = toggleSessionPin(listOf("a"), listOf("b"), "b")
        // 置顶时自动移出归档（互斥）
        assertEquals(listOf("a", "b"), added.pinnedIds)
        assertEquals(emptyList<String>(), added.archivedIds)

        val removed = toggleSessionPin(listOf("a", "b"), emptyList(), "a")
        assertEquals(listOf("b"), removed.pinnedIds)
    }

    @Test
    fun toggleArchiveAddsAndRemovesAndDropsPin() {
        val added = toggleSessionArchive(listOf("a"), listOf("c"), "a")
        assertEquals(emptyList<String>(), added.pinnedIds)
        assertEquals(listOf("c", "a"), added.archivedIds)

        val removed = toggleSessionArchive(emptyList(), listOf("c", "a"), "a")
        assertEquals(listOf("c"), removed.archivedIds)
    }

    @Test
    fun toggleDoesNotDuplicateIds() {
        val added = toggleSessionPin(listOf("a"), emptyList(), "a").let {
            toggleSessionPin(it.pinnedIds, it.archivedIds, "a")
        }
        // 第一次是取消置顶，第二次又加回，仍不重复
        assertEquals(listOf("a"), added.pinnedIds)
        assertEquals(listOf("b", "a"), toggleSessionPin(listOf("b"), emptyList(), "a").pinnedIds)
    }

    @Test
    fun encodeDecodeRoundTripDedupesAndTrims() {
        assertEquals("", encodeSessionIdList(emptyList()))
        assertEquals("a\nb", encodeSessionIdList(listOf(" a ", "b", "a", "", "b")))
        assertEquals(emptyList<String>(), decodeSessionIdList(null))
        assertEquals(emptyList<String>(), decodeSessionIdList(""))
        assertEquals(listOf("a", "b"), decodeSessionIdList("a\nb\na\n\n b "))
    }
}

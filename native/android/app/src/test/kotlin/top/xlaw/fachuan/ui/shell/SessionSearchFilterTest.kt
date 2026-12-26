package top.xlaw.fachuan.ui.shell

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.AgentSession

/** [filterSessionsByQuery] 会话抽屉纯客户端搜索（真机深测 F-10）：标题/归属匹配、多关键词 AND、大小写无关。 */
class SessionSearchFilterTest {
    private fun session(id: String, title: String, scopeName: String? = null) = AgentSession(
        sessionId = id,
        title = title,
        scopeName = scopeName,
    )

    private val sessions = listOf(
        session("1", "建设工程施工合同审查", "某地产项目 / 一期"),
        session("2", "租赁合同违约金", "某商业地产"),
        session("3", "Hello World", null),
    )

    @Test
    fun blankQueryReturnsOriginalListUnchanged() {
        assertTrue(filterSessionsByQuery(sessions, "   ").size == 3)
        assertEquals(sessions, filterSessionsByQuery(sessions, ""))
    }

    @Test
    fun matchesTitleSubstring() {
        val matched = filterSessionsByQuery(sessions, "违约金")
        assertEquals(listOf("2"), matched.map { it.sessionId })
    }

    @Test
    fun matchesScopeNameSubstring() {
        val matched = filterSessionsByQuery(sessions, "商业地产")
        assertEquals(listOf("2"), matched.map { it.sessionId })
    }

    @Test
    fun isCaseInsensitive() {
        val matched = filterSessionsByQuery(sessions, "hello")
        assertEquals(listOf("3"), matched.map { it.sessionId })
    }

    @Test
    fun multipleTokensRequireAllToMatch() {
        assertEquals(listOf("1", "2"), filterSessionsByQuery(sessions, "合同 地产").map { it.sessionId })
        assertEquals(listOf("2"), filterSessionsByQuery(sessions, "合同 商业").map { it.sessionId })
        assertTrue(filterSessionsByQuery(sessions, "合同 不存在的词").isEmpty())
    }

    @Test
    fun tokenCanMatchTitleAndScopeAcrossFields() {
        assertEquals(listOf("1"), filterSessionsByQuery(sessions, "审查 一期").map { it.sessionId })
    }

    @Test
    fun noMatchReturnsEmpty() {
        assertTrue(filterSessionsByQuery(sessions, "zzz").isEmpty())
    }
}

package top.xlaw.fachuan.core.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.ScopeOption

class ScopeOptionFilterTest {
    private val options = listOf(
        ScopeOption("contract:1", "contract", "买卖合同 A"),
        ScopeOption("case:2", "case", "张三诉李四"),
        ScopeOption("contract:3", "contract", "房屋租赁"),
        ScopeOption("case:4", "case", "王五借款纠纷"),
    )

    @Test
    fun groupsProjectsAndCasesPreservingOrder() {
        assertEquals(listOf("contract:1", "contract:3"), ScopeOptionFilter.projects(options).map { it.id })
        assertEquals(listOf("case:2", "case:4"), ScopeOptionFilter.cases(options).map { it.id })
    }

    @Test
    fun blankQueryReturnsAllOptions() {
        assertSame(options, ScopeOptionFilter.filter(options, ""))
        assertSame(options, ScopeOptionFilter.filter(options, "   "))
    }

    @Test
    fun matchesChineseNameAfterTrim() {
        assertEquals(
            listOf("contract:1"),
            ScopeOptionFilter.filter(options, "  合同  ").map { it.id },
        )
        assertEquals(listOf("case:2"), ScopeOptionFilter.filter(options, "张三").map { it.id })
    }

    @Test
    fun matchesNameOrIdIgnoringCase() {
        assertEquals(listOf("contract:1"), ScopeOptionFilter.filter(options, "买卖合同 a").map { it.id })
        assertEquals(listOf("contract:1"), ScopeOptionFilter.filter(options, "CONTRACT:1").map { it.id })
    }

    @Test
    fun noMatchReturnsEmptyList() {
        assertTrue(ScopeOptionFilter.filter(options, "不存在的归属").isEmpty())
    }
}

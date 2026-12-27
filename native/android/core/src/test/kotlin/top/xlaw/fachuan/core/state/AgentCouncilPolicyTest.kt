package top.xlaw.fachuan.core.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** 多专家合议（L1）纯逻辑：≤5 栏、去重保序、满栏拒绝与展示标签。 */
class AgentCouncilPolicyTest {
    @Test
    fun toggleAddsAndRemovesPreservingOrder() {
        val first = AgentCouncilPolicy.toggle(emptyList(), "pi")
        assertEquals(listOf("pi"), first.kinds)
        assertTrue(first.changed)
        val second = AgentCouncilPolicy.toggle(first.kinds, "dsh")
        assertEquals(listOf("pi", "dsh"), second.kinds)
        val removed = AgentCouncilPolicy.toggle(second.kinds, "pi")
        assertEquals(listOf("dsh"), removed.kinds)
        assertTrue(removed.changed)
    }

    @Test
    fun toggleRejectsWhenAtMaxLanes() {
        val five = listOf("a", "b", "c", "d", "e")
        val result = AgentCouncilPolicy.toggle(five, "f")
        assertFalse(result.changed)
        assertTrue(result.rejectedByLimit)
        assertEquals(five, result.kinds)
        // 满栏时仍可取消已选项
        val remove = AgentCouncilPolicy.toggle(five, "c")
        assertTrue(remove.changed)
        assertEquals(listOf("a", "b", "d", "e"), remove.kinds)
    }

    @Test
    fun clampTrimsDedupesAndCapsAtFive() {
        val clamped = AgentCouncilPolicy.clamp(
            listOf(" pi ", "", "dsh", "pi", "a", "b", "c", "d", "e"),
        )
        assertEquals(listOf("pi", "dsh", "a", "b", "c"), clamped)
        assertEquals(AgentCouncilPolicy.MAX_LANES, 5)
    }

    @Test
    fun toggleBlankKindIsNoop() {
        val result = AgentCouncilPolicy.toggle(listOf("pi"), "   ")
        assertFalse(result.changed)
        assertFalse(result.rejectedByLimit)
        assertEquals(listOf("pi"), result.kinds)
    }

    @Test
    fun displayLabelsKnownAndUnknown() {
        assertEquals("Pi", AgentCouncilPolicy.displayLabel("pi"))
        assertEquals("Pydantic AI", AgentCouncilPolicy.displayLabel("pydantic-ai"))
        assertEquals("DSH", AgentCouncilPolicy.displayLabel("dsh"))
        assertEquals("自研", AgentCouncilPolicy.displayLabel("自研"))
        assertEquals("Claude", AgentCouncilPolicy.displayLabel(" CLAUDE "))
    }
}

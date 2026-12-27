package top.xlaw.fachuan.core.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.ToolState

/**
 * [groupToolMessages] / [toolGroupSummary] 的 JVM 单测（批11 工具时间线折叠）：
 * 连续同轮同栏 ≥2 工具成组、单工具保持 Single、非工具/换轮/换栏截断、摘要各状态与 key 稳定性。
 */
class ToolTimelineGroupingTest {
    private fun tool(
        id: String,
        state: ToolState? = ToolState.Ok,
        turn: String? = "turn-1",
        agent: String? = null,
        name: String = "search_cases",
    ): CopilotMessage = CopilotMessage(
        id = id,
        role = ChatRole.Tool,
        toolName = name,
        toolState = state,
        toolCallId = "call-$id",
        toolStartedAt = 1_000L,
        toolEndedAt = if (state == ToolState.Ok || state == ToolState.Error) 1_500L else null,
        localTurn = turn,
        agentKind = agent,
    )

    private fun assistant(id: String, turn: String? = "turn-1"): CopilotMessage = CopilotMessage(
        id = id,
        role = ChatRole.Assistant,
        content = "正文",
        localTurn = turn,
    )

    private fun user(id: String): CopilotMessage = CopilotMessage(id = id, role = ChatRole.User, content = "问")

    @Test
    fun threeAdjacentToolsCollapseIntoOneGroupPreservingOrder() {
        val a = tool("t1", ToolState.Ok)
        val b = tool("t2", ToolState.Ok)
        val c = tool("t3", ToolState.Running)
        val entries = groupToolMessages(listOf(a, b, c))
        assertEquals(1, entries.size)
        val group = (entries.single() as TimelineEntry.ToolGroup).group
        assertEquals(listOf("t1", "t2", "t3"), group.items.map { it.id })
        assertEquals(3, group.size)
        assertEquals(2, group.doneCount)
        assertEquals(1, group.runningCount)
        assertEquals(0, group.stoppedCount)
        assertEquals(0, group.failedCount)
        assertEquals(0, group.pausedCount)
        assertTrue(group.inFlight)
        assertEquals("t3", group.activeItem?.id)
    }

    @Test
    fun assistantMessageTruncatesToolGroup() {
        val entries = groupToolMessages(
            listOf(
                tool("t1"),
                tool("t2"),
                assistant("a1"),
                tool("t3"),
                tool("t4"),
            ),
        )
        assertEquals(3, entries.size)
        val first = entries[0] as TimelineEntry.ToolGroup
        assertEquals(listOf("t1", "t2"), first.group.items.map { it.id })
        val middle = entries[1] as TimelineEntry.Single
        assertEquals("a1", middle.message.id)
        val last = entries[2] as TimelineEntry.ToolGroup
        assertEquals(listOf("t3", "t4"), last.group.items.map { it.id })
    }

    @Test
    fun singleToolStaysSingleAndNonToolMessagesKeepOrder() {
        val entries = groupToolMessages(listOf(user("u1"), tool("t1"), assistant("a1"), user("u2")))
        assertEquals(4, entries.size)
        assertTrue(entries[0] is TimelineEntry.Single)
        val singleTool = entries[1] as TimelineEntry.Single
        assertEquals("t1", singleTool.message.id)
        assertTrue(entries[2] is TimelineEntry.Single)
        assertTrue(entries[3] is TimelineEntry.Single)
    }

    @Test
    fun differentLocalTurnDoesNotMerge() {
        val entries = groupToolMessages(
            listOf(
                tool("t1", turn = "turn-1"),
                tool("t2", turn = "turn-1"),
                tool("t3", turn = "turn-2"),
                tool("t4", turn = "turn-2"),
            ),
        )
        assertEquals(2, entries.size)
        assertEquals(listOf("t1", "t2"), (entries[0] as TimelineEntry.ToolGroup).group.items.map { it.id })
        assertEquals(listOf("t3", "t4"), (entries[1] as TimelineEntry.ToolGroup).group.items.map { it.id })
    }

    @Test
    fun differentAgentKindsStayInSeparateGroupsEvenInSameTurn() {
        val entries = groupToolMessages(
            listOf(
                tool("t1", agent = "pydantic-ai"),
                tool("t2", agent = "pydantic-ai"),
                tool("t3", agent = "claude-agent"),
                tool("t4", agent = "claude-agent"),
            ),
        )
        assertEquals(2, entries.size)
        assertEquals("pydantic-ai", (entries[0] as TimelineEntry.ToolGroup).group.items.first().agentKind)
        assertEquals("claude-agent", (entries[1] as TimelineEntry.ToolGroup).group.items.first().agentKind)
    }

    @Test
    fun interleavedAgentKindsBreakIntoSeparateContiguousRuns() {
        val entries = groupToolMessages(
            listOf(
                tool("t1", agent = "a"),
                tool("t2", agent = "b"),
                tool("t3", agent = "a"),
            ),
        )
        assertEquals(3, entries.size)
        assertTrue(entries.all { it is TimelineEntry.Single })
    }

    @Test
    fun historyRowsWithoutLocalTurnStillGroupWhenAdjacent() {
        val entries = groupToolMessages(listOf(tool("t1", turn = null), tool("t2", turn = null)))
        assertEquals(1, entries.size)
        val group = (entries.single() as TimelineEntry.ToolGroup).group
        assertEquals(2, group.size)
    }

    @Test
    fun nullAndNonNullLocalTurnDoNotMerge() {
        val entries = groupToolMessages(listOf(tool("t1", turn = null), tool("t2", turn = "turn-1")))
        assertEquals(2, entries.size)
        assertTrue(entries.all { it is TimelineEntry.Single })
    }

    @Test
    fun groupKeyIsStableWhenGroupGrowsAtTail() {
        val two = (groupToolMessages(listOf(tool("t1"), tool("t2"))).single() as TimelineEntry.ToolGroup).group
        val three = (
            groupToolMessages(listOf(tool("t1"), tool("t2"), tool("t3")))
                .single() as TimelineEntry.ToolGroup
            ).group
        assertEquals(two.key, three.key)
        assertEquals("t1", three.key)
    }

    @Test
    fun summaryFormatMatchesRequirementForMixedStates() {
        val group = (
            groupToolMessages(
                listOf(
                    tool("t1", ToolState.Ok),
                    tool("t2", ToolState.Ok),
                    tool("t3", ToolState.Running),
                ),
            ).single() as TimelineEntry.ToolGroup
            ).group
        assertEquals("工具调用 · 3 步 · 已完成 2 / 进行中 1", toolGroupSummary(group))
    }

    @Test
    fun summaryListsStoppedFailedAndPausedStates() {
        val group = (
            groupToolMessages(
                listOf(
                    tool("t1", ToolState.Ok),
                    tool("t2", ToolState.Running),
                    tool("t3", ToolState.Paused),
                    tool("t4", ToolState.Stopped),
                    tool("t5", ToolState.Error),
                ),
            ).single() as TimelineEntry.ToolGroup
            ).group
        assertEquals(1, group.doneCount)
        assertEquals(1, group.runningCount)
        assertEquals(1, group.pausedCount)
        assertEquals(1, group.stoppedCount)
        assertEquals(1, group.failedCount)
        assertEquals("工具调用 · 5 步 · 已完成 1 / 进行中 1 / 等待审批 1 / 已停止 1 / 失败 1", toolGroupSummary(group))
        assertTrue(group.inFlight)
    }

    @Test
    fun summaryShowsOnlyInProgressWhenAllToolsRunning() {
        val group = (
            groupToolMessages(listOf(tool("t1", ToolState.Running), tool("t2", ToolState.Preparing)))
                .single() as TimelineEntry.ToolGroup
            ).group
        assertEquals("工具调用 · 2 步 · 进行中 2", toolGroupSummary(group))
        assertEquals("t1", group.activeItem?.id)
    }

    @Test
    fun completedGroupIsNotInFlightAndHasNoActiveItem() {
        val group = (
            groupToolMessages(listOf(tool("t1", ToolState.Ok), tool("t2", ToolState.Error)))
                .single() as TimelineEntry.ToolGroup
            ).group
        assertFalse(group.inFlight)
        assertNull(group.activeItem)
        assertEquals("工具调用 · 2 步 · 已完成 1 / 失败 1", toolGroupSummary(group))
        assertEquals(ToolState.Error, group.items[1].toolState)
    }

    @Test
    fun nullToolStateCountsAsDoneAndKeepsSummaryComplete() {
        val group = (
            groupToolMessages(listOf(tool("t1", null), tool("t2", ToolState.Ok)))
                .single() as TimelineEntry.ToolGroup
            ).group
        assertEquals(2, group.doneCount)
        assertEquals("工具调用 · 2 步 · 已完成 2", toolGroupSummary(group))
    }

    @Test
    fun emptyInputYieldsNoEntries() {
        assertEquals(emptyList<TimelineEntry>(), groupToolMessages(emptyList()))
    }

    @Test
    fun unchangedEntriesAreReusedAcrossCallsWhenMessagesAreSameInstances() {
        val a = user("u1")
        val b = assistant("a1")
        val t1 = tool("t1")
        val t2 = tool("t2")
        val first = groupToolMessages(listOf(a, t1, t2, b))
        // 下一批只追加尾部新消息：前面未变条目必须复用同一实例（LazyColumn 行参数稳定）
        val third = tool("t3")
        val second = groupToolMessages(listOf(a, t1, t2, b, third), reuseFrom = first)
        assertEquals(first.size, second.size - 1)
        assertTrue(first[0] === second[0])
        assertTrue(first[1] === second[1])
        assertTrue(first[2] === second[2])
        // 组内追加工具：组对象更新（3 步），但前面的单条仍复用
        val t4 = tool("t4")
        val thirdCall = groupToolMessages(listOf(a, t1, t2, t4, b, third), reuseFrom = second)
        assertTrue(thirdCall[0] === second[0])
        val grown = thirdCall[1] as TimelineEntry.ToolGroup
        assertEquals(listOf("t1", "t2", "t4"), grown.group.items.map { it.id })
        assertFalse(first[1] === grown)
    }

    @Test
    fun changedToolInstanceRebuildsGroupInsteadOfReusingStaleOne() {
        val t1 = tool("t1", ToolState.Running)
        val t2 = tool("t2", ToolState.Running)
        val first = groupToolMessages(listOf(t1, t2))
        val updated = listOf(t1.copy(toolState = ToolState.Ok), t2)
        val second = groupToolMessages(updated, reuseFrom = first)
        val group = (second.single() as TimelineEntry.ToolGroup).group
        assertEquals(1, group.doneCount)
        assertEquals(1, group.runningCount)
        assertEquals(ToolState.Ok, group.items[0].toolState)
        assertFalse(group.inFlight.not())
    }

    @Test
    fun everyInputMessageAppearsExactlyOnceInOrder() {
        val input = listOf(
            user("u1"),
            tool("t1"),
            tool("t2"),
            assistant("a1"),
            tool("t3"),
            user("u2"),
            tool("t4"),
            tool("t5"),
            tool("t6"),
        )
        val flat = groupToolMessages(input).flatMap { entry ->
            when (entry) {
                is TimelineEntry.Single -> listOf(entry.message.id)
                is TimelineEntry.ToolGroup -> entry.group.items.map { it.id }
            }
        }
        assertEquals(input.map { it.id }, flat)
    }
}

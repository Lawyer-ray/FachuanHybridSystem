package top.xlaw.fachuan.core.state

import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.ToolState

/**
 * 一条时间线分组：同一轮（`localTurn`）且同一专家栏（`agentKind`）里**连续相邻**的 ≥2 个工具调用。
 *
 * `key` 取组内首条消息 id（组在流式期间只会向尾部增长，首条稳定；与单卡 LazyColumn key 同一口径，
 * 单工具长成多工具时 key 不换），UI 用它做展开状态与 testTag；
 * 计数按 [ToolState] 归并：`Preparing`/`Running` → 进行中，`Paused` → 等待审批，`Ok`/未知 → 已完成，
 * `Stopped` → 已停止，`Error` → 失败。
 */
data class ToolTimelineGroup(
    val key: String,
    val items: List<CopilotMessage>,
    val runningCount: Int = 0,
    val doneCount: Int = 0,
    val stoppedCount: Int = 0,
    val failedCount: Int = 0,
    val pausedCount: Int = 0,
) {
    val size: Int get() = items.size

    /** 组内仍有在飞步骤（准备中/执行中/等待审批）：折叠标题行据此显示转圈 + 当前步骤摘要。 */
    val inFlight: Boolean get() = runningCount > 0 || pausedCount > 0

    /** 当前在飞步骤（第一条非终态工具卡）；全部完成后为 null。 */
    val activeItem: CopilotMessage?
        get() = items.firstOrNull { item ->
            item.toolState == ToolState.Preparing ||
                item.toolState == ToolState.Running ||
                item.toolState == ToolState.Paused
        }
}

/** 消息列的时间线条目：单条消息原样渲染，连续多工具调用折叠成 [ToolGroup]。 */
sealed interface TimelineEntry {
    data class Single(val message: CopilotMessage) : TimelineEntry

    data class ToolGroup(val group: ToolTimelineGroup) : TimelineEntry
}

/**
 * 把消息列归并成时间线条目（纯函数，保序）：
 * - 连续相邻的 `ChatRole.Tool` 消息且 `localTurn` 相同、`agentKind` 相同 → 合并为 [ToolTimelineGroup]；
 * - 组内只有 1 条时保持 [TimelineEntry.Single]（单工具仍按原样单卡渲染）；
 * - 任意非 Tool 消息 / 不同 `localTurn` / 不同 `agentKind` 都会截断当前组；
 * - 不改变原顺序、不丢消息（每个输入消息恰好出现在一个条目中）。
 *
 * 历史消息没有 `localTurn`（null）：相邻工具行同为 null 时视为同轮（历史按 serverId 排序，
 * 轮与轮之间必有 user/assistant 行隔开）。多专家合议时不同 `agentKind` 各自成组，互不串栏。
 */
fun groupToolMessages(
    messages: List<CopilotMessage>,
    reuseFrom: List<TimelineEntry> = emptyList(),
): List<TimelineEntry> {
    if (messages.isEmpty()) return emptyList()
    // 流式每批合帧都会重新归组；未变的条目复用上一次实例，避免 LazyColumn 所有行因新包装对象被迫重组。
    val oldSingles = HashMap<String, TimelineEntry.Single>()
    val oldGroups = HashMap<String, TimelineEntry.ToolGroup>()
    for (entry in reuseFrom) {
        when (entry) {
            is TimelineEntry.Single -> oldSingles[entry.message.id] = entry
            is TimelineEntry.ToolGroup -> oldGroups[entry.group.key] = entry
        }
    }
    val entries = ArrayList<TimelineEntry>(messages.size)
    var index = 0
    while (index < messages.size) {
        val head = messages[index]
        if (head.role != ChatRole.Tool) {
            val old = oldSingles[head.id]
            entries.add(if (old != null && old.message === head) old else TimelineEntry.Single(head))
            index++
            continue
        }
        var end = index + 1
        while (end < messages.size) {
            val next = messages[end]
            if (next.role != ChatRole.Tool) break
            if (next.localTurn != head.localTurn) break
            if (next.agentKind != head.agentKind) break
            end++
        }
        val items = messages.subList(index, end).toList()
        entries.add(
            if (items.size == 1) {
                val old = oldSingles[items[0].id]
                if (old != null && old.message === items[0]) old else TimelineEntry.Single(items[0])
            } else {
                val reusable = oldGroups[items[0].id]
                if (reusable != null && sameItems(reusable.group.items, items)) {
                    reusable
                } else {
                    TimelineEntry.ToolGroup(buildToolTimelineGroup(items))
                }
            },
        )
        index = end
    }
    return entries
}

/** 组内消息全部是同一批实例（未变）时才能复用旧组；流式尾部追加/状态更新会换成新实例。 */
private fun sameItems(previous: List<CopilotMessage>, next: List<CopilotMessage>): Boolean {
    if (previous.size != next.size) return false
    for (i in previous.indices) {
        if (previous[i] !== next[i]) return false
    }
    return true
}

/** 折叠组标题文案：`工具调用 · 3 步 · 已完成 2 / 进行中 1`（只列非零状态）。 */
fun toolGroupSummary(group: ToolTimelineGroup): String {
    val parts = ArrayList<String>(5)
    if (group.doneCount > 0) parts.add("已完成 ${group.doneCount}")
    if (group.runningCount > 0) parts.add("进行中 ${group.runningCount}")
    if (group.pausedCount > 0) parts.add("等待审批 ${group.pausedCount}")
    if (group.stoppedCount > 0) parts.add("已停止 ${group.stoppedCount}")
    if (group.failedCount > 0) parts.add("失败 ${group.failedCount}")
    val base = "工具调用 · ${group.items.size} 步"
    return if (parts.isEmpty()) base else "$base · ${parts.joinToString(" / ")}"
}

private fun buildToolTimelineGroup(items: List<CopilotMessage>): ToolTimelineGroup {
    var running = 0
    var done = 0
    var stopped = 0
    var failed = 0
    var paused = 0
    for (item in items) {
        when (item.toolState) {
            ToolState.Preparing, ToolState.Running -> running++
            ToolState.Paused -> paused++
            ToolState.Stopped -> stopped++
            ToolState.Error -> failed++
            ToolState.Ok, null -> done++
        }
    }
    return ToolTimelineGroup(
        key = items.first().id,
        items = items,
        runningCount = running,
        doneCount = done,
        stoppedCount = stopped,
        failedCount = failed,
        pausedCount = paused,
    )
}

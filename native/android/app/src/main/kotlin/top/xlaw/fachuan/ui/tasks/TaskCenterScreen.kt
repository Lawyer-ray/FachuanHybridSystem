package top.xlaw.fachuan.ui.tasks

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.path
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import top.xlaw.fachuan.core.model.TaskCenterModel
import top.xlaw.fachuan.core.model.TaskItem
import top.xlaw.fachuan.core.model.UsageDailyRow
import top.xlaw.fachuan.core.model.UsageSummary
import top.xlaw.fachuan.store.AppSessionStore
import top.xlaw.fachuan.ui.stateSlice
import top.xlaw.fachuan.ui.theme.FachuanIcons
import top.xlaw.fachuan.ui.theme.LocalFachuanColors
import java.util.Locale

/**
 * 任务中心页（X1 / BENCHMARK E4 / 审计 D-22）。
 *
 * 数据面：`origin=task` 会话列表 + 活动任务逐个 `GET /agent/tasks/{session_id}` 补状态（[AppSessionStore.refreshTaskCenter]），
 * 不依赖当前会话；取消走 `DELETE /agent/tasks/{session_id}`（仅排队中可出队，运行中由后端如实拒绝）；
 * 点击任务行 `store.selectSession(sessionId)` 返回 Bot 页查看详情。
 *
 * 同时展示近 30 天用量汇总（X5，`/agent/usage*`）：入口只落在这里，避免触碰设置页/上下文弹窗（另线所有权）。
 * 文案全部来自 [TaskItem]/[UsageSummary] 的只读字段，不拼任何后端原始报错堆栈。
 */
object TaskCenterTags {
    const val SCREEN = "task.center.screen"
    const val BACK = "task.center.back"
    const val REFRESH = "task.center.refresh"
    const val LIST = "task.center.list"
    const val EMPTY = "task.center.empty"
    const val ERROR = "task.center.error"
    const val USAGE = "task.center.usage"
    const val USAGE_TREND = "task.center.usage.trend"
    const val LOADING = "task.center.loading"

    fun usageTrendBar(day: String): String = "task.center.usage.trend.bar.$day"

    fun row(sessionId: String): String = "task.center.row.$sessionId"

    fun cancel(sessionId: String): String = "task.center.cancel.$sessionId"

    fun status(sessionId: String): String = "task.center.status.$sessionId"
}

/** 更新时间文案（纯函数）：ISO-8601 → `MM-DD HH:mm`（本地字符串截取，不依赖时区库）；空/不可解析原样返回。 */
fun taskTimeLabel(raw: String): String {
    val text = raw.trim()
    if (text.isEmpty()) return ""
    val t = text.indexOf('T')
    if (t <= 0) return text
    val date = text.substring(0, t)
    val rest = text.substring(t + 1)
    if (rest.length < 5) return date
    val time = rest.substring(0, 5)
    return if (date.length >= 10) "${date.substring(5, 10)} $time" else "$date $time"
}

/** 用量 token 可读文案（纯函数）：`12,345` / `1.2万` 等，避免长数字撑爆行宽。 */
fun usageTokenLabel(tokens: Long): String = when {
    tokens <= 0L -> "0"
    tokens >= 100_000_000L -> String.format(Locale.US, "%.2f亿", tokens / 100_000_000.0)
    tokens >= 10_000L -> String.format(Locale.US, "%.1f万", tokens / 10_000.0)
    else -> String.format(Locale.US, "%,d", tokens)
}

/**
 * 任务状态展示文案（纯函数，N-R3-04）：`TaskItem` 只暴露归一化后的 `TaskState` 枚举，
 * 无法区分「历史上 `task_state` 为空」与「真正的未知值」，因此展示层把 `Unknown` 统一
 * 改文案为「未记录状态」（不再显「未知状态」），不删除、仍可点开查看会话。
 */
fun taskStatusLabel(state: TaskItem.TaskState): String = when (state) {
    TaskItem.TaskState.Unknown -> "未记录状态"
    else -> state.label
}

/** 任务展示排序档位（纯函数，N-R3-04）：活动 → 失败 → 已完成 → 已取消 → 未记录状态（Unknown 统一置底）。 */
fun taskDisplayRank(state: TaskItem.TaskState): Int = when (state) {
    TaskItem.TaskState.Running -> 0
    TaskItem.TaskState.Queued -> 1
    TaskItem.TaskState.Failed -> 2
    TaskItem.TaskState.Succeeded -> 3
    TaskItem.TaskState.Cancelled -> 4
    TaskItem.TaskState.Unknown -> 5
}

/**
 * 任务列表展示排序（纯函数，N-R3-04）：未知/空状态的历史任务（`task_state` 为空的历史数据归为 `Unknown`）
 * 一律置底，同档按更新时间倒序；不删除条目（点开仍可查看会话）。
 */
fun orderTasksForDisplay(items: List<TaskItem>): List<TaskItem> =
    items.sortedWith(compareBy<TaskItem> { taskDisplayRank(it.state) }.thenByDescending { it.updatedAt })

/** 任务状态点的语义色（纯函数；色彩 token 来自主题，不硬编码）。 */
@Composable
private fun taskStatusColor(state: TaskItem.TaskState): Color {
    val semantic = LocalFachuanColors.current
    return when (state) {
        TaskItem.TaskState.Running -> MaterialTheme.colorScheme.primary
        TaskItem.TaskState.Queued -> semantic.statusYellow
        TaskItem.TaskState.Succeeded -> semantic.statusGreen
        TaskItem.TaskState.Failed -> semantic.statusRed
        TaskItem.TaskState.Cancelled, TaskItem.TaskState.Unknown -> MaterialTheme.colorScheme.onSurfaceVariant
    }
}

@Composable
fun TaskCenterScreen(store: AppSessionStore, onBack: () -> Unit, onOpenSession: (String) -> Unit) {
    val items by store.stateSlice { it.taskItems }
    val loading by store.stateSlice { it.taskLoading }
    val error by store.stateSlice { it.taskError }
    val cancelling by store.stateSlice { it.cancellingTaskIds }
    val usage by store.stateSlice { it.usageSummary }
    val usageByModel by store.stateSlice { it.usageByModel }
    val usageDaily by store.stateSlice { it.usageDaily }
    val usageLoading by store.stateSlice { it.usageLoading }
    val semantic = LocalFachuanColors.current
    val orderedItems = remember(items) { orderTasksForDisplay(items) }

    LaunchedEffect(Unit) {
        store.refreshTaskCenter()
        store.loadUsageSummary(days = 30)
    }
    BackHandler(onBack = onBack)

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(MaterialTheme.colorScheme.background)
            .testTag(TaskCenterTags.SCREEN),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .statusBarsPadding()
                .heightIn(min = 52.dp)
                .padding(horizontal = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            IconButton(
                onClick = onBack,
                modifier = Modifier
                    .minimumInteractiveComponentSize()
                    .testTag(TaskCenterTags.BACK),
            ) {
                Icon(
                    imageVector = TaskCenterIcons.Back,
                    contentDescription = "返回",
                    modifier = Modifier.size(20.dp),
                    tint = MaterialTheme.colorScheme.onSurface,
                )
            }
            Text(
                text = "任务中心",
                style = MaterialTheme.typography.titleMedium.copy(fontWeight = FontWeight.SemiBold),
                color = MaterialTheme.colorScheme.onSurface,
                modifier = Modifier.weight(1f),
            )
            IconButton(
                onClick = {
                    store.refreshTaskCenter()
                    store.loadUsageSummary(days = 30)
                },
                modifier = Modifier
                    .minimumInteractiveComponentSize()
                    .testTag(TaskCenterTags.REFRESH),
            ) {
                Icon(
                    imageVector = FachuanIcons.Refresh,
                    contentDescription = "刷新任务",
                    modifier = Modifier.size(19.dp),
                    tint = MaterialTheme.colorScheme.onSurface,
                )
            }
        }
        HorizontalDivider(color = semantic.border, thickness = 0.75.dp)

        error?.takeIf { it.isNotBlank() }?.let { message ->
            Surface(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 14.dp, vertical = 8.dp)
                    .testTag(TaskCenterTags.ERROR)
                    .semantics { liveRegion = LiveRegionMode.Polite },
                shape = RoundedCornerShape(10.dp),
                color = MaterialTheme.colorScheme.errorContainer,
                contentColor = MaterialTheme.colorScheme.onErrorContainer,
            ) {
                Row(
                    modifier = Modifier.padding(start = 12.dp, end = 4.dp, top = 4.dp, bottom = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        text = message,
                        style = MaterialTheme.typography.bodySmall,
                        modifier = Modifier.weight(1f),
                    )
                    TextButton(onClick = { store.refreshTaskCenter() }) {
                        Text("重试", style = MaterialTheme.typography.labelMedium)
                    }
                }
            }
        }

        if (loading && items.isEmpty()) {
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(vertical = 32.dp)
                    .testTag(TaskCenterTags.LOADING),
                contentAlignment = Alignment.Center,
            ) {
                CircularProgressIndicator(
                    modifier = Modifier.size(22.dp),
                    strokeWidth = 2.dp,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }

        LazyColumn(
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth()
                .testTag(TaskCenterTags.LIST),
            contentPadding = androidx.compose.foundation.layout.PaddingValues(
                start = 14.dp,
                end = 14.dp,
                top = 10.dp,
                bottom = 20.dp,
            ),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            item(key = "usage-card", contentType = "usage") {
                UsageSummaryCard(
                    summary = usage,
                    byModel = usageByModel,
                    daily = usageDaily,
                    loading = usageLoading,
                )
            }
            if (items.isEmpty()) {
                if (!loading) {
                    item(key = "empty", contentType = "empty") {
                        Column(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 8.dp, vertical = 28.dp)
                                .testTag(TaskCenterTags.EMPTY),
                            horizontalAlignment = Alignment.CenterHorizontally,
                            verticalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            Text(
                                text = "暂无后台任务",
                                style = MaterialTheme.typography.titleSmall,
                                color = MaterialTheme.colorScheme.onSurface,
                            )
                            Text(
                                text = "在输入框里把长任务交给后台执行后，进度与结果会出现在这里。",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }
                }
            } else {
                items(items = orderedItems, key = { it.sessionId }, contentType = { "task-row" }) { item ->
                    TaskRow(
                        item = item,
                        cancelling = item.sessionId in cancelling,
                        onOpen = { onOpenSession(item.sessionId) },
                        onCancel = { store.cancelTask(item.sessionId) },
                    )
                }
            }
        }
    }
}

@Composable
private fun TaskRow(item: TaskItem, cancelling: Boolean, onOpen: () -> Unit, onCancel: () -> Unit) {
    val semantic = LocalFachuanColors.current
    val dotColor = taskStatusColor(item.state)
    val timeText = taskTimeLabel(item.updatedAt)
    Surface(
        shape = RoundedCornerShape(12.dp),
        color = MaterialTheme.colorScheme.surfaceContainerLowest,
        border = BorderStroke(1.dp, semantic.border),
        modifier = Modifier
            .fillMaxWidth()
            .testTag(TaskCenterTags.row(item.sessionId))
            .clickable(onClick = onOpen)
            .semantics(mergeDescendants = true) {
                contentDescription = "${item.title.ifBlank { "未命名任务" }}，${taskStatusLabel(item.state)}"
            },
    ) {
        Column(
            modifier = Modifier.fillMaxWidth().padding(start = 14.dp, end = 8.dp, top = 10.dp, bottom = 10.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Box(
                    modifier = Modifier
                        .size(8.dp)
                        .background(dotColor, CircleShape)
                        .testTag(TaskCenterTags.status(item.sessionId)),
                )
                Text(
                    text = item.title.ifBlank { "未命名任务" },
                    style = MaterialTheme.typography.bodyMedium.copy(fontWeight = FontWeight.Medium),
                    color = MaterialTheme.colorScheme.onSurface,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )
                Text(
                    text = taskStatusLabel(item.state),
                    style = MaterialTheme.typography.labelMedium,
                    color = dotColor,
                )
            }
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                val meta = buildList {
                    item.scopeName.takeIf { it.isNotBlank() }?.let(::add)
                    if (timeText.isNotBlank()) add(timeText)
                }.joinToString(" · ")
                if (meta.isNotBlank()) {
                    Text(
                        text = meta,
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f),
                    )
                } else {
                    Spacer(modifier = Modifier.weight(1f))
                }
                if (item.supportsCancel) {
                    TextButton(
                        onClick = onCancel,
                        enabled = !cancelling,
                        modifier = Modifier
                            .minimumInteractiveComponentSize()
                            .testTag(TaskCenterTags.cancel(item.sessionId)),
                    ) {
                        Text(
                            text = if (cancelling) "取消中…" else "取消任务",
                            style = MaterialTheme.typography.labelMedium,
                        )
                    }
                }
            }
            item.failureText?.let { failure ->
                Text(
                    text = failure,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error,
                )
            }
        }
    }
}

@Composable
private fun UsageSummaryCard(
    summary: UsageSummary?,
    byModel: List<top.xlaw.fachuan.core.model.UsageByModelRow>,
    daily: List<UsageDailyRow>,
    loading: Boolean,
) {
    val semantic = LocalFachuanColors.current
    Surface(
        shape = RoundedCornerShape(12.dp),
        color = MaterialTheme.colorScheme.surfaceContainer,
        border = BorderStroke(0.75.dp, semantic.border),
        modifier = Modifier.fillMaxWidth().testTag(TaskCenterTags.USAGE),
    ) {
        Column(
            modifier = Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 10.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Text(
                text = "近 30 天用量",
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            when {
                summary == null && loading -> Text(
                    text = "正在加载…",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )

                summary == null -> Text(
                    text = "暂无用量数据",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )

                else -> {
                    Text(
                        text = usageHeadline(summary),
                        style = MaterialTheme.typography.bodyMedium.copy(fontWeight = FontWeight.Medium),
                        color = MaterialTheme.colorScheme.onSurface,
                    )
                    if (byModel.isNotEmpty()) {
                        Text(
                            text = byModel.take(3).joinToString(" · ") { row ->
                                "${row.model.ifBlank {
                                    "未记录模型"
                                }} ${
                                    usageTokenLabel(
                                        usageBilledTokens(row.inputTokens, row.outputTokens, row.cacheWriteTokens),
                                    )
                                }"
                            },
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            maxLines = 2,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    val trendBars = remember(daily) { usageTrendBars(daily) }
                    if (trendBars.isNotEmpty()) {
                        UsageTrendSection(trendBars)
                    }
                    if (summary.budgetWarn) {
                        Text(
                            text = "已接近月度用量预算",
                            style = MaterialTheme.typography.labelSmall,
                            color = semantic.statusRed,
                        )
                    }
                }
            }
        }
    }
}

/** 趋势图单根柱（纯函数数据）：`fraction` 为相对当日最大值的 0f..1f。 */
data class UsageTrendBar(val day: String, val tokens: Long, val fraction: Float)

/**
 * 计费口径 token（纯函数）：与后端 `UsageSummary.total_tokens`（`usage_stats.py`）一致，
 * 即 `input + output + cacheWrite`，**不含** `cacheRead`（重读的累计前缀，计入会让花费虚高数倍）。
 */
internal fun usageBilledTokens(inputTokens: Long, outputTokens: Long, cacheWriteTokens: Long): Long =
    inputTokens + outputTokens + cacheWriteTokens

/**
 * 近 N 天 token 趋势（纯函数）：忽略 `day` 为空的脏行，同一天重复行合并求和，
 * 按 `day` 字符串升序后取最后 [maxBars] 条；`maxBars <= 0` 回退 7。
 * 每日 token 口径与卡头 `UsageSummary.total_tokens` 对齐（[usageBilledTokens]，不含 cacheRead）。
 */
internal fun usageTrendBars(rows: List<UsageDailyRow>, maxBars: Int = 7): List<UsageTrendBar> {
    val limit = if (maxBars <= 0) 7 else maxBars
    val totals = LinkedHashMap<String, Long>()
    rows.forEach { row ->
        val day = row.day.trim()
        if (day.isEmpty()) return@forEach
        val tokens = usageBilledTokens(row.inputTokens, row.outputTokens, row.cacheWriteTokens)
        totals[day] = (totals[day] ?: 0L) + tokens.coerceAtLeast(0L)
    }
    if (totals.isEmpty()) return emptyList()
    val picked = totals.entries
        .sortedBy { it.key }
        .takeLast(limit)
    val maxTokens = picked.maxOf { it.value }
    return picked.map { (day, tokens) ->
        UsageTrendBar(
            day = day,
            tokens = tokens,
            fraction = if (maxTokens <= 0L) 0f else (tokens.toFloat() / maxTokens.toFloat()).coerceIn(0f, 1f),
        )
    }
}

/** 趋势日期简写（纯函数）：仅识别 `YYYY-MM-DD` 前缀 → `MM-DD`；其它非空原样返回。 */
internal fun usageTrendDayLabel(day: String): String {
    val text = day.trim()
    if (text.isEmpty()) return ""
    val hasDatePrefix = text.length >= 10 &&
        text[4] == '-' &&
        text[7] == '-' &&
        (0..3).all { text[it].isDigit() } &&
        (5..6).all { text[it].isDigit() } &&
        (8..9).all { text[it].isDigit() }
    return if (hasDatePrefix) text.substring(5, 10) else text
}

/** 单根柱无障碍描述（纯函数）：`12-28 1.2万`。 */
internal fun usageTrendBarDescription(day: String, tokens: Long): String =
    "${usageTrendDayLabel(day)} ${usageTokenLabel(tokens)}"

/** 趋势区间文案（纯函数）：首尾 `12-22 … 12-28`；不足 2 根取首日；空 → 空串。 */
internal fun usageTrendRangeLabel(bars: List<UsageTrendBar>): String = when {
    bars.isEmpty() -> ""
    bars.size == 1 -> usageTrendDayLabel(bars.first().day)
    else -> "${usageTrendDayLabel(bars.first().day)} … ${usageTrendDayLabel(bars.last().day)}"
}

/** 近 N 天 token 迷你柱状趋势（纯 Compose，无新依赖；只展示日期与 token，不涉账号/会话内容）。 */
@Composable
private fun UsageTrendSection(bars: List<UsageTrendBar>) {
    val primary = MaterialTheme.colorScheme.primary
    val muted = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.35f)
    val labelColor = MaterialTheme.colorScheme.onSurfaceVariant
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .testTag(TaskCenterTags.USAGE_TREND),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Text(
            text = "近 ${bars.size} 天趋势",
            style = MaterialTheme.typography.labelSmall,
            color = labelColor,
        )
        Row(
            modifier = Modifier.fillMaxWidth().height(36.dp),
            verticalAlignment = Alignment.Bottom,
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            bars.forEachIndexed { index, bar ->
                val rawHeight = 36.dp * bar.fraction.coerceIn(0f, 1f)
                val barHeight = if (rawHeight < 2.dp) 2.dp else rawHeight
                val barColor = if (index == bars.lastIndex) primary else muted
                Box(
                    modifier = Modifier
                        .weight(1f)
                        .height(barHeight)
                        .background(barColor, RoundedCornerShape(2.dp))
                        .testTag(TaskCenterTags.usageTrendBar(bar.day))
                        .semantics {
                            contentDescription = usageTrendBarDescription(bar.day, bar.tokens)
                        },
                )
            }
        }
        val range = usageTrendRangeLabel(bars)
        if (range.isNotBlank()) {
            Text(
                text = range,
                style = MaterialTheme.typography.labelSmall,
                color = labelColor,
                maxLines = 1,
            )
        }
    }
}

/** 用量首行文案（纯函数）：总 tokens / 轮次 / 缓存命中率 / 出错率。 */
fun usageHeadline(summary: UsageSummary): String {
    val parts = buildList {
        add("${usageTokenLabel(summary.totalTokens)} tokens")
        add("${summary.runs} 轮")
        if (summary.errorRuns > 0) add("失败 ${summary.errorRuns}")
        if (summary.cacheHitRate > 0.0) add("缓存命中 ${(summary.cacheHitRate * 100).toInt()}%")
    }
    return parts.joinToString(" · ")
}

/** 任务中心自用图标（不触碰共享的 `FachuanIcons.kt`，避免并行 lane 冲突）。 */
internal object TaskCenterIcons {
    val Back: ImageVector by lazy {
        ImageVector.Builder(
            name = "TaskCenterBack",
            defaultWidth = 24.dp,
            defaultHeight = 24.dp,
            viewportWidth = 24f,
            viewportHeight = 24f,
        ).apply {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(15f, 5f)
                lineTo(8f, 12f)
                lineTo(15f, 19f)
            }
        }.build()
    }
}

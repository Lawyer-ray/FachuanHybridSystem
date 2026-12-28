package top.xlaw.fachuan.ui.bot

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.size
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.testTagsAsResourceId
import androidx.compose.ui.unit.dp
import top.xlaw.fachuan.core.model.ContextUsage
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.theme.LocalFachuanColors
import kotlin.math.max
import kotlin.math.min

/** 上下文水位百分比文案：`percentLabel` 优先；`percent==null`（冷启 stats 未回 / total<=0）显示「—」而非「null%」。 */
internal fun contextPercentText(usage: ContextUsage): String =
    usage.percentLabel ?: usage.percent?.let { "$it%" } ?: "—"

/** 圆环进度（0..1）：百分比按小数绘制，>0 时至少给 4% 可见弧，避免「<1%」看起来像空环。 */
internal fun contextProgress(usage: ContextUsage): Float {
    val percent = usage.percent ?: return 0f
    if (percent <= 0) {
        val used = usage.used ?: 0
        val total = usage.total ?: 0
        return if (used > 0 && total > 0) MIN_RING_ARC_FRACTION else 0f
    }
    return min(1f, max(MIN_RING_ARC_FRACTION, percent / 100f))
}

/** 数值水位等级：决定圆环颜色（≥90 红、≥70 黄、其余中性）。未知/null 视为 0。 */
internal fun contextUsageLevel(percent: Int?): ContextUsageLevel = when {
    percent == null -> ContextUsageLevel.Normal
    percent >= 90 -> ContextUsageLevel.Critical
    percent >= 70 -> ContextUsageLevel.Warning
    else -> ContextUsageLevel.Normal
}

internal enum class ContextUsageLevel { Normal, Warning, Critical }

/** 把 token 数按千分位分组（176000 → `176,000`），避免长数字难读。 */
internal fun formatTokenCount(value: Int): String {
    val negative = value < 0
    val digits = kotlin.math.abs(value.toLong()).toString()
    val grouped = buildString {
        for ((index, ch) in digits.withIndex()) {
            if (index > 0 && (digits.length - index) % 3 == 0) append(',')
            append(ch)
        }
    }
    return if (negative) "-$grouped" else grouped
}

/**
 * 缓存命中率（0..100 取整）：`cacheRead / (input + cacheRead + cacheWrite)`（对齐 Web `domain/usage.ts`
 * 与 `MessageList.usageDetailLine` 口径）；分母 <= 0（或 cacheRead 缺失）返回 null，UI 显示「—」。
 */
internal fun contextCacheHitPercent(usage: ContextUsage): Int? {
    val read = usage.cacheReadTokens ?: return null
    val denom = (usage.inputTokens ?: 0) + read + (usage.cacheWriteTokens ?: 0)
    if (denom <= 0) return null
    return kotlin.math.round(read * 100.0 / denom).toInt()
}

/**
 * 上下文弹窗的明细行（基于 [ContextUsage]）：已用 / 总窗口 / 剩余 / 占用比例。
 *
 * 当 store 从 SessionStats 透传了四类 token（输入/输出/缓存读写）任一非 null 时，追加：
 * 输入 / 输出 / 缓存读 / 缓存写（千分位）与缓存命中率（分母 0 显示「—」）。
 * 四类全为 null（旧构造 / 流式帧未刷新）时保持原 4 行不变，不在本类伪造数据。
 */
internal fun contextDetailLines(usage: ContextUsage): List<String> {
    val used = usage.used
    val total = usage.total
    val lines = mutableListOf<String>()
    lines += "已用：${used?.let(::formatTokenCount) ?: "—"} tokens"
    lines += "总窗口：${total?.let(::formatTokenCount) ?: "—"} tokens"
    if (used != null && total != null && total > 0) {
        lines += "剩余：${formatTokenCount((total - used).coerceAtLeast(0))} tokens"
    }
    lines += "占用：${contextPercentText(usage)}"
    val tokenBuckets = listOf(
        usage.inputTokens,
        usage.outputTokens,
        usage.cacheReadTokens,
        usage.cacheWriteTokens,
    )
    if (tokenBuckets.any { it != null }) {
        lines += "输入：${usage.inputTokens?.let(::formatTokenCount) ?: "—"}"
        lines += "输出：${usage.outputTokens?.let(::formatTokenCount) ?: "—"}"
        lines += "缓存读：${usage.cacheReadTokens?.let(::formatTokenCount) ?: "—"}"
        lines += "缓存写：${usage.cacheWriteTokens?.let(::formatTokenCount) ?: "—"}"
        lines += "缓存命中率：${contextCacheHitPercent(usage)?.let { "$it%" } ?: "—"}"
    }
    return lines
}

private const val MIN_RING_ARC_FRACTION = 0.04f

/**
 * 上下文窗口水位徽标（对齐 macOS `ContextUsageRing`）：
 * 17dp 进度环 + 百分比文案（未知时「—」），点击确认后手动压缩；压缩中显示转圈与「压缩中」。
 *
 * 无障碍：整行用 [minimumInteractiveComponentSize] 补足 48dp 触控目标（视觉大小不变），
 * 并给出 `contentDescription`（水位文案 + 点击可压缩提示）。
 */
@OptIn(ExperimentalComposeUiApi::class)
@Composable
fun ContextUsageBadge(
    usage: ContextUsage?,
    isCompacting: Boolean,
    onCompact: (() -> Unit)?,
    modifier: Modifier = Modifier,
) {
    var showCompactDialog by remember { mutableStateOf(false) }
    if (usage == null && !isCompacting) return

    if (isCompacting) {
        Row(
            modifier = modifier.minimumInteractiveComponentSize(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            CircularProgressIndicator(
                modifier = Modifier.size(12.dp),
                strokeWidth = 1.5.dp,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Text(
                text = "压缩中",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        return
    }

    val current = usage ?: return
    val percent = current.percent
    val progress = contextProgress(current)
    val ringColor = when (contextUsageLevel(percent)) {
        ContextUsageLevel.Critical -> MaterialTheme.colorScheme.error
        ContextUsageLevel.Warning -> MaterialTheme.colorScheme.tertiary
        ContextUsageLevel.Normal -> MaterialTheme.colorScheme.onSurfaceVariant
    }
    val trackColor = LocalFachuanColors.current.border
    val percentText = contextPercentText(current)
    val badgeDescription = if (current.percent == null) {
        "上下文占用未知"
    } else {
        "上下文占用 $percentText"
    } + if (onCompact != null) "，点击可压缩" else ""

    Row(
        modifier = modifier
            .minimumInteractiveComponentSize()
            .testTag(UiTestTags.BOT_CONTEXT_BADGE)
            .semantics {
                contentDescription = badgeDescription
                role = Role.Button
            }
            .clickable(enabled = onCompact != null) {
                showCompactDialog = true
            },
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Canvas(modifier = Modifier.size(17.dp)) {
            val strokePx = 1.8.dp.toPx()
            val diameter = size.minDimension
            drawCircle(
                color = trackColor,
                radius = (diameter - strokePx) / 2f,
                style = Stroke(width = strokePx),
            )
            if (progress > 0f) {
                drawArc(
                    color = ringColor,
                    startAngle = -90f,
                    sweepAngle = 360f * progress,
                    useCenter = false,
                    topLeft = Offset(strokePx / 2f, strokePx / 2f),
                    size = Size(diameter - strokePx, diameter - strokePx),
                    style = Stroke(width = strokePx, cap = StrokeCap.Round),
                )
            }
        }
        Text(
            text = "上下文 $percentText",
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }

    if (showCompactDialog) {
        AlertDialog(
            onDismissRequest = { showCompactDialog = false },
            modifier = Modifier.semantics { testTagsAsResourceId = true },
            title = { Text("上下文窗口占用") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    val hasAnyStats = current.tokenDetailText != null ||
                        current.inputTokens != null ||
                        current.outputTokens != null ||
                        current.cacheReadTokens != null ||
                        current.cacheWriteTokens != null
                    if (!hasAnyStats) {
                        Text("token 统计暂未返回")
                    }
                    contextDetailLines(current).forEach { line ->
                        Text(
                            text = line,
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    Text(
                        when (contextUsageLevel(percent)) {
                            ContextUsageLevel.Critical -> "占用已超过 90%，建议尽快压缩上下文"
                            ContextUsageLevel.Warning -> "占用已达 70% 以上，压缩后将保留摘要与关键锚点"
                            ContextUsageLevel.Normal -> "压缩后将保留摘要与关键锚点"
                        },
                    )
                }
            },
            confirmButton = {
                TextButton(
                    onClick = {
                        showCompactDialog = false
                        onCompact?.invoke()
                    },
                    enabled = onCompact != null,
                    modifier = Modifier.testTag(UiTestTags.BOT_CONTEXT_COMPACT_CONFIRM),
                ) {
                    Text("压缩上下文")
                }
            },
            dismissButton = {
                TextButton(
                    onClick = { showCompactDialog = false },
                    modifier = Modifier.testTag(UiTestTags.BOT_CONTEXT_COMPACT_CANCEL),
                ) {
                    Text("取消")
                }
            },
        )
    }
}

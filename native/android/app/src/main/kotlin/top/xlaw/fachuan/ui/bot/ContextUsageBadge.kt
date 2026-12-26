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
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.testTagsAsResourceId
import androidx.compose.ui.unit.dp
import top.xlaw.fachuan.core.model.ContextUsage
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.theme.LocalFachuanColors
import kotlin.math.max
import kotlin.math.min

/**
 * 上下文窗口水位徽标（对齐 macOS `ContextUsageRing`）：
 * 17dp 进度环 + 百分比文案，点击确认后手动压缩；压缩中显示转圈与「压缩中」。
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
            modifier = modifier,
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
    val percent = current.percent ?: 0
    val progress = if (percent > 0) min(1f, max(0.04f, percent / 100f)) else 0f
    val ringColor = when {
        percent >= 90 -> MaterialTheme.colorScheme.error
        percent >= 70 -> MaterialTheme.colorScheme.tertiary
        else -> MaterialTheme.colorScheme.onSurfaceVariant
    }
    val trackColor = LocalFachuanColors.current.border
    val percentText = current.percentLabel ?: "${current.percent}%"

    Row(
        modifier = modifier
            .testTag(UiTestTags.BOT_CONTEXT_BADGE)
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
                    Text(current.tokenDetailText ?: "${current.used}/${current.total} tokens")
                    Text("当前占用 $percentText")
                    Text("压缩后将保留摘要与关键锚点")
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
                TextButton(onClick = { showCompactDialog = false }) {
                    Text("取消")
                }
            },
        )
    }
}

package top.xlaw.fachuan.ui.bot

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.ToolState
import top.xlaw.fachuan.ui.theme.FachuanIcons
import top.xlaw.fachuan.ui.theme.LocalFachuanColors

/**
 * 聊天消息列（对齐 macOS `MessageRow.swift` 与现代安卓 AI 对话排版）：
 * - 用户消息：右侧克制浅冷灰圆角气泡（`userBubble`）；
 * - 助手回复：无框通栏阅读流 + 可折叠思考过程 + 引用胶囊 + 反馈赞/踩；
 * - 工具调用：低调圆角状态条（绿/黄/红状态点 + 摘要）；
 * - 顶部支持分页加载更早历史消息。
 */
@Composable
fun MessageList(
    messages: List<CopilotMessage>,
    modifier: Modifier = Modifier,
    listState: LazyListState = rememberLazyListState(),
    hasMoreHistory: Boolean = false,
    loadingMoreHistory: Boolean = false,
    onLoadMoreHistory: (() -> Unit)? = null,
    onRateMessage: ((Int, String) -> Unit)? = null,
) {
    // 首次进入（切会话后历史刚回来）直接跳到底，不播滚动画：
    // 旧实现每次都用 animateScrollToItem，切会话瞬间会看到内容从顶部「翻」到底部
    // （对齐 Apple `scrollToLast(animated: false)` 的首帧语义）。
    var firstScroll by remember { mutableStateOf(true) }
    LaunchedEffect(messages.size, messages.lastOrNull()?.content?.length) {
        if (messages.isNotEmpty() && !loadingMoreHistory) {
            val target = messages.lastIndex + if (hasMoreHistory) 1 else 0
            if (firstScroll) {
                firstScroll = false
                listState.scrollToItem(target)
            } else {
                listState.animateScrollToItem(target)
            }
        }
    }
    LazyColumn(
        modifier = modifier.fillMaxWidth(),
        state = listState,
        contentPadding = PaddingValues(horizontal = 16.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        if (hasMoreHistory && onLoadMoreHistory != null) {
            item(key = "load-more-history") {
                Box(modifier = Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                    if (loadingMoreHistory) {
                        CircularProgressIndicator(modifier = Modifier.size(20.dp), strokeWidth = 2.dp)
                    } else {
                        TextButton(onClick = onLoadMoreHistory) {
                            Text(
                                text = "加载更早消息",
                                style = MaterialTheme.typography.labelMedium,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }
                }
            }
        }
        items(items = messages, key = { it.id }) { message ->
            when (message.role) {
                ChatRole.User -> UserMessageRow(message)
                ChatRole.Assistant -> AssistantMessageRow(message, onRateMessage = onRateMessage)
                ChatRole.Tool -> ToolMessageRow(message)
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun UserMessageRow(message: CopilotMessage) {
    val semantic = LocalFachuanColors.current
    Column(
        modifier = Modifier.fillMaxWidth(),
        horizontalAlignment = Alignment.End,
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        message.quote?.takeIf { it.text.isNotBlank() }?.let { quote ->
            Text(
                text = "引用：${quote.text}",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.widthIn(max = 320.dp),
            )
        }
        if (message.bizHint != null || message.attachmentNames.isNotEmpty() || message.refs.isNotEmpty()) {
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(6.dp, Alignment.End),
                verticalArrangement = Arrangement.spacedBy(4.dp),
                modifier = Modifier.widthIn(max = 320.dp),
            ) {
                message.bizHint?.let { biz ->
                    val kindLabel = if (biz.kind == "case") "本案" else "本委托"
                    MetaChip("$kindLabel · ${biz.title}")
                }
                message.attachmentNames.forEach { name -> MetaChip("附件 · $name") }
                message.refs.forEach { ref -> MetaChip("材料 · ${ref.name}") }
            }
        }
        if (message.content.isNotBlank()) {
            Surface(
                modifier = Modifier.widthIn(max = 320.dp),
                shape = RoundedCornerShape(topStart = 18.dp, topEnd = 18.dp, bottomStart = 18.dp, bottomEnd = 6.dp),
                color = semantic.userBubble,
                contentColor = MaterialTheme.colorScheme.onSurface,
            ) {
                Text(
                    text = message.content,
                    style = MaterialTheme.typography.bodyMedium,
                    modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp),
                )
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun AssistantMessageRow(message: CopilotMessage, onRateMessage: ((Int, String) -> Unit)?) {
    val semantic = LocalFachuanColors.current
    var thinkingExpanded by remember(message.id) { mutableStateOf(false) }

    Column(
        modifier = Modifier.fillMaxWidth().padding(end = 8.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        if (message.thinking.isNotBlank()) {
            Surface(
                shape = RoundedCornerShape(10.dp),
                color = MaterialTheme.colorScheme.surfaceContainerLow,
                border = BorderStroke(1.dp, semantic.border),
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable { thinkingExpanded = !thinkingExpanded },
            ) {
                Column(
                    modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Text(
                        text = if (message.thinkingDone) {
                            if (thinkingExpanded) "思考过程（收起）" else "已思考（点击展开）"
                        } else {
                            "正在思考…"
                        },
                        style = MaterialTheme.typography.labelMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    if (thinkingExpanded || !message.thinkingDone) {
                        Text(
                            text = message.thinking,
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            maxLines = if (thinkingExpanded) Int.MAX_VALUE else 4,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
            }
        }

        if (message.content.isNotBlank()) {
            MarkdownBody(
                content = message.content,
                streaming = message.streaming,
                modifier = Modifier.fillMaxWidth(),
            )
        } else if (message.streaming && message.thinking.isBlank()) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                modifier = Modifier.padding(vertical = 4.dp),
            ) {
                CircularProgressIndicator(
                    modifier = Modifier.size(14.dp),
                    strokeWidth = 1.8.dp,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Text(
                    text = "思考中…",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }

        if (message.failed) {
            Text(
                text = "本轮未完成，请核对或重试",
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.error,
            )
        }

        if (message.citations.isNotEmpty()) {
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                message.citations.forEach { cite ->
                    Surface(
                        shape = RoundedCornerShape(8.dp),
                        color = MaterialTheme.colorScheme.surfaceContainer,
                        border = BorderStroke(1.dp, semantic.border),
                    ) {
                        Text(
                            text = "[K${cite.citeNo}] ${cite.name}",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp),
                        )
                    }
                }
            }
        }

        val serverId = message.serverId
        if (!message.streaming && serverId != null && onRateMessage != null) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(2.dp),
            ) {
                val upActive = message.rating == "up"
                val downActive = message.rating == "down"
                IconButton(
                    onClick = { onRateMessage(serverId, if (upActive) "none" else "up") },
                    modifier = Modifier.size(32.dp),
                ) {
                    Icon(
                        imageVector = FachuanIcons.ThumbUp,
                        contentDescription = "有帮助",
                        modifier = Modifier.size(16.dp),
                        tint = if (upActive) {
                            semantic.brandAccent
                        } else {
                            MaterialTheme.colorScheme.onSurfaceVariant
                        },
                    )
                }
                IconButton(
                    onClick = { onRateMessage(serverId, if (downActive) "none" else "down") },
                    modifier = Modifier.size(32.dp),
                ) {
                    Icon(
                        imageVector = FachuanIcons.ThumbDown,
                        contentDescription = "待改进",
                        modifier = Modifier.size(16.dp),
                        tint = if (downActive) {
                            MaterialTheme.colorScheme.error
                        } else {
                            MaterialTheme.colorScheme.onSurfaceVariant
                        },
                    )
                }
            }
        }
    }
}

@Composable
private fun ToolMessageRow(message: CopilotMessage) {
    val semantic = LocalFachuanColors.current
    val stateLabel = toolStateLabel(message.toolState)
    val dotColor = when (message.toolState) {
        ToolState.Ok -> semantic.statusGreen
        ToolState.Error -> semantic.statusRed
        ToolState.Paused, ToolState.Running, ToolState.Preparing -> semantic.statusYellow
        else -> MaterialTheme.colorScheme.onSurfaceVariant
    }
    var expanded by remember(message.id) { mutableStateOf(false) }
    val summary = summarizeToolContent(message.content)

    Surface(
        shape = RoundedCornerShape(10.dp),
        color = MaterialTheme.colorScheme.surfaceContainerLow,
        border = BorderStroke(1.dp, semantic.border),
        modifier = Modifier
            .fillMaxWidth()
            .clickable(enabled = summary.isNotEmpty()) { expanded = !expanded },
    ) {
        Column(
            modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Row(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Box(modifier = Modifier.size(7.dp).clip(CircleShape).background(dotColor))
                Text(
                    text = message.toolName?.takeIf { it.isNotBlank() } ?: "工具调用",
                    style = MaterialTheme.typography.labelMedium.copy(fontWeight = FontWeight.Medium),
                    color = MaterialTheme.colorScheme.onSurface,
                    modifier = Modifier.weight(1f),
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                if (stateLabel.isNotEmpty()) {
                    Text(
                        text = stateLabel,
                        style = MaterialTheme.typography.labelSmall,
                        color = if (message.toolState == ToolState.Error) {
                            MaterialTheme.colorScheme.error
                        } else {
                            MaterialTheme.colorScheme.onSurfaceVariant
                        },
                    )
                }
            }
            if (summary.isNotEmpty()) {
                Text(
                    text = if (expanded) message.content.trim() else summary,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = if (expanded) 12 else 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

@Composable
private fun MetaChip(text: String) {
    val semantic = LocalFachuanColors.current
    Surface(
        shape = RoundedCornerShape(8.dp),
        color = MaterialTheme.colorScheme.surfaceContainer,
        border = BorderStroke(1.dp, semantic.border),
    ) {
        Text(
            text = text,
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp),
        )
    }
}

private const val TOOL_SUMMARY_MAX_CHARS = 200

private fun summarizeToolContent(content: String): String {
    val trimmed = content.trim()
    return if (trimmed.length > TOOL_SUMMARY_MAX_CHARS) {
        trimmed.take(TOOL_SUMMARY_MAX_CHARS) + "…"
    } else {
        trimmed
    }
}

private fun toolStateLabel(state: ToolState?): String = when (state) {
    ToolState.Preparing -> "准备中"
    ToolState.Running -> "执行中"
    ToolState.Paused -> "等待审批"
    ToolState.Ok -> "已完成"
    ToolState.Error -> "失败"
    ToolState.Stopped -> "已停止"
    null -> ""
}

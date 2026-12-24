package top.xlaw.fachuan.ui.bot

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.ToolState

/**
 * 聊天消息列（对齐 REVIEW §8 Phase 1「流式收发」、lanes/backend-contract.md §12 引用角标与
 * Apple `MessageRow.swift` 的行结构）：user 右侧气泡（quote / bizHint / attachmentNames / refs
 * 前缀）、assistant 气泡（[MarkdownBody] + 失败错误色 + citations 角标）、tool 低调行
 * （toolName + toolState + 200 字摘要）。
 *
 * 新消息或流式正文增长时滚动到末条。
 */
@Composable
fun MessageList(
    messages: List<CopilotMessage>,
    modifier: Modifier = Modifier,
    listState: LazyListState = rememberLazyListState(),
) {
    LaunchedEffect(messages.size, messages.lastOrNull()?.content?.length) {
        if (messages.isNotEmpty()) listState.animateScrollToItem(messages.lastIndex)
    }
    LazyColumn(
        modifier = modifier.fillMaxWidth(),
        state = listState,
        contentPadding = PaddingValues(vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        items(items = messages, key = { it.id }) { message ->
            when (message.role) {
                ChatRole.User -> UserMessageRow(message)
                ChatRole.Assistant -> AssistantMessageRow(message)
                ChatRole.Tool -> ToolMessageRow(message)
            }
        }
    }
}

@Composable
private fun UserMessageRow(message: CopilotMessage) {
    Column(
        modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp),
        horizontalAlignment = Alignment.End,
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        message.quote?.takeIf { it.text.isNotBlank() }?.let { quote ->
            Text(
                text = "引用：" + quote.text,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
        }
        message.bizHint?.let { biz ->
            val kindLabel = if (biz.kind == "case") "本案" else "本委托"
            Text(
                text = "$kindLabel · ${biz.title} #${biz.refId}",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
        if (message.attachmentNames.isNotEmpty()) {
            Text(
                text = "附件：" + message.attachmentNames.joinToString("、"),
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
        if (message.refs.isNotEmpty()) {
            Text(
                text = "材料：" + message.refs.joinToString("、") { it.name },
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
        if (message.content.isNotBlank()) {
            Surface(
                modifier = Modifier.padding(start = 48.dp),
                shape = RoundedCornerShape(16.dp),
                color = MaterialTheme.colorScheme.primaryContainer,
                contentColor = MaterialTheme.colorScheme.onPrimaryContainer,
            ) {
                Text(
                    text = message.content,
                    style = MaterialTheme.typography.bodyMedium,
                    modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                )
            }
        }
    }
}

@Composable
private fun AssistantMessageRow(message: CopilotMessage) {
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .padding(start = 12.dp, end = 24.dp, top = 4.dp, bottom = 4.dp),
        shape = RoundedCornerShape(16.dp),
        color = MaterialTheme.colorScheme.surfaceContainerLow,
        contentColor = MaterialTheme.colorScheme.onSurface,
    ) {
        Column(
            modifier = Modifier.fillMaxWidth().padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            if (message.content.isNotBlank()) {
                MarkdownBody(
                    content = message.content,
                    streaming = message.streaming,
                    modifier = Modifier.fillMaxWidth(),
                )
            }
            if (message.streaming) {
                Text(
                    text = "思考中…",
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            if (message.failed) {
                Text(
                    text = "本轮未完成",
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.error,
                )
            }
            if (message.citations.isNotEmpty()) {
                Text(
                    text = message.citations.joinToString(" ") { "[K${it.citeNo}]" },
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

@Composable
private fun ToolMessageRow(message: CopilotMessage) {
    val stateLabel = toolStateLabel(message.toolState)
    val stateColor = if (message.toolState == ToolState.Error) {
        MaterialTheme.colorScheme.error
    } else {
        MaterialTheme.colorScheme.onSurfaceVariant
    }
    Column(
        modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp),
        verticalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        Row(
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = message.toolName?.takeIf { it.isNotBlank() } ?: "工具调用",
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (stateLabel.isNotEmpty()) {
                Text(
                    text = stateLabel,
                    style = MaterialTheme.typography.labelSmall,
                    color = stateColor,
                )
            }
        }
        val summary = summarizeToolContent(message.content)
        if (summary.isNotEmpty()) {
            Text(
                text = summary,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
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

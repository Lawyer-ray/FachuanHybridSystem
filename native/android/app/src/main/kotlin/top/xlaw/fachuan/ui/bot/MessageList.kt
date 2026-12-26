package top.xlaw.fachuan.ui.bot

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.collectIsDraggedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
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
import androidx.compose.material3.FilledTonalIconButton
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
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.launch
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.ToolState
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.theme.FachuanIcons
import top.xlaw.fachuan.ui.theme.LocalFachuanColors

/** 流式尾部去抖窗口：多个 delta 在窗口内合并成一次贴底滚动。 */
internal const val CHAT_STREAM_FOLLOW_DEBOUNCE_MS: Long = 80L

/**
 * 聊天消息列（对齐 macOS `MessageRow.swift` 与现代安卓 AI 对话排版）：
 * - 用户消息：右侧克制浅冷灰圆角气泡（`userBubble`）；
 * - 助手回复：无框通栏阅读流 + 可折叠思考过程 + 引用胶囊 + 反馈赞/踩；
 * - 工具调用：低调圆角状态条（中文动作 + 参数/结果的单行可读摘要，点击展开原始结果）；
 * - 顶部支持分页加载更早历史消息。
 *
 * 滚动策略（[ChatScrollFollowPolicy]）：
 * - 首次进入 / 切换会话：直接 `scrollToItem` 跳到底（不播动画）；
 * - 流式吐字：`snapshotFlow` 按 [CHAT_STREAM_FOLLOW_DEBOUNCE_MS] 去抖，只有当前锁定贴底才跟随，
 *   且一律用非动画 `scrollToItem`（不再每个 delta 取消/重启 `animateScrollToItem`）；
 * - 用户上翻即解锁跟随（`collectIsDraggedAsState` + 反向滚动），离开底部时右下角浮出「回到底部」；
 * - 历史 prepend 不拽底（由 `LazyColumn` key 锚点保持阅读位置）。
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
    val policy = remember { ChatScrollFollowPolicy() }
    var followingBottom by remember { mutableStateOf(true) }
    val isDragged by listState.interactionSource.collectIsDraggedAsState()
    val scope = rememberCoroutineScope()
    val headerOffset = if (hasMoreHistory && onLoadMoreHistory != null) 1 else 0
    val latestMessages by rememberUpdatedState(messages)
    val latestHeaderOffset by rememberUpdatedState(headerOffset)
    val latestLoadingMore by rememberUpdatedState(loadingMoreHistory)

    fun jumpToBottom() {
        if (messages.isEmpty()) return
        scope.launch { listState.scrollToItem(messages.lastIndex + headerOffset) }
    }

    // 滚动观测：用户拖动或以反向滚动（滚轮/按键/惯性）离开底部即解锁；回到底部重新锁定
    LaunchedEffect(listState, policy) {
        snapshotFlow {
            ChatScrollObservation(
                isScrollInProgress = listState.isScrollInProgress,
                canScrollForward = listState.canScrollForward,
                isUserDragging = isDragged || (listState.isScrollInProgress && listState.lastScrolledBackward),
            )
        }.distinctUntilChanged().collect { observation ->
            policy.onScrollObservation(observation)
            followingBottom = policy.isFollowingBottom
        }
    }

    // 列表变化：流式尾块按固定节流窗口合帧（窗口内多个 delta 只滚一次，且始终用非动画
    // scrollToItem，不再每个 delta 取消/重启 animateScrollToItem）；贴底才跟随；历史 prepend /
    // 上翻时不拽底；用户发消息追加尾部时强制贴底。
    // `messages` 是普通参数（不是 State），用 rememberUpdatedState 包成 State 后再交给 snapshotFlow。
    LaunchedEffect(listState, policy) {
        var lastFollowAt = 0L
        snapshotFlow {
            latestMessages.toChatListScrollSnapshot() to latestHeaderOffset
        }.distinctUntilChanged().collect { (snapshot, offset) ->
            val command = policy.onListChanged(snapshot)
            followingBottom = policy.isFollowingBottom
            if (command !is ChatScrollCommand.JumpToBottom) return@collect
            if (latestLoadingMore) return@collect
            val target = snapshot.count - 1 + offset
            if (target < 0) return@collect
            if (snapshot.lastStreaming) {
                val elapsed = android.os.SystemClock.uptimeMillis() - lastFollowAt
                val wait = CHAT_STREAM_FOLLOW_DEBOUNCE_MS - elapsed
                if (wait > 0) delay(wait)
            }
            lastFollowAt = android.os.SystemClock.uptimeMillis()
            listState.scrollToItem(target)
        }
    }

    Box(modifier = modifier.fillMaxWidth()) {
        LazyColumn(
            modifier = Modifier.fillMaxSize().testTag(UiTestTags.BOT_MESSAGE_LIST),
            state = listState,
            contentPadding = PaddingValues(horizontal = 16.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            if (hasMoreHistory && onLoadMoreHistory != null) {
                item(key = "load-more-history", contentType = "load-more-history") {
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
            items(
                items = messages,
                key = { it.id },
                contentType = { it.role },
            ) { message ->
                when (message.role) {
                    ChatRole.User -> UserMessageRow(message)
                    ChatRole.Assistant -> AssistantMessageRow(message, onRateMessage = onRateMessage)
                    ChatRole.Tool -> ToolMessageRow(message)
                }
            }
        }
        if (!followingBottom && messages.isNotEmpty()) {
            FilledTonalIconButton(
                onClick = {
                    policy.lockToBottom()
                    followingBottom = true
                    jumpToBottom()
                },
                modifier = Modifier
                    .align(Alignment.BottomCenter)
                    .padding(bottom = 12.dp)
                    .testTag(UiTestTags.BOT_MESSAGE_SCROLL_TO_BOTTOM),
            ) {
                Icon(
                    imageVector = FachuanIcons.ChevronDown,
                    contentDescription = "回到底部",
                    modifier = Modifier.size(20.dp),
                )
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun UserMessageRow(message: CopilotMessage) {
    val semantic = LocalFachuanColors.current
    Column(
        modifier = Modifier.fillMaxWidth().testTag(UiTestTags.messageRow(message.id)),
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
        modifier = Modifier.fillMaxWidth().padding(end = 8.dp).testTag(UiTestTags.messageRow(message.id)),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        if (message.thinking.isNotBlank()) {
            val thinkingLabel = if (message.thinkingDone) {
                if (thinkingExpanded) "思考过程（收起）" else "已思考（点击展开）"
            } else {
                "正在思考…"
            }
            Surface(
                shape = RoundedCornerShape(10.dp),
                color = MaterialTheme.colorScheme.surfaceContainerLow,
                border = BorderStroke(1.dp, semantic.border),
                modifier = Modifier
                    .fillMaxWidth()
                    .testTag(UiTestTags.messageThinking(message.id))
                    .semantics {
                        contentDescription = thinkingLabel
                        stateDescription = if (thinkingExpanded) "已展开" else "已收起"
                    }
                    .clickable { thinkingExpanded = !thinkingExpanded },
            ) {
                Column(
                    modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Text(
                        text = thinkingLabel,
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
                modifier = Modifier
                    .padding(vertical = 4.dp)
                    .testTag(UiTestTags.BOT_TYPING_STATUS),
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
                    modifier = Modifier
                        .minimumInteractiveComponentSize()
                        .size(32.dp)
                        .testTag(UiTestTags.messageRatingUp(message.id))
                        .semantics {
                            contentDescription = "有帮助"
                            selected = upActive
                        },
                ) {
                    Icon(
                        imageVector = FachuanIcons.ThumbUp,
                        contentDescription = null,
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
                    modifier = Modifier
                        .minimumInteractiveComponentSize()
                        .size(32.dp)
                        .testTag(UiTestTags.messageRatingDown(message.id))
                        .semantics {
                            contentDescription = "没有帮助"
                            selected = downActive
                        },
                ) {
                    Icon(
                        imageVector = FachuanIcons.ThumbDown,
                        contentDescription = null,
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
    val card = remember(message.toolName, message.toolArgs, message.content) {
        formatToolCard(message.toolName, message.toolArgs, message.content)
    }
    val clickable = card.hasDetail
    val toggleLabel = if (expanded) "收起原始结果" else "查看原始结果"

    Surface(
        shape = RoundedCornerShape(10.dp),
        color = MaterialTheme.colorScheme.surfaceContainerLow,
        border = BorderStroke(1.dp, semantic.border),
        modifier = Modifier
            .fillMaxWidth()
            .testTag(UiTestTags.messageTool(message.id))
            .semantics {
                contentDescription = buildString {
                    append(card.action)
                    if (card.summary.isNotBlank()) append("：").append(card.summary)
                    if (stateLabel.isNotEmpty()) append("（").append(stateLabel).append("）")
                }
                if (clickable) stateDescription = if (expanded) "已展开" else "已收起"
            }
            .clickable(enabled = clickable) { expanded = !expanded },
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
                    text = card.action,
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
            if (card.summary.isNotEmpty()) {
                Text(
                    text = card.summary,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = if (expanded) 4 else 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            if (expanded && card.hasDetail) {
                Text(
                    text = card.detail,
                    style = MaterialTheme.typography.bodySmall,
                    fontFamily = FontFamily.Monospace,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 12,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            if (clickable) {
                Text(
                    text = toggleLabel,
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.primary,
                    modifier = Modifier.testTag(UiTestTags.messageToolToggle(message.id)),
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

private fun toolStateLabel(state: ToolState?): String = when (state) {
    ToolState.Preparing -> "准备中"
    ToolState.Running -> "执行中"
    ToolState.Paused -> "等待审批"
    ToolState.Ok -> "已完成"
    ToolState.Error -> "失败"
    ToolState.Stopped -> "已停止"
    null -> ""
}

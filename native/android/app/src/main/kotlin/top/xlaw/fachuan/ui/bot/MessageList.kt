package top.xlaw.fachuan.ui.bot

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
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
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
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
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.role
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
import top.xlaw.fachuan.core.model.Citation
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.DraftAttachment
import top.xlaw.fachuan.core.model.MessageAttachmentRef
import top.xlaw.fachuan.core.model.RegenerateMode
import top.xlaw.fachuan.core.model.ToolState
import top.xlaw.fachuan.core.state.AgentCouncilPolicy
import top.xlaw.fachuan.core.state.CitationView
import top.xlaw.fachuan.core.state.MessageActions
import top.xlaw.fachuan.core.state.MessageProcessSummary
import top.xlaw.fachuan.core.state.TimelineEntry
import top.xlaw.fachuan.core.state.ToolTimeline
import top.xlaw.fachuan.core.state.ToolTimelineGroup
import top.xlaw.fachuan.core.state.groupToolMessages
import top.xlaw.fachuan.core.state.toolGroupSummary
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.theme.FachuanIcons
import top.xlaw.fachuan.ui.theme.LocalFachuanColors

/** 流式尾部去抖窗口：多个 delta 在窗口内合并成一次贴底滚动。 */
internal const val CHAT_STREAM_FOLLOW_DEBOUNCE_MS: Long = 80L

/** 时间线归组的跨帧复用缓存：流式每批合帧只换尾部消息实例，未变条目的包装对象沿用上一次结果。 */
private class TimelineEntryMemo {
    private var previous: List<TimelineEntry> = emptyList()

    fun update(messages: List<CopilotMessage>): List<TimelineEntry> {
        val next = groupToolMessages(messages, previous)
        previous = next
        return next
    }
}

/** 复制成功反馈的停留时长（对齐 Apple `MessageRow` 的 1.5s）。 */
internal const val COPY_FEEDBACK_MS: Long = 1500L

/**
 * 聊天消息列（对齐 macOS `MessageRow.swift` 与现代安卓 AI 对话排版）：
 * - 用户消息：右侧克制浅冷灰圆角气泡（`userBubble`）；
 * - 助手回复：无框通栏阅读流 + 可折叠思考过程 + 引用胶囊 + 反馈赞/踩；
 * - 消息操作栏（N1）：复制 Markdown/纯文本、引用到输入框、复制到新会话、重新生成、继续写；
 * - 引用出处（A5）：`[Kn] 名称` 胶囊可点击弹出详情（名称/种类/定位/原文/关键词）；
 * - 工具调用（N4）：低调圆角状态条（中文动作 + 参数/结果的可读摘要 + 耗时 + 运行中可取消）；
 *   批11 起同轮同栏连续 ≥2 个工具调用折叠成「工具调用 · N 步 · 进度」一行（默认折叠，点开逐条复用原卡），
 *   单工具保持原样单卡（`ToolTimelineGrouping.groupToolMessages`）；
 * - 失败闭环（N5）：失败气泡在 `recoverableSends` 可对应时给出「重试 / 取回编辑」；
 * - 顶部支持分页加载更早历史消息。
 *
 * 滚动策略（[ChatScrollFollowPolicy]）：
 * - 首次进入 / 切换会话：直接 `scrollToItem` 跳到底（不播动画）；
 * - 流式吐字：`snapshotFlow` 按 [CHAT_STREAM_FOLLOW_DEBOUNCE_MS] 去抖，只有当前锁定贴底才跟随，
 *   且一律用非动画 `scrollToItem`（不再每个 delta 取消/重启 `animateScrollToItem`）；
 * - 用户上翻即解锁跟随（`collectIsDraggedAsState` + 反向滚动），离开底部时右下角浮出「回到底部」；
 * - 历史 prepend 不拽底（由 `LazyColumn` key 锚点保持阅读位置）。
 *
 * 新增回调全部带默认值：ShellScreen 不传也能工作（BotChatScreen 内部从 store 取能力）。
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
    onRegenerate: ((Int, RegenerateMode) -> Unit)? = null,
    onQuoteMessage: ((CopilotMessage) -> Unit)? = null,
    onCopyToNewSession: ((CopilotMessage) -> Unit)? = null,
    onCancelTool: ((String) -> Unit)? = null,
    onRetryFailedSend: ((String) -> Unit)? = null,
    onRecoverFailedSend: ((String) -> Unit)? = null,
    recoverableSnapshotIds: Set<String> = emptySet(),
    draftAttachments: List<DraftAttachment> = emptyList(),
    onOpenDraftAttachment: ((DraftAttachment) -> Unit)? = null,
    /** 点历史用户消息上的附件胶囊（X4）：带 attachment_id 下载预览；默认 null 时保持纯文本。 */
    onOpenHistoryAttachment: ((MessageAttachmentRef) -> Unit)? = null,
    seeingHistoryAttachmentId: String? = null,
    streaming: Boolean = false,
    /** 朗读错误提示回调（上层可接 Snackbar）；为 null 时控制器内置 Toast（不依赖 BotChatScreen 改动）。 */
    onTtsError: ((String) -> Unit)? = null,
    /** 会话内查找跳转目标（消息 id）：非空时定位到对应条目（含工具组内的工具消息）后回调 [onJumpHandled]。 */
    jumpToMessageId: String? = null,
    onJumpHandled: (() -> Unit)? = null,
) {
    val policy = remember { ChatScrollFollowPolicy() }
    val ttsController = rememberMessageTtsController(onError = onTtsError)
    var followingBottom by remember { mutableStateOf(true) }
    val isDragged by listState.interactionSource.collectIsDraggedAsState()
    val scope = rememberCoroutineScope()
    // 被重生成取代的旧回答不再展示（服务端历史已过滤；本地残留占位也不显示）。
    val visibleMessages = remember(messages) {
        messages.filterNot { it.role == ChatRole.Assistant && it.superseded }
    }
    // 批11：同一轮同专家栏连续相邻的 ≥2 个工具调用折叠成一个「工具调用 · N 步」组；
    // 单工具仍按原 ToolMessageRow 单卡；非工具消息 / 换轮 / 换栏截断分组，顺序不变。
    // 流式每批合帧只换尾部消息实例：复用上一次未变条目的包装对象，避免整列行被迫重组。
    val timelineMemo = remember { TimelineEntryMemo() }
    val timelineEntries = remember(visibleMessages) { timelineMemo.update(visibleMessages) }
    // 切会话 / 清空列表 / 用户发出新消息（尾部消息变化）时自动停朗读，避免继续念上一条会话内容；
    // 历史 prepend（首条变、尾部不变）与流式吐字（尾部 id 不变）不会误停。
    LaunchedEffect(visibleMessages.lastOrNull()?.id) {
        ttsController.stop()
    }
    val headerOffset = if (hasMoreHistory && onLoadMoreHistory != null) 1 else 0
    val latestMessages by rememberUpdatedState(visibleMessages)
    val latestEntryCount by rememberUpdatedState(timelineEntries.size)
    val latestHeaderOffset by rememberUpdatedState(headerOffset)
    val latestLoadingMore by rememberUpdatedState(loadingMoreHistory)
    val latestTimelineEntries by rememberUpdatedState(timelineEntries)
    val latestOnJumpHandled by rememberUpdatedState(onJumpHandled)

    fun jumpToBottom() {
        if (timelineEntries.isEmpty()) return
        scope.launch { listState.scrollToItem(timelineEntries.lastIndex + headerOffset) }
    }

    // 会话内查找跳转：主动跳到命中的消息（非动画 scrollToItem）。跳到历史位置时先按用户上翻
    // 语义解锁跟随底部，避免流式 delta 立刻把列表拉回底部（对齐 ChatScrollFollowPolicy 的用户拖动路径）；
    // 跳到尾部则重新锁定贴底。未找到（如命中已被过滤）也回调 onJumpHandled，避免同 id 无法再次触发。
    LaunchedEffect(jumpToMessageId) {
        val targetId = jumpToMessageId ?: return@LaunchedEffect
        val entries = latestTimelineEntries
        val targetIndex = entries.indexOfFirst { entry ->
            when (entry) {
                is TimelineEntry.Single -> entry.message.id == targetId
                is TimelineEntry.ToolGroup -> entry.group.items.any { it.id == targetId }
            }
        }
        if (targetIndex >= 0) {
            if (targetIndex == entries.lastIndex) {
                policy.lockToBottom()
                followingBottom = true
            } else {
                policy.onScrollObservation(
                    ChatScrollObservation(
                        isScrollInProgress = true,
                        canScrollForward = true,
                        isUserDragging = true,
                    ),
                )
                followingBottom = policy.isFollowingBottom
            }
            listState.scrollToItem(targetIndex + latestHeaderOffset)
        }
        latestOnJumpHandled?.invoke()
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
            // 滚动目标是 LazyColumn 的最后一项（可能是折叠组）：count 必须用归组后的条目数。
            latestMessages.toChatListScrollSnapshot().copy(count = latestEntryCount) to latestHeaderOffset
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

    val lastAssistantIndex = visibleMessages.indexOfLast { it.role == ChatRole.Assistant }
    val assistantCount = visibleMessages.count { it.role == ChatRole.Assistant }
    // 消息 id → 操作栏位置（按原消息序算，与归组前保持一致；组内工具无操作栏）。
    val messagePositions = remember(visibleMessages) {
        visibleMessages.mapIndexed { index, message ->
            message.id to when {
                assistantCount <= 1 -> MessageActions.Position.Only
                index == lastAssistantIndex -> MessageActions.Position.Last
                else -> MessageActions.Position.Middle
            }
        }.toMap()
    }
    // 多专家合议（L1）：同一 `localTurn` 的多个助手气泡 → 首栏顶部显示「合议 N 栏」小标题，
    // 让单栏/宽屏下都能认出这是一轮多栏回答（真正横向并排待后续）。
    val councilTurns = remember(visibleMessages) {
        visibleMessages.asSequence()
            .filter { it.role == ChatRole.Assistant && it.localTurn != null }
            .groupingBy { it.localTurn }
            .eachCount()
            .filterValues { it > 1 }
    }
    val councilFirstIds = remember(visibleMessages, councilTurns) {
        if (councilTurns.isEmpty()) {
            emptySet()
        } else {
            visibleMessages.asSequence()
                .filter { it.role == ChatRole.Assistant && it.localTurn != null && councilTurns[it.localTurn] != null }
                .distinctBy { it.localTurn }
                .map { it.id }
                .toSet()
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
            itemsIndexed(
                items = timelineEntries,
                // 组 key = 组内首条消息 id：单工具长成多工具组时 LazyColumn 槽位不换（保住滚动锚点）。
                key = { _, entry ->
                    when (entry) {
                        is TimelineEntry.Single -> entry.message.id
                        is TimelineEntry.ToolGroup -> entry.group.key
                    }
                },
                contentType = { _, entry ->
                    when (entry) {
                        is TimelineEntry.Single -> entry.message.role
                        is TimelineEntry.ToolGroup -> "tool-group"
                    }
                },
            ) { _, entry ->
                when (entry) {
                    is TimelineEntry.Single -> {
                        val message = entry.message
                        val position = messagePositions[message.id] ?: MessageActions.Position.Only
                        // 朗读回调稳定化（N3 性能）：lambda 按「消息 id」remember，正文用 rememberUpdatedState 读取最新值；
                        // 否则每次流式合帧重组都为每条消息新建 lambda → 行参数不稳定 → 其他消息行也被迫重组。
                        val latestMessage by rememberUpdatedState(message)
                        val onToggleTts: () -> Unit = remember(ttsController, message.id) {
                            { ttsController.toggle(message.id, latestMessage.content) }
                        }
                        when (message.role) {
                            ChatRole.User -> UserMessageRow(
                                message = message,
                                position = position,
                                streaming = streaming,
                                onRegenerate = onRegenerate,
                                onQuoteMessage = onQuoteMessage,
                                onCopyToNewSession = onCopyToNewSession,
                                onOpenHistoryAttachment = onOpenHistoryAttachment,
                                seeingHistoryAttachmentId = seeingHistoryAttachmentId,
                                speaking = ttsController.isSpeaking(message.id),
                                onToggleTts = onToggleTts,
                            )

                            ChatRole.Assistant -> AssistantMessageRow(
                                message = message,
                                position = position,
                                streaming = streaming,
                                councilLaneCount = message.localTurn?.let { councilTurns[it] }
                                    ?.takeIf { message.id in councilFirstIds },
                                onRateMessage = onRateMessage,
                                onRegenerate = onRegenerate,
                                onQuoteMessage = onQuoteMessage,
                                onCopyToNewSession = onCopyToNewSession,
                                onRetryFailedSend = onRetryFailedSend,
                                onRecoverFailedSend = onRecoverFailedSend,
                                recoverable = message.sendSnapshotId?.let { it in recoverableSnapshotIds } == true,
                                citationsDraftAttachments = draftAttachments,
                                onOpenDraftAttachment = onOpenDraftAttachment,
                                speaking = ttsController.isSpeaking(message.id),
                                onToggleTts = onToggleTts,
                            )

                            // 单工具（或历史/非连续工具）仍按原样单卡渲染。
                            ChatRole.Tool -> ToolMessageRow(message = message, onCancelTool = onCancelTool)
                        }
                    }

                    is TimelineEntry.ToolGroup -> ToolGroupRow(
                        group = entry.group,
                        onCancelTool = onCancelTool,
                    )
                }
            }
        }
        if (!followingBottom && timelineEntries.isNotEmpty()) {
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

/**
 * 消息操作栏（N1 / A6）：底部主按钮行（复制 / 引用 / 重生成）+ 「更多」下拉菜单
 * （复制纯文本、复制到新会话、继续写与其余动作）。可用性由 `MessageActions.items` 纯函数决定。
 */
@Composable
private fun MessageActionBar(
    message: CopilotMessage,
    position: MessageActions.Position,
    streaming: Boolean,
    onRegenerate: ((Int, RegenerateMode) -> Unit)?,
    onQuoteMessage: ((CopilotMessage) -> Unit)?,
    onCopyToNewSession: ((CopilotMessage) -> Unit)?,
    speaking: Boolean = false,
    onToggleTts: (() -> Unit)? = null,
) {
    val context = LocalContext.current
    // 键只取 [MessageActions.visibleItems] 真正读取的字段（不拿整条 message）：流式每批 delta 只改 content，
    // 只要「有无正文」不变就不必重建 items 列表。
    val hasContent = message.content.isNotBlank()
    val items = remember(
        message.role,
        message.serverId,
        message.superseded,
        message.streaming,
        hasContent,
        position,
        streaming,
        onRegenerate,
        onQuoteMessage,
        onCopyToNewSession,
    ) {
        MessageActions.visibleItems(
            message = message,
            streaming = streaming,
            position = position,
            hasRegenerate = onRegenerate != null && message.serverId != null,
            hasQuote = onQuoteMessage != null,
            hasCopyToNewSession = onCopyToNewSession != null && message.role == ChatRole.Assistant,
        )
    }
    if (items.isEmpty()) return
    var copied by remember(message.id) { mutableStateOf(false) }
    var menuOpen by remember(message.id) { mutableStateOf(false) }
    LaunchedEffect(copied) {
        if (copied) {
            delay(COPY_FEEDBACK_MS)
            copied = false
        }
    }

    fun perform(item: MessageActions.Item): Boolean {
        if (!item.isEnabled) return false
        when (item.action) {
            MessageActions.Action.CopyMarkdown -> {
                copyToClipboard(context, MessageActions.copyText(message, markdown = true))
                copied = true
            }

            MessageActions.Action.CopyPlainText -> {
                copyToClipboard(context, MessageActions.copyText(message, markdown = false))
                copied = true
            }

            MessageActions.Action.Quote -> onQuoteMessage?.invoke(message)

            MessageActions.Action.CopyToNewSession -> onCopyToNewSession?.invoke(message)

            MessageActions.Action.Regenerate -> message.serverId?.let {
                onRegenerate?.invoke(it, RegenerateMode.Regenerate)
            }

            MessageActions.Action.Continue -> message.serverId?.let {
                onRegenerate?.invoke(it, RegenerateMode.Continue)
            }
        }
        return true
    }

    fun itemOf(action: MessageActions.Action): MessageActions.Item? = items.firstOrNull { it.action == action }

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .testTag(UiTestTags.messageActions(message.id)),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        itemOf(MessageActions.Action.CopyMarkdown)?.let { item ->
            TextButton(
                onClick = { perform(item) },
                enabled = item.isEnabled,
                modifier = Modifier
                    .minimumInteractiveComponentSize()
                    .testTag(UiTestTags.messageAction(message.id, MessageActions.Action.CopyMarkdown.wire)),
            ) {
                Text(
                    text = if (copied) "已复制" else "复制",
                    style = MaterialTheme.typography.labelSmall,
                    maxLines = 1,
                )
            }
        }
        itemOf(MessageActions.Action.Quote)?.let { item ->
            TextButton(
                onClick = { perform(item) },
                enabled = item.isEnabled,
                modifier = Modifier
                    .minimumInteractiveComponentSize()
                    .testTag(UiTestTags.messageAction(message.id, MessageActions.Action.Quote.wire)),
            ) {
                Text("引用", style = MaterialTheme.typography.labelSmall, maxLines = 1)
            }
        }
        itemOf(MessageActions.Action.Regenerate)?.let { item ->
            TextButton(
                onClick = { perform(item) },
                enabled = item.isEnabled,
                modifier = Modifier
                    .minimumInteractiveComponentSize()
                    .testTag(UiTestTags.messageAction(message.id, MessageActions.Action.Regenerate.wire)),
            ) {
                Text("重生成", style = MaterialTheme.typography.labelSmall, maxLines = 1)
            }
        }
        val hasTts = onToggleTts != null && message.content.isNotBlank()
        if (items.size > 1 || hasTts) {
            Box {
                IconButton(
                    onClick = { menuOpen = true },
                    modifier = Modifier
                        .minimumInteractiveComponentSize()
                        .size(32.dp)
                        .testTag(UiTestTags.messageAction(message.id, "more"))
                        .semantics {
                            contentDescription = if (speaking) "更多消息操作，正在朗读" else "更多消息操作"
                        },
                ) {
                    Icon(
                        imageVector = FachuanIcons.MoreVert,
                        contentDescription = null,
                        modifier = Modifier.size(16.dp),
                        tint = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                DropdownMenu(expanded = menuOpen, onDismissRequest = { menuOpen = false }) {
                    items.forEach { item ->
                        DropdownMenuItem(
                            text = { Text(actionMenuLabel(item)) },
                            enabled = item.isEnabled,
                            onClick = {
                                menuOpen = false
                                perform(item)
                            },
                            modifier = Modifier.testTag(
                                UiTestTags.messageAction(message.id, item.action.wire),
                            ),
                        )
                    }
                    if (hasTts) {
                        DropdownMenuItem(
                            text = { Text(if (speaking) "停止朗读" else "朗读") },
                            onClick = {
                                menuOpen = false
                                onToggleTts?.invoke()
                            },
                            modifier = Modifier
                                .testTag(UiTestTags.messageTts(message.id))
                                .semantics {
                                    stateDescription = if (speaking) "正在朗读" else "未朗读"
                                },
                        )
                    }
                }
            }
        }
    }
}

/**
 * 过程小字（N4 + 批9 + 批11 用量细节）：[MessageProcessSummary.line] 之外再拼三段：
 * - 用量明细：`usage` 四桶非零项（至少两桶非零才展开，为 0 的桶整段省略）
 *   与缓存命中率 `cacheRead / (input + cacheRead + cacheWrite)`（对齐 Web `domain/usage.ts` 口径）；
 * - 上下文水位：`done` 事件落回消息的 `contextUsedTokens/contextTotalTokens`（`上下文 34,114 / 1,000,000`）；
 * - 转录里的 `ui_action` 记录拼成「已执行页面动作：<动作>」（去重；`ui_snapshot_request` 不打扰用户）。
 *
 * 缺失的值一律省略（不写 0、不编数）。
 */
internal fun messageProcessLine(message: CopilotMessage): String? {
    val parts = ArrayList<String>(3)
    MessageProcessSummary.line(message)?.let { parts.add(it) }
    usageDetailLine(message)?.let { parts.add(it) }
    val actions = message.uiActionLog
        .filter { it.type == "ui_action" }
        .map { it.action.trim() }
        .filter { it.isNotEmpty() }
        .distinct()
    if (actions.isNotEmpty()) parts.add("已执行页面动作：${actions.joinToString("、")}")
    return parts.takeIf { it.isNotEmpty() }?.joinToString(" · ")
}

/**
 * 助手过程小字的用量 / 上下文细节段（纯函数）：
 * - 四桶 token 至少两桶非零才展开（只有总 token 时 `MessageProcessSummary` 已写「本轮 N tokens」）；
 * - 缓存命中率仅当存在缓存读且分母（input + cacheRead + cacheWrite）> 0 时给出；
 * - 上下文水位取消息上的 `contextUsedTokens/contextTotalTokens`（总数缺失时只写已用）。
 */
internal fun usageDetailLine(message: CopilotMessage): String? {
    val segments = ArrayList<String>(3)
    val usage = message.usage
    if (usage != null && usage.totalTokens > 0) {
        val buckets = listOf(
            "输入" to usage.inputTokens,
            "输出" to usage.outputTokens,
            "缓存读" to usage.cacheReadTokens,
            "缓存写" to usage.cacheWriteTokens,
        )
        // 桶细分至少两桶非零才有新信息（只有总量时尾段「本轮 N tokens」已覆盖）；
        // 为 0 的桶整段省略（同 Web `laneUsageDetail`：写「缓存写 0」会被读成真花过 0）。
        val nonZero = buckets.filter { it.second > 0 }
        if (nonZero.size >= 2) {
            segments.add(nonZero.joinToString(" / ") { "${it.first} ${formatTokenCount(it.second)}" })
        }
        val hit = usageCacheHitPercent(usage)
        if (hit != null) segments.add("缓存命中 $hit%")
    }
    val used = message.contextUsedTokens
    if (used != null && used > 0) {
        val total = message.contextTotalTokens
        segments.add(
            if (total != null && total > 0) {
                "上下文 ${formatTokenCount(used)} / ${formatTokenCount(total)}"
            } else {
                "上下文 ${formatTokenCount(used)}"
            },
        )
    }
    return segments.takeIf { it.isNotEmpty() }?.joinToString(" · ")
}

/** 缓存命中率（0..100 取整）：`cacheRead / (input + cacheRead + cacheWrite)`；分母为 0 或未命中返回 null。 */
internal fun usageCacheHitPercent(usage: top.xlaw.fachuan.core.model.StreamUsage): Int? {
    val denom = usage.inputTokens + usage.cacheReadTokens + usage.cacheWriteTokens
    if (denom <= 0 || usage.cacheReadTokens <= 0) return null
    return kotlin.math.round(usage.cacheReadTokens * 100.0 / denom).toInt()
}

private fun actionMenuLabel(item: MessageActions.Item): String =
    if (item.isEnabled) item.action.title else "${item.action.title}（${item.reason.orEmpty()}）"

private fun copyToClipboard(context: Context, text: String) {
    val manager = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager ?: return
    manager.setPrimaryClip(ClipData.newPlainText("法穿", text))
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun UserMessageRow(
    message: CopilotMessage,
    position: MessageActions.Position,
    streaming: Boolean,
    onRegenerate: ((Int, RegenerateMode) -> Unit)?,
    onQuoteMessage: ((CopilotMessage) -> Unit)?,
    onCopyToNewSession: ((CopilotMessage) -> Unit)?,
    onOpenHistoryAttachment: ((MessageAttachmentRef) -> Unit)? = null,
    seeingHistoryAttachmentId: String? = null,
    speaking: Boolean = false,
    onToggleTts: (() -> Unit)? = null,
) {
    val semantic = LocalFachuanColors.current
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .testTag(UiTestTags.messageRow(message.id))
            .semantics {
                contentDescription = "用户消息"
                if (speaking) stateDescription = "正在朗读"
            },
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
                // X4：有 attachment_id 的附件胶囊可点（下载预览）；旧数据无 id 时退回纯文本。
                val resolved =
                    remember(message.attachments, message.attachmentNames) { resolveUserAttachments(message) }
                resolved.forEach { ref ->
                    val loading = ref.attachmentId.isNotBlank() && ref.attachmentId == seeingHistoryAttachmentId
                    val label = if (loading) "附件 · ${ref.name} · 下载中…" else "附件 · ${ref.name}"
                    if (onOpenHistoryAttachment != null && ref.attachmentId.isNotBlank()) {
                        MetaChip(
                            text = label,
                            onClick = { onOpenHistoryAttachment(MessageAttachmentRef(ref.name, ref.attachmentId)) },
                            testTag = UiTestTags.messageAttachment(message.id, ref.attachmentId),
                            description = "打开附件 ${ref.name}",
                        )
                    } else {
                        MetaChip(label)
                    }
                }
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
                // 长按可选文本/复制（与 N1 操作栏的「复制」按钮并存）
                SelectionContainer(modifier = Modifier.testTag(UiTestTags.messageSelection(message.id))) {
                    Text(
                        text = message.content,
                        style = MaterialTheme.typography.bodyMedium,
                        modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp),
                    )
                }
            }
        }
        MessageActionBar(
            message = message,
            position = position,
            streaming = streaming,
            onRegenerate = onRegenerate,
            onQuoteMessage = onQuoteMessage,
            onCopyToNewSession = onCopyToNewSession,
            speaking = speaking,
            onToggleTts = onToggleTts,
        )
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun AssistantMessageRow(
    message: CopilotMessage,
    position: MessageActions.Position,
    streaming: Boolean,
    councilLaneCount: Int? = null,
    onRateMessage: ((Int, String) -> Unit)?,
    onRegenerate: ((Int, RegenerateMode) -> Unit)?,
    onQuoteMessage: ((CopilotMessage) -> Unit)?,
    onCopyToNewSession: ((CopilotMessage) -> Unit)?,
    onRetryFailedSend: ((String) -> Unit)?,
    onRecoverFailedSend: ((String) -> Unit)?,
    recoverable: Boolean,
    citationsDraftAttachments: List<DraftAttachment>,
    onOpenDraftAttachment: ((DraftAttachment) -> Unit)?,
    speaking: Boolean = false,
    onToggleTts: (() -> Unit)? = null,
) {
    val semantic = LocalFachuanColors.current
    var thinkingExpanded by remember(message.id) { mutableStateOf(false) }
    var activeCitation by remember(message.id) { mutableStateOf<Citation?>(null) }

    activeCitation?.let { citation ->
        CitationDetailDialog(
            citation = citation,
            attachments = citationsDraftAttachments,
            onOpenAttachment = onOpenDraftAttachment,
            onDismiss = { activeCitation = null },
        )
    }

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .padding(end = 8.dp)
            .testTag(UiTestTags.messageRow(message.id))
            .semantics {
                contentDescription = "助手消息"
                stateDescription = when {
                    message.streaming -> "生成中"
                    speaking -> "正在朗读"
                    else -> "已完成"
                }
            },
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        // 多专家合议（L1）：同轮多栏气泡的首栏顶部给出「合议 N 栏」小标题（视觉分组）。
        councilLaneCount?.let { lanes ->
            Text(
                text = "合议 $lanes 栏",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.primary,
                modifier = Modifier
                    .testTag(UiTestTags.BOT_COUNCIL_LANE_HEADER)
                    .semantics { contentDescription = "本轮合议共 $lanes 栏回答" },
            )
        }
        // 多专家合议（L1）：每栏助手气泡顶部显示专家标签，同屏可区分不同后端。
        message.agentKind?.takeIf { it.isNotBlank() }?.let { kind ->
            val label = AgentCouncilPolicy.displayLabel(kind)
            Text(
                text = "专家 · $label",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.testTag(UiTestTags.messageRow(message.id) + ".agent")
                    .semantics { contentDescription = "专家 $label 回答" },
            )
        }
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
                        role = Role.Button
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
            // 消息正文长按文本选择/复制（系统 SelectionContainer，与 N1 操作栏并存）。
            // 批13 重组隔离：正文区收窄成只接 messageId/content/streaming 的独立 composable，
            // 流式期间 thinking / usage / processLine / 操作栏等字段变化但正文未变时该子树可被跳过。
            AssistantMessageMarkdown(
                messageId = message.id,
                content = message.content,
                streaming = message.streaming,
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

        if (message.streaming && message.content.isNotBlank()) {
            val streamAnnouncement = if (speaking) "正在生成回答（同时朗读中）" else "正在生成回答"
            Box(
                modifier = Modifier
                    .size(1.dp)
                    .semantics {
                        contentDescription = streamAnnouncement
                        liveRegion = LiveRegionMode.Polite
                    },
            )
        }

        // 过程提示（N4 compact）：上下文压缩 / 思考步数 / 降级 / 本轮 token + 页面动作记录（一行小字）；
        // 按相关字段记录，流式正文每次合帧不重建该列表。
        val processLine = remember(
            message.activityLog,
            message.compactionNotices,
            message.usage,
            message.contextUsedTokens,
            message.contextTotalTokens,
            message.uiActionLog,
        ) {
            messageProcessLine(message)
        }
        processLine?.let { line ->
            Text(
                text = line,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.testTag(UiTestTags.messageProcess(message.id)),
            )
        }

        if (message.failed) {
            Text(
                text = "本轮未完成，请核对或重试",
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.error,
                modifier = Modifier.semantics { liveRegion = LiveRegionMode.Assertive },
            )
            val snapshotId = message.sendSnapshotId
            if (snapshotId != null && recoverable) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    if (onRetryFailedSend != null) {
                        TextButton(
                            onClick = { onRetryFailedSend(snapshotId) },
                            modifier = Modifier
                                .minimumInteractiveComponentSize()
                                .testTag(UiTestTags.messageFailedAction(message.id, "retry")),
                        ) {
                            Text("重试", style = MaterialTheme.typography.labelMedium)
                        }
                    }
                    if (onRecoverFailedSend != null) {
                        TextButton(
                            onClick = { onRecoverFailedSend(snapshotId) },
                            modifier = Modifier
                                .minimumInteractiveComponentSize()
                                .testTag(UiTestTags.messageFailedAction(message.id, "recover")),
                        ) {
                            Text("取回编辑", style = MaterialTheme.typography.labelMedium)
                        }
                    }
                }
            }
        }

        if (message.citations.isNotEmpty()) {
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                message.citations.forEach { cite ->
                    Surface(
                        onClick = { activeCitation = cite },
                        shape = RoundedCornerShape(8.dp),
                        color = MaterialTheme.colorScheme.surfaceContainer,
                        border = BorderStroke(1.dp, semantic.border),
                        modifier = Modifier
                            .minimumInteractiveComponentSize()
                            .testTag(UiTestTags.messageCitation(message.id, cite.citeNo))
                            .semantics {
                                contentDescription = "来源 ${cite.citeNo}：${cite.name}"
                            },
                    ) {
                        Text(
                            text = CitationView.chipLabel(cite),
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

        MessageActionBar(
            message = message,
            position = position,
            streaming = streaming,
            onRegenerate = onRegenerate,
            onQuoteMessage = onQuoteMessage,
            onCopyToNewSession = onCopyToNewSession,
            speaking = speaking,
            onToggleTts = onToggleTts,
        )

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
                            stateDescription = if (upActive) "已选" else "未选"
                            role = Role.Button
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
                            stateDescription = if (downActive) "已选" else "未选"
                            role = Role.Button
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

/**
 * 助手正文区（批13 重组隔离）：只依赖 messageId / content / streaming 三个稳定参数。
 *
 * 流式每批合帧会整体换成新的 `CopilotMessage`（data class），`AssistantMessageRow` 因此整行重启；
 * 把 MarkdownBody 包进这个窄参数 composable 后，只有正文内容或流式状态真正变化时才重组正文子树，
 * 思考块/引用/操作栏/过程小字的更新不会连带触发 MarkdownBody 重启（其内部逐块稳定缓存继续生效）。
 */
@Composable
private fun AssistantMessageMarkdown(messageId: String, content: String, streaming: Boolean) {
    SelectionContainer(modifier = Modifier.testTag(UiTestTags.messageSelection(messageId))) {
        MarkdownBody(
            content = content,
            streaming = streaming,
            modifier = Modifier.fillMaxWidth(),
        )
    }
}

/** 引用出处详情（A5）：名称/种类/定位/原文片段/关键词；附件类可定位到本地草稿附件时给「打开附件」。 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun CitationDetailDialog(
    citation: Citation,
    attachments: List<DraftAttachment>,
    onOpenAttachment: ((DraftAttachment) -> Unit)?,
    onDismiss: () -> Unit,
) {
    val attachment = remember(citation, attachments) { CitationView.matchingDraftAttachment(citation, attachments) }
    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier.testTag(UiTestTags.BOT_CITATION_SHEET),
        title = {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Text(
                    text = citation.name.ifBlank { "未命名来源" },
                    style = MaterialTheme.typography.titleSmall,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )
                Surface(
                    shape = RoundedCornerShape(6.dp),
                    color = MaterialTheme.colorScheme.secondaryContainer,
                ) {
                    Text(
                        text = CitationView.kindLabel(citation.kind),
                        style = MaterialTheme.typography.labelSmall,
                        modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
                    )
                }
            }
        },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(
                    text = CitationView.detailLine(citation),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                citation.refId?.takeIf { it > 0 }?.let { refId ->
                    Text(
                        text = "编号 #$refId",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                if (citation.text.isNotBlank()) {
                    Text(
                        text = citation.text,
                        style = MaterialTheme.typography.bodyMedium,
                    )
                } else {
                    Text(
                        text = "原文未随本轮保存",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                val keywords = citation.keywords?.filter { it.isNotBlank() }.orEmpty()
                if (keywords.isNotEmpty()) {
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        keywords.forEach { keyword ->
                            Surface(
                                shape = RoundedCornerShape(6.dp),
                                color = MaterialTheme.colorScheme.surfaceContainer,
                            ) {
                                Text(
                                    text = keyword,
                                    style = MaterialTheme.typography.labelSmall,
                                    modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
                                )
                            }
                        }
                    }
                }
            }
        },
        confirmButton = {
            if (attachment != null && onOpenAttachment != null) {
                TextButton(
                    onClick = {
                        onOpenAttachment(attachment)
                        onDismiss()
                    },
                    modifier = Modifier.testTag(UiTestTags.BOT_CITATION_OPEN_ATTACHMENT),
                ) {
                    Text("打开附件")
                }
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) {
                Text("关闭")
            }
        },
    )
}

/**
 * 工具时间线折叠组（批11）：同轮同栏连续 ≥2 工具调用默认只占一行「工具调用 · N 步 · …」；
 * - 默认折叠（运行中/已完成都折叠），点标题行展开后逐条复用 [ToolMessageRow]（取消/耗时/摘要/原始结果全保留）；
 * - 组内有在飞（准备中/执行中/等待审批）时标题行带转圈并补一行「当前：<动作>（<状态>）」，折叠也看得到进度；
 * - 展开状态按组 key（首条消息 id，流式期间稳定）用 rememberSaveable 保存，旋转 / 切会话保持。
 */
@Composable
private fun ToolGroupRow(group: ToolTimelineGroup, onCancelTool: ((String) -> Unit)?) {
    val semantic = LocalFachuanColors.current
    var expanded by rememberSaveable(group.key) { mutableStateOf(false) }
    val summary = remember(
        group.items.size,
        group.doneCount,
        group.runningCount,
        group.pausedCount,
        group.stoppedCount,
        group.failedCount,
    ) {
        toolGroupSummary(group)
    }
    val active = group.activeItem
    val activeCard = remember(active?.id, active?.toolName, active?.toolArgs, active?.content) {
        active?.let { formatToolCard(it.toolName, it.toolArgs, it.content) }
    }
    val activeLabel = active?.let { item ->
        val state = toolStateLabel(item.toolState)
        val action = activeCard?.action.orEmpty()
        buildString {
            append("当前：")
            append(action.ifBlank { item.toolName.orEmpty().ifBlank { "工具" } })
            if (state.isNotEmpty()) append("（").append(state).append("）")
        }
    }
    Surface(
        shape = RoundedCornerShape(10.dp),
        color = MaterialTheme.colorScheme.surfaceContainerLow,
        border = BorderStroke(1.dp, semantic.border),
        modifier = Modifier
            .fillMaxWidth()
            .testTag(UiTestTags.botToolGroup(group.key)),
    ) {
        Column(
            modifier = Modifier.fillMaxWidth(),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .minimumInteractiveComponentSize()
                    .testTag(UiTestTags.botToolGroupToggle(group.key))
                    .semantics(mergeDescendants = true) {
                        contentDescription = summary
                        stateDescription = if (expanded) "已展开" else "已收起"
                        role = Role.Button
                    }
                    .clickable { expanded = !expanded }
                    .padding(horizontal = 12.dp, vertical = 8.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                if (group.inFlight) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(12.dp),
                        strokeWidth = 1.6.dp,
                        color = semantic.statusYellow,
                    )
                } else {
                    Box(
                        modifier = Modifier
                            .size(7.dp)
                            .clip(CircleShape)
                            .background(
                                when {
                                    group.failedCount > 0 -> semantic.statusRed
                                    group.stoppedCount > 0 -> MaterialTheme.colorScheme.onSurfaceVariant
                                    else -> semantic.statusGreen
                                },
                            ),
                    )
                }
                Text(
                    text = summary,
                    style = MaterialTheme.typography.labelMedium.copy(fontWeight = FontWeight.Medium),
                    color = MaterialTheme.colorScheme.onSurface,
                    modifier = Modifier.weight(1f),
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
                Icon(
                    imageVector = FachuanIcons.ChevronDown,
                    contentDescription = if (expanded) "收起工具步骤" else "展开工具步骤",
                    modifier = Modifier
                        .size(16.dp)
                        .rotate(if (expanded) 180f else 0f),
                    tint = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            if (!expanded && activeLabel != null) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag(UiTestTags.botToolGroupCurrent(group.key))
                        .padding(start = 12.dp, end = 12.dp, bottom = 8.dp),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        text = activeLabel,
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
            if (expanded) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(start = 8.dp, end = 8.dp, bottom = 8.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    group.items.forEach { item ->
                        ToolMessageRow(message = item, onCancelTool = onCancelTool)
                    }
                }
            }
        }
    }
}

@Composable
private fun ToolMessageRow(message: CopilotMessage, onCancelTool: ((String) -> Unit)?) {
    val semantic = LocalFachuanColors.current
    val stateLabel = toolStateLabel(message.toolState)
    val duration = ToolTimeline.durationLabel(message.toolStartedAt, message.toolEndedAt)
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
    val canCancel = ToolTimeline.canCancel(message) && onCancelTool != null
    val cancelReason = message.toolCancelReason?.takeIf { it.isNotBlank() }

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
                    if (duration != null) append("，").append(duration)
                }
                val stateText = buildString {
                    if (stateLabel.isNotEmpty()) append(stateLabel)
                    if (clickable) {
                        if (isNotEmpty()) append("，")
                        append(if (expanded) "已展开" else "已收起")
                    }
                }
                if (stateText.isNotEmpty()) stateDescription = stateText
                if (clickable) role = Role.Button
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
                if (duration != null) {
                    Text(
                        text = duration,
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                    )
                }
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
                if (canCancel) {
                    TextButton(
                        onClick = { message.toolCallId?.let(onCancelTool) },
                        contentPadding = PaddingValues(horizontal = 6.dp, vertical = 0.dp),
                        modifier = Modifier
                            .minimumInteractiveComponentSize()
                            .testTag(UiTestTags.messageToolCancel(message.id)),
                    ) {
                        Text("取消", style = MaterialTheme.typography.labelSmall)
                    }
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
            if (cancelReason != null) {
                Text(
                    text = cancelReason,
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.testTag(UiTestTags.messageToolCancelReason(message.id)),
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

/** 把用户消息的 `attachmentNames` 与 `attachments`（带 id）对齐：有 id 的优先生成可点引用。 */
internal fun resolveUserAttachments(message: CopilotMessage): List<MessageAttachmentRef> {
    if (message.attachments.isNotEmpty()) return message.attachments
    val names = message.attachmentNames
    if (names.isEmpty()) return emptyList()
    return names.map { MessageAttachmentRef(it, "") }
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

@Composable
private fun MetaChip(text: String, onClick: () -> Unit, testTag: String, description: String) {
    val semantic = LocalFachuanColors.current
    Surface(
        shape = RoundedCornerShape(8.dp),
        color = MaterialTheme.colorScheme.surfaceContainer,
        border = BorderStroke(1.dp, semantic.border),
        modifier = Modifier
            .minimumInteractiveComponentSize()
            .testTag(testTag)
            .semantics(mergeDescendants = true) {
                contentDescription = description
                role = Role.Button
            }
            .clickable(onClick = onClick),
    ) {
        Text(
            text = text,
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.primary,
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

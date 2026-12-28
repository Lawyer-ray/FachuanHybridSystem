package top.xlaw.fachuan.ui.bot

import android.Manifest
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.input.TextFieldLineLimits
import androidx.compose.foundation.text.input.TextFieldState
import androidx.compose.foundation.text.input.rememberTextFieldState
import androidx.compose.foundation.text.input.setTextAndPlaceCursorAtEnd
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SheetValue
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.material3.rememberBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEvent
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.isCtrlPressed
import androidx.compose.ui.input.key.isMetaPressed
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.DraftAttachment
import top.xlaw.fachuan.core.model.MessageAttachmentRef
import top.xlaw.fachuan.core.model.OutgoingAttachment
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion
import top.xlaw.fachuan.core.model.RegenerateMode
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.state.AgentCouncilPolicy
import top.xlaw.fachuan.core.state.AttachmentIntakePolicy
import top.xlaw.fachuan.core.state.MentionDetector
import top.xlaw.fachuan.core.state.MessageActions
import top.xlaw.fachuan.core.state.SessionExportFormat
import top.xlaw.fachuan.core.state.SessionExportOptions
import top.xlaw.fachuan.core.state.SessionExporter
import top.xlaw.fachuan.core.state.SessionFindHit
import top.xlaw.fachuan.core.state.SessionFindPolicy
import top.xlaw.fachuan.core.state.SessionJsonMode
import top.xlaw.fachuan.core.state.SessionTitle
import top.xlaw.fachuan.core.state.SteerPolicy
import top.xlaw.fachuan.core.state.boundBotName
import top.xlaw.fachuan.store.AppSessionStore
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.pdf.PdfDocumentHandle
import top.xlaw.fachuan.ui.pdf.PdfPreviewDialog
import top.xlaw.fachuan.ui.shell.ShellViewModel
import top.xlaw.fachuan.ui.stateSlice
import top.xlaw.fachuan.ui.theme.FachuanBrandMedallion
import top.xlaw.fachuan.ui.theme.FachuanIcons
import top.xlaw.fachuan.ui.theme.LocalFachuanColors

/**
 * Bot 对话内容区（对齐 macOS `BotChatView` + `ComposerToolbar` + 现代安卓 AI 聊天交互）：
 * - 顶栏由 `ShellScreen` 统一承载（单行 `[ Bot | Web ]` 分段切换，零底部导航栏占用）；
 * - 模型/后端/思考强度选择收进底部输入胶囊工具行，单手拇指一指可达；
 * - 无消息时展示对齐 macOS `brandMedallion` 的官方松鼠徽章空态与快捷建议。
 *
 * 重组边界（Top #3 / #5）：本组件不再接收整份 `BotUiState` 与 20+ 回调；每个叶子区块（元信息条、
 * 错误横幅、消息流、审批/提问、输入胶囊、配置面板）各自用 [stateSlice] 只订阅自己需要的字段，
 * 回调统一来自稳定的 [BotChatActions] 对象。因此流式 delta 只让「消息流」区块重组，输入每个字只让
 * 发送按钮 / 占位符两个叶子重组（`canSend` 与占位符下沉到 `derivedStateOf`）。
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun BotChatScreen(
    store: AppSessionStore,
    shellViewModel: ShellViewModel,
    actions: BotChatActions,
    scopePickerRequestNonce: Int = 0,
    modifier: Modifier = Modifier,
) {
    var showConfigSheet by remember { mutableStateOf(false) }
    var showScopePicker by remember { mutableStateOf(false) }
    var previewPdf by remember { mutableStateOf<PdfDocumentHandle?>(null) }
    // 会话内查找（Ctrl+F / 更多菜单）：输入框用 TextFieldState，关键词由 derivedStateOf 同步；
    // 关键词一变化就把命中序号归零（对齐 Apple `onChange(of: query) { index = 0 }`）。
    var showFind by remember { mutableStateOf(false) }
    val findInputState = rememberTextFieldState()
    val findQuery by remember(findInputState) {
        derivedStateOf { findInputState.text.toString() }
    }
    var findIndex by remember { mutableIntStateOf(0) }
    var jumpTarget by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(findQuery) { findIndex = 0 }
    val context = LocalContext.current
    var exportNotice by remember { mutableStateOf<String?>(null) }
    var pendingExport by remember { mutableStateOf<PendingExport?>(null) }
    LaunchedEffect(exportNotice) {
        if (exportNotice != null) {
            delay(EXPORT_NOTICE_MS)
            exportNotice = null
        }
    }
    // SheetState 必须建立在条件 `if (showConfigSheet)` 之外，并用稳定的 enabledValues 常量 + 显式
    // show()/hide() 驱动：旧实现把 rememberBottomSheetState(initialValue = Hidden) 放在 if 内，
    // 每次父级重组（如点选思考等级触发 store 状态更新）都可能重建回 Hidden 并重播 show 动画，
    // 动画期间 `isVisible=false` 让系统返回键被吞掉，需要按两次（真机深测 F-13）。
    val configSheetState = rememberBottomSheetState(
        initialValue = SheetValue.Hidden,
        enabledValues = CONFIG_SHEET_ENABLED_VALUES,
    )
    val screenScope = rememberCoroutineScope()
    val closeConfigSheet: () -> Unit = remember(configSheetState, screenScope) {
        {
            screenScope.launch {
                runCatching { configSheetState.hide() }
                showConfigSheet = false
            }
        }
    }
    LaunchedEffect(showConfigSheet) {
        if (showConfigSheet && !configSheetState.isVisible) {
            configSheetState.show()
        }
    }
    // 会话导出（对齐 Apple SessionExporter 语义）：系统 CreateDocument 选择落盘位置，写入后页面内提示条反馈。
    val exportLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.CreateDocument("*/*"),
    ) { uri ->
        val pending = pendingExport
        pendingExport = null
        if (uri == null || pending == null) return@rememberLauncherForActivityResult
        screenScope.launch {
            val ok = withContext(Dispatchers.IO) {
                runCatching {
                    val stream = context.contentResolver.openOutputStream(uri) ?: error("无法打开输出流")
                    stream.use { it.write(pending.bytes) }
                }.isSuccess
            }
            exportNotice = if (ok) "已导出 ${pending.filename}" else "导出失败"
        }
    }
    fun exportSnapshot(): Pair<List<CopilotMessage>, SessionExportOptions> {
        val snapshot = store.state.value
        val title = snapshot.sessions.firstOrNull { it.sessionId == snapshot.currentSessionId }
            ?.title?.trim()?.takeIf { it.isNotEmpty() } ?: "法穿问答"
        val options = SessionExportOptions(
            title = title,
            completeness = if (snapshot.hasMoreHistory) "partial" else "complete",
        )
        return snapshot.messages to options
    }
    val copyAllReplies: () -> Unit = {
        val (messages, options) = exportSnapshot()
        if (messages.isNotEmpty()) {
            val text = SessionExporter.clipboardText(messages, markdown = true, options = options)
            val manager = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
            manager?.setPrimaryClip(ClipData.newPlainText("法穿", text))
            val scopeLabel = if (options.completeness == "complete") "完整" else "部分记录"
            exportNotice = "已复制整段答复：${messages.size} 条消息，$scopeLabel"
        }
    }
    val startExport: (SessionExportFormat) -> Unit = { format ->
        val (messages, options) = exportSnapshot()
        if (messages.isNotEmpty()) {
            val content = when (format) {
                SessionExportFormat.Markdown -> SessionExporter.toMarkdown(messages, options)

                SessionExportFormat.PlainText -> SessionExporter.toPlainText(messages, options)

                SessionExportFormat.Json -> SessionExporter.toJson(
                    messages = messages,
                    mode = SessionJsonMode.Full,
                    options = options,
                    exportedAt = java.time.Instant.now().toString(),
                )
            }
            val filename = SessionExporter.filename(format, System.currentTimeMillis())
            pendingExport = PendingExport(filename, content.toByteArray(Charsets.UTF_8))
            exportLauncher.launch(filename)
        }
    }
    val openConfig: () -> Unit = remember { { showConfigSheet = true } }
    val openScope: () -> Unit = remember { { showScopePicker = true } }
    val closePreview: () -> Unit = remember { { previewPdf = null } }

    LaunchedEffect(scopePickerRequestNonce) {
        if (scopePickerRequestNonce > 0) showScopePicker = true
    }

    PdfPreviewDialog(handle = previewPdf, onClose = closePreview)

    // X4：历史附件下载载荷（PDF 走 PdfPreviewDialog；图片/文本/其它走内置弹窗）
    val historyAttachmentPreview by store.stateSlice { it.historyAttachmentPreview }
    LaunchedEffect(historyAttachmentPreview) {
        val preview = historyAttachmentPreview ?: return@LaunchedEffect
        if (preview.kind == AttachmentIntakePolicy.PreviewKind.Pdf) {
            previewPdf = PdfDocumentHandle.Bytes(preview.bytes)
            store.clearHistoryAttachmentPreview()
        }
    }
    historyAttachmentPreview?.takeIf { it.kind != AttachmentIntakePolicy.PreviewKind.Pdf }?.let { preview ->
        HistoryAttachmentPreviewDialog(
            preview = preview,
            onClose = { store.clearHistoryAttachmentPreview() },
        )
    }

    Column(
        modifier = modifier
            .fillMaxSize()
            .navigationBarsPadding()
            .imePadding()
            .onPreviewKeyEvent { event ->
                handleBotShortcut(
                    event,
                    store,
                    shellViewModel,
                    actions,
                    onFind = { showFind = true },
                )
            },
    ) {
        BotMetaRow(
            store = store,
            actions = actions,
            onCopyAll = copyAllReplies,
            onExport = startExport,
            onOpenFind = { showFind = true },
        )

        if (showFind) {
            BotFindSection(
                store = store,
                inputState = findInputState,
                index = findIndex,
                onIndexChange = { findIndex = it },
                onJump = { messageId -> jumpTarget = messageId },
                onClose = {
                    showFind = false
                    findInputState.setTextAndPlaceCursorAtEnd("")
                    findIndex = 0
                },
            )
        }

        exportNotice?.let { notice ->
            Surface(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp, vertical = 4.dp)
                    .testTag(UiTestTags.BOT_EXPORT_NOTICE)
                    .semantics { liveRegion = LiveRegionMode.Polite },
                shape = RoundedCornerShape(10.dp),
                color = MaterialTheme.colorScheme.secondaryContainer,
                contentColor = MaterialTheme.colorScheme.onSecondaryContainer,
            ) {
                Text(
                    text = notice,
                    style = MaterialTheme.typography.bodySmall,
                    modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                )
            }
        }

        BotErrorBanner(store = store)

        BotRecoverableBar(store = store)

        BotMessagesSection(
            store = store,
            actions = actions,
            modifier = Modifier.weight(1f).fillMaxWidth(),
            onPreviewPdf = { bytes -> previewPdf = PdfDocumentHandle.Bytes(bytes) },
            jumpToMessageId = jumpTarget,
            onJumpHandled = { jumpTarget = null },
        )

        BotPendingSection(store = store, actions = actions)

        BotComposerSection(
            store = store,
            shellViewModel = shellViewModel,
            actions = actions,
            onOpenConfig = openConfig,
            onOpenScope = openScope,
            onPreviewPdf = { bytes -> previewPdf = PdfDocumentHandle.Bytes(bytes) },
        )
    }

    // 底部模型/后端/思考强度配置面板（sheet state 提升到 if 之外，避免首帧 Hidden 导致首次返回被吞）
    if (showConfigSheet) {
        ModalBottomSheet(
            onDismissRequest = closeConfigSheet,
            sheetState = configSheetState,
            containerColor = MaterialTheme.colorScheme.surfaceContainerLowest,
            modifier = Modifier.testTag(UiTestTags.BOT_CONFIG_SHEET),
        ) {
            BotConfigSheetContent(store = store, actions = actions, onClose = closeConfigSheet)
        }
    }

    // 归属选择弹窗（全量项目 / 案件 + 搜索）
    if (showScopePicker) {
        val scopeOptions by store.stateSlice { it.scopeOptions }
        val scope by store.stateSlice { it.scope }
        ScopePickerSheet(
            scopeOptions = scopeOptions,
            selected = scope,
            onPick = { next ->
                showScopePicker = false
                actions.onSelectScope(next)
            },
            onDismiss = { showScopePicker = false },
        )
    }
}

/** DeX / 外接键盘可触发的 Bot 快捷动作（纯逻辑；`Key` 是 Compose 类型不进 core）。 */
internal enum class BotShortcut { NewChat, Find, SendOrSteer, Stop }

/**
 * 硬件键盘快捷键映射（对齐桌面聊天常见约定；软键盘不走 `onPreviewKeyEvent`，故不会与 IME 冲突）：
 * - `Ctrl+N` → 新对话；
 * - `Ctrl+F` → 会话内查找（不依赖 streaming）；
 * - `Ctrl+Enter` / `Meta+Enter` → 流式中可插话则插话，否则发送；
 * - `Escape` → 流式中停止生成。
 * 普通字符键与 `Shift+Enter` 等返回 null，交默认 TextField 处理。
 *
 * 纯逻辑单测留待后续（`Key` 需 Compose 依赖且不在本次文件所有权内，故以注释说明并保持函数无副作用）。
 */
internal fun botShortcutFor(
    key: Key,
    ctrl: Boolean,
    meta: Boolean,
    streaming: Boolean,
    canSteer: Boolean,
): BotShortcut? {
    val isEnter = key == Key.Enter || key == Key.NumPadEnter
    return when {
        ctrl && key == Key.N -> BotShortcut.NewChat
        ctrl && key == Key.F -> BotShortcut.Find
        isEnter && (ctrl || meta) -> BotShortcut.SendOrSteer
        key == Key.Escape && streaming -> BotShortcut.Stop
        else -> null
    }
}

/** 键盘事件 → 执行；仅消费 KeyDown 且命中的快捷键，其余交默认分发。 */
private fun handleBotShortcut(
    event: KeyEvent,
    store: AppSessionStore,
    shellViewModel: ShellViewModel,
    actions: BotChatActions,
    onFind: () -> Unit,
): Boolean {
    if (event.type != KeyEventType.KeyDown) return false
    val snapshot = store.state.value
    val canSteer = SteerPolicy.canSteer(
        streaming = snapshot.streaming,
        currentSessionId = snapshot.currentSessionId,
        selectedAgentKinds = snapshot.selectedAgentKinds,
        selectedBackend = snapshot.selectedBackend,
        backends = snapshot.backends,
    )
    val shortcut = botShortcutFor(
        key = event.key,
        ctrl = event.isCtrlPressed,
        meta = event.isMetaPressed,
        streaming = snapshot.streaming,
        canSteer = canSteer,
    ) ?: return false
    when (shortcut) {
        BotShortcut.NewChat -> {
            shellViewModel.clearDraftState(store)
            store.newLocalDraft()
        }

        BotShortcut.Find -> onFind()

        BotShortcut.SendOrSteer -> {
            if (snapshot.streaming && canSteer) actions.onSteer() else actions.onSend()
        }

        BotShortcut.Stop -> actions.onStop()
    }
    return true
}

/**
 * 超紧凑元信息条：仅在会话被重命名过 / 有业务归属 / 有上下文水位时显示。
 * 只订阅 `contextUsage`、`isCompacting`、`scope`、当前会话与首条用户消息（字符串切片），
 * 流式正文变化不会让本区块重组。
 */
@Composable
private fun BotMetaRow(
    store: AppSessionStore,
    actions: BotChatActions,
    onCopyAll: () -> Unit,
    onExport: (SessionExportFormat) -> Unit,
    onOpenFind: () -> Unit,
) {
    val contextUsage by store.stateSlice { it.contextUsage }
    val isCompacting by store.stateSlice { it.isCompacting }
    val sessionScope by store.stateSlice { it.scope }
    val session by store.stateSlice { s -> s.sessions.firstOrNull { it.sessionId == s.currentSessionId } }
    val bots by store.stateSlice { it.bots }
    val firstUserMessage by store.stateSlice { s -> s.messages.firstOrNull { it.role == ChatRole.User }?.content }
    // 只用布尔切片判断是否有消息，避免流式 delta 每次改写 messages 都让元信息条重组；点击时再读最新快照。
    val hasMessages by store.stateSlice { it.messages.isNotEmpty() }
    var moreMenuOpen by remember { mutableStateOf(false) }
    val sessionTitle = session?.title?.takeIf { SessionTitle.shouldShowHeader(it, firstUserMessage) }
    val hasScopeBanner = sessionScope.kind != SessionScope.Kind.Chat
    // 会话头绑定的专业 Bot 只读胶囊：按 session.botId 在 bots 清单查名字，查不到/清单未加载不显示。
    val boundBot = boundBotName(session?.botId, bots)
    // 水位未知（stats 未返回 / total<=0）时不显示徽标，避免冷启深链出现「上下文 —」
    val showContextBadge = isCompacting || contextUsage?.percent != null
    if (sessionTitle == null && !hasScopeBanner && !showContextBadge && boundBot == null && !hasMessages) return

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 16.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        if (hasScopeBanner) {
            val kindLabel = if (sessionScope.kind == SessionScope.Kind.Case) "案件" else "项目"
            val nameText = sessionScope.title.ifBlank { "#${sessionScope.refId ?: 0}" }
            Surface(
                shape = RoundedCornerShape(6.dp),
                color = MaterialTheme.colorScheme.secondaryContainer,
            ) {
                Text(
                    text = "$kindLabel · $nameText",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSecondaryContainer,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.padding(horizontal = 7.dp, vertical = 2.dp),
                )
            }
        }
        if (boundBot != null) {
            Surface(
                shape = RoundedCornerShape(6.dp),
                color = MaterialTheme.colorScheme.tertiaryContainer,
                modifier = Modifier.testTag(UiTestTags.BOT_BOUND_BOT),
            ) {
                Text(
                    text = "专业 Bot · $boundBot",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onTertiaryContainer,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.padding(horizontal = 7.dp, vertical = 2.dp),
                )
            }
        }
        if (sessionTitle != null) {
            Text(
                text = sessionTitle,
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
        } else {
            Spacer(modifier = Modifier.weight(1f))
        }
        if (showContextBadge) {
            ContextUsageBadge(
                usage = contextUsage,
                isCompacting = isCompacting,
                onCompact = actions.onCompact,
            )
        }
        if (hasMessages) {
            Box {
                IconButton(
                    onClick = { moreMenuOpen = true },
                    modifier = Modifier
                        .size(34.dp)
                        .testTag(UiTestTags.BOT_META_MORE),
                ) {
                    Icon(
                        imageVector = FachuanIcons.MoreVert,
                        contentDescription = "会话操作",
                        modifier = Modifier.size(19.dp),
                        tint = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                DropdownMenu(
                    expanded = moreMenuOpen,
                    onDismissRequest = { moreMenuOpen = false },
                ) {
                    DropdownMenuItem(
                        text = { Text("在会话中查找") },
                        onClick = {
                            moreMenuOpen = false
                            onOpenFind()
                        },
                        modifier = Modifier.testTag(UiTestTags.BOT_META_FIND),
                    )
                    DropdownMenuItem(
                        text = { Text("复制整段答复") },
                        onClick = {
                            moreMenuOpen = false
                            onCopyAll()
                        },
                        modifier = Modifier.testTag(UiTestTags.BOT_META_COPY_ALL),
                    )
                    DropdownMenuItem(
                        text = { Text("导出 Markdown") },
                        onClick = {
                            moreMenuOpen = false
                            onExport(SessionExportFormat.Markdown)
                        },
                        modifier = Modifier.testTag(UiTestTags.BOT_META_EXPORT_MD),
                    )
                    DropdownMenuItem(
                        text = { Text("导出纯文本") },
                        onClick = {
                            moreMenuOpen = false
                            onExport(SessionExportFormat.PlainText)
                        },
                        modifier = Modifier.testTag(UiTestTags.BOT_META_EXPORT_TXT),
                    )
                    DropdownMenuItem(
                        text = { Text("导出 JSON") },
                        onClick = {
                            moreMenuOpen = false
                            onExport(SessionExportFormat.Json)
                        },
                        modifier = Modifier.testTag(UiTestTags.BOT_META_EXPORT_JSON),
                    )
                }
            }
        }
    }
}

/** 命中结果列表最多展示的条数（超过后仍可上下切换全部命中，避免查找条占满屏幕）。 */
private const val MAX_VISIBLE_FIND_HITS = 20

/**
 * 会话内查找条（对齐 Apple `SessionFindSheet` 的 Android 内联版）：
 * - 输入框 + 关闭「×」；
 * - 信息条：范围「已加载 N 条 · 仅当前会话」+ 命中数/序号/上一下一个；无匹配时显示空态提示；
 * - 结果列表：snippet 高亮分段 + 角色小标（我 / 助手），点击或上下切换跳转到对应消息。
 *
 * 只在 `showFind` 为真时组合，因此 `messages` 切片订阅不会影响主屏的流式重组边界。
 */
@Composable
private fun BotFindSection(
    store: AppSessionStore,
    inputState: TextFieldState,
    index: Int,
    onIndexChange: (Int) -> Unit,
    onJump: (String) -> Unit,
    onClose: () -> Unit,
) {
    val messages by store.stateSlice { it.messages }
    if (messages.isEmpty()) return
    val query by remember(inputState) { derivedStateOf { inputState.text.toString() } }
    val keyword = query.trim()
    val hits = remember(messages, keyword) { SessionFindPolicy.findHits(messages, keyword) }
    val count = hits.size
    val safeIndex = if (count > 0) index.coerceIn(0, count - 1) else 0

    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 16.dp, vertical = 4.dp),
        shape = RoundedCornerShape(12.dp),
        color = MaterialTheme.colorScheme.surfaceContainerLow,
        tonalElevation = 1.dp,
    ) {
        Column(modifier = Modifier.fillMaxWidth()) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(start = 10.dp, end = 4.dp, top = 4.dp, bottom = 2.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                OutlinedTextField(
                    state = inputState,
                    placeholder = {
                        Text(
                            text = "在当前会话中查找…",
                            style = MaterialTheme.typography.bodyMedium,
                        )
                    },
                    lineLimits = TextFieldLineLimits.SingleLine,
                    textStyle = MaterialTheme.typography.bodyMedium,
                    modifier = Modifier
                        .weight(1f)
                        .testTag(UiTestTags.BOT_FIND_INPUT),
                )
                IconButton(
                    onClick = onClose,
                    modifier = Modifier
                        .size(36.dp)
                        .testTag(UiTestTags.BOT_FIND_CLOSE),
                ) {
                    Icon(
                        imageVector = FachuanIcons.Close,
                        contentDescription = "关闭查找",
                        modifier = Modifier.size(18.dp),
                        tint = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 12.dp, vertical = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                Text(
                    text = SessionFindPolicy.scopeText(messages.size),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier
                        .weight(1f)
                        .testTag(UiTestTags.BOT_FIND_SCOPE),
                )
                if (count > 0) {
                    Text(
                        text = SessionFindPolicy.hitCountText(count),
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        modifier = Modifier.testTag(UiTestTags.BOT_FIND_COUNT),
                    )
                    SessionFindPolicy.indexBadgeText(safeIndex, count)?.let { badge ->
                        Text(
                            text = badge,
                            style = MaterialTheme.typography.labelMedium,
                            fontWeight = FontWeight.SemiBold,
                            maxLines = 1,
                            modifier = Modifier.testTag(UiTestTags.BOT_FIND_INDEX),
                        )
                    }
                    IconButton(
                        onClick = {
                            val next = SessionFindPolicy.stepped(safeIndex, -1, count)
                            onIndexChange(next)
                            hits.getOrNull(next)?.let { onJump(it.messageId) }
                        },
                        enabled = safeIndex > 0,
                        modifier = Modifier
                            .size(30.dp)
                            .testTag(UiTestTags.BOT_FIND_PREV),
                    ) {
                        Icon(
                            imageVector = FachuanIcons.ChevronDown,
                            contentDescription = "上一个",
                            modifier = Modifier
                                .size(18.dp)
                                .rotate(180f),
                        )
                    }
                    IconButton(
                        onClick = {
                            val next = SessionFindPolicy.stepped(safeIndex, 1, count)
                            onIndexChange(next)
                            hits.getOrNull(next)?.let { onJump(it.messageId) }
                        },
                        enabled = safeIndex < count - 1,
                        modifier = Modifier
                            .size(30.dp)
                            .testTag(UiTestTags.BOT_FIND_NEXT),
                    ) {
                        Icon(
                            imageVector = FachuanIcons.ChevronDown,
                            contentDescription = "下一个",
                            modifier = Modifier.size(18.dp),
                        )
                    }
                } else if (keyword.isNotEmpty()) {
                    Text(
                        text = SessionFindPolicy.emptyHint(true),
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.testTag(UiTestTags.BOT_FIND_EMPTY),
                    )
                }
            }
            if (count > 0) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(max = 220.dp)
                        .verticalScroll(rememberScrollState())
                        .padding(horizontal = 6.dp, vertical = 4.dp),
                    verticalArrangement = Arrangement.spacedBy(2.dp),
                ) {
                    hits.take(MAX_VISIBLE_FIND_HITS).forEachIndexed { hitIndex, hit ->
                        FindHitRow(
                            hit = hit,
                            keyword = keyword,
                            active = hitIndex == safeIndex,
                            onClick = {
                                onIndexChange(hitIndex)
                                onJump(hit.messageId)
                            },
                        )
                    }
                }
            } else {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 14.dp, vertical = 10.dp),
                    verticalArrangement = Arrangement.spacedBy(2.dp),
                ) {
                    if (keyword.isEmpty()) {
                        Text(
                            text = SessionFindPolicy.emptyHint(false),
                            style = MaterialTheme.typography.labelMedium,
                            color = MaterialTheme.colorScheme.onSurface,
                        )
                    }
                    Text(
                        text = SessionFindPolicy.emptyHintDetail(messages.size),
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        }
    }
}

/** 单条查找命中行：角色小标 + snippet 高亮分段 + 点击跳转。 */
@Composable
private fun FindHitRow(hit: SessionFindHit, keyword: String, active: Boolean, onClick: () -> Unit) {
    val matchColor = MaterialTheme.colorScheme.primary
    val plainColor = MaterialTheme.colorScheme.onSurfaceVariant
    val annotated = remember(hit.snippet, keyword, matchColor, plainColor) {
        buildAnnotatedString {
            SessionFindPolicy.highlightedSegments(hit.snippet, keyword).forEach { segment ->
                val start = length
                append(segment.text)
                val style = if (segment.isMatch) {
                    SpanStyle(color = matchColor, fontWeight = FontWeight.SemiBold)
                } else {
                    SpanStyle(color = plainColor)
                }
                addStyle(style, start, length)
            }
        }
    }
    Surface(
        onClick = onClick,
        shape = RoundedCornerShape(8.dp),
        color = if (active) {
            MaterialTheme.colorScheme.secondaryContainer
        } else {
            MaterialTheme.colorScheme.surface
        },
        modifier = Modifier
            .fillMaxWidth()
            .testTag(UiTestTags.botFindHit(hit.messageId)),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(
                text = if (hit.isUser) "我" else "助手",
                style = MaterialTheme.typography.labelSmall,
                color = if (hit.isUser) {
                    MaterialTheme.colorScheme.primary
                } else {
                    MaterialTheme.colorScheme.onSurfaceVariant
                },
                maxLines = 1,
                modifier = Modifier.widthIn(min = 28.dp),
            )
            Text(
                text = annotated,
                style = MaterialTheme.typography.bodySmall,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
        }
    }
}

@Composable
private fun BotErrorBanner(store: AppSessionStore) {
    val errorMessage by store.stateSlice { it.errorMessage }
    errorMessage?.takeIf { it.isNotBlank() }?.let { message ->
        Surface(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp, vertical = 6.dp)
                .testTag(UiTestTags.BOT_ERROR_BANNER)
                .semantics { liveRegion = LiveRegionMode.Assertive },
            shape = RoundedCornerShape(10.dp),
            color = MaterialTheme.colorScheme.errorContainer,
            contentColor = MaterialTheme.colorScheme.onErrorContainer,
        ) {
            Text(
                text = message,
                style = MaterialTheme.typography.bodySmall,
                modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
            )
        }
    }
}

/**
 * 未确认发送条（D-09 / N5）：当前会话有 `recoverableSends` 时显示「有 N 条未确认发送」，
 * 带「重试（原幂等键）/ 取回编辑」按钮（与失败气泡里的动作等价，避免气泡滚出屏幕后没有入口）。
 */
@Composable
private fun BotRecoverableBar(store: AppSessionStore) {
    val recoverable by store.stateSlice { it.recoverableSends }
    val streaming by store.stateSlice { it.streaming }
    if (recoverable.isEmpty()) return
    val snapshot = recoverable.last()
    Surface(
        shape = RoundedCornerShape(10.dp),
        color = MaterialTheme.colorScheme.secondaryContainer,
        contentColor = MaterialTheme.colorScheme.onSecondaryContainer,
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 16.dp, vertical = 6.dp)
            .testTag(UiTestTags.BOT_RECOVERABLE_BAR)
            .semantics(mergeDescendants = true) { contentDescription = "有 ${recoverable.size} 条未确认发送" },
    ) {
        Row(
            modifier = Modifier.padding(start = 12.dp, end = 6.dp, top = 4.dp, bottom = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Text(
                text = "有 ${recoverable.size} 条未确认发送",
                style = MaterialTheme.typography.labelMedium,
                modifier = Modifier.weight(1f),
            )
            TextButton(
                onClick = { store.retryFailedSend(snapshot.id) },
                enabled = !streaming,
                modifier = Modifier
                    .minimumInteractiveComponentSize()
                    .testTag(UiTestTags.BOT_RECOVERABLE_RETRY),
            ) {
                Text("重试", style = MaterialTheme.typography.labelMedium)
            }
            TextButton(
                onClick = { store.recoverFailedSend(snapshot.id) },
                modifier = Modifier
                    .minimumInteractiveComponentSize()
                    .testTag(UiTestTags.BOT_RECOVERABLE_RECOVER),
            ) {
                Text("取回", style = MaterialTheme.typography.labelMedium)
            }
        }
    }
}

@Composable
private fun BotMessagesSection(
    store: AppSessionStore,
    actions: BotChatActions,
    modifier: Modifier = Modifier,
    onPreviewPdf: (ByteArray) -> Unit = {},
    jumpToMessageId: String? = null,
    onJumpHandled: () -> Unit = {},
) {
    val messages by store.stateSlice { it.messages }
    val loadingHistory by store.stateSlice { it.loadingHistory }
    val hasMoreHistory by store.stateSlice { it.hasMoreHistory }
    val loadingMoreHistory by store.stateSlice { it.loadingMoreHistory }
    val streaming by store.stateSlice { it.streaming }
    val recoverableSends by store.stateSlice { it.recoverableSends }
    val scope by store.stateSlice { it.scope }
    val draftAttachments by store.stateSlice { it.draft?.attachments.orEmpty() }
    val historyAttachmentLoadingId by store.stateSlice { it.historyAttachmentLoadingId }
    val listState = rememberLazyListState()
    val recoverableSnapshotIds = remember(recoverableSends) { recoverableSends.map { it.id }.toSet() }
    // 回调稳定化（N3 性能）：下面传给 [MessageList] 的 lambda 若每次组合新建，会让 `MessageList` 的
    // 参数不稳定 → 强跳过失效，流式每批 delta（33–80ms）都可能把整个消息列表 + 每条消息行全部重组。
    // 这里用 `remember(store, actions)` 固定 lambda 实例，随处变化的 `scope`/`streaming` 用
    // `rememberUpdatedState` 读取最新值（lambda 内部解引用 State，不捕获变化的局部变量）。
    val latestScope by rememberUpdatedState(scope)
    val latestStreaming by rememberUpdatedState(streaming)
    val latestOnPreviewPdf by rememberUpdatedState(onPreviewPdf)
    val onRegenerateStable: (Int, RegenerateMode) -> Unit = remember(store) {
        { fromMessageId, mode -> store.regenerate(fromMessageId, mode) }
    }
    val onQuoteMessageStable: (CopilotMessage) -> Unit = remember(store) {
        { message ->
            val outcome = MessageActions.quoteFromMessage(message, latestScope, latestStreaming)
            val quote = outcome.quote
            if (quote == null) {
                store.showNotice(outcome.reason ?: "当前无法引用这条消息")
            } else {
                store.editDraft { it.copy(quote = quote) }
                store.showNotice("已引用到输入框")
            }
        }
    }
    val onCopyToNewSessionStable: (CopilotMessage) -> Unit = remember(store) {
        { message ->
            val seed = MessageActions.newSessionSeedText(message)
            if (seed == null) {
                store.showNotice("这条消息没有可复制到新会话的正文")
            } else {
                store.newLocalDraft()
                store.editDraft { it.copy(text = seed) }
                store.showNotice(MessageActions.NEW_SESSION_NOTICE)
            }
        }
    }
    val onCancelToolStable: (String) -> Unit = remember(store) { { toolCallId -> store.cancelTool(toolCallId) } }
    val onRetryFailedSendStable: (
        String,
    ) -> Unit = remember(store) { { snapshotId -> store.retryFailedSend(snapshotId) } }
    val onRecoverFailedSendStable: (
        String,
    ) -> Unit = remember(store) { { snapshotId -> store.recoverFailedSend(snapshotId) } }
    val onOpenDraftAttachmentStable: (DraftAttachment) -> Unit = remember {
        { attachment -> attachment.data?.let(latestOnPreviewPdf) }
    }
    val onOpenHistoryAttachmentStable: (MessageAttachmentRef) -> Unit = remember(store) {
        { ref: MessageAttachmentRef ->
            val sessionId = store.state.value.currentSessionId
            if (sessionId == null) {
                store.showNotice("当前会话未保存，无法下载历史附件")
            } else {
                store.openHistoryAttachment(sessionId, ref.attachmentId, ref.name)
            }
        }
    }

    // 切会话拉历史期间显示加载态（对齐 Apple `isLoadingHistory`），
    // 不能直接画「新对话」空态，否则抽屉收起时主画布会闪一下松鼠页。
    if (messages.isEmpty() && loadingHistory) {
        Box(
            modifier = modifier.fillMaxWidth(),
            contentAlignment = Alignment.Center,
        ) {
            Column(
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                CircularProgressIndicator(
                    modifier = Modifier.size(20.dp),
                    strokeWidth = 2.dp,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Text(
                    text = "正在加载历史…",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    } else if (messages.isEmpty()) {
        ChatEmptyState(
            onQuickPrompt = actions.onQuickPrompt,
            modifier = modifier,
        )
    } else {
        MessageList(
            messages = messages,
            modifier = modifier,
            listState = listState,
            hasMoreHistory = hasMoreHistory,
            loadingMoreHistory = loadingMoreHistory,
            onLoadMoreHistory = actions.onLoadMoreHistory,
            onRateMessage = actions.onRateMessage,
            onRegenerate = onRegenerateStable,
            onQuoteMessage = onQuoteMessageStable,
            onCopyToNewSession = onCopyToNewSessionStable,
            onCancelTool = onCancelToolStable,
            onRetryFailedSend = onRetryFailedSendStable,
            onRecoverFailedSend = onRecoverFailedSendStable,
            recoverableSnapshotIds = recoverableSnapshotIds,
            draftAttachments = draftAttachments,
            onOpenDraftAttachment = onOpenDraftAttachmentStable,
            onOpenHistoryAttachment = onOpenHistoryAttachmentStable,
            seeingHistoryAttachmentId = historyAttachmentLoadingId,
            streaming = streaming,
            jumpToMessageId = jumpToMessageId,
            onJumpHandled = onJumpHandled,
        )
    }
}

@Composable
private fun ColumnScope.BotPendingSection(store: AppSessionStore, actions: BotChatActions) {
    val approvals by store.stateSlice { it.approvals }
    val questions by store.stateSlice { it.questions }
    // 2C 遗留接线：store 侧在飞的提交集合传入卡片（防双击/跨重组保持「提交中…」禁用态）。
    val submittingApprovalIds by store.stateSlice { it.submittingApprovalIds }
    val submittingQuestionIds by store.stateSlice { it.submittingQuestionIds }
    // X2 补全：通知点击打开会话后的一次性聚焦信号（nonce 自增），待办就绪时把首张卡滚入视野。
    val focusNonce by store.stateSlice { it.pendingFocusNonce }
    val hasPending = approvals.isNotEmpty() || questions.isNotEmpty()
    val focusRequester = remember { BringIntoViewRequester() }
    var lastFocusedNonce by remember { mutableIntStateOf(0) }
    LaunchedEffect(focusNonce, hasPending) {
        if (hasPending && focusNonce > 0 && focusNonce != lastFocusedNonce) {
            lastFocusedNonce = focusNonce
            runCatching { focusRequester.bringIntoView() }
        }
    }
    if (!hasPending) return
    // N-R7-03：待办区不再参与 Column 的 weight 压缩（原先 weight(1f, fill=false) 与消息列表对半分剩余高度，
    // 双栏 711dp 高度下高风险审批卡的说明文字会被压到仅约 10px）。改为固定夹在 120–320dp 的可滚动视口：
    // 消息列表仍用 weight(1f) 吃掉剩余空间；卡片超出 320dp 时在 pending 区内滚动，不挤压卡片本身。
    Column(
        modifier = Modifier
            .heightIn(min = 120.dp, max = 320.dp)
            .fillMaxWidth()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 16.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        approvals.forEachIndexed { index, approval ->
            key(approval.approvalId) {
                ApprovalCard(
                    approval = approval,
                    onDecide = { approved -> actions.onApprove(approval, approved) },
                    // 首张卡挂 BringIntoViewRequester：通知点击定位时把它滚回可见区。
                    modifier = if (index == 0) Modifier.bringIntoViewRequester(focusRequester) else Modifier,
                    submittingFromStore = approval.approvalId in submittingApprovalIds,
                    onDecideWithReason = { approved, reason ->
                        actions.onApproveWithReason(approval, approved, reason)
                    },
                )
            }
        }
        questions.forEachIndexed { index, question ->
            key(question.questionId) {
                QuestionCard(
                    question = question,
                    onAnswer = { items, skipped -> actions.onAnswerQuestion(question, items, skipped) },
                    onSkip = { actions.onSkipQuestion(question) },
                    modifier = if (approvals.isEmpty() && index == 0) {
                        Modifier.bringIntoViewRequester(focusRequester)
                    } else {
                        Modifier
                    },
                    submittingFromStore = question.questionId in submittingQuestionIds,
                )
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun BotComposerSection(
    store: AppSessionStore,
    shellViewModel: ShellViewModel,
    actions: BotChatActions,
    onOpenConfig: () -> Unit,
    onOpenScope: () -> Unit,
    onPreviewPdf: (ByteArray) -> Unit,
) {
    val semantic = LocalFachuanColors.current
    val context = LocalContext.current
    val coroutineScope = rememberCoroutineScope()
    val dictation = rememberSpeechDictationController()
    val dictationAvailable = remember(dictation) { dictation.isAvailable() }

    val attachments by store.stateSlice { it.draft?.attachments.orEmpty() }
    val quote by store.stateSlice { it.draft?.quote }
    val streaming by store.stateSlice { it.streaming }
    val backends by store.stateSlice { it.backends }
    val selectedBackend by store.stateSlice { it.selectedBackend }
    val selectedModel by store.stateSlice { it.selectedModel }
    val selectedThinkingLevel by store.stateSlice { it.selectedThinkingLevel }
    val session by store.stateSlice { s -> s.sessions.firstOrNull { it.sessionId == s.currentSessionId } }
    val scopeOptions by store.stateSlice { it.scopeOptions }
    val sessionScope by store.stateSlice { it.scope }
    val mentions by store.stateSlice { it.draft?.mentions.orEmpty() }
    val folderEntries by store.stateSlice { it.folderEntries }
    val skills by store.stateSlice { it.skills }
    val inputState = shellViewModel.input
    var reselectTarget by remember { mutableStateOf<DraftAttachment?>(null) }
    var attachMenuOpen by remember { mutableStateOf(false) }
    // N-R4-02：拍照期间系统相机可能触发配置变化/页面重建，用 rememberSaveable 保存输出文件路径，
    // 避免返回回调里的 File 引用丢失导致首拍附件消失。
    var cameraFilePath by rememberSaveable { mutableStateOf<String?>(null) }

    // X3：进入 Bot 页（或切换归属）时预加载 @ 候选与 / 技能清单，失败静默（不阻塞对话）。
    LaunchedEffect(sessionScope.kind, sessionScope.refId) {
        store.loadScopeFolderEntries(sessionScope)
    }
    LaunchedEffect(Unit) {
        store.loadSkills()
    }

    val selectedBackendOption = backends.firstOrNull { it.kind == selectedBackend }
    val modelDisplay = selectedModel
        ?: selectedBackendOption?.defaultModel?.takeIf { it.isNotBlank() }
        ?: ""
    val backendDisplay = selectedBackendOption?.label?.takeIf { it.isNotBlank() }
        ?: selectedBackend
        ?: "默认模型"
    val selectedAgentKinds by store.stateSlice { it.selectedAgentKinds }
    // L2：运行中插话/追问（仅单栏 + 当前后端 capabilities.steer == true）与排队条。
    // 用 store 的 currentSessionId（权威值）而不是 `session?.sessionId`：首轮懒建会话/列表刷新滞后时
    // `sessions` 里可能还查不到该会话，但流式已经开始了。
    val currentSessionId by store.stateSlice { it.currentSessionId }
    val queuedSteers by store.stateSlice { it.queuedSteers }
    val isSteering by store.stateSlice { it.isSteering }
    val canSteerNow = SteerPolicy.canSteer(
        streaming = streaming,
        currentSessionId = currentSessionId,
        selectedAgentKinds = selectedAgentKinds,
        selectedBackend = selectedBackend,
        backends = backends,
    )
    val modelPillLabel = remember(modelDisplay, backendDisplay, selectedThinkingLevel, selectedAgentKinds) {
        buildString {
            if (selectedAgentKinds.size > 1) {
                append("合议 ").append(selectedAgentKinds.size).append(" 栏")
            } else {
                if (modelDisplay.isNotBlank()) append(modelDisplay) else append(backendDisplay)
            }
            if (selectedThinkingLevel.isNotBlank()) append(" · ").append(selectedThinkingLevel)
        }
    }

    // ── 附件全链路（X4）：多选文件 / 相册 / 拍照 / 粘贴图片 ─────────────
    val currentTotalBytes = remember(attachments) { AttachmentIntakePolicy.totalBytes(attachments) }

    val attachLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.OpenMultipleDocuments(),
    ) { uris ->
        val target = reselectTarget
        reselectTarget = null
        if (uris.isEmpty()) return@rememberLauncherForActivityResult
        coroutineScope.launch {
            val outcome = withContext(Dispatchers.IO) {
                AttachmentFlow.prepareBatch(
                    context = context,
                    uris = uris,
                    currentTotalBytes = currentTotalBytes,
                    reselectTargetId = target?.id,
                )
            }
            outcome.attachments.forEach { att ->
                // 重新选择：新附件挂上后移除旧的失效条目（不改模型，纯 UI 编排）
                if (target != null) actions.onRemoveAttachment(target.id)
                actions.onAttachFile(att)
            }
            outcome.notice?.let(actions.onAttachmentRejected)
        }
    }

    fun acceptImage(result: AttachmentFlow.ImageResult) {
        val att = result.attachment
        if (att != null) {
            actions.onAttachFile(att)
        } else {
            result.message?.let(actions.onAttachmentRejected)
        }
    }

    val galleryLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.PickVisualMedia(),
    ) { uri ->
        if (uri != null) {
            coroutineScope.launch {
                val result = withContext(Dispatchers.IO) {
                    AttachmentFlow.readImageAsAttachment(
                        context = context,
                        uri = uri,
                        prefix = "album",
                        stamp = System.currentTimeMillis(),
                        currentTotalBytes = currentTotalBytes,
                    )
                }
                acceptImage(result)
            }
        }
    }

    val cameraLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.TakePicture(),
    ) { success ->
        val file = cameraFilePath?.let { java.io.File(it) }
        cameraFilePath = null
        if (success && file != null) {
            coroutineScope.launch {
                val result = withContext(Dispatchers.IO) {
                    AttachmentFlow.readCameraOutput(file, currentTotalBytes)
                }
                acceptImage(result)
            }
        }
    }

    fun pasteClipboardImage() {
        val uri = AttachmentFlow.clipboardImageUri(context)
        if (uri == null) {
            actions.onAttachmentRejected("剪贴板里没有可粘贴的图片")
            return
        }
        coroutineScope.launch {
            val result = withContext(Dispatchers.IO) {
                AttachmentFlow.readImageAsAttachment(
                    context = context,
                    uri = uri,
                    prefix = "paste",
                    stamp = System.currentTimeMillis(),
                    currentTotalBytes = currentTotalBytes,
                )
            }
            acceptImage(result)
        }
    }

    val recordAudioPermissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission(),
    ) { granted ->
        if (granted) {
            startDictation(dictation, inputState)
        } else {
            dictation.setError("请在系统设置中允许法穿使用麦克风权限。")
        }
    }

    // 切换会话/草稿或离开页面时取消听写，避免迟到识别结果写回新输入框
    LaunchedEffect(session?.sessionId, inputState) {
        dictation.cancel()
    }

    // ── 底部一体化大圆角输入胶囊（紧贴手势条/键盘，零底部导航栏浪费） ──
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 12.dp, vertical = 8.dp),
        shape = RoundedCornerShape(24.dp),
        color = MaterialTheme.colorScheme.surfaceContainerLowest,
        border = BorderStroke(1.dp, semantic.border),
        tonalElevation = 0.dp,
        shadowElevation = 1.dp,
    ) {
        Column(
            modifier = Modifier.fillMaxWidth().padding(start = 14.dp, end = 10.dp, top = 10.dp, bottom = 8.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            // X3：输入框内当前 @ / 查询（仅折叠光标），在胶囊上方展示候选浮层（非模态）
            val mentionQuery by remember(inputState) {
                derivedStateOf {
                    val selection = inputState.selection
                    currentMentionQuery(inputState.text.toString(), selection.start, selection.end)
                }
            }
            val activeQuery = mentionQuery
            when (activeQuery?.kind) {
                MentionDetector.Kind.At -> {
                    val candidates = remember(activeQuery.text, sessionScope, folderEntries) {
                        MentionDetector.filterMentionCandidates(activeQuery.text, sessionScope, folderEntries)
                    }
                    MentionCandidateMenu(
                        candidates = candidates,
                        queryText = activeQuery.text,
                        onPick = { candidate ->
                            val replacement = MentionDetector.replaceToken(
                                inputState.text.toString(),
                                activeQuery,
                                MentionDetector.mentionInsertText(candidate),
                            )
                            inputState.setTextAndPlaceCursorAtEnd(replacement.text)
                            inputState.edit { selection = TextRange(replacement.cursor.coerceAtMost(length)) }
                            store.editDraft { draft ->
                                val next = draft.mentions.filterNot {
                                    it.kind == candidate.kind && it.label == candidate.label &&
                                        it.subpath == candidate.subpath
                                } + candidate
                                // N-R4-01：替换后的文本必须与 mentions 同一次写入草稿——只改 mentions 会让
                                // revision+1 但 draft.text 仍是旧 `@`，DraftSyncEffect → syncFromDraft 把输入框回退。
                                draft.copy(text = replacement.text, mentions = next)
                            }
                        },
                    )
                }

                MentionDetector.Kind.Slash -> {
                    val matches = remember(activeQuery.text, skills) {
                        MentionDetector.filterSkills(activeQuery.text, skills)
                    }
                    SkillCandidateMenu(
                        skills = matches,
                        queryText = activeQuery.text,
                        onPick = { skill ->
                            val replacement = MentionDetector.replaceToken(
                                inputState.text.toString(),
                                activeQuery,
                                MentionDetector.skillInsertText(skill),
                            )
                            inputState.setTextAndPlaceCursorAtEnd(replacement.text)
                            inputState.edit { selection = TextRange(replacement.cursor.coerceAtMost(length)) }
                            // 与 @ 选中同口径：把替换后的文本同步落草稿，避免其它 editDraft 用旧 text 覆盖输入框。
                            store.editDraft { draft -> draft.copy(text = replacement.text) }
                        },
                    )
                }

                null -> Unit
            }

            // X3：已选 @ 引用 chips（可移除，与草稿 mentions 同步；出站块由 OutgoingBuilder.base 统一追加）
            SelectedMentionChips(
                mentions = mentions,
                onRemove = { candidate ->
                    store.editDraft { draft ->
                        draft.copy(
                            mentions = draft.mentions.filterNot {
                                it.kind == candidate.kind && it.label == candidate.label &&
                                    it.subpath == candidate.subpath
                            },
                        )
                    }
                },
            )

            // 已选附件胶囊条（PDF 可直接点击预览；needsReselection 时提示并点击重新选择）
            if (attachments.isNotEmpty()) {
                Row(
                    modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    attachments.forEach { att ->
                        AttachmentChip(
                            attachment = att,
                            onPreview = { bytes -> onPreviewPdf(bytes) },
                            onRemove = { actions.onRemoveAttachment(att.id) },
                            onReselect = {
                                reselectTarget = att
                                attachLauncher.launch(ALLOWED_PICKER_MIMES)
                            },
                        )
                    }
                }
            }

            // 引用到输入框的选段条（N1）：展示已引用选段，可一键移除（出站仍走 OutgoingBuilder 既有引用块）
            quote?.takeIf { it.text.isNotBlank() }?.let { activeQuote ->
                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = MaterialTheme.colorScheme.surfaceContainer,
                    border = BorderStroke(1.dp, semantic.border),
                    modifier = Modifier.fillMaxWidth().testTag(UiTestTags.BOT_COMPOSER_QUOTE),
                ) {
                    Row(
                        modifier = Modifier.padding(start = 10.dp, end = 2.dp, top = 2.dp, bottom = 2.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(4.dp),
                    ) {
                        Text(
                            text = "引用：${activeQuote.text}",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            maxLines = 2,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.weight(1f),
                        )
                        IconButton(
                            onClick = { store.editDraft { it.copy(quote = null) } },
                            modifier = Modifier
                                .minimumInteractiveComponentSize()
                                .size(24.dp)
                                .testTag(UiTestTags.BOT_COMPOSER_QUOTE_REMOVE),
                        ) {
                            Icon(
                                imageVector = FachuanIcons.Close,
                                contentDescription = "移除引用选段",
                                modifier = Modifier.size(14.dp),
                                tint = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }
                }
            }

            // 无框多行输入框（占位符独立叶子，输入每个字只重组占位符本身）
            BasicTextField(
                state = inputState,
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 2.dp, vertical = 4.dp)
                    .testTag(UiTestTags.BOT_COMPOSER_INPUT),
                textStyle = MaterialTheme.typography.bodyLarge.copy(
                    color = MaterialTheme.colorScheme.onSurface,
                ),
                cursorBrush = SolidColor(MaterialTheme.colorScheme.primary),
                lineLimits = TextFieldLineLimits.MultiLine(minHeightInLines = 1, maxHeightInLines = 6),
                decorator = { innerTextField ->
                    Box {
                        ComposerPlaceholder(inputState = inputState)
                        innerTextField()
                    }
                },
            )

            // 听写进行中状态（对齐真机深测 F-14：明确「正在聆听」并有结束提示）
            if (dictation.isListening) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag(UiTestTags.BOT_COMPOSER_STATUS)
                        .semantics { liveRegion = LiveRegionMode.Polite },
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(12.dp),
                        strokeWidth = 1.5.dp,
                        color = MaterialTheme.colorScheme.error,
                    )
                    Text(
                        text = "正在聆听…再次点击麦克风结束",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }

            // 语音听写失败提示（权限/网络/无结果/识别服务不可用）
            dictation.errorMessage?.takeIf { it.isNotBlank() }?.let { message ->
                Text(
                    text = message,
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.error,
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag(UiTestTags.BOT_COMPOSER_STATUS)
                        .semantics { liveRegion = LiveRegionMode.Polite }
                        .clickable { dictation.clearError() }
                        .padding(horizontal = 2.dp, vertical = 2.dp),
                )
            }

            // L2：已排队但未生效的插话/追问条（可一键撤回，撤回需后端确认）。
            QueuedSteerBar(
                queued = queuedSteers,
                isSteering = isSteering,
                onRevoke = actions.onRevokeQueued,
            )

            // 底部工具行：附件 + 模型/引擎胶囊 + 归属 + 圆形发送/停止按钮
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                // 附件入口（X4）：点开菜单选「文件（多选）/ 相册 / 拍照 / 粘贴图片」
                Box {
                    IconButton(
                        onClick = { attachMenuOpen = true },
                        modifier = Modifier
                            .minimumInteractiveComponentSize()
                            .size(34.dp)
                            .testTag(UiTestTags.BOT_COMPOSER_ATTACH),
                    ) {
                        Icon(
                            imageVector = FachuanIcons.Attach,
                            contentDescription = "添加附件",
                            modifier = Modifier.size(19.dp),
                            tint = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    DropdownMenu(
                        expanded = attachMenuOpen,
                        onDismissRequest = { attachMenuOpen = false },
                        modifier = Modifier.testTag(UiTestTags.BOT_COMPOSER_ATTACH_MENU),
                    ) {
                        DropdownMenuItem(
                            text = { Text("选择文件（可多选）") },
                            onClick = {
                                attachMenuOpen = false
                                attachLauncher.launch(ALLOWED_PICKER_MIMES)
                            },
                            modifier = Modifier.testTag(UiTestTags.BOT_COMPOSER_ATTACH_MULTI),
                        )
                        DropdownMenuItem(
                            text = { Text("从相册选图片") },
                            onClick = {
                                attachMenuOpen = false
                                galleryLauncher.launch(
                                    PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly),
                                )
                            },
                            modifier = Modifier.testTag(UiTestTags.BOT_COMPOSER_ATTACH_GALLERY),
                        )
                        DropdownMenuItem(
                            text = { Text("拍照") },
                            onClick = {
                                attachMenuOpen = false
                                val file = AttachmentFlow.newCameraFile(context, System.currentTimeMillis())
                                cameraFilePath = file.absolutePath
                                cameraLauncher.launch(AttachmentFlow.newCameraTarget(context, file))
                            },
                            modifier = Modifier.testTag(UiTestTags.BOT_COMPOSER_ATTACH_CAMERA),
                        )
                        DropdownMenuItem(
                            text = { Text("粘贴图片") },
                            onClick = {
                                attachMenuOpen = false
                                pasteClipboardImage()
                            },
                            modifier = Modifier.testTag(UiTestTags.BOT_COMPOSER_ATTACH_PASTE),
                        )
                    }
                }

                // 模型 / 引擎 / 思考统一入口胶囊（对齐 macOS ComposerToolbar）
                ComposerPillButton(
                    label = modelPillLabel,
                    onClick = onOpenConfig,
                    modifier = Modifier.testTag(UiTestTags.BOT_MODEL_PILL),
                )

                // 归属选择（仅新建草稿且有可选项时）
                if (session == null && scopeOptions.isNotEmpty()) {
                    ComposerPillButton(
                        label = when {
                            sessionScope.isChat -> "通用"
                            sessionScope.title.isNotBlank() -> sessionScope.title
                            else -> "#${sessionScope.refId ?: 0}"
                        },
                        onClick = onOpenScope,
                        modifier = Modifier.testTag(UiTestTags.BOT_SCOPE_PILL),
                    )
                }

                Spacer(modifier = Modifier.weight(1f))

                // 语音听写（对齐 Apple ComposerToolbar：紧邻发送球左侧，系统无识别服务时隐藏）
                if (dictationAvailable && !streaming) {
                    val listening = dictation.isListening
                    IconButton(
                        onClick = {
                            if (listening) {
                                dictation.stop()
                            } else if (hasRecordAudioPermission(context)) {
                                startDictation(dictation, inputState)
                            } else {
                                recordAudioPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
                            }
                        },
                        modifier = Modifier
                            .minimumInteractiveComponentSize()
                            .size(34.dp)
                            .testTag(UiTestTags.BOT_COMPOSER_MIC),
                    ) {
                        Icon(
                            imageVector = SpeechUiIcons.Mic,
                            contentDescription = if (listening) "停止语音输入" else "语音输入",
                            modifier = Modifier.size(19.dp),
                            tint = if (listening) {
                                MaterialTheme.colorScheme.error
                            } else {
                                MaterialTheme.colorScheme.onSurfaceVariant
                            },
                        )
                    }
                }

                if (canSteerNow) {
                    // L2：流式中且当前单栏后端支持插话 → 发送球左侧出现「插话」「追问」两个小胶囊按钮
                    // （对齐 Apple ComposerToolbar actionCluster）；文本非空且未在飞才可点。
                    val canSubmitLive by remember(inputState, isSteering) {
                        derivedStateOf { inputState.text.isNotBlank() && !isSteering }
                    }
                    ComposerSteerButton(
                        label = "插话",
                        enabled = canSubmitLive,
                        primary = true,
                        testTag = UiTestTags.BOT_COMPOSER_STEER,
                        onClick = {
                            dictation.cancel()
                            actions.onSteer()
                        },
                    )
                    ComposerSteerButton(
                        label = "追问",
                        enabled = canSubmitLive,
                        primary = false,
                        testTag = UiTestTags.BOT_COMPOSER_FOLLOW_UP,
                        onClick = {
                            dictation.cancel()
                            actions.onFollowUp()
                        },
                    )
                }

                ComposerSendButton(
                    inputState = inputState,
                    streaming = streaming,
                    attachmentsUnresolved = attachments.any { it.needsReselection },
                    onSend = {
                        dictation.cancel()
                        actions.onSend()
                    },
                    onStop = actions.onStop,
                )
            }
        }
    }
}

/**
 * 排队插话/追问条（L2）：显示已排队条数与最新一条文本，右侧「撤回」调用
 * `DELETE /agent/sessions/{id}/queue`（后端确认后才清空 `queuedSteers`）。
 */
@Composable
private fun QueuedSteerBar(queued: List<String>, isSteering: Boolean, onRevoke: () -> Unit) {
    if (queued.isEmpty()) return
    Surface(
        shape = RoundedCornerShape(10.dp),
        color = MaterialTheme.colorScheme.surfaceContainer,
        border = BorderStroke(1.dp, LocalFachuanColors.current.border),
        modifier = Modifier.fillMaxWidth().testTag(UiTestTags.BOT_COMPOSER_QUEUED_BAR),
    ) {
        Row(
            modifier = Modifier.padding(start = 10.dp, end = 2.dp, top = 2.dp, bottom = 2.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Text(
                text = SteerPolicy.queuedBarLabel(queued),
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
            TextButton(
                onClick = onRevoke,
                enabled = !isSteering,
                modifier = Modifier.testTag(UiTestTags.BOT_COMPOSER_QUEUED_REVOKE),
            ) {
                Text("撤回", style = MaterialTheme.typography.labelSmall)
            }
        }
    }
}

/**
 * 插话 / 追问小胶囊按钮（L2，流式中才出现）：颜色语义对齐 Apple `ComposerToolbar.actionCluster`：
 * 「插话」主按钮（primary）「追问」次按钮（surfaceContainer + 描边）。
 */
@Composable
private fun ComposerSteerButton(
    label: String,
    enabled: Boolean,
    primary: Boolean,
    testTag: String,
    onClick: () -> Unit,
) {
    val semantic = LocalFachuanColors.current
    Surface(
        onClick = { if (enabled) onClick() },
        enabled = enabled,
        shape = RoundedCornerShape(14.dp),
        color = if (primary) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.surfaceContainer,
        contentColor = if (primary) {
            MaterialTheme.colorScheme.onPrimary
        } else {
            MaterialTheme.colorScheme.onSurface
        },
        border = if (primary) null else BorderStroke(1.dp, semantic.border),
        modifier = Modifier
            .minimumInteractiveComponentSize()
            .testTag(testTag),
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.labelMedium,
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
            color = if (enabled) {
                if (primary) MaterialTheme.colorScheme.onPrimary else MaterialTheme.colorScheme.onSurface
            } else {
                MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.5f)
            },
        )
    }
}

/** 输入框占位符：在叶子内用 `derivedStateOf` 读 `inputState.text`，输入每个字只重组这个 Text。 */
@Composable
private fun ComposerPlaceholder(inputState: TextFieldState) {
    val empty by remember(inputState) { derivedStateOf { inputState.text.isEmpty() } }
    if (empty) {
        Text(
            text = "输入问题，或附带合同/案卷材料…",
            style = MaterialTheme.typography.bodyLarge,
            // 占位符对比度：0.85 alpha（浅色白底约 5.9:1，满足 WCAG 4.5:1；0.75 时仅 4.04:1）
            color = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.85f),
        )
    }
}

/**
 * 发送 / 停止圆形按钮叶子：
 * `canSend` 用 `derivedStateOf` 只在布尔结果翻转时通知，输入每个字不会让整个 Bot 页重组；
 * 存在 `needsReselection` 的附件时禁发（由「需重新选择」提示与点击重选引导处理）。
 */
@Composable
private fun ComposerSendButton(
    inputState: TextFieldState,
    streaming: Boolean,
    attachmentsUnresolved: Boolean,
    onSend: () -> Unit,
    onStop: () -> Unit,
) {
    if (streaming) {
        Surface(
            onClick = onStop,
            shape = CircleShape,
            color = MaterialTheme.colorScheme.primary,
            contentColor = MaterialTheme.colorScheme.onPrimary,
            modifier = Modifier
                .minimumInteractiveComponentSize()
                .size(36.dp)
                .testTag(UiTestTags.BOT_COMPOSER_STOP),
        ) {
            Box(contentAlignment = Alignment.Center) {
                Icon(
                    imageVector = FachuanIcons.StopSquare,
                    contentDescription = "停止生成",
                    modifier = Modifier.size(16.dp),
                )
            }
        }
        return
    }
    val canSend by remember(inputState, attachmentsUnresolved) {
        derivedStateOf { inputState.text.isNotBlank() && !attachmentsUnresolved }
    }
    val sendDescription = when {
        attachmentsUnresolved -> "有附件需重新选择，无法发送"
        else -> "发送"
    }
    Surface(
        onClick = {
            if (canSend) onSend()
        },
        enabled = canSend,
        shape = CircleShape,
        color = if (canSend) {
            MaterialTheme.colorScheme.primary
        } else {
            MaterialTheme.colorScheme.surfaceContainerHighest
        },
        contentColor = if (canSend) {
            MaterialTheme.colorScheme.onPrimary
        } else {
            MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.5f)
        },
        modifier = Modifier
            .minimumInteractiveComponentSize()
            .size(36.dp)
            .testTag(UiTestTags.BOT_COMPOSER_SEND),
    ) {
        Box(contentAlignment = Alignment.Center) {
            Icon(
                imageVector = FachuanIcons.SendArrow,
                contentDescription = sendDescription,
                modifier = Modifier.size(18.dp),
            )
        }
    }
}

@Composable
private fun AttachmentChip(
    attachment: DraftAttachment,
    onPreview: (ByteArray) -> Unit,
    onRemove: () -> Unit,
    onReselect: () -> Unit,
) {
    val semantic = LocalFachuanColors.current
    val needsReselection = attachment.needsReselection
    val isPdf = attachment.filename.endsWith(".pdf", ignoreCase = true) && attachment.data != null
    val chipDescription = when {
        needsReselection -> "附件 ${attachment.filename} 需重新选择"
        isPdf -> "预览 PDF ${attachment.filename}"
        else -> "附件 ${attachment.filename}"
    }
    Surface(
        shape = RoundedCornerShape(10.dp),
        color = if (needsReselection) {
            MaterialTheme.colorScheme.errorContainer
        } else {
            MaterialTheme.colorScheme.surfaceContainer
        },
        border = BorderStroke(
            1.dp,
            if (needsReselection) MaterialTheme.colorScheme.error else semantic.border,
        ),
        modifier = Modifier.testTag(UiTestTags.BOT_ATTACHMENT_CHIP),
    ) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            modifier = Modifier
                .clickable(enabled = needsReselection || isPdf) {
                    if (needsReselection) {
                        onReselect()
                    } else {
                        attachment.data?.let(onPreview)
                    }
                }
                .semantics(mergeDescendants = true) {
                    contentDescription = chipDescription
                    if (needsReselection) role = Role.Button
                }
                .padding(start = 10.dp, end = 2.dp, top = 2.dp, bottom = 2.dp),
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Column(modifier = Modifier.widthIn(max = 170.dp)) {
                Text(
                    text = attachment.filename,
                    style = MaterialTheme.typography.labelSmall,
                    color = if (needsReselection) {
                        MaterialTheme.colorScheme.onErrorContainer
                    } else {
                        MaterialTheme.colorScheme.onSurface
                    },
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                if (needsReselection) {
                    Text(
                        text = "需重新选择",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.error,
                        modifier = Modifier.testTag(UiTestTags.BOT_ATTACHMENT_RESELECT),
                    )
                }
            }
            IconButton(
                onClick = onRemove,
                modifier = Modifier
                    .minimumInteractiveComponentSize()
                    .size(24.dp)
                    .testTag(UiTestTags.BOT_ATTACHMENT_REMOVE),
            ) {
                Icon(
                    imageVector = FachuanIcons.Close,
                    contentDescription = "移除附件",
                    modifier = Modifier.size(14.dp),
                    tint = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun BotConfigSheetContent(store: AppSessionStore, actions: BotChatActions, onClose: () -> Unit) {
    val backends by store.stateSlice { it.backends }
    val selectedBackend by store.stateSlice { it.selectedBackend }
    val selectedModel by store.stateSlice { it.selectedModel }
    val selectedThinkingLevel by store.stateSlice { it.selectedThinkingLevel }
    val selectedAgentKinds by store.stateSlice { it.selectedAgentKinds }
    val bots by store.stateSlice { it.bots }
    val selectedBotId by store.stateSlice { it.selectedBotId }
    val streaming by store.stateSlice { it.streaming }
    val selectedBackendOption = backends.firstOrNull { it.kind == selectedBackend }
    val thinkingLevels = selectedBackendOption?.thinkingLevels.orEmpty()
    val models = selectedBackendOption?.models.orEmpty()

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 20.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(
                text = "对话引擎与模型",
                style = MaterialTheme.typography.titleMedium.copy(fontWeight = FontWeight.SemiBold),
            )
            TextButton(
                onClick = {
                    actions.onRefreshPending()
                    onClose()
                },
                modifier = Modifier.testTag(UiTestTags.BOT_CONFIG_SYNC_PENDING),
            ) {
                Text("同步待办")
            }
        }

        if (bots.isNotEmpty()) {
            Text(
                text = "专业 Bot",
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                bots.forEach { bot ->
                    SelectablePill(
                        label = bot.name.ifBlank { bot.botId },
                        selected = (selectedBotId ?: "").trim() == bot.botId.trim(),
                        enabled = !streaming,
                        onClick = { store.selectBot(bot) },
                        modifier = Modifier.testTag(UiTestTags.botConfigBotPill(bot.botId)),
                    )
                }
            }
            if (streaming) {
                Text(
                    text = "本轮回答进行中，结束后可切换专业 Bot",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.testTag(UiTestTags.BOT_CONFIG_BOTS_BUSY),
                )
            }
            Text(
                text = "带范围的 Bot 会切到对应归属的新对话；已建会话不能改绑",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }

        if (backends.isNotEmpty()) {
            Text(
                text = "后端引擎",
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                backends.forEach { backend ->
                    SelectablePill(
                        label = backend.label.ifBlank { backend.kind },
                        selected = backend.kind == selectedBackend,
                        enabled = backend.available,
                        onClick = { actions.onBackendSelected(backend.kind) },
                        modifier = Modifier.testTag(UiTestTags.botBackendPill(backend.kind)),
                    )
                }
            }
        }

        if (models.isNotEmpty()) {
            Text(
                text = "模型",
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                SelectablePill(
                    label = "默认模型",
                    selected = selectedModel == null,
                    enabled = true,
                    onClick = { actions.onModelSelected(null) },
                    modifier = Modifier.testTag(UiTestTags.botModelPill("default")),
                )
                models.forEach { model ->
                    SelectablePill(
                        label = model,
                        selected = selectedModel == model,
                        enabled = true,
                        onClick = { actions.onModelSelected(model) },
                        modifier = Modifier.testTag(UiTestTags.botModelPill(model)),
                    )
                }
            }
        }

        // 多专家合议（L1）：同一问题并行问 ≤5 个后端（后端 agents[] 上限 5），首栏为主栏。
        if (backends.isNotEmpty()) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Text(
                    text = "多专家合议（最多 ${AgentCouncilPolicy.MAX_LANES} 栏）",
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                if (selectedAgentKinds.isNotEmpty()) {
                    TextButton(
                        onClick = { store.clearAgentKinds() },
                        modifier = Modifier.testTag(UiTestTags.BOT_COUNCIL_CLEAR),
                    ) {
                        Text("清除", style = MaterialTheme.typography.labelSmall)
                    }
                }
            }
            Text(
                text = "选多个后端时同一问题并行回答，首栏为主栏；不选则按上方单选引擎发送。",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
                modifier = Modifier.testTag(UiTestTags.BOT_COUNCIL_SECTION),
            ) {
                backends.forEach { backend ->
                    val kind = backend.kind
                    val active = kind in selectedAgentKinds
                    SelectablePill(
                        label = backend.label.ifBlank { kind },
                        selected = active,
                        enabled = backend.available || active,
                        onClick = { store.toggleAgentKind(kind) },
                        modifier = Modifier.testTag(UiTestTags.botCouncilPill(kind)),
                    )
                }
            }
        }

        if (thinkingLevels.isNotEmpty()) {
            Text(
                text = "思考强度",
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                thinkingLevels.forEach { level ->
                    SelectablePill(
                        label = level.ifBlank { "默认" },
                        selected = selectedThinkingLevel == level,
                        enabled = true,
                        onClick = { actions.onThinkingLevelSelected(level) },
                        modifier = Modifier.testTag(UiTestTags.botThinkingPill(level.ifBlank { "default" })),
                    )
                }
            }
        }
        Spacer(modifier = Modifier.height(20.dp))
    }
}

@Composable
private fun ChatEmptyState(onQuickPrompt: (String) -> Unit, modifier: Modifier = Modifier) {
    val semantic = LocalFachuanColors.current
    val suggestions = remember {
        listOf(
            "帮我审查一份合同的核心风险条款",
            "梳理本案事实时间线与争议焦点",
            "检索最新相关法条与类案裁判观点",
        )
    }
    Box(
        modifier = modifier.padding(horizontal = 24.dp),
        contentAlignment = Alignment.Center,
    ) {
        Column(
            modifier = Modifier.widthIn(max = 420.dp).fillMaxWidth(),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            FachuanBrandMedallion(size = 64.dp)
            Text(
                text = "有什么法律事务需要协助？",
                style = MaterialTheme.typography.titleMedium.copy(fontWeight = FontWeight.SemiBold),
                color = MaterialTheme.colorScheme.onBackground,
            )
            Text(
                text = "支持合同审查、案卷梳理、文书起草与类案检索",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Spacer(modifier = Modifier.height(4.dp))
            Column(
                modifier = Modifier.fillMaxWidth(),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                suggestions.forEach { prompt ->
                    Surface(
                        onClick = { onQuickPrompt(prompt) },
                        shape = RoundedCornerShape(12.dp),
                        color = MaterialTheme.colorScheme.surfaceContainerLowest,
                        border = BorderStroke(1.dp, semantic.border),
                        modifier = Modifier
                            .fillMaxWidth()
                            .semantics(mergeDescendants = true) { contentDescription = prompt },
                    ) {
                        Text(
                            text = prompt,
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurface,
                            modifier = Modifier.padding(horizontal = 14.dp, vertical = 12.dp),
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun ComposerPillButton(label: String, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val semantic = LocalFachuanColors.current
    Surface(
        onClick = onClick,
        modifier = modifier
            .minimumInteractiveComponentSize()
            .semantics(mergeDescendants = true) { contentDescription = label },
        shape = RoundedCornerShape(16.dp),
        color = MaterialTheme.colorScheme.surfaceContainer,
        border = BorderStroke(1.dp, semantic.border),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(3.dp),
        ) {
            Text(
                text = label,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.widthIn(max = 140.dp),
            )
            Icon(
                imageVector = FachuanIcons.ChevronDown,
                contentDescription = null,
                modifier = Modifier.size(12.dp),
                tint = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun SelectablePill(
    label: String,
    selected: Boolean,
    enabled: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val semantic = LocalFachuanColors.current
    Surface(
        shape = RoundedCornerShape(10.dp),
        color = if (selected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.surfaceContainer,
        contentColor = if (selected) {
            MaterialTheme.colorScheme.onPrimary
        } else {
            MaterialTheme.colorScheme.onSurface
        },
        border = if (selected) null else BorderStroke(1.dp, semantic.border),
        modifier = modifier
            .minimumInteractiveComponentSize()
            .selectable(
                selected = selected,
                enabled = enabled,
                role = Role.RadioButton,
                onClick = onClick,
            ),
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.labelMedium,
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
        )
    }
}

/** 导出/复制整段反馈条停留时长。 */
internal const val EXPORT_NOTICE_MS: Long = 2500L

/** 待写入系统文件选择器 URI 的导出载荷。 */
private data class PendingExport(val filename: String, val bytes: ByteArray)

/** 配置面板允许的 Sheet 状态（稳定常量集合，避免每次重组新建 Set 导致 SheetState 被重建/重播动画）。 */
@OptIn(ExperimentalMaterial3Api::class)
private val CONFIG_SHEET_ENABLED_VALUES: Set<SheetValue> = setOf(SheetValue.Hidden, SheetValue.Expanded)

private val ALLOWED_PICKER_MIMES = arrayOf(
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/msword",
    "image/*",
    "image/tiff",
    "text/plain",
)

private fun hasRecordAudioPermission(context: Context): Boolean = ContextCompat.checkSelfPermission(
    context,
    Manifest.permission.RECORD_AUDIO,
) == PackageManager.PERMISSION_GRANTED

private fun startDictation(dictation: SpeechDictationController, inputState: TextFieldState) {
    dictation.start(
        currentText = { inputState.text.toString() },
        onText = { text -> inputState.setTextAndPlaceCursorAtEnd(text) },
    )
}

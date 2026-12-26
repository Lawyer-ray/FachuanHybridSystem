package top.xlaw.fachuan.ui.bot

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.input.TextFieldLineLimits
import androidx.compose.foundation.text.input.TextFieldState
import androidx.compose.foundation.text.input.setTextAndPlaceCursorAtEnd
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.SheetValue
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import top.xlaw.fachuan.core.model.AgentSession
import top.xlaw.fachuan.core.model.AgentSpec
import top.xlaw.fachuan.core.model.BackendOption
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.ContextUsage
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.DraftAttachment
import top.xlaw.fachuan.core.model.OutgoingAttachment
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion
import top.xlaw.fachuan.core.model.QuestionAnswerItem
import top.xlaw.fachuan.core.model.ScopeOption
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.state.SessionTitle
import top.xlaw.fachuan.share.ShareIntake
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.pdf.PdfDocumentHandle
import top.xlaw.fachuan.ui.pdf.PdfPreviewDialog
import top.xlaw.fachuan.ui.theme.FachuanBrandMedallion
import top.xlaw.fachuan.ui.theme.FachuanIcons
import top.xlaw.fachuan.ui.theme.LocalFachuanColors
import java.util.UUID

/**
 * Bot 对话内容区（对齐 macOS `BotChatView` + `ComposerToolbar` + 现代安卓 AI 聊天交互）：
 * - 顶栏由 `ShellScreen` 统一承载（单行 `[ Bot | Web ]` 分段切换，零底部导航栏占用）；
 * - 模型/后端/思考强度选择收进底部输入胶囊工具行，单手拇指一指可达；
 * - 无消息时展示对齐 macOS `brandMedallion` 的官方松鼠徽章空态与快捷建议。
 */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
@Suppress("LongParameterList")
fun BotChatScreen(
    session: AgentSession?,
    sessionScope: SessionScope?,
    messages: List<CopilotMessage>,
    approvals: List<PendingApproval>,
    questions: List<PendingQuestion>,
    streaming: Boolean,
    errorMessage: String?,
    contextUsage: ContextUsage?,
    inputState: TextFieldState,
    selectedAgents: List<AgentSpec>,
    backends: List<BackendOption>,
    selectedBackend: String?,
    selectedModel: String?,
    selectedThinkingLevel: String,
    onSend: () -> Unit,
    onStop: () -> Unit,
    onApprove: (PendingApproval, Boolean) -> Unit,
    onAnswerQuestion: (PendingQuestion, List<QuestionAnswerItem>, Boolean) -> Unit,
    onSkipQuestion: (PendingQuestion) -> Unit,
    onBackendSelected: (String) -> Unit,
    onModelSelected: (String?) -> Unit,
    onThinkingLevelSelected: (String) -> Unit,
    isCompacting: Boolean = false,
    onCompact: (() -> Unit)? = null,
    modifier: Modifier = Modifier,
    attachments: List<DraftAttachment> = emptyList(),
    onAttachFile: (OutgoingAttachment) -> Unit = {},
    onRemoveAttachment: (String) -> Unit = {},
    onAttachmentRejected: (String) -> Unit = {},
    scopeOptions: List<ScopeOption> = emptyList(),
    onSelectScope: (SessionScope) -> Unit = {},
    onQuickPrompt: (String) -> Unit = {},
    loadingHistory: Boolean = false,
    hasMoreHistory: Boolean = false,
    loadingMoreHistory: Boolean = false,
    onLoadMoreHistory: () -> Unit = {},
    onRateMessage: (Int, String) -> Unit = { _, _ -> },
    onRefreshPending: () -> Unit = {},
    scopePickerRequestNonce: Int = 0,
) {
    val semantic = LocalFachuanColors.current
    val context = LocalContext.current
    val coroutineScope = rememberCoroutineScope()
    val dictation = rememberSpeechDictationController()
    val dictationAvailable = remember(dictation) { dictation.isAvailable() }

    var showConfigSheet by remember { mutableStateOf(false) }
    var showScopePicker by remember { mutableStateOf(false) }
    var previewPdf by remember { mutableStateOf<PdfDocumentHandle?>(null) }

    LaunchedEffect(scopePickerRequestNonce) {
        if (scopePickerRequestNonce > 0) showScopePicker = true
    }

    val selectedBackendOption = backends.firstOrNull { it.kind == selectedBackend }
    val modelDisplay = selectedModel
        ?: selectedBackendOption?.defaultModel?.takeIf { it.isNotBlank() }
        ?: ""
    val backendDisplay = selectedBackendOption?.label?.takeIf { it.isNotBlank() }
        ?: selectedBackend
        ?: "默认模型"
    val modelPillLabel = buildString {
        if (modelDisplay.isNotBlank()) {
            append(modelDisplay)
        } else {
            append(backendDisplay)
        }
        if (selectedThinkingLevel.isNotBlank()) {
            append(" · ").append(selectedThinkingLevel)
        }
    }
    val thinkingLevels = selectedBackendOption?.thinkingLevels.orEmpty()

    val pickDocumentLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.OpenDocument(),
    ) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        coroutineScope.launch {
            val validated = withContext(Dispatchers.IO) { ShareIntake.validateAttachment(context, uri) }
            if (validated != null) {
                onAttachFile(
                    OutgoingAttachment(
                        id = UUID.randomUUID().toString(),
                        filename = validated.filename,
                        mime = validated.mime,
                        data = validated.bytes,
                    ),
                )
            } else {
                onAttachmentRejected("文件格式不支持或超过 20MB 上限")
            }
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

    PdfPreviewDialog(handle = previewPdf, onClose = { previewPdf = null })

    Column(
        modifier = modifier
            .fillMaxSize()
            .navigationBarsPadding()
            .imePadding(),
    ) {
        // 仅在有会话标题 / 业务归属 / 上下文水位时显示超紧凑一行元信息条；
        // 会话标题默认就是首条用户消息前 30 字，和下方气泡完全重复，所以仅在用户重命名过
        // （与首条用户消息不相等且非自动截断）时展示。
        val firstUserMessage = messages.firstOrNull { it.role == ChatRole.User }?.content
        val sessionTitle = session?.title?.takeIf { SessionTitle.shouldShowHeader(it, firstUserMessage) }
        val hasScopeBanner = sessionScope != null && sessionScope.kind != SessionScope.Kind.Chat
        if (sessionTitle != null || hasScopeBanner || contextUsage != null || isCompacting) {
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
                if (contextUsage != null || isCompacting) {
                    ContextUsageBadge(
                        usage = contextUsage,
                        isCompacting = isCompacting,
                        onCompact = onCompact,
                    )
                }
            }
        }

        // 错误提示条
        errorMessage?.takeIf { it.isNotBlank() }?.let { message ->
            Surface(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp, vertical = 6.dp)
                    .testTag(UiTestTags.BOT_ERROR_BANNER),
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

        // 消息流或品牌空态：切会话拉历史期间显示加载态（对齐 Apple `isLoadingHistory`），
        // 不能直接画「新对话」空态，否则抽屉收起时主画布会闪一下松鼠页。
        if (messages.isEmpty() && loadingHistory) {
            Box(
                modifier = Modifier.weight(1f).fillMaxWidth(),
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
                onQuickPrompt = onQuickPrompt,
                modifier = Modifier.weight(1f).fillMaxWidth(),
            )
        } else {
            MessageList(
                messages = messages,
                modifier = Modifier.weight(1f).fillMaxWidth(),
                hasMoreHistory = hasMoreHistory,
                loadingMoreHistory = loadingMoreHistory,
                onLoadMoreHistory = onLoadMoreHistory,
                onRateMessage = onRateMessage,
            )
        }

        // 待审批 / 待回答卡片
        if (approvals.isNotEmpty() || questions.isNotEmpty()) {
            Column(
                modifier = Modifier
                    .weight(1f, fill = false)
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState())
                    .padding(horizontal = 16.dp, vertical = 8.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                approvals.forEach { approval ->
                    ApprovalCard(
                        approval = approval,
                        onDecide = { approved -> onApprove(approval, approved) },
                    )
                }
                questions.forEach { question ->
                    QuestionCard(
                        question = question,
                        onAnswer = { items, skipped -> onAnswerQuestion(question, items, skipped) },
                        onSkip = { onSkipQuestion(question) },
                    )
                }
            }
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
                // 已选附件胶囊条（PDF 可直接点击预览）
                if (attachments.isNotEmpty()) {
                    Row(
                        modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        attachments.forEach { att ->
                            val isPdf = att.filename.endsWith(".pdf", ignoreCase = true) && att.data != null
                            Surface(
                                shape = RoundedCornerShape(10.dp),
                                color = MaterialTheme.colorScheme.surfaceContainer,
                                border = BorderStroke(1.dp, semantic.border),
                            ) {
                                Row(
                                    verticalAlignment = Alignment.CenterVertically,
                                    modifier = Modifier
                                        .clickable(enabled = isPdf) {
                                            att.data?.let { bytes -> previewPdf = PdfDocumentHandle.Bytes(bytes) }
                                        }
                                        .padding(start = 10.dp, end = 4.dp, top = 4.dp, bottom = 4.dp),
                                    horizontalArrangement = Arrangement.spacedBy(4.dp),
                                ) {
                                    Text(
                                        text = att.filename,
                                        style = MaterialTheme.typography.labelSmall,
                                        color = MaterialTheme.colorScheme.onSurface,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                        modifier = Modifier.widthIn(max = 160.dp),
                                    )
                                    IconButton(
                                        onClick = { onRemoveAttachment(att.id) },
                                        modifier = Modifier.size(20.dp),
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
                    }
                }

                // 无框多行输入框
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
                            if (inputState.text.isEmpty()) {
                                Text(
                                    text = "输入问题，或附带合同/案卷材料…",
                                    style = MaterialTheme.typography.bodyLarge,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.75f),
                                )
                            }
                            innerTextField()
                        }
                    },
                )

                // 语音听写失败提示（权限/网络/识别服务不可用）
                dictation.errorMessage?.takeIf { it.isNotBlank() }?.let { message ->
                    Text(
                        text = message,
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.error,
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { dictation.clearError() }
                            .padding(horizontal = 2.dp, vertical = 2.dp),
                    )
                }

                // 底部工具行：附件 + 模型/引擎胶囊 + 归属 + 圆形发送/停止按钮
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    IconButton(
                        onClick = { pickDocumentLauncher.launch(ALLOWED_PICKER_MIMES) },
                        modifier = Modifier.size(34.dp).testTag(UiTestTags.BOT_COMPOSER_ATTACH),
                    ) {
                        Icon(
                            imageVector = FachuanIcons.Attach,
                            contentDescription = "添加附件",
                            modifier = Modifier.size(19.dp),
                            tint = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }

                    // 模型 / 引擎 / 思考统一入口胶囊（对齐 macOS ComposerToolbar）
                    ComposerPillButton(
                        label = modelPillLabel,
                        onClick = { showConfigSheet = true },
                        modifier = Modifier.testTag(UiTestTags.BOT_MODEL_PILL),
                    )

                    // 归属选择（仅新建草稿且有可选项时）
                    if (session == null && scopeOptions.isNotEmpty()) {
                        ComposerPillButton(
                            label = when {
                                sessionScope == null || sessionScope.isChat -> "通用"
                                sessionScope.title.isNotBlank() -> sessionScope.title
                                else -> "#${sessionScope.refId ?: 0}"
                            },
                            onClick = { showScopePicker = true },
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
                            modifier = Modifier.size(34.dp).testTag("bot.composer.mic"),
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

                    // 发送 / 停止圆形按钮
                    if (streaming) {
                        Surface(
                            onClick = onStop,
                            shape = CircleShape,
                            color = MaterialTheme.colorScheme.primary,
                            contentColor = MaterialTheme.colorScheme.onPrimary,
                            modifier = Modifier.size(36.dp).testTag(UiTestTags.BOT_COMPOSER_STOP),
                        ) {
                            Box(contentAlignment = Alignment.Center) {
                                Icon(
                                    imageVector = FachuanIcons.StopSquare,
                                    contentDescription = "停止生成",
                                    modifier = Modifier.size(16.dp),
                                )
                            }
                        }
                    } else {
                        val canSend = inputState.text.isNotBlank()
                        Surface(
                            onClick = {
                                if (canSend) {
                                    dictation.cancel()
                                    onSend()
                                }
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
                            modifier = Modifier.size(36.dp).testTag(UiTestTags.BOT_COMPOSER_SEND),
                        ) {
                            Box(contentAlignment = Alignment.Center) {
                                Icon(
                                    imageVector = FachuanIcons.SendArrow,
                                    contentDescription = "发送",
                                    modifier = Modifier.size(18.dp),
                                )
                            }
                        }
                    }
                }
            }
        }
    }

    // 底部模型/后端/思考强度配置面板
    if (showConfigSheet) {
        val sheetState = rememberBottomSheetState(initialValue = SheetValue.Hidden)
        ModalBottomSheet(
            onDismissRequest = { showConfigSheet = false },
            sheetState = sheetState,
            containerColor = MaterialTheme.colorScheme.surfaceContainerLowest,
        ) {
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
                            onRefreshPending()
                            showConfigSheet = false
                        },
                    ) {
                        Text("同步待办")
                    }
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
                                onClick = { onBackendSelected(backend.kind) },
                            )
                        }
                    }
                }

                val models = selectedBackendOption?.models.orEmpty()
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
                            onClick = { onModelSelected(null) },
                        )
                        models.forEach { model ->
                            SelectablePill(
                                label = model,
                                selected = selectedModel == model,
                                enabled = true,
                                onClick = { onModelSelected(model) },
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
                                onClick = { onThinkingLevelSelected(level) },
                            )
                        }
                    }
                }
                Spacer(modifier = Modifier.height(20.dp))
            }
        }
    }

    // 归属选择弹窗（全量项目 / 案件 + 搜索）
    if (showScopePicker) {
        ScopePickerSheet(
            scopeOptions = scopeOptions,
            selected = sessionScope ?: SessionScope.chat,
            onPick = { next ->
                showScopePicker = false
                onSelectScope(next)
            },
            onDismiss = { showScopePicker = false },
        )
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
                        modifier = Modifier.fillMaxWidth(),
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
        modifier = modifier,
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
private fun SelectablePill(label: String, selected: Boolean, enabled: Boolean, onClick: () -> Unit) {
    val semantic = LocalFachuanColors.current
    Surface(
        onClick = onClick,
        enabled = enabled,
        shape = RoundedCornerShape(10.dp),
        color = if (selected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.surfaceContainer,
        contentColor = if (selected) {
            MaterialTheme.colorScheme.onPrimary
        } else {
            MaterialTheme.colorScheme.onSurface
        },
        border = if (selected) null else BorderStroke(1.dp, semantic.border),
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.labelMedium,
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
        )
    }
}

private val ALLOWED_PICKER_MIMES = arrayOf(
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/msword",
    "image/*",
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

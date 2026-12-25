package top.xlaw.fachuan.ui.bot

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
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.input.TextFieldLineLimits
import androidx.compose.foundation.text.input.TextFieldState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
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
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import top.xlaw.fachuan.core.model.AgentSession
import top.xlaw.fachuan.core.model.AgentSpec
import top.xlaw.fachuan.core.model.BackendOption
import top.xlaw.fachuan.core.model.ContextUsage
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.DraftAttachment
import top.xlaw.fachuan.core.model.OutgoingAttachment
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion
import top.xlaw.fachuan.core.model.QuestionAnswerItem
import top.xlaw.fachuan.core.model.ScopeOption
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.share.ShareIntake
import top.xlaw.fachuan.ui.pdf.PdfDocumentHandle
import top.xlaw.fachuan.ui.pdf.PdfPreviewDialog
import top.xlaw.fachuan.ui.theme.FachuanBrandMark
import top.xlaw.fachuan.ui.theme.FachuanIcons
import top.xlaw.fachuan.ui.theme.LocalFachuanColors
import java.util.UUID

/**
 * Bot 对话页（对齐 macOS `BotChatView` 极简风格 + 主流安卓 Material 3 AI 聊天体验）：
 * - 单行紧凑顶部栏：左侧菜单图标（单栏模式）+ 居中标题/模型胶囊（点开底部配置面板）+ 右侧新建对话；
 * - 无消息时展示品牌空态与快捷建议；
 * - 底部一体化大圆角输入胶囊（无框多行输入、附件选择与 PDF 预览、业务归属/思考档位、圆形发送/停止按钮）。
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
    modifier: Modifier = Modifier,
    showMenuButton: Boolean = true,
    onOpenDrawer: () -> Unit = {},
    onNewChat: () -> Unit = {},
    attachments: List<DraftAttachment> = emptyList(),
    onAttachFile: (OutgoingAttachment) -> Unit = {},
    onRemoveAttachment: (String) -> Unit = {},
    onAttachmentRejected: (String) -> Unit = {},
    scopeOptions: List<ScopeOption> = emptyList(),
    onSelectScope: (SessionScope) -> Unit = {},
    onQuickPrompt: (String) -> Unit = {},
    hasMoreHistory: Boolean = false,
    loadingMoreHistory: Boolean = false,
    onLoadMoreHistory: () -> Unit = {},
    onRateMessage: (Int, String) -> Unit = { _, _ -> },
    onRefreshPending: () -> Unit = {},
) {
    val semantic = LocalFachuanColors.current
    val context = LocalContext.current
    val coroutineScope = rememberCoroutineScope()

    var showConfigSheet by remember { mutableStateOf(false) }
    var thinkingMenuExpanded by remember { mutableStateOf(false) }
    var scopeMenuExpanded by remember { mutableStateOf(false) }
    var previewPdf by remember { mutableStateOf<PdfDocumentHandle?>(null) }

    val selectedBackendOption = backends.firstOrNull { it.kind == selectedBackend }
    val title = session?.title?.takeIf { it.isNotBlank() } ?: "法穿 Copilot"
    val modelDisplay = selectedModel
        ?: selectedBackendOption?.defaultModel?.takeIf { it.isNotBlank() }
        ?: ""
    val backendDisplay = selectedBackendOption?.label?.takeIf { it.isNotBlank() }
        ?: selectedBackend
        ?: "默认后端"
    val subtitlePill = buildString {
        append(backendDisplay)
        if (modelDisplay.isNotBlank()) append(" · ").append(modelDisplay)
    }
    val usageLabel = contextUsageLabel(contextUsage)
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

    PdfPreviewDialog(handle = previewPdf, onClose = { previewPdf = null })

    Column(modifier = modifier.fillMaxSize().imePadding()) {
        // ── 单行紧凑顶部栏 ──
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .statusBarsPadding()
                .padding(horizontal = 8.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            if (showMenuButton) {
                IconButton(onClick = onOpenDrawer) {
                    Icon(
                        imageVector = FachuanIcons.Menu,
                        contentDescription = "打开会话列表",
                        modifier = Modifier.size(22.dp),
                        tint = MaterialTheme.colorScheme.onSurface,
                    )
                }
            }
            // 中间标题 + 模型选择胶囊
            Column(
                modifier = Modifier
                    .weight(1f)
                    .clickable { showConfigSheet = true }
                    .padding(horizontal = 8.dp, vertical = 4.dp),
                horizontalAlignment = if (showMenuButton) Alignment.CenterHorizontally else Alignment.Start,
            ) {
                Text(
                    text = title,
                    style = MaterialTheme.typography.titleMedium.copy(fontWeight = FontWeight.SemiBold),
                    color = MaterialTheme.colorScheme.onSurface,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(2.dp),
                ) {
                    Text(
                        text = subtitlePill,
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    Icon(
                        imageVector = FachuanIcons.ChevronDown,
                        contentDescription = "切换模型",
                        modifier = Modifier.size(14.dp),
                        tint = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            IconButton(onClick = onNewChat) {
                Icon(
                    imageVector = FachuanIcons.NewChat,
                    contentDescription = "新对话",
                    modifier = Modifier.size(20.dp),
                    tint = MaterialTheme.colorScheme.onSurface,
                )
            }
        }
        HorizontalDivider(color = semantic.border, thickness = 0.75.dp)

        // 业务归属 / 上下文水位精简状态条（仅非通用对话或有水位时显示）
        val hasScopeBanner = sessionScope != null && sessionScope.kind != SessionScope.Kind.Chat
        if (hasScopeBanner || usageLabel != null) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp, vertical = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                if (hasScopeBanner) {
                    val kindLabel = if (sessionScope.kind == SessionScope.Kind.Case) "案件" else "项目"
                    val nameText = sessionScope.title.ifBlank { "#${sessionScope.refId ?: 0}" }
                    Text(
                        text = "$kindLabel · $nameText",
                        style = MaterialTheme.typography.labelSmall,
                        color = semantic.brandAccent,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f),
                    )
                } else {
                    Spacer(modifier = Modifier.weight(1f))
                }
                if (usageLabel != null) {
                    Text(
                        text = usageLabel,
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        }

        // 错误提示条
        errorMessage?.takeIf { it.isNotBlank() }?.let { message ->
            Surface(
                modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp),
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

        // 消息流或品牌空态
        if (messages.isEmpty()) {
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

        // ── 底部一体化大圆角输入胶囊 ──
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
                        .padding(horizontal = 2.dp, vertical = 4.dp),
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

                // 底部工具行：左侧附件 / 归属 / 思考档位，右侧圆形发送/停止按钮
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    IconButton(
                        onClick = { pickDocumentLauncher.launch(ALLOWED_PICKER_MIMES) },
                        modifier = Modifier.size(36.dp),
                    ) {
                        Icon(
                            imageVector = FachuanIcons.Attach,
                            contentDescription = "添加附件",
                            modifier = Modifier.size(20.dp),
                            tint = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }

                    // 归属选择（仅新建草稿或有可选项时）
                    if (session == null && scopeOptions.isNotEmpty()) {
                        Box {
                            ComposerPillButton(
                                label = when {
                                    sessionScope == null || sessionScope.isChat -> "通用"
                                    sessionScope.title.isNotBlank() -> sessionScope.title
                                    else -> "#${sessionScope.refId ?: 0}"
                                },
                                onClick = { scopeMenuExpanded = true },
                            )
                            DropdownMenu(
                                expanded = scopeMenuExpanded,
                                onDismissRequest = { scopeMenuExpanded = false },
                            ) {
                                DropdownMenuItem(
                                    text = { Text("通用对话") },
                                    onClick = {
                                        scopeMenuExpanded = false
                                        onSelectScope(SessionScope.chat)
                                    },
                                )
                                scopeOptions.take(30).forEach { opt ->
                                    val refId = opt.id.substringAfter(':').toIntOrNull()
                                    if (refId != null) {
                                        val kind = if (opt.kind == "case") {
                                            SessionScope.Kind.Case
                                        } else {
                                            SessionScope.Kind.Contract
                                        }
                                        val prefix = if (kind == SessionScope.Kind.Case) "案件" else "项目"
                                        DropdownMenuItem(
                                            text = { Text("$prefix · ${opt.name}") },
                                            onClick = {
                                                scopeMenuExpanded = false
                                                onSelectScope(SessionScope(kind, refId, opt.name))
                                            },
                                        )
                                    }
                                }
                            }
                        }
                    }

                    // 思考档位紧凑切换
                    if (thinkingLevels.isNotEmpty()) {
                        Box {
                            ComposerPillButton(
                                label = "思考 ${selectedThinkingLevel.ifBlank { "默认" }}",
                                onClick = { thinkingMenuExpanded = true },
                            )
                            DropdownMenu(
                                expanded = thinkingMenuExpanded,
                                onDismissRequest = { thinkingMenuExpanded = false },
                            ) {
                                thinkingLevels.forEach { level ->
                                    DropdownMenuItem(
                                        text = { Text(level.ifBlank { "默认" }) },
                                        onClick = {
                                            thinkingMenuExpanded = false
                                            onThinkingLevelSelected(level)
                                        },
                                    )
                                }
                            }
                        }
                    }

                    Spacer(modifier = Modifier.weight(1f))

                    // 发送 / 停止圆形按钮
                    if (streaming) {
                        Surface(
                            onClick = onStop,
                            shape = CircleShape,
                            color = MaterialTheme.colorScheme.primary,
                            contentColor = MaterialTheme.colorScheme.onPrimary,
                            modifier = Modifier.size(36.dp),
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
                            onClick = { if (canSend) onSend() },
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
                            modifier = Modifier.size(36.dp),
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

    // 顶部点击后弹出的模型/后端配置面板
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
            FachuanBrandMark(size = 48.dp)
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
private fun ComposerPillButton(label: String, onClick: () -> Unit) {
    val semantic = LocalFachuanColors.current
    Surface(
        onClick = onClick,
        shape = RoundedCornerShape(16.dp),
        color = MaterialTheme.colorScheme.surfaceContainer,
        border = BorderStroke(1.dp, semantic.border),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(2.dp),
        ) {
            Text(
                text = label,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.widthIn(max = 110.dp),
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

private fun contextUsageLabel(usage: ContextUsage?): String? {
    usage ?: return null
    usage.percent?.let { return "上下文 $it%" }
    val used = usage.used ?: return null
    val total = usage.total ?: return null
    if (total <= 0) return null
    return "上下文 $used/$total"
}

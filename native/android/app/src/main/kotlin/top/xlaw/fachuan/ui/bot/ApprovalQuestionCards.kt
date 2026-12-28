package top.xlaw.fachuan.ui.bot

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.input.TextFieldState
import androidx.compose.foundation.text.input.rememberTextFieldState
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.semantics.testTagsAsResourceId
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion
import top.xlaw.fachuan.core.model.QuestionAnswerItem
import top.xlaw.fachuan.core.model.QuestionSpec
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.theme.LocalFachuanColors
import java.time.Instant
import java.time.OffsetDateTime
import kotlin.math.ceil
import kotlin.math.max

/**
 * 组装提问答案（纯函数，对齐 REVIEW §8 Phase 1 提问卡片、lanes/backend-contract.md §2.2 的
 * `question answer` 载荷与 Apple `QuestionSheet.swift` 的 `buildAnswers`）：
 * 按选项原始顺序过滤已选标签；`allowFreeform` / `allowComment` 关闭时丢弃对应文本；
 * 未作答的题不回传（后端会把空答案标成 answered 而非 unanswered）。
 */
fun buildAnswerItems(
    questions: List<QuestionSpec>,
    selections: Map<String, Set<String>>,
    freeText: Map<String, String>,
    comments: Map<String, String>,
): List<QuestionAnswerItem> = questions.mapNotNull { spec ->
    val selectedLabels = spec.options
        .map { it.label }
        .filter { label -> selections[spec.id]?.contains(label) == true }
    val text = if (spec.allowFreeform) freeText[spec.id].orEmpty().trim() else ""
    val comment = if (spec.allowComment) comments[spec.id].orEmpty().trim() else ""
    if (selectedLabels.isEmpty() && text.isEmpty()) {
        null
    } else {
        QuestionAnswerItem(
            id = spec.id,
            selections = selectedLabels,
            text = text,
            comment = comment,
        )
    }
}

/** 待回答倒计时文案（纯函数）：`timeoutSeconds` 为 null/非正时返回 null；否则「剩余 mm:ss」或「即将超时」。 */
fun questionCountdownText(remainingSeconds: Int?): String? {
    if (remainingSeconds == null) return null
    if (remainingSeconds <= 0) return "即将超时"
    val minutes = remainingSeconds / 60
    val seconds = remainingSeconds % 60
    return if (minutes > 0) {
        "剩余 $minutes:${seconds.toString().padStart(2, '0')}"
    } else {
        "剩余 $seconds 秒"
    }
}

/** 根据 `timeoutSeconds` 与已流逝毫秒数计算剩余整秒（向上取整，至少 0）。 */
fun questionRemainingSeconds(timeoutSeconds: Double?, elapsedMillis: Long): Int? {
    if (timeoutSeconds == null || timeoutSeconds <= 0.0) return null
    val remainingMs = (timeoutSeconds * 1000.0).toLong() - elapsedMillis.coerceAtLeast(0L)
    if (remainingMs <= 0L) return 0
    return ceil(remainingMs / 1000.0).toInt()
}

private const val APPROVAL_ARGS_COLLAPSED_LINES = 3
private const val APPROVAL_ARGS_EXPANDED_MAX_LINES = 12
private const val APPROVAL_ARG_VALUE_MAX_CHARS = 160

/**
 * 工具名 → 律师可读的中文动作摘要（纯函数，真机深测 N6 / 审计 D-32）。
 *
 * 先剥掉 MCP 前缀（`mcp__fachuan__rewrite_folder_file` → `rewrite_folder_file`），
 * 命中精确表优先，再按前缀（`delete_`/`send_`/`submit_`…）兜底；都不命中时保留原始短名，
 * 绝不让用户只看到一串 JSON 式工具名却不知道为什么被拦。
 */
fun approvalActionSummary(toolName: String): String {
    val short = toolName.trim().substringAfterLast("__").lowercase()
    if (short.isEmpty()) return "工具调用"
    EXACT_TOOL_SUMMARIES[short]?.let { return it }
    for ((prefix, label) in PREFIX_TOOL_SUMMARIES) {
        if (short.startsWith(prefix)) return label
    }
    return "调用工具 $short"
}

private val EXACT_TOOL_SUMMARIES: Map<String, String> = mapOf(
    "rewrite_folder_file" to "修改卷宗文件",
    "write_case_folder_file" to "写入卷宗文件",
    "create_folder_file" to "新建卷宗文件",
    "apply_document_revisions" to "应用文书修订",
    "add_document_comments" to "添加文书批注",
    "review_folder_file" to "审查卷宗文件",
    "draft_document" to "起草文书",
    "delete_case" to "删除案件",
    "confirm_archive" to "确认归档",
    "execute_court_filing" to "向法院递交立案",
    "trigger_oa_filing" to "提交 OA 立案",
    "trigger_case_import" to "导入案件材料",
    "trigger_client_import" to "导入客户资料",
    "archive_pdf_split_to_case_folder" to "扫描件拆分归档",
    "save_user_skill" to "保存个人技能（会影响后续每轮对话）",
    "remember" to "写入长期记忆",
    "restore_memory" to "恢复长期记忆",
    "file_lawsuit" to "提交起诉材料",
    "send_document" to "外发文书",
    "submit_court_document" to "提交法院文书",
    "batch_create_cases" to "批量新建案件",
    "batch_create_clients" to "批量新建客户",
)

private val PREFIX_TOOL_SUMMARIES: List<Pair<String, String>> = listOf(
    "delete_" to "删除数据",
    "remove_" to "移除数据",
    "destroy_" to "销毁数据",
    "forget_" to "删除记忆",
    "send_" to "对外发送内容",
    "submit_" to "提交内容",
    "upload_" to "上传文件",
    "file_" to "提交/归档文件",
    "confirm_" to "确认流程",
    "approve_" to "批准流程",
    "execute_" to "执行外部操作",
    "trigger_" to "触发流程",
    "batch_" to "批量操作",
    "clear_all" to "清空全部数据",
    "reset_and_" to "重置数据",
    "clear_" to "清空数据",
    "reset_" to "重置数据",
    "rewrite_" to "改写文件",
    "move_" to "移动文件",
    "rename_" to "重命名",
    "generate_" to "生成内容",
    "draft_" to "起草内容",
    "export_" to "导出数据",
    "create_" to "新建数据",
    "update_" to "更新数据",
    "save_" to "保存设置",
)

/**
 * 审批已等待时长文案（纯函数）：`createdAt` 是后端 ISO-8601（`+08:00` 偏移或 `Z`）。
 * 解析失败/空则返回 null（卡片不显示等待行）；时钟回拨（负数）也返回 null。
 */
fun approvalWaitingText(createdAt: String?, nowMs: Long): String? {
    val createdMs = parseIsoEpochMillis(createdAt) ?: return null
    val elapsedMs = nowMs - createdMs
    if (elapsedMs < 0L) return null
    val minutes = elapsedMs / 60_000L
    if (minutes < 1L) return "刚刚创建"
    if (minutes < 60L) return "已等待 $minutes 分钟"
    val hours = minutes / 60L
    if (hours < 24L) return "已等待 $hours 小时"
    return "已等待 ${hours / 24L} 天"
}

private fun parseIsoEpochMillis(raw: String?): Long? {
    val text = raw?.trim().orEmpty()
    if (text.isEmpty()) return null
    return runCatching { Instant.parse(text).toEpochMilli() }.getOrNull()
        ?: runCatching { OffsetDateTime.parse(text).toInstant().toEpochMilli() }.getOrNull()
}

/**
 * 把 `toolArgs` 格式化为律师可读的多行「键: 值」列表（纯函数）：
 * 去掉 JSON 引号噪音；字符串值用引号包裹、过长截断（默认 160 字符）并追加 `…`；嵌套对象/数组紧凑显示。
 */
fun formatApprovalArgs(toolArgs: JsonObject, maxValueChars: Int = APPROVAL_ARG_VALUE_MAX_CHARS): List<String> {
    if (toolArgs.isEmpty()) return emptyList()
    return toolArgs.entries.map { (key, value) ->
        val rendered = when (value) {
            is JsonPrimitive -> {
                if (value.isString) {
                    val text = value.content
                    if (maxValueChars > 0 && text.length > maxValueChars) {
                        "\"${text.take(maxValueChars)}…\""
                    } else {
                        "\"$text\""
                    }
                } else {
                    value.content
                }
            }

            else -> value.toString()
        }
        "$key: $rendered"
    }
}

/** 拒绝审批时的常用理由（纯函数，作为输入框快捷回显；用户仍可自定义理由）。 */
val APPROVAL_REJECT_REASONS: List<String> = listOf(
    "操作有风险，暂不执行",
    "参数或对象不正确",
    "现在不需要",
)

/** 审批同意/拒绝后的动作文案（纯函数，用于按钮与二次确认对话）。 */
fun approvalDecisionVerb(approved: Boolean): String = if (approved) "同意" else "拒绝"

/**
 * 审批提交键（纯函数）：`(approvalId, approved)` → 稳定字符串，供本地防抖/提交去重逻辑单测引用。
 */
fun approvalDecisionKey(approvalId: String, approved: Boolean): String = "$approvalId:$approved"

/** 提问提交按钮文案（纯函数，D-32：零答案时明确是「跳过」而不是“空提交”）。 */
fun questionSubmitLabel(itemCount: Int): String = if (itemCount > 0) "提交（$itemCount 题）" else "跳过（未作答）"

/** 审批/提问提交态合并（纯函数）：本地点击防抖 与 store 的 in-flight 集合任一为真即禁用按钮。 */
fun isSubmissionLocked(localSubmitting: Boolean, storeSubmitting: Boolean): Boolean = localSubmitting || storeSubmitting

/**
 * 工具审批卡片（对齐 REVIEW §8 Phase 1 审批卡片、lanes/backend-contract.md §2.2 与 §14-9，
 * 交互同 Apple `ApprovalSheet.swift`）：展示 toolName、riskLevel、toolArgs 与同意/拒绝按钮；
 * `needsSecondConfirmation` 时同意必须经 [AlertDialog] 二次确认；`waiterDead` 时禁用操作。
 *
 * - `toolArgs` 折叠展示（最多 3 行 + 「展开/收起」），避免大参数（整份文档/长 JSON）撑爆卡片；
 * - 提交中（点击同意/拒绝后本地置忙，且合并 store 的 `submittingApprovalIds`）禁用按钮并显示「提交中…」，防止快速双击重复提交；
 * - 中文动作摘要（[approvalActionSummary]）+ 已等待时长（[approvalWaitingText]）+ 拒绝理由输入
 *   （仅当调用方提供 `onDecideWithReason` 时可用，旧调用签名 `onDecide: (Boolean) -> Unit` 保持兼容）。
 */
@OptIn(ExperimentalComposeUiApi::class)
@Composable
fun ApprovalCard(
    approval: PendingApproval,
    onDecide: (Boolean) -> Unit,
    modifier: Modifier = Modifier,
    submittingFromStore: Boolean = false,
    onDecideWithReason: ((Boolean, String) -> Unit)? = null,
) {
    var showSecondConfirmation by remember(approval.approvalId) { mutableStateOf(false) }
    var submittingLocal by remember(approval.approvalId) { mutableStateOf(false) }
    var argsExpanded by remember(approval.approvalId) { mutableStateOf(false) }
    var showRejectReason by remember(approval.approvalId) { mutableStateOf(false) }
    val riskRaw = approval.riskLevel?.trim()?.lowercase().orEmpty()
    val riskLabel = when (riskRaw) {
        "critical" -> "极高风险"
        "high" -> "高风险"
        "medium" -> "中风险"
        "low" -> "低风险"
        "" -> "未知风险"
        else -> riskRaw.uppercase()
    }
    val riskColor = when (riskRaw) {
        "critical", "high" -> MaterialTheme.colorScheme.error
        "medium" -> MaterialTheme.colorScheme.tertiary
        "low" -> MaterialTheme.colorScheme.primary
        else -> MaterialTheme.colorScheme.onSurfaceVariant
    }
    val submitting = isSubmissionLocked(submittingLocal, submittingFromStore)
    val blocked = approval.waiterDead || submitting
    val semantic = LocalFachuanColors.current
    val toolArgsLines = remember(approval.approvalId, approval.toolArgs) { formatApprovalArgs(approval.toolArgs) }
    val toolArgsText = remember(toolArgsLines) { toolArgsLines.joinToString("\n") }
    val hasArgs = toolArgsLines.isNotEmpty()
    val actionSummary = remember(approval.toolName) { approvalActionSummary(approval.toolName) }
    val waitingText = remember(approval.approvalId, approval.createdAt) {
        approvalWaitingText(approval.createdAt, System.currentTimeMillis())
    }
    val reasonState = rememberTextFieldState()

    fun decide(approved: Boolean) {
        if (submitting) return
        submittingLocal = true
        val reason = if (approved) "" else reasonState.text.toString().trim()
        if (onDecideWithReason != null) {
            onDecideWithReason(approved, reason)
        } else {
            onDecide(approved)
        }
    }
    // 本地防抖提交态：若请求失败卡片未被移除，10s 后自动解锁以免永久禁用
    LaunchedEffect(submittingLocal) {
        if (submittingLocal) {
            delay(10_000)
            submittingLocal = false
        }
    }

    Card(
        modifier = modifier.fillMaxWidth().testTag(UiTestTags.approvalCard(approval.approvalId)),
        shape = RoundedCornerShape(14.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLowest),
        border = BorderStroke(1.dp, semantic.border),
    ) {
        Column(
            modifier = Modifier.fillMaxWidth().padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Text(
                    text = actionSummary,
                    style = MaterialTheme.typography.titleSmall,
                    modifier = Modifier.weight(1f),
                )
                Text(
                    text = riskLabel,
                    style = MaterialTheme.typography.labelMedium,
                    color = riskColor,
                )
            }
            Text(
                text = buildString {
                    append(approval.toolName.ifBlank { "工具调用" })
                    if (waitingText != null) append(" · ").append(waitingText)
                },
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            if (approval.message.isNotBlank()) {
                Text(
                    text = approval.message,
                    style = MaterialTheme.typography.bodyMedium,
                )
            }
            if (approval.waiterDead) {
                Text(
                    text = "等待进程已失效，该审批可能已超时；请重新同步确认。",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error,
                )
            }
            if (hasArgs) {
                Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    Text(
                        text = "参数",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Text(
                        text = toolArgsText,
                        style = MaterialTheme.typography.bodySmall,
                        fontFamily = FontFamily.Monospace,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = if (argsExpanded) {
                            APPROVAL_ARGS_EXPANDED_MAX_LINES
                        } else {
                            APPROVAL_ARGS_COLLAPSED_LINES
                        },
                        overflow = TextOverflow.Ellipsis,
                    )
                    val argsToggleLabel = if (argsExpanded) "收起参数" else "展开参数"
                    TextButton(
                        onClick = { argsExpanded = !argsExpanded },
                        modifier = Modifier
                            .testTag(UiTestTags.APPROVAL_TOOL_ARGS_TOGGLE)
                            .semantics {
                                contentDescription = argsToggleLabel
                                stateDescription = if (argsExpanded) "已展开" else "已收起"
                            },
                    ) {
                        Text(
                            text = argsToggleLabel,
                            style = MaterialTheme.typography.labelSmall,
                        )
                    }
                }
            }
            if (submitting) {
                Text(
                    text = "提交中…",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            if (onDecideWithReason != null && showRejectReason && !blocked) {
                Text(
                    text = "拒绝理由（可选，会回传给模型）",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                OutlinedTextField(
                    state = reasonState,
                    modifier = Modifier.fillMaxWidth(),
                    label = { Text("拒绝理由") },
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
                )
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    APPROVAL_REJECT_REASONS.forEach { preset ->
                        TextButton(
                            onClick = { reasonState.edit { replace(0, length, preset) } },
                            modifier = Modifier.semantics {
                                contentDescription = "快捷拒绝理由：$preset"
                            },
                        ) {
                            Text(preset, style = MaterialTheme.typography.labelSmall)
                        }
                    }
                }
            }
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End),
            ) {
                val rejectLabel = if (onDecideWithReason != null &&
                    !showRejectReason
                ) {
                    "拒绝…"
                } else {
                    approvalDecisionVerb(false)
                }
                OutlinedButton(
                    onClick = {
                        if (onDecideWithReason != null && !showRejectReason) {
                            reasonState.edit { replace(0, length, "") }
                            showRejectReason = true
                        } else {
                            decide(false)
                        }
                    },
                    enabled = !blocked,
                    modifier = Modifier
                        .testTag(UiTestTags.APPROVAL_REJECT)
                        .semantics { contentDescription = rejectLabel },
                ) {
                    Text(rejectLabel)
                }
                val approveLabel = approvalDecisionVerb(true)
                Button(
                    onClick = {
                        if (approval.needsSecondConfirmation) {
                            showSecondConfirmation = true
                        } else {
                            decide(true)
                        }
                    },
                    enabled = !blocked,
                    modifier = Modifier
                        .testTag(UiTestTags.APPROVAL_APPROVE)
                        .semantics { contentDescription = approveLabel },
                ) {
                    Text(approveLabel)
                }
            }
        }
    }
    if (showSecondConfirmation) {
        AlertDialog(
            onDismissRequest = { showSecondConfirmation = false },
            modifier = Modifier.semantics { testTagsAsResourceId = true },
            title = { Text("二次确认") },
            text = { Text("即将执行「$actionSummary」（${approval.toolName.ifBlank { "工具调用" }}），请确认是否同意。") },
            confirmButton = {
                TextButton(
                    onClick = {
                        showSecondConfirmation = false
                        decide(true)
                    },
                    enabled = !submitting,
                    modifier = Modifier
                        .testTag(UiTestTags.APPROVAL_CONFIRM_SECOND)
                        .semantics { contentDescription = "二次确认：确认同意" },
                ) {
                    Text("确认同意")
                }
            },
            dismissButton = {
                TextButton(onClick = { showSecondConfirmation = false }) {
                    Text("取消")
                }
            },
        )
    }
}

/**
 * 提问卡片（对齐 REVIEW §8 Phase 1 提问卡片、lanes/backend-contract.md §2.2 与 Apple
 * `QuestionSheet.swift`）：按 [QuestionSpec] 渲染单选/多选（RadioButton/Checkbox）、自由文本与备注
 * （`OutlinedTextField(state = rememberTextFieldState())`，TextFieldState 由 remember 持有）；
 * 提交用 [buildAnswerItems] 组装，零答案按 skipped 提交。
 */
@Composable
fun QuestionCard(
    question: PendingQuestion,
    onAnswer: (List<QuestionAnswerItem>, Boolean) -> Unit,
    onSkip: () -> Unit,
    modifier: Modifier = Modifier,
    submittingFromStore: Boolean = false,
) {
    key(question.questionId) {
        QuestionCardContent(
            question = question,
            onAnswer = onAnswer,
            onSkip = onSkip,
            modifier = modifier,
            submittingFromStore = submittingFromStore,
        )
    }
}

@Composable
private fun QuestionCardContent(
    question: PendingQuestion,
    onAnswer: (List<QuestionAnswerItem>, Boolean) -> Unit,
    onSkip: () -> Unit,
    modifier: Modifier,
    submittingFromStore: Boolean,
) {
    var selections by remember { mutableStateOf<Map<String, Set<String>>>(emptyMap()) }
    var submittingLocal by remember { mutableStateOf(false) }
    val submitting = isSubmissionLocked(submittingLocal, submittingFromStore)
    // 先在组合外（remember 块内）按 spec.id 预建 TextFieldState，避免在 associate 内联循环里调 remember 导致位置记忆错位
    val freeTextStates: Map<String, TextFieldState> = remember(question.questionId, question.questions) {
        question.questions.filter { it.allowFreeform }.associate { spec -> spec.id to TextFieldState() }
    }
    val commentStates: Map<String, TextFieldState> = remember(question.questionId, question.questions) {
        question.questions.filter { it.allowComment }.associate { spec -> spec.id to TextFieldState() }
    }
    val semantic = LocalFachuanColors.current
    val remainingSeconds = rememberTimeoutCountdown(question.timeoutSeconds)
    val countdownText = questionCountdownText(remainingSeconds)

    fun submit(answers: List<QuestionAnswerItem>, skipped: Boolean) {
        if (submitting) return
        submittingLocal = true
        onAnswer(answers, skipped)
    }
    // 本地防抖提交态：失败未移除卡片时 10s 自动解锁
    LaunchedEffect(submittingLocal) {
        if (submittingLocal) {
            delay(10_000)
            submittingLocal = false
        }
    }
    val draftItemCount = buildAnswerItems(
        questions = question.questions,
        selections = selections,
        freeText = freeTextStates.mapValues { (_, state) -> state.text.toString() },
        comments = commentStates.mapValues { (_, state) -> state.text.toString() },
    ).size

    Card(
        modifier = modifier.fillMaxWidth().testTag(UiTestTags.questionCard(question.questionId)),
        shape = RoundedCornerShape(14.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLowest),
        border = BorderStroke(1.dp, semantic.border),
    ) {
        Column(
            modifier = Modifier.fillMaxWidth().padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Text(
                    text = "请回答问题",
                    style = MaterialTheme.typography.titleSmall,
                    modifier = Modifier.weight(1f),
                )
                if (countdownText != null) {
                    Text(
                        text = countdownText,
                        style = MaterialTheme.typography.labelSmall,
                        color = if (remainingSeconds == 0) {
                            MaterialTheme.colorScheme.error
                        } else {
                            MaterialTheme.colorScheme.onSurfaceVariant
                        },
                        modifier = Modifier.testTag(UiTestTags.QUESTION_COUNTDOWN),
                    )
                }
            }
            question.questions.forEach { spec ->
                QuestionSpecEditor(
                    spec = spec,
                    selections = selections,
                    freeTextState = freeTextStates[spec.id],
                    commentState = commentStates[spec.id],
                    onSelectionChange = { specId, labels -> selections = selections + (specId to labels) },
                )
            }
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                if (submitting) {
                    Text(
                        text = "提交中…",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                OutlinedButton(
                    onClick = {
                        if (!submitting) {
                            submittingLocal = true
                            onSkip()
                        }
                    },
                    enabled = !submitting,
                    modifier = Modifier
                        .testTag(UiTestTags.QUESTION_SKIP)
                        .semantics { contentDescription = "跳过本题（不提交答案）" },
                ) {
                    Text("跳过")
                }
                val submitLabel = questionSubmitLabel(draftItemCount)
                Button(
                    onClick = {
                        val freeText = freeTextStates.mapValues { (_, state) -> state.text.toString() }
                        val comments = commentStates.mapValues { (_, state) -> state.text.toString() }
                        val items = buildAnswerItems(question.questions, selections, freeText, comments)
                        submit(items, items.isEmpty())
                    },
                    enabled = !submitting,
                    modifier = Modifier
                        .testTag(UiTestTags.QUESTION_SUBMIT)
                        .semantics { contentDescription = "提交答案：$submitLabel" },
                ) {
                    Text(submitLabel)
                }
            }
        }
    }
}

/** 按 `timeoutSeconds` 每秒递减的本地倒计时（null/非正表示无超时提示；到 0 后保持「即将超时」）。 */
@Composable
private fun rememberTimeoutCountdown(timeoutSeconds: Double?): Int? {
    if (timeoutSeconds == null || timeoutSeconds <= 0.0) return null
    val latestTimeout by rememberUpdatedState(timeoutSeconds)
    var remaining by remember(timeoutSeconds) {
        mutableIntStateOf(questionRemainingSeconds(timeoutSeconds, 0L) ?: 0)
    }
    LaunchedEffect(timeoutSeconds) {
        val deadline = (latestTimeout * 1000.0).toLong()
        val startedAt = android.os.SystemClock.elapsedRealtime()
        while (true) {
            val elapsed = android.os.SystemClock.elapsedRealtime() - startedAt
            val next = questionRemainingSeconds(latestTimeout, elapsed) ?: 0
            remaining = max(0, next)
            if (next <= 0) break
            val intoSecond = elapsed % 1000L
            delay(if (intoSecond == 0L) 1000L else 1000L - intoSecond)
            if (deadline <= 0L) break
        }
    }
    return remaining
}

@Composable
private fun QuestionSpecEditor(
    spec: QuestionSpec,
    selections: Map<String, Set<String>>,
    freeTextState: TextFieldState?,
    commentState: TextFieldState?,
    onSelectionChange: (String, Set<String>) -> Unit,
) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(
            text = spec.question,
            style = MaterialTheme.typography.bodyLarge,
        )
        if (spec.context.isNotBlank()) {
            Text(
                text = spec.context,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        val current = selections[spec.id].orEmpty()
        spec.options.forEach { option ->
            val selected = current.contains(option.label)
            val toggle: (Boolean) -> Unit = { checked ->
                val next = if (spec.allowMultiple) {
                    if (checked) current + option.label else current - option.label
                } else {
                    if (checked) setOf(option.label) else emptySet()
                }
                onSelectionChange(spec.id, next)
            }
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .toggleable(
                        value = selected,
                        role = if (spec.allowMultiple) Role.Checkbox else Role.RadioButton,
                        onValueChange = toggle,
                    )
                    .testTag(UiTestTags.questionOption(spec.id, option.label))
                    .semantics(mergeDescendants = true) {
                        contentDescription = option.label
                        this.selected = selected
                    },
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                if (spec.allowMultiple) {
                    Checkbox(
                        checked = selected,
                        onCheckedChange = toggle,
                    )
                } else {
                    RadioButton(
                        selected = selected,
                        onClick = { toggle(true) },
                    )
                }
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = option.label,
                        style = MaterialTheme.typography.bodyMedium,
                    )
                    if (option.description.isNotBlank()) {
                        Text(
                            text = option.description,
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }
        }
        if (spec.allowFreeform && freeTextState != null) {
            OutlinedTextField(
                state = freeTextState,
                modifier = Modifier.fillMaxWidth(),
                label = { Text("补充回答") },
            )
        }
        if (spec.allowComment && commentState != null) {
            OutlinedTextField(
                state = commentState,
                modifier = Modifier.fillMaxWidth(),
                label = { Text("备注（可选）") },
            )
        }
    }
}

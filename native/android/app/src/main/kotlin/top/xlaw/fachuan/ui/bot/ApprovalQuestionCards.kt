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
import androidx.compose.ui.semantics.testTagsAsResourceId
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion
import top.xlaw.fachuan.core.model.QuestionAnswerItem
import top.xlaw.fachuan.core.model.QuestionSpec
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.theme.LocalFachuanColors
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

/**
 * 工具审批卡片（对齐 REVIEW §8 Phase 1 审批卡片、lanes/backend-contract.md §2.2 与 §14-9，
 * 交互同 Apple `ApprovalSheet.swift`）：展示 toolName、riskLevel、toolArgs 与同意/拒绝按钮；
 * `needsSecondConfirmation` 时同意必须经 [AlertDialog] 二次确认；`waiterDead` 时禁用操作。
 *
 * - `toolArgs` 折叠展示（最多 3 行 + 「展开/收起」），避免大参数（整份文档/长 JSON）撑爆卡片；
 * - 提交中（点击同意/拒绝后）本地置忙、禁用按钮并显示「提交中…」，防止快速双击重复提交。
 */
@OptIn(ExperimentalComposeUiApi::class)
@Composable
fun ApprovalCard(approval: PendingApproval, onDecide: (Boolean) -> Unit, modifier: Modifier = Modifier) {
    var showSecondConfirmation by remember(approval.approvalId) { mutableStateOf(false) }
    var submitting by remember(approval.approvalId) { mutableStateOf(false) }
    var argsExpanded by remember(approval.approvalId) { mutableStateOf(false) }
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
    val blocked = approval.waiterDead || submitting
    val semantic = LocalFachuanColors.current
    val toolArgsText = remember(approval.approvalId, approval.toolArgs) {
        approval.toolArgs.entries.joinToString(",\n") { (key, value) -> "\"$key\": $value" }
    }
    val hasArgs = approval.toolArgs.isNotEmpty()

    fun decide(approved: Boolean) {
        if (submitting) return
        submitting = true
        onDecide(approved)
    }
    // 本地防抖提交态：若请求失败卡片未被移除，10s 后自动解锁以免永久禁用
    LaunchedEffect(submitting) {
        if (submitting) {
            delay(10_000)
            submitting = false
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
                    text = approval.toolName.ifBlank { "工具调用" },
                    style = MaterialTheme.typography.titleSmall,
                    modifier = Modifier.weight(1f),
                )
                Text(
                    text = riskLabel,
                    style = MaterialTheme.typography.labelMedium,
                    color = riskColor,
                )
            }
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
                    TextButton(
                        onClick = { argsExpanded = !argsExpanded },
                        modifier = Modifier.testTag(UiTestTags.APPROVAL_TOOL_ARGS_TOGGLE),
                    ) {
                        Text(
                            text = if (argsExpanded) "收起参数" else "展开参数",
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
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End),
            ) {
                OutlinedButton(
                    onClick = { decide(false) },
                    enabled = !blocked,
                    modifier = Modifier.testTag(UiTestTags.APPROVAL_REJECT),
                ) {
                    Text("拒绝")
                }
                Button(
                    onClick = {
                        if (approval.needsSecondConfirmation) {
                            showSecondConfirmation = true
                        } else {
                            decide(true)
                        }
                    },
                    enabled = !blocked,
                    modifier = Modifier.testTag(UiTestTags.APPROVAL_APPROVE),
                ) {
                    Text("同意")
                }
            }
        }
    }
    if (showSecondConfirmation) {
        AlertDialog(
            onDismissRequest = { showSecondConfirmation = false },
            modifier = Modifier.semantics { testTagsAsResourceId = true },
            title = { Text("二次确认") },
            text = { Text("即将执行 ${approval.toolName.ifBlank { "工具调用" }}，请确认是否同意。") },
            confirmButton = {
                TextButton(
                    onClick = {
                        showSecondConfirmation = false
                        decide(true)
                    },
                    enabled = !submitting,
                    modifier = Modifier.testTag(UiTestTags.APPROVAL_CONFIRM_SECOND),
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
) {
    key(question.questionId) {
        QuestionCardContent(
            question = question,
            onAnswer = onAnswer,
            onSkip = onSkip,
            modifier = modifier,
        )
    }
}

@Composable
private fun QuestionCardContent(
    question: PendingQuestion,
    onAnswer: (List<QuestionAnswerItem>, Boolean) -> Unit,
    onSkip: () -> Unit,
    modifier: Modifier,
) {
    var selections by remember { mutableStateOf<Map<String, Set<String>>>(emptyMap()) }
    var submitting by remember { mutableStateOf(false) }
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
        submitting = true
        onAnswer(answers, skipped)
    }
    // 本地防抖提交态：失败未移除卡片时 10s 自动解锁
    LaunchedEffect(submitting) {
        if (submitting) {
            delay(10_000)
            submitting = false
        }
    }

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
                            submitting = true
                            onSkip()
                        }
                    },
                    enabled = !submitting,
                    modifier = Modifier.testTag(UiTestTags.QUESTION_SKIP),
                ) {
                    Text("跳过")
                }
                Button(
                    onClick = {
                        val freeText = freeTextStates.mapValues { (_, state) -> state.text.toString() }
                        val comments = commentStates.mapValues { (_, state) -> state.text.toString() }
                        val items = buildAnswerItems(question.questions, selections, freeText, comments)
                        submit(items, items.isEmpty())
                    },
                    enabled = !submitting,
                    modifier = Modifier.testTag(UiTestTags.QUESTION_SUBMIT),
                ) {
                    Text("提交")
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

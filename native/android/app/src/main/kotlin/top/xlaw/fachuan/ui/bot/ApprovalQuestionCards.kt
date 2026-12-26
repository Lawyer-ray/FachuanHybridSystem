package top.xlaw.fachuan.ui.bot

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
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
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.testTagsAsResourceId
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion
import top.xlaw.fachuan.core.model.QuestionAnswerItem
import top.xlaw.fachuan.core.model.QuestionSpec
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.theme.LocalFachuanColors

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

/**
 * 工具审批卡片（对齐 REVIEW §8 Phase 1 审批卡片、lanes/backend-contract.md §2.2 与 §14-9，
 * 交互同 Apple `ApprovalSheet.swift`）：展示 toolName、riskLevel、toolArgs 与同意/拒绝按钮；
 * `needsSecondConfirmation` 时同意必须经 [AlertDialog] 二次确认；`waiterDead` 时禁用操作。
 */
@OptIn(ExperimentalComposeUiApi::class)
@Composable
fun ApprovalCard(approval: PendingApproval, onDecide: (Boolean) -> Unit, modifier: Modifier = Modifier) {
    var showSecondConfirmation by remember(approval.approvalId) { mutableStateOf(false) }
    val riskRaw = approval.riskLevel?.trim()?.lowercase().orEmpty()
    val riskLabel = if (riskRaw.isEmpty()) "未知风险" else riskRaw.uppercase()
    val riskColor = when (riskRaw) {
        "critical", "high" -> MaterialTheme.colorScheme.error
        "medium" -> MaterialTheme.colorScheme.tertiary
        "low" -> MaterialTheme.colorScheme.primary
        else -> MaterialTheme.colorScheme.onSurfaceVariant
    }
    val blocked = approval.waiterDead
    val semantic = LocalFachuanColors.current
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
            if (blocked) {
                Text(
                    text = "等待进程已失效，该审批可能已超时；请重新同步确认。",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error,
                )
            }
            Text(
                text = approval.toolArgs.toString(),
                style = MaterialTheme.typography.bodySmall,
                fontFamily = FontFamily.Monospace,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End),
            ) {
                OutlinedButton(
                    onClick = { onDecide(false) },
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
                            onDecide(true)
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
                        onDecide(true)
                    },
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
    val freeTextStates: Map<String, TextFieldState> = question.questions
        .filter { it.allowFreeform }
        .associate { spec -> spec.id to rememberTextFieldState() }
    val commentStates: Map<String, TextFieldState> = question.questions
        .filter { it.allowComment }
        .associate { spec -> spec.id to rememberTextFieldState() }
    val semantic = LocalFachuanColors.current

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
            Text(
                text = "请回答问题",
                style = MaterialTheme.typography.titleSmall,
            )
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
                OutlinedButton(
                    onClick = onSkip,
                    modifier = Modifier.testTag(UiTestTags.QUESTION_SKIP),
                ) {
                    Text("跳过")
                }
                Button(
                    onClick = {
                        val freeText = freeTextStates.mapValues { (_, state) -> state.text.toString() }
                        val comments = commentStates.mapValues { (_, state) -> state.text.toString() }
                        val items = buildAnswerItems(question.questions, selections, freeText, comments)
                        onAnswer(items, items.isEmpty())
                    },
                    modifier = Modifier.testTag(UiTestTags.QUESTION_SUBMIT),
                ) {
                    Text("提交")
                }
            }
        }
    }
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
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                if (spec.allowMultiple) {
                    Checkbox(
                        checked = selected,
                        onCheckedChange = { checked ->
                            val next = if (checked) current + option.label else current - option.label
                            onSelectionChange(spec.id, next)
                        },
                    )
                } else {
                    RadioButton(
                        selected = selected,
                        onClick = { onSelectionChange(spec.id, setOf(option.label)) },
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

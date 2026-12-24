package top.xlaw.fachuan.ui.bot

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.input.TextFieldLineLimits
import androidx.compose.foundation.text.input.TextFieldState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import top.xlaw.fachuan.core.model.AgentSession
import top.xlaw.fachuan.core.model.AgentSpec
import top.xlaw.fachuan.core.model.BackendOption
import top.xlaw.fachuan.core.model.ContextUsage
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion
import top.xlaw.fachuan.core.model.QuestionAnswerItem
import top.xlaw.fachuan.core.model.SessionScope

/**
 * Bot 会话页（对齐 REVIEW §4 自适应与 imePadding、§8 Phase 1「流式收发 + 审批/提问卡片 +
 * TextFieldState Composer」，结构同构 Apple `BotChatView.swift` 的顶部配置栏 + 消息列 + 输入栏）。
 *
 * 不持有业务状态（仅下拉展开本地 state）：会话、消息、待办、输入 [TextFieldState]、后端/模型/
 * 思考档位全部由 ViewModel 注入并通过回调回传。
 */
@Composable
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
) {
    var backendMenuExpanded by remember { mutableStateOf(false) }
    var modelMenuExpanded by remember { mutableStateOf(false) }
    var thinkingMenuExpanded by remember { mutableStateOf(false) }

    val selectedBackendOption = backends.firstOrNull { it.kind == selectedBackend }
    val title = session?.title?.takeIf { it.isNotBlank() } ?: "新对话"
    val scopeLabel = sessionScope?.title?.takeIf { it.isNotBlank() }
        ?: session?.scopeName?.takeIf { it.isNotBlank() }
    val usageLabel = contextUsageLabel(contextUsage)
    val models = selectedBackendOption?.models.orEmpty()
    val thinkingLevels = selectedBackendOption?.thinkingLevels.orEmpty()

    Column(modifier = modifier.fillMaxSize().imePadding()) {
        Column(
            modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = title,
                    style = MaterialTheme.typography.titleMedium,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )
                if (usageLabel != null) {
                    Text(
                        text = usageLabel,
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            if (scopeLabel != null) {
                Text(
                    text = scopeLabel,
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Box {
                    TextButton(onClick = { backendMenuExpanded = true }) {
                        Text(
                            selectedBackendOption?.label?.takeIf { it.isNotBlank() }
                                ?: selectedBackend
                                ?: "选择后端",
                        )
                    }
                    DropdownMenu(
                        expanded = backendMenuExpanded,
                        onDismissRequest = { backendMenuExpanded = false },
                    ) {
                        backends.forEach { backend ->
                            DropdownMenuItem(
                                text = { Text(backend.label.ifBlank { backend.kind }) },
                                onClick = {
                                    backendMenuExpanded = false
                                    onBackendSelected(backend.kind)
                                },
                                enabled = backend.available,
                            )
                        }
                    }
                }
                Box {
                    TextButton(
                        onClick = { modelMenuExpanded = true },
                        enabled = models.isNotEmpty(),
                    ) {
                        Text(
                            selectedModel
                                ?: selectedBackendOption?.defaultModel?.takeIf { it.isNotBlank() }
                                ?: "模型",
                        )
                    }
                    DropdownMenu(
                        expanded = modelMenuExpanded,
                        onDismissRequest = { modelMenuExpanded = false },
                    ) {
                        DropdownMenuItem(
                            text = { Text("默认模型") },
                            onClick = {
                                modelMenuExpanded = false
                                onModelSelected(null)
                            },
                        )
                        models.forEach { model ->
                            DropdownMenuItem(
                                text = { Text(model) },
                                onClick = {
                                    modelMenuExpanded = false
                                    onModelSelected(model)
                                },
                            )
                        }
                    }
                }
                Box {
                    TextButton(
                        onClick = { thinkingMenuExpanded = true },
                        enabled = thinkingLevels.isNotEmpty(),
                    ) {
                        Text("思考 ${selectedThinkingLevel.ifBlank { "默认" }}")
                    }
                    DropdownMenu(
                        expanded = thinkingMenuExpanded,
                        onDismissRequest = { thinkingMenuExpanded = false },
                    ) {
                        thinkingLevels.forEach { level ->
                            DropdownMenuItem(
                                text = { Text(level) },
                                onClick = {
                                    thinkingMenuExpanded = false
                                    onThinkingLevelSelected(level)
                                },
                            )
                        }
                    }
                }
            }
        }
        HorizontalDivider()
        errorMessage?.takeIf { it.isNotBlank() }?.let { message ->
            Surface(
                modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp),
                shape = MaterialTheme.shapes.small,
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
        MessageList(
            messages = messages,
            modifier = Modifier.weight(1f).fillMaxWidth(),
        )
        if (approvals.isNotEmpty() || questions.isNotEmpty()) {
            Column(
                modifier = Modifier
                    .weight(1f, fill = false)
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState())
                    .padding(horizontal = 12.dp, vertical = 8.dp),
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
        HorizontalDivider()
        Row(
            modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp),
            verticalAlignment = Alignment.Bottom,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            OutlinedTextField(
                state = inputState,
                modifier = Modifier.weight(1f),
                label = { Text("输入消息") },
                lineLimits = TextFieldLineLimits.MultiLine(minHeightInLines = 1, maxHeightInLines = 6),
            )
            if (streaming) {
                OutlinedButton(onClick = onStop) {
                    Text("停止")
                }
            } else {
                Button(
                    onClick = onSend,
                    enabled = inputState.text.isNotBlank(),
                ) {
                    Text("发送")
                }
            }
        }
    }
}

private fun contextUsageLabel(usage: ContextUsage?): String? {
    usage ?: return null
    usage.percent?.let { return "上下文 $it%" }
    val used = usage.used ?: return null
    val total = usage.total ?: return null
    if (total <= 0) return null
    return "上下文 $used/$total"
}

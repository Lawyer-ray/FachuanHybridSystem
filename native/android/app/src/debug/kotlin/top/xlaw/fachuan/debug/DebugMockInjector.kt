package top.xlaw.fachuan.debug

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.ContextUsage
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion
import top.xlaw.fachuan.core.model.QuestionOption
import top.xlaw.fachuan.core.model.QuestionSpec
import top.xlaw.fachuan.store.BotUiState

/**
 * 仅 Debug 变体：零后端等待的难复现 UI 状态注入器。
 * 所有模拟条目均以 `debug-mock-` 前缀标识，执行 `clear` 时只移除模拟条目，不伤真实会话数据。
 */
object DebugMockInjector {
    const val MOCK_PREFIX = "debug-mock-"

    fun apply(state: BotUiState, kind: String): BotUiState = when (kind.lowercase()) {
        "approval" -> {
            val mockApproval = PendingApproval(
                approvalId = "${MOCK_PREFIX}approval-1",
                sessionId = state.currentSessionId ?: "${MOCK_PREFIX}session",
                toolName = "write_case_note",
                toolArgs = JsonObject(
                    mapOf(
                        "action" to JsonPrimitive("append_summary"),
                        "dry_run" to JsonPrimitive(true),
                    ),
                ),
                message = "【调试模拟】请求确认将模拟审查结论写入案件笔记（不会真实提交后端）。",
                riskLevel = "high",
                needsSecondConfirmation = true,
                waiterDead = false,
            )
            state.copy(
                approvals = state.approvals.filterNot { it.approvalId.startsWith(MOCK_PREFIX) } + mockApproval,
                statusNotice = "已注入模拟审批卡片",
            )
        }

        "question" -> {
            val mockQuestion = PendingQuestion(
                questionId = "${MOCK_PREFIX}question-1",
                sessionId = state.currentSessionId ?: "${MOCK_PREFIX}session",
                questions = listOf(
                    QuestionSpec(
                        id = "q_scope",
                        question = "【调试模拟】本轮优先核查哪一类条款？",
                        context = "用于验证单选/自由输入/提交/跳过交互",
                        options = listOf(
                            QuestionOption("违约责任与管辖条款", "重点核对管辖法院与违约金上限"),
                            QuestionOption("付款节点与开票条件", "重点核对验收与付款触发条件"),
                        ),
                        allowFreeform = true,
                        allowMultiple = false,
                        allowComment = true,
                    ),
                ),
            )
            state.copy(
                questions = state.questions.filterNot { it.questionId.startsWith(MOCK_PREFIX) } + mockQuestion,
                statusNotice = "已注入模拟提问卡片",
            )
        }

        "stream_error" -> {
            val failedMsg = CopilotMessage(
                id = "${MOCK_PREFIX}err-${System.currentTimeMillis()}",
                role = ChatRole.Assistant,
                content = "【调试模拟】模型输出校验重试超限（OutputRetriesExceeded），已保留失败态气泡供验收对账逻辑。",
                failed = true,
            )
            state.copy(
                messages = state.messages + failedMsg,
                errorMessage = "【调试模拟】流式返回错误帧",
            )
        }

        "context_high" -> state.copy(
            contextUsage = ContextUsage(used = 176_000, total = 200_000),
            statusNotice = "已模拟上下文水位 88%（警告态）",
        )

        "context_critical" -> state.copy(
            contextUsage = ContextUsage(used = 192_000, total = 200_000),
            statusNotice = "已模拟上下文水位 96%（告警态）",
        )

        "offline" -> state.copy(
            offline = !state.offline,
            statusNotice = if (!state.offline) "已开启模拟离线状态" else "已恢复模拟在线状态",
        )

        // 真机 R2 N-08：clear 还需重置 contextUsage（context_high/context_critical 会直接覆盖它，
        // 旧代码清后仍显示模拟 96% 徽标）。
        "clear" -> state.copy(
            approvals = state.approvals.filterNot { it.approvalId.startsWith(MOCK_PREFIX) },
            questions = state.questions.filterNot { it.questionId.startsWith(MOCK_PREFIX) },
            messages = state.messages.filterNot { it.id.startsWith(MOCK_PREFIX) },
            errorMessage = null,
            contextUsage = null,
            offline = false,
            statusNotice = "已清理调试模拟状态",
        )

        else -> state.copy(statusNotice = "未知模拟类型: $kind")
    }
}

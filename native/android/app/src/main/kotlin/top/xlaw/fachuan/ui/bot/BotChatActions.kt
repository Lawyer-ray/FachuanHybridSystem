package top.xlaw.fachuan.ui.bot

import androidx.compose.runtime.Stable
import top.xlaw.fachuan.core.model.OutgoingAttachment
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion
import top.xlaw.fachuan.core.model.QuestionAnswerItem
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.debug.appDebugBridge
import top.xlaw.fachuan.store.AppSessionStore
import top.xlaw.fachuan.ui.shell.ShellViewModel

/**
 * Bot 页全部回调的稳定容器：在 `ShellScreen` 里用 `remember(store, shellViewModel)` 建一次，
 * 之后传给 `BotChatScreen` 的每个 lambda 都是同一个实例，避免每次重组都新建 20+ 个 lambda
 * 导致强跳过失效、整页子组件被迫重组。
 */
@Stable
class BotChatActions(private val store: AppSessionStore, private val shellViewModel: ShellViewModel) {
    val onSend: () -> Unit = {
        shellViewModel.flushToDraft { text ->
            store.editDraft { it.copy(text = text) }
        }
        if (store.send()) {
            shellViewModel.resetInput()
        }
    }

    val onStop: () -> Unit = { store.stop() }

    /** 运行中插话（L2）：把当前输入交给 `store.steer`；成功后清空输入框（失败保留草稿）。 */
    val onSteer: () -> Unit = {
        shellViewModel.flushToDraft { text ->
            store.editDraft { it.copy(text = text) }
        }
        val text = shellViewModel.input.text.toString()
        if (store.steer(text)) {
            shellViewModel.resetInput()
        }
    }

    /** 追问（L2）：本轮干完后作为下一轮跑；成功后清空输入框。 */
    val onFollowUp: () -> Unit = {
        shellViewModel.flushToDraft { text ->
            store.editDraft { it.copy(text = text) }
        }
        val text = shellViewModel.input.text.toString()
        if (store.followUp(text)) {
            shellViewModel.resetInput()
        }
    }

    /** 撤回已排队的插话/追问（L2）。 */
    val onRevokeQueued: () -> Unit = { store.revokeQueuedSteers() }

    val onApprove: (PendingApproval, Boolean) -> Unit = { approval, approved ->
        if (!appDebugBridge.interceptMockApproval(store, approval.approvalId, approved)) {
            store.decideApproval(approval.approvalId, approved)
        }
    }

    /** 带拒绝理由的审批决定（2C 遗留接线：`ApprovalCard(onDecideWithReason=)` → `store.decideApproval`）。 */
    val onApproveWithReason: (PendingApproval, Boolean, String) -> Unit = { approval, approved, reason ->
        if (!appDebugBridge.interceptMockApproval(store, approval.approvalId, approved)) {
            store.decideApproval(approval.approvalId, approved, reason)
        }
    }

    val onAnswerQuestion: (PendingQuestion, List<QuestionAnswerItem>, Boolean) -> Unit =
        { question, answers, skipped ->
            if (!appDebugBridge.interceptMockQuestion(store, question.questionId, skipped)) {
                store.answerQuestion(question.questionId, answers, skipped)
            }
        }

    val onSkipQuestion: (PendingQuestion) -> Unit = { question ->
        if (!appDebugBridge.interceptMockQuestion(store, question.questionId, skipped = true)) {
            store.answerQuestion(question.questionId, emptyList(), skipped = true)
        }
    }

    val onBackendSelected: (String) -> Unit = { kind -> store.selectBackend(kind) }

    val onModelSelected: (String?) -> Unit = { model -> store.selectModel(model) }

    val onThinkingLevelSelected: (String) -> Unit = { level -> store.selectThinkingLevel(level) }

    val onCompact: () -> Unit = { store.compactContext() }

    val onAttachFile: (OutgoingAttachment) -> Unit = { store.attachFile(it) }

    val onRemoveAttachment: (String) -> Unit = { store.removeAttachment(it) }

    val onAttachmentRejected: (String) -> Unit = { store.showNotice(it) }

    val onSelectScope: (SessionScope) -> Unit = { nextScope ->
        shellViewModel.clearDraftState(store)
        store.newLocalDraft(nextScope)
    }

    val onQuickPrompt: (String) -> Unit = { prompt ->
        store.editDraft { it.copy(text = prompt) }
    }

    val onLoadMoreHistory: () -> Unit = { store.loadMoreHistory() }

    val onRateMessage: (Int, String) -> Unit = { messageId, rating ->
        store.rateMessage(messageId, rating)
    }

    val onRefreshPending: () -> Unit = { store.refreshPending() }
}

package top.xlaw.fachuan.ui.shell

import androidx.compose.foundation.text.input.TextFieldState
import androidx.compose.foundation.text.input.setTextAndPlaceCursorAtEnd
import androidx.lifecycle.ViewModel
import top.xlaw.fachuan.core.model.ComposerDraft
import top.xlaw.fachuan.core.model.DraftKey
import top.xlaw.fachuan.store.AppSessionStore

/**
 * Shell 层 ViewModel：持有 `TextFieldState`（REVIEW §2.2：value/onValueChange 已废弃）。
 * 草稿持久化由 [AppSessionStore] 的 DraftBook 负责；这里只做输入框与草稿的双向同步。
 */
class ShellViewModel : ViewModel() {
    val input = TextFieldState()
    private var boundKey: DraftKey? = null
    private var boundDraftRevision: Long = -1L
    private var lastPushedText: String = ""

    /**
     * 从 store 的当前草稿刷新输入框（只在外部草稿变化时覆盖，避免打断输入法组词）。
     *
     * N-R4-01：
     * - 输入框与草稿文本已经一致时只推进已绑定 revision，绝不再 `setTextAndPlaceCursorAtEnd`
     *   （否则仅 mentions 变化引起的 revision bump 会把光标弹到末尾/打断组词）；
     * - 外部（比如 `@` 候选 onPick 自己 setText 后 concurrent 的 `DraftBook.edit` 推进 revision）
     *   但文本已经与草稿一致时，也要把 [lastPushedText] 同步成草稿文本，避免后续 `flushToDraft`
     *   拿旧基线把相同文本再写一遍。
     */
    fun syncFromDraft(draft: ComposerDraft) {
        if (boundKey == draft.key && boundDraftRevision == draft.revision) return
        boundKey = draft.key
        boundDraftRevision = draft.revision
        val current = input.text.toString()
        if (draft.text != current) {
            lastPushedText = draft.text
            input.setTextAndPlaceCursorAtEnd(draft.text)
        } else {
            lastPushedText = draft.text
        }
    }

    /** 把输入框当前文本写回草稿（仅当与已推送文本不同）。 */
    fun flushToDraft(onText: (String) -> Unit) {
        val text = input.text.toString()
        if (text != lastPushedText) {
            lastPushedText = text
            onText(text)
        }
    }

    /** 清空输入框（发送后编辑区换新稿）。 */
    fun resetInput() {
        lastPushedText = ""
        input.setTextAndPlaceCursorAtEnd("")
    }

    fun clearDraftState(store: AppSessionStore) {
        boundKey = null
        boundDraftRevision = -1L
        resetInput()
    }

    /** 当前与草稿同步的文本基线（单测用）。 */
    internal fun lastPushedTextForTest(): String = lastPushedText
}

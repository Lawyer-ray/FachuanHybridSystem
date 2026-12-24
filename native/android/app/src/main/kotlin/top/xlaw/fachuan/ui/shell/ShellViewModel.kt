package top.xlaw.fachuan.ui.shell

import androidx.compose.foundation.text.input.TextFieldState
import androidx.compose.foundation.text.input.setTextAndPlaceCursorAtEnd
import androidx.lifecycle.ViewModel
import top.xlaw.fachuan.store.AppSessionStore

/**
 * Shell 层 ViewModel：持有 `TextFieldState`（REVIEW §2.2：value/onValueChange 已废弃）。
 * 草稿持久化由 [AppSessionStore] 的 DraftBook 负责；这里只做输入框与草稿的双向同步。
 */
class ShellViewModel : ViewModel() {
    val input = TextFieldState()
    private var boundDraftRevision: Long = -1L
    private var lastPushedText: String = ""

    /** 从 store 的当前草稿刷新输入框（只在外部草稿变化时覆盖，避免打断输入法组词）。 */
    fun syncFromDraft(draftText: String, revision: Long) {
        if (revision == boundDraftRevision) return
        boundDraftRevision = revision
        if (draftText != lastPushedText) {
            lastPushedText = draftText
            input.setTextAndPlaceCursorAtEnd(draftText)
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
        boundDraftRevision = store.state.value.draft?.revision ?: -1L
        resetInput()
    }
}

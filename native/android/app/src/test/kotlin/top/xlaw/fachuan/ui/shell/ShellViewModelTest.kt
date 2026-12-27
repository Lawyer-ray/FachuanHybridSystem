package top.xlaw.fachuan.ui.shell

import androidx.compose.foundation.text.input.setTextAndPlaceCursorAtEnd
import androidx.compose.ui.text.TextRange
import org.junit.Assert.assertEquals
import org.junit.Test
import top.xlaw.fachuan.core.model.ComposerDraft
import top.xlaw.fachuan.core.model.DraftKey
import top.xlaw.fachuan.core.model.SessionScope

/**
 * [ShellViewModel.syncFromDraft] 草稿↔输入框同步（N-R4-01）：
 * - 文本已一致但 revision 因 mentions 变化 +1 时：不再 `setTextAndPlaceCursorAtEnd`（光标不被弹到末尾），
 *   且 `lastPushedText` 基线同步为草稿文本，后续 `flushToDraft` 不会拿旧基线把相同文本再写一遍；
 * - 外部草稿文本确实不同（切会话/清稿等）时：仍以草稿文本覆盖输入框。
 */
class ShellViewModelTest {
    private val key = DraftKey.local("acct", SessionScope.chat, "draft-1")

    @Test
    fun syncFromDraftSameTextBumpedRevisionKeepsCursorAndUpdatesBaseline() {
        val vm = ShellViewModel()
        vm.syncFromDraft(ComposerDraft(key = key, revision = 1, text = "@"))
        assertEquals("@", vm.lastPushedTextForTest())

        // 模拟 @ 选中：onPick 已把输入框 setText 成 "@1-答辩材料 " 并把光标放到插入文本中间；
        // 随后 DraftBook.edit 带出新 revision 2、text 相同。旧实现因 draft.text != lastPushedText("@")
        // 会把光标弹到末尾（打断组词）；新实现只在文本不一致时才重设输入框。
        vm.input.setTextAndPlaceCursorAtEnd("@1-答辩材料 ")
        vm.input.edit { selection = TextRange(2) }
        vm.syncFromDraft(ComposerDraft(key = key, revision = 2, text = "@1-答辩材料 "))
        assertEquals(TextRange(2), vm.input.selection)
        assertEquals("@1-答辩材料 ", vm.input.text.toString())
        assertEquals("@1-答辩材料 ", vm.lastPushedTextForTest())
    }

    @Test
    fun syncFromDraftSameUserTypedTextUpdatesBaselineSoFlushIsNoop() {
        val vm = ShellViewModel()
        vm.syncFromDraft(ComposerDraft(key = key, revision = 1, text = "@"))
        // 用户在输入框继续打字（onPick + 键盘输入），输入框已与下一次草稿文本一致。
        vm.input.setTextAndPlaceCursorAtEnd("@1-答辩材料 好的")
        var flushed: String? = null
        vm.syncFromDraft(ComposerDraft(key = key, revision = 2, text = "@1-答辩材料 好的"))
        vm.flushToDraft { flushed = it }
        assertEquals("@1-答辩材料 好的", vm.input.text.toString())
        assertEquals("@1-答辩材料 好的", vm.lastPushedTextForTest())
        assertEquals("文本与草稿已一致时 flush 不应重复回调", null, flushed)
    }

    @Test
    fun syncFromDraftDifferentTextOverwritesInput() {
        val vm = ShellViewModel()
        vm.syncFromDraft(ComposerDraft(key = key, revision = 1, text = "旧草稿"))
        assertEquals("旧草稿", vm.input.text.toString())

        // 切到另一个草稿 / 外部清稿：文本不同必须覆盖输入框并更新基线。
        vm.syncFromDraft(ComposerDraft(key = key.copy(localId = "draft-2"), revision = 1, text = "外部新文本"))
        assertEquals("外部新文本", vm.input.text.toString())
        assertEquals("外部新文本", vm.lastPushedTextForTest())
    }
}

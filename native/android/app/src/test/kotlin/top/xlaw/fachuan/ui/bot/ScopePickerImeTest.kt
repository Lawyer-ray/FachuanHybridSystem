package top.xlaw.fachuan.ui.bot

import android.app.Activity
import android.app.Application
import android.content.Context
import android.view.View
import android.view.ViewGroup
import android.view.Window
import android.view.WindowManager
import android.widget.FrameLayout
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.window.DialogWindowProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowDialog
import top.xlaw.fachuan.core.model.ScopeOption
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.theme.FachuanTheme

/**
 * N-R4-10 回归测试（ScopePicker 弹窗键盘遮挡）：
 * 1. `findDialogWindow` 沿 View parent 链向上查找 `DialogWindowProvider` —— R5 真机证实
 *    `LocalView.current` 是 `AndroidComposeView`（普通 ViewGroup），直接 `as? DialogWindowProvider`
 *    永远为 null，整段 `setSoftInputMode` 变 no-op；
 * 2. `applySoftInputResize` 只改 adjust 位、保留 state 位，幂等且 null 安全；
 * 3. Robolectric 下真实打开 M3 `ModalBottomSheet`（`ScopePickerSheet`）：弹窗窗口 softInputMode 的
 *    adjust 位必须是 `ADJUST_RESIZE`（输入搜索词触发内容重组后依然成立），结果项可点并回调正确 scope。
 */
@RunWith(AndroidJUnit4::class)
@Config(sdk = [35], application = Application::class)
class ScopePickerImeTest {
    @get:Rule
    val composeRule = createComposeRule()

    private class FakeDialogProviderView(context: Context, dialogWindow: Window) :
        ViewGroup(context),
        DialogWindowProvider {
        override val window: Window = dialogWindow
        override fun onLayout(changed: Boolean, l: Int, t: Int, r: Int, b: Int) = Unit
    }

    // ── 纯逻辑：parent 链查找 ────────────────────────────────────────────────

    @Test
    fun findDialogWindowWalksUpParentChain() {
        val activity = Robolectric.buildActivity(Activity::class.java).setup().get()
        val dialogWindow = activity.window
        val provider = FakeDialogProviderView(activity, dialogWindow)
        val child = FrameLayout(activity)
        val grandChild = FrameLayout(activity)
        provider.addView(child)
        child.addView(grandChild)

        // 自身/祖先任一节点实现 DialogWindowProvider 都应被找到（LocalView 是孙节点的情况）
        assertEquals(dialogWindow, findDialogWindow(grandChild))
        assertEquals(dialogWindow, findDialogWindow(provider))
        // 链上没有任何 DialogWindowProvider → null
        val orphan = View(activity)
        assertNull(findDialogWindow(orphan))
        assertNull(findDialogWindow(null))
    }

    @Test
    fun applySoftInputResizeOnlyTouchesAdjustBits() {
        val activity = Robolectric.buildActivity(Activity::class.java).setup().get()
        val window = activity.window
        // state 位（STATE_VISIBLE）必须保留，adjust 位从默认改到 RESIZE
        window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_VISIBLE)
        applySoftInputResize(window)
        val mode = window.attributes.softInputMode
        assertEquals(
            WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE,
            mode and WindowManager.LayoutParams.SOFT_INPUT_MASK_ADJUST,
        )
        assertEquals(
            WindowManager.LayoutParams.SOFT_INPUT_STATE_VISIBLE,
            mode and WindowManager.LayoutParams.SOFT_INPUT_MASK_STATE,
        )
    }

    @Test
    fun applySoftInputResizeIsIdempotentAndNullSafe() {
        val activity = Robolectric.buildActivity(Activity::class.java).setup().get()
        val window = activity.window
        applySoftInputResize(window)
        val first = window.attributes.softInputMode
        applySoftInputResize(window)
        assertEquals(first, window.attributes.softInputMode)
        applySoftInputResize(null)
    }

    // ── Compose 真实弹窗：窗口 softInputMode=ADJUST_RESIZE + 搜索后仍成立 + 选中回调 ──

    @Test
    fun scopePickerDialogWindowUsesAdjustResizeAndPickCallsBack() {
        var picked: SessionScope? = null
        val options = listOf(
            ScopeOption(id = "case:515", kind = "case", name = "示例案件 515"),
            ScopeOption(id = "contract:7", kind = "contract", name = "示例合同 7"),
        )
        composeRule.setContent {
            FachuanTheme(darkTheme = false) {
                Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    ScopePickerSheet(
                        scopeOptions = options,
                        selected = SessionScope.chat,
                        onPick = { picked = it },
                        onDismiss = {},
                    )
                }
            }
        }
        composeRule.waitForIdle()
        composeRule.onNodeWithTag(UiTestTags.SCOPE_SEARCH).assertIsDisplayed()

        val dialog = ShadowDialog.getLatestDialog()
        assertNotNull("ScopePickerSheet 应展示 ModalBottomSheet 弹窗", dialog)
        assertNotNull(dialog.window)
        // 根因回归：弹窗窗口 softInputMode 的 adjust 位必须是 ADJUST_RESIZE（不再是 ADJUST_NOTHING）
        assertEquals(
            WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE,
            dialog.window!!.attributes.softInputMode and WindowManager.LayoutParams.SOFT_INPUT_MASK_ADJUST,
        )

        // 输入搜索词（触发 ScopePickerSheet 重组 + 列表过滤）后仍为 ADJUST_RESIZE，结果项可点
        composeRule.onNodeWithTag(UiTestTags.SCOPE_SEARCH).performTextInput("515")
        composeRule.waitForIdle()
        assertEquals(
            WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE,
            dialog.window!!.attributes.softInputMode and WindowManager.LayoutParams.SOFT_INPUT_MASK_ADJUST,
        )
        // 过滤后只剩案件 515（合同 7 被筛掉）；直接触发节点点击语义回调（Robolectric 小屏下列表项可能在视口外）
        composeRule.onNodeWithTag(UiTestTags.scopeItem("contract", 7)).assertDoesNotExist()
        composeRule.onNodeWithTag(UiTestTags.scopeItem("case", 515))
            .performSemanticsAction(SemanticsActions.OnClick)
        composeRule.waitForIdle()
        assertEquals(SessionScope(SessionScope.Kind.Case, 515, "示例案件 515"), picked)
    }

    /**
     * 真实 Compose 弹窗里 `LocalView.current`（AndroidComposeView）沿 parent 链必须能找到
     * M3 的 `ModalBottomSheetDialogLayout`（DialogWindowProvider），且其 window 与我们断言的一致。
     */
    @Test
    fun localViewInsideComposeDialogResolvesToDialogWindow() {
        var resolved: Window? = null
        var hasProvider = false
        composeRule.setContent {
            FachuanTheme(darkTheme = false) {
                androidx.compose.ui.window.Dialog(onDismissRequest = {}) {
                    val view = LocalView.current
                    resolved = findDialogWindow(view)
                    var current: View? = view
                    while (current != null) {
                        if (current is DialogWindowProvider) {
                            hasProvider = true
                            break
                        }
                        current = current.parent as? View
                    }
                }
            }
        }
        composeRule.waitForIdle()
        val dialog = ShadowDialog.getLatestDialog()
        assertNotNull(dialog)
        assertNotNull("parent 链上应存在 DialogWindowProvider（DialogLayout）", resolved)
        assertNotNull(ShadowDialog.getLatestDialog().window)
        assertEquals(dialog.window, resolved)
        // LocalView 自身不是 DialogWindowProvider（R5 真机根因），必须靠 parent 链查找
        assertEquals(true, hasProvider)
    }
}

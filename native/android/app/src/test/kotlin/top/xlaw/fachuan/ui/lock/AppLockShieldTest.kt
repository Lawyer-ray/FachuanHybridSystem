package top.xlaw.fachuan.ui.lock

import android.app.Application
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import top.xlaw.fachuan.core.security.AppLockBlock
import top.xlaw.fachuan.core.security.AppLockState
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.theme.FachuanTheme

/**
 * 隐私遮罩 UI 单测（Robolectric + Compose）：
 * - locked=true 显示「已锁定」标题、解锁按钮与退出登录入口，点击「解锁」触发回调；
 * - locked=false 不渲染遮罩；
 * - unlockBlocked=Unavailable 显示设备凭证/生物识别不可用提示；
 * - unlockBlocked=Denied 显示可重试文案。
 */
@RunWith(AndroidJUnit4::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], application = Application::class)
class AppLockShieldTest {
    @get:Rule
    val composeRule = createAndroidComposeRule<ComponentActivity>()

    private fun setContent(state: AppLockState, onUnlock: () -> Unit = {}, onLogout: () -> Unit = {}) {
        composeRule.setContent {
            FachuanTheme(darkTheme = false) {
                Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    AppLockShield(state = state, onUnlock = onUnlock, onLogout = onLogout)
                }
            }
        }
    }

    @Test
    fun lockedStateShowsShieldTitleAndUnlockButtonInvokesCallback() {
        var unlockClicks = 0
        setContent(state = AppLockState(isLocked = true), onUnlock = { unlockClicks += 1 })
        composeRule.onNodeWithTag(UiTestTags.APP_LOCK_SHIELD).assertIsDisplayed()
        composeRule.onNodeWithText("已锁定").assertIsDisplayed()
        composeRule.onNodeWithText("离开应用后需验证身份再查看案件内容").assertIsDisplayed()
        composeRule.onNodeWithTag(UiTestTags.APP_LOCK_UNLOCK).assertIsDisplayed().performClick()
        composeRule.waitForIdle()
        assertTrue(unlockClicks == 1)
    }

    @Test
    fun unlockedStateRendersNoShield() {
        setContent(state = AppLockState(isLocked = false))
        composeRule.onNodeWithTag(UiTestTags.APP_LOCK_SHIELD).assertDoesNotExist()
        composeRule.onNodeWithText("已锁定").assertDoesNotExist()
        composeRule.onNodeWithTag(UiTestTags.APP_LOCK_UNLOCK).assertDoesNotExist()
    }

    @Test
    fun unavailableBlockShowsSystemSettingsHint() {
        setContent(
            state = AppLockState(isLocked = true, unlockBlocked = AppLockBlock.Unavailable),
        )
        composeRule.onNodeWithText("无法启动生物识别/设备凭证，请先在系统设置中设置锁屏密码或录指纹")
            .assertIsDisplayed()
    }

    @Test
    fun deniedBlockShowsRetryHint() {
        setContent(
            state = AppLockState(isLocked = true, unlockBlocked = AppLockBlock.Denied),
        )
        composeRule.onNodeWithText("验证未通过，可重试").assertIsDisplayed()
    }

    @Test
    fun lockedStateAllowsLogoutFromShield() {
        var logoutClicks = 0
        setContent(state = AppLockState(isLocked = true), onLogout = { logoutClicks += 1 })
        composeRule.onNodeWithTag(UiTestTags.APP_LOCK_LOGOUT).assertIsDisplayed().performClick()
        composeRule.waitForIdle()
        assertTrue(logoutClicks == 1)
    }
}

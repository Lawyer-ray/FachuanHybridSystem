package top.xlaw.fachuan.lock

import android.app.Application
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.annotation.Config
import top.xlaw.fachuan.core.security.AppLockBlock

/**
 * [AppLockController] 状态机接入单测（Robolectric，不构造真实 BiometricPrompt）：
 * - 5 分钟超时回前台触发锁定；立即模式（timeout=0）有后台记录即锁；
 * - 关闭开关永不锁；
 * - lockOnInactive 进后台立即锁；
 * - 换号且开启时重锁，登出重置。
 */
@RunWith(AndroidJUnit4::class)
@Config(sdk = [35], application = Application::class)
class AppLockControllerTest {
    private val enabled = AppLockConfig(enabled = true, timeoutMinutes = 5, lockOnInactive = false)
    private val minute = 60_000L

    @Test
    fun fiveMinuteTimeoutLocksOnForeground() {
        val controller = AppLockController(clock = { 0L })
        controller.bindAccount("acct-a", enabled)
        controller.onBackgroundForTest(nowMs = 1_000L, config = enabled, immediateLock = false)
        assertFalse(controller.state.value.isLocked)

        controller.onForegroundForTest(nowMs = 1_000L + (5 * minute) - 1L, config = enabled)
        assertFalse(controller.state.value.isLocked)

        controller.onBackgroundForTest(nowMs = 2_000L, config = enabled, immediateLock = false)
        controller.onForegroundForTest(nowMs = 2_000L + 5 * minute, config = enabled)
        assertTrue(controller.state.value.isLocked)
        assertEquals(2_000L + 5 * minute, controller.state.value.lockedAtMs)
    }

    @Test
    fun immediateTimeoutLocksWheneverBackgrounded() {
        val config = enabled.copy(timeoutMinutes = 0)
        val controller = AppLockController(clock = { 0L })
        controller.bindAccount("acct-a", config)
        controller.onBackgroundForTest(nowMs = 100L, config = config, immediateLock = false)
        controller.onForegroundForTest(nowMs = 101L, config = config)
        assertTrue(controller.state.value.isLocked)
    }

    @Test
    fun disabledSwitchNeverLocks() {
        val disabled = AppLockConfig(enabled = false, timeoutMinutes = 0, lockOnInactive = true)
        val controller = AppLockController(clock = { 0L })
        controller.bindAccount("acct-a", disabled)
        controller.onBackgroundForTest(nowMs = 100L, config = disabled, immediateLock = true)
        controller.onForegroundForTest(nowMs = 100L + 24 * 60 * minute, config = disabled)
        assertFalse(controller.state.value.isLocked)
        assertNull(controller.state.value.unlockBlocked)
    }

    @Test
    fun lockOnInactiveImmediatelyLocksOnBackground() {
        val config = enabled.copy(lockOnInactive = true)
        val controller = AppLockController(clock = { 0L })
        controller.bindAccount("acct-a", config)
        controller.onBackgroundForTest(nowMs = 500L, config = config, immediateLock = true)
        assertTrue(controller.state.value.isLocked)
        assertEquals(500L, controller.state.value.lockedAtMs)
    }

    @Test
    fun accountSwitchRelocksAndLogoutResets() {
        val controller = AppLockController(clock = { 0L })
        controller.bindAccount("acct-a", enabled)
        assertFalse(controller.state.value.isLocked)

        controller.bindAccount("acct-b", enabled)
        assertTrue(controller.state.value.isLocked)
        assertEquals("acct-b", controller.state.value.boundAccountId)

        controller.handleLogout()
        assertFalse(controller.state.value.isLocked)
        assertEquals("acct-b", controller.state.value.boundAccountId)

        // 同账号重新登录不重锁
        controller.bindAccount("acct-b", enabled)
        assertFalse(controller.state.value.isLocked)
    }

    @Test
    fun unlockWithoutFragmentActivityFailsUnavailableInsteadOfCrashing() {
        val controller = AppLockController(clock = { 0L })
        controller.bindAccount("acct-a", enabled)
        controller.onBackgroundForTest(nowMs = 100L, config = enabled, immediateLock = true)
        assertTrue(controller.state.value.isLocked)
        var result: AppLockBlock? = null
        controller.unlock(activity = null) { result = it }
        assertTrue(controller.state.value.isLocked)
        assertEquals(AppLockBlock.Unavailable, controller.state.value.unlockBlocked)
        assertEquals(AppLockBlock.Unavailable, result)
    }
}

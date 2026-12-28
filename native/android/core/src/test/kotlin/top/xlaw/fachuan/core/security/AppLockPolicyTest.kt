package top.xlaw.fachuan.core.security

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** [AppLockPolicy] 纯状态机单测（对齐 Apple `BiometricLockController` 语义）。 */
class AppLockPolicyTest {
    private val minute = AppLockPolicy.MINUTE_MS

    @Test
    fun disabledSwitchNeverLocksEvenAfterLongBackground() {
        val backgrounded = AppLockPolicy.onBackground(
            state = AppLockState(),
            nowMs = 0L,
            enabled = false,
            immediateLock = true,
        )
        assertFalse(backgrounded.isLocked)
        assertFalse(
            AppLockPolicy.shouldLockOnResume(
                enabled = false,
                timeoutMinutes = 0,
                backgroundedAtMs = 0L,
                resumedAtMs = 24 * 60 * minute,
            ),
        )
        assertFalse(
            AppLockPolicy.onForeground(
                AppLockState(),
                nowMs = 10 * minute,
                enabled = false,
                timeoutMinutes = 0,
            ).isLocked,
        )
    }

    @Test
    fun immediateTimeoutLocksOnResumeWheneverBackgrounded() {
        assertTrue(
            AppLockPolicy.shouldLockOnResume(
                enabled = true,
                timeoutMinutes = 0,
                backgroundedAtMs = 1_000L,
                resumedAtMs = 1_001L,
            ),
        )
        val locked = AppLockPolicy.onForeground(
            state = AppLockState(backgroundedAtMs = 1_000L),
            nowMs = 1_001L,
            enabled = true,
            timeoutMinutes = 0,
        )
        assertTrue(locked.isLocked)
        assertEquals(1_001L, locked.lockedAtMs)
        assertNull(locked.backgroundedAtMs)
    }

    @Test
    fun fiveMinuteBoundaryDoesNotLockBeforeThresholdButLocksAtThreshold() {
        val start = 10 * minute
        assertFalse(
            AppLockPolicy.shouldLockOnResume(
                enabled = true,
                timeoutMinutes = 5,
                backgroundedAtMs = start,
                resumedAtMs = start + (5 * minute) - 6_000L, // 4.9 分钟
            ),
        )
        assertTrue(
            AppLockPolicy.shouldLockOnResume(
                enabled = true,
                timeoutMinutes = 5,
                backgroundedAtMs = start,
                resumedAtMs = start + 5 * minute, // 5.0 分钟
            ),
        )
        val below = AppLockPolicy.onForeground(
            state = AppLockState(backgroundedAtMs = start),
            nowMs = start + (5 * minute) - 1L,
            enabled = true,
            timeoutMinutes = 5,
        )
        assertFalse(below.isLocked)
        assertNull(below.backgroundedAtMs)
        val at = AppLockPolicy.onForeground(
            state = AppLockState(backgroundedAtMs = start),
            nowMs = start + 5 * minute,
            enabled = true,
            timeoutMinutes = 5,
        )
        assertTrue(at.isLocked)
    }

    @Test
    fun missingBackgroundedAtNeverLocks() {
        assertFalse(
            AppLockPolicy.shouldLockOnResume(
                enabled = true,
                timeoutMinutes = 0,
                backgroundedAtMs = null,
                resumedAtMs = 100 * minute,
            ),
        )
        val state = AppLockPolicy.onForeground(
            state = AppLockState(),
            nowMs = 100 * minute,
            enabled = true,
            timeoutMinutes = 0,
        )
        assertFalse(state.isLocked)
    }

    @Test
    fun unlockSucceededClearsLockAndBlock() {
        val locked = AppLockState(
            isLocked = true,
            lockedAtMs = 1_000L,
            unlockBlocked = AppLockBlock.Denied,
            boundAccountId = "acct-a",
        )
        val unlocked = AppLockPolicy.unlockSucceeded(locked)
        assertFalse(unlocked.isLocked)
        assertNull(unlocked.lockedAtMs)
        assertNull(unlocked.unlockBlocked)
        assertEquals("acct-a", unlocked.boundAccountId)
    }

    @Test
    fun deniedAndUnavailableKeepLockedAndRecordBlock() {
        val locked = AppLockPolicy.lockNow(AppLockState(), nowMs = 5_000L)
        val denied = AppLockPolicy.unlockDenied(locked)
        assertTrue(denied.isLocked)
        assertEquals(AppLockBlock.Denied, denied.unlockBlocked)
        val unavailable = AppLockPolicy.unlockUnavailable(locked)
        assertTrue(unavailable.isLocked)
        assertEquals(AppLockBlock.Unavailable, unavailable.unlockBlocked)
        // 未锁定时不产生 block 噪声
        assertEquals(
            AppLockBlock.Denied,
            AppLockPolicy.unlockDenied(AppLockState()).unlockBlocked ?: AppLockBlock.Denied,
        )
        assertNull(AppLockPolicy.unlockDenied(AppLockState()).unlockBlocked)
        assertNull(AppLockPolicy.unlockUnavailable(AppLockState()).unlockBlocked)
    }

    @Test
    fun resetClearsAllLockFieldsButKeepsBoundAccountForChangeDetection() {
        val locked = AppLockState(
            isLocked = true,
            lockedAtMs = 9_000L,
            unlockBlocked = AppLockBlock.Unavailable,
            boundAccountId = "acct-a",
            backgroundedAtMs = 8_000L,
        )
        val reset = AppLockPolicy.reset(locked)
        assertFalse(reset.isLocked)
        assertNull(reset.lockedAtMs)
        assertNull(reset.unlockBlocked)
        assertNull(reset.backgroundedAtMs)
        assertEquals("acct-a", reset.boundAccountId)
        assertEquals(AppLockState(), AppLockPolicy.reset())
    }

    @Test
    fun logoutResetsThenLoginFromAnotherAccountRelocksWhenEnabled() {
        val loggedIn = AppLockPolicy.bindAccount(AppLockState(), "acct-a", enabled = true, nowMs = 1_000L)
        assertFalse(loggedIn.isLocked)
        assertEquals("acct-a", loggedIn.boundAccountId)

        val loggedOut = AppLockPolicy.handleLogout(loggedIn)
        assertFalse(loggedOut.isLocked)
        assertNull(loggedOut.lockedAtMs)
        assertEquals("acct-a", loggedOut.boundAccountId)

        val switched = AppLockPolicy.bindAccount(loggedOut, "acct-b", enabled = true, nowMs = 2_000L)
        assertTrue(switched.isLocked)
        assertEquals("acct-b", switched.boundAccountId)
        assertEquals(2_000L, switched.lockedAtMs)

        // 关闭开关时换号不锁
        val disabled = AppLockPolicy.bindAccount(loggedOut, "acct-b", enabled = false, nowMs = 2_000L)
        assertFalse(disabled.isLocked)
        assertEquals("acct-b", disabled.boundAccountId)
    }

    @Test
    fun bindAccountNullLogsOutAndSameAccountDoesNotRelock() {
        val loggedIn = AppLockPolicy.bindAccount(AppLockState(), "acct-a", enabled = true, nowMs = 1_000L)
        val loggedOut = AppLockPolicy.bindAccount(loggedIn, null, enabled = true, nowMs = 2_000L)
        assertFalse(loggedOut.isLocked)
        assertEquals("acct-a", loggedOut.boundAccountId)

        // 同账号重新登录不触发换号重锁
        val same = AppLockPolicy.bindAccount(loggedOut, "acct-a", enabled = true, nowMs = 3_000L)
        assertFalse(same.isLocked)
        assertEquals("acct-a", same.boundAccountId)
    }

    @Test
    fun immediateLockOnBackgroundAndTimeoutAreEquivalentlyStickyOnLockedState() {
        val bg = AppLockPolicy.onBackground(
            state = AppLockState(boundAccountId = "acct-a"),
            nowMs = 1_000L,
            enabled = true,
            immediateLock = true,
        )
        assertTrue(bg.isLocked)
        assertEquals(1_000L, bg.lockedAtMs)
        assertNull(bg.backgroundedAtMs)
        // 已锁定后再次回前台/超时不会覆盖锁定时间
        val again = AppLockPolicy.onForeground(bg, nowMs = 5 * minute, enabled = true, timeoutMinutes = 5)
        assertEquals(bg, again)
        val lockedAfter = AppLockPolicy.lockAfterTimeout(AppLockState(backgroundedAtMs = 1_000L), nowMs = 2_000L)
        assertTrue(lockedAfter.isLocked)
        assertEquals(2_000L, lockedAfter.lockedAtMs)
    }

    @Test
    fun immediateLockDisabledOnlyMarksBackgroundTime() {
        val bg = AppLockPolicy.onBackground(
            state = AppLockState(),
            nowMs = 3_000L,
            enabled = true,
            immediateLock = false,
        )
        assertFalse(bg.isLocked)
        assertEquals(3_000L, bg.backgroundedAtMs)
        // 再次进入后台不覆盖首次时间点
        val again = AppLockPolicy.onBackground(bg, nowMs = 4_000L, enabled = true, immediateLock = false)
        assertEquals(3_000L, again.backgroundedAtMs)
    }

    @Test
    fun timeoutOptionsAreImmediateOneFiveFifteen() {
        assertEquals(listOf(0, 1, 5, 15), AppLockPolicy.TIMEOUT_OPTIONS_MINUTES)
    }
}

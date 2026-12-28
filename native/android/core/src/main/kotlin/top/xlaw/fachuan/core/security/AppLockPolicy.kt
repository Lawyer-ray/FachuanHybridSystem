package top.xlaw.fachuan.core.security

/** 解锁失败原因：用户取消/拒绝可重试；硬件/凭证不可用需引导设置或退出登录。 */
enum class AppLockBlock {
    Denied,
    Unavailable,
}

/**
 * 应用锁状态机快照（纯数据，可 JVM 单测）。
 *
 * - [boundAccountId] 记录最近绑定的账号（登出后保留，用于识别「换号登录」并立即重锁）；
 * - [backgroundedAtMs] 进入后台的时间点，回前台按超时阈值判断是否锁定；
 * - [lockedAtMs] 触发锁定的时间点（仅观测/日志用）。
 */
data class AppLockState(
    val isLocked: Boolean = false,
    val lockedAtMs: Long? = null,
    val unlockBlocked: AppLockBlock? = null,
    val boundAccountId: String? = null,
    val backgroundedAtMs: Long? = null,
)

/** 生物识别锁纯状态机（对齐 Apple `BiometricLockController` / `PrivacyShieldState` 语义）。 */
object AppLockPolicy {
    const val MINUTE_MS: Long = 60_000L

    /** 设置页可选超时档位（分钟；0 表示立即）。 */
    val TIMEOUT_OPTIONS_MINUTES: List<Int> = listOf(0, 1, 5, 15)

    /**
     * 回前台是否应锁定：
     * - 关闭开关、无后台时间点 → 不锁；
     * - 超时 <= 0（立即）→ 有后台记录即锁；
     * - 否则后台停留 >= timeoutMinutes 分钟才锁。
     */
    fun shouldLockOnResume(
        enabled: Boolean,
        timeoutMinutes: Int,
        backgroundedAtMs: Long?,
        resumedAtMs: Long,
    ): Boolean {
        if (!enabled) return false
        if (backgroundedAtMs == null) return false
        if (timeoutMinutes <= 0) return true
        return resumedAtMs - backgroundedAtMs >= timeoutMinutes.toLong() * MINUTE_MS
    }

    /** 记录进入后台；[immediateLock] 为 true（lockOnInactive）时立刻锁定。 */
    fun onBackground(state: AppLockState, nowMs: Long, enabled: Boolean, immediateLock: Boolean): AppLockState {
        if (!enabled) return reset(state)
        val marked = if (state.backgroundedAtMs == null) state.copy(backgroundedAtMs = nowMs) else state
        return if (immediateLock) lockNow(marked, nowMs) else marked
    }

    /** 回前台：未锁且超过阈值则锁定；否则清掉后台时间点。 */
    fun onForeground(state: AppLockState, nowMs: Long, enabled: Boolean, timeoutMinutes: Int): AppLockState {
        if (!enabled) return reset(state)
        if (state.isLocked) return state
        return if (shouldLockOnResume(enabled, timeoutMinutes, state.backgroundedAtMs, nowMs)) {
            lockNow(state, nowMs)
        } else {
            state.copy(backgroundedAtMs = null)
        }
    }

    /** 立即锁定（保留当前背景时间点由调用方决定；这里清掉背景时间点避免重复触发）。 */
    fun lockNow(state: AppLockState, nowMs: Long): AppLockState {
        if (state.isLocked) return state
        return state.copy(
            isLocked = true,
            lockedAtMs = nowMs,
            unlockBlocked = null,
            backgroundedAtMs = null,
        )
    }

    /** 超时到达后的锁定（与 [lockNow] 同语义，单独命名便于状态迁移可读性）。 */
    fun lockAfterTimeout(state: AppLockState, nowMs: Long): AppLockState = lockNow(state, nowMs)

    fun unlockSucceeded(state: AppLockState): AppLockState = state.copy(
        isLocked = false,
        lockedAtMs = null,
        unlockBlocked = null,
        backgroundedAtMs = null,
    )

    fun unlockDenied(state: AppLockState): AppLockState = if (state.isLocked) {
        state.copy(unlockBlocked = AppLockBlock.Denied)
    } else {
        state
    }

    fun unlockUnavailable(state: AppLockState): AppLockState = if (state.isLocked) {
        state.copy(unlockBlocked = AppLockBlock.Unavailable)
    } else {
        state
    }

    /** 关闭开关/手动重置：清空锁与提示，保留最近绑定账号用于换号判定。 */
    fun reset(state: AppLockState): AppLockState = AppLockState(boundAccountId = state.boundAccountId)

    fun reset(): AppLockState = AppLockState()

    /** 登出：已无敏感内容 → 解除锁定；保留最近账号 id，换号登录时能识别为账号变更。 */
    fun handleLogout(state: AppLockState): AppLockState = AppLockState(boundAccountId = state.boundAccountId)

    /**
     * 绑定当前登录账号：
     * - accountId 为空 → [handleLogout]；
     * - 关闭开关 → 重置并记录账号；
     * - 已有旧账号且账号变化且开启 → 立即重锁（防跨号泄露）；
     * - 首次绑定/同账号 → 保留当前锁态。
     */
    fun bindAccount(state: AppLockState, accountId: String?, enabled: Boolean, nowMs: Long): AppLockState {
        if (accountId.isNullOrBlank()) return handleLogout(state)
        val previous = state.boundAccountId
        if (!enabled) return reset(state).copy(boundAccountId = accountId)
        val accountChanged = previous != null && previous != accountId
        return if (accountChanged) {
            state.copy(
                isLocked = true,
                lockedAtMs = nowMs,
                unlockBlocked = null,
                boundAccountId = accountId,
                backgroundedAtMs = null,
            )
        } else {
            state.copy(boundAccountId = accountId)
        }
    }
}

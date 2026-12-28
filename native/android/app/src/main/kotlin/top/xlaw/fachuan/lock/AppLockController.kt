package top.xlaw.fachuan.lock

import android.app.Activity
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import top.xlaw.fachuan.core.security.AppLockBlock
import top.xlaw.fachuan.core.security.AppLockPolicy
import top.xlaw.fachuan.core.security.AppLockState

/** 根层订阅的三个生物识别锁设置字段切片（避免其它设置变动触发锁相关重组/副作用）。 */
data class AppLockConfig(
    val enabled: Boolean = false,
    val timeoutMinutes: Int = 5,
    val lockOnInactive: Boolean = false,
)

/**
 * 进程级生物识别锁控制器（对齐 Apple `BiometricLockController` 语义）。
 *
 * 状态迁移全部委托给 core 纯状态机 [AppLockPolicy]（可 JVM 单测）；本类只负责：
 * - 持有 `StateFlow<AppLockState>` 作为 Compose 唯一状态源；
 * - 用 `androidx.biometric.BiometricPrompt` 发起真实解锁（生物识别 + 设备凭证兜底）；
 * - 把系统回调映射为状态机迁移，任何构造/调用异常统一降级为 `Unavailable`（绝不让真机/单测崩）。
 *
 * 前后台监听由 `FachuanRoot` 的 `Application.ActivityLifecycleCallbacks` 驱动：
 * 活动计数归零调 [onBackground]，从 0→1 调 [onForeground]。
 */
class AppLockController(private val clock: () -> Long = System::currentTimeMillis) {
    private val _state = MutableStateFlow(AppLockState())

    /** 当前锁状态（Compose `collectAsStateWithLifecycle` 消费）。 */
    val state: StateFlow<AppLockState> = _state.asStateFlow()

    @Volatile
    private var authenticating: Boolean = false

    /**
     * 绑定当前登录账号：
     * - accountId 为空（登出）→ 重置为未锁（已无敏感内容），保留旧账号 id 用于识别换号；
     * - 账号变化且开启生物识别锁 → 立即重锁，防止跨号泄露；
     * - 同账号/首次绑定 → 仅记录账号。
     */
    fun bindAccount(accountId: String?, config: AppLockConfig) {
        _state.value = AppLockPolicy.bindAccount(
            state = _state.value,
            accountId = accountId,
            enabled = config.enabled,
            nowMs = clock(),
        )
    }

    /** 进入后台：记录时间点；`immediateLock`（lockOnInactive）为 true 时立即锁定。 */
    fun onBackground(nowMs: Long = clock(), config: AppLockConfig, immediateLock: Boolean = config.lockOnInactive) {
        _state.value = AppLockPolicy.onBackground(
            state = _state.value,
            nowMs = nowMs,
            enabled = config.enabled,
            immediateLock = immediateLock,
        )
    }

    /** 回到前台：按超时阈值判断是否锁定（关闭开关时重置）。 */
    fun onForeground(nowMs: Long = clock(), config: AppLockConfig) {
        _state.value = AppLockPolicy.onForeground(
            state = _state.value,
            nowMs = nowMs,
            enabled = config.enabled,
            timeoutMinutes = config.timeoutMinutes,
        )
    }

    /** 立即锁定（供设置/调试入口调用）。 */
    fun lockNow(nowMs: Long = clock()) {
        _state.value = AppLockPolicy.lockNow(_state.value, nowMs)
    }

    /** 关闭开关/手动重置（保留最近绑定账号用于换号检测）。 */
    fun reset() {
        _state.value = AppLockPolicy.reset(_state.value)
    }

    /** 登出：解除遮罩并清空锁定字段（保留最近绑定账号 id）。 */
    fun handleLogout() {
        _state.value = AppLockPolicy.handleLogout(_state.value)
    }

    internal fun onForegroundForTest(nowMs: Long, config: AppLockConfig) {
        onForeground(nowMs = nowMs, config = config)
    }

    internal fun onBackgroundForTest(nowMs: Long, config: AppLockConfig, immediateLock: Boolean) {
        onBackground(nowMs = nowMs, config = config, immediateLock = immediateLock)
    }

    /**
     * 发起系统生物识别/设备凭证解锁（`BIOMETRIC_WEAK | DEVICE_CREDENTIAL`）。
     *
     * - 未锁或正在认证时重复调用直接忽略；
     * - 非 [FragmentActivity] 宿主、`BiometricManager.canAuthenticate` 不成功、或 BiometricPrompt
     *   构造/调用任何异常 → [AppLockPolicy.unlockUnavailable] 并回调 `Unavailable`；
     * - 成功 → [AppLockPolicy.unlockSucceeded]；
     * - 取消/拒绝类错误 → [AppLockPolicy.unlockDenied]（可重试）；
     * - 硬件不存在/无录入/无设备凭证/永久锁定 → [AppLockPolicy.unlockUnavailable]；
     * - 单次指纹不匹配（`onAuthenticationFailed`）不判死，等系统最终 error/success 回调。
     */
    fun unlock(activity: Activity?, onResult: (AppLockBlock?) -> Unit = {}) {
        if (!_state.value.isLocked || authenticating) return
        if (activity !is FragmentActivity) {
            failUnavailable(onResult)
            return
        }
        val allowedAuthenticators = BiometricManager.Authenticators.BIOMETRIC_WEAK or
            BiometricManager.Authenticators.DEVICE_CREDENTIAL
        val canAuthenticate = runCatching {
            BiometricManager.from(activity).canAuthenticate(allowedAuthenticators) ==
                BiometricManager.BIOMETRIC_SUCCESS
        }.getOrDefault(false)
        if (!canAuthenticate) {
            failUnavailable(onResult)
            return
        }
        authenticating = true
        val started = runCatching {
            val callback = object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    authenticating = false
                    _state.value = AppLockPolicy.unlockSucceeded(_state.value)
                    onResult(null)
                }

                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                    authenticating = false
                    when (errorCode) {
                        BiometricPrompt.ERROR_HW_NOT_PRESENT,
                        BiometricPrompt.ERROR_HW_UNAVAILABLE,
                        BiometricPrompt.ERROR_NO_BIOMETRICS,
                        BiometricPrompt.ERROR_NO_DEVICE_CREDENTIAL,
                        BiometricPrompt.ERROR_LOCKOUT_PERMANENT,
                        BiometricPrompt.ERROR_SECURITY_UPDATE_REQUIRED,
                        -> {
                            _state.value = AppLockPolicy.unlockUnavailable(_state.value)
                            onResult(AppLockBlock.Unavailable)
                        }

                        else -> {
                            // ERROR_NEGATIVE_BUTTON / ERROR_USER_CANCELED / ERROR_CANCELED / 其它可重试失败
                            _state.value = AppLockPolicy.unlockDenied(_state.value)
                            onResult(AppLockBlock.Denied)
                        }
                    }
                }

                override fun onAuthenticationFailed() {
                    // 单次比对失败系统仍允许重试，不迁移状态，等最终 error/success。
                }
            }
            val prompt = BiometricPrompt(activity, ContextCompat.getMainExecutor(activity), callback)
            val promptInfo = BiometricPrompt.PromptInfo.Builder()
                .setTitle("解锁法穿SI Copilot")
                .setSubtitle("验证身份以继续查看案件内容")
                .setAllowedAuthenticators(allowedAuthenticators)
                .build()
            prompt.authenticate(promptInfo)
        }
        if (started.isFailure) {
            failUnavailable(onResult)
        }
    }

    private fun failUnavailable(onResult: (AppLockBlock?) -> Unit) {
        authenticating = false
        _state.value = AppLockPolicy.unlockUnavailable(_state.value)
        onResult(AppLockBlock.Unavailable)
    }
}

package top.xlaw.fachuan.ui.theme

import android.content.ContentResolver
import android.database.ContentObserver
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import androidx.compose.animation.core.AnimationSpec
import androidx.compose.animation.core.snap
import androidx.compose.animation.core.tween
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext

/**
 * 降低动效（Reduce Motion / 系统「移除动画」）辅助。
 *
 * Android 系统设置 `Settings.Global.ANIMATOR_DURATION_SCALE == 0` 时表示关闭动画；
 * Compose 的 `animate*AsState` 自身会遵循 `MotionDurationScale`，但显式 tween/自定义时长与
 * 不可动画的 alpha 渐变需要在调用方用本文件的 helper 把时长归零（避免「淡入 160ms」在
 * 无障碍「移除动画」下仍然生效）。
 *
 * 纯函数 [MotionPolicy.durationMillis] / [MotionPolicy.isReducedMotion] 可在 JVM 单测直接断言
 * （见 `ThemeAndMotionTest`）；`ShellScreen` 的 Web Tab 160ms 淡入已接 `motionTweenSpec(160)`，
 * 系统「移除动画」时 duration=0 直接到终态。
 */
internal object MotionPolicy {
    /**
     * 把基准时长按系统动画缩放换算成实际毫秒：
     * 缩放 <= 0（系统「移除动画」）→ 0；非有限值按 0 处理；正数按比例并至少 1ms。
     */
    fun durationMillis(baseMillis: Int, scale: Float): Int {
        if (baseMillis <= 0) return 0
        if (!scale.isFinite() || scale <= 0f) return 0
        return (baseMillis * scale).toInt().coerceAtLeast(1)
    }

    /** 系统是否处于「移除动画」状态。 */
    fun isReducedMotion(scale: Float): Boolean = !scale.isFinite() || scale <= 0f

    /** 给定基准时长与缩放是否应直接跳到终态（`snap()`），不再播放 tween。 */
    fun usesSnap(baseMillis: Int, scale: Float): Boolean = durationMillis(baseMillis, scale) <= 0
}

/** 当前系统的动画时长缩放（读 `Settings.Global.ANIMATOR_DURATION_SCALE`，失败回落 1.0）。 */
fun readAnimatorDurationScale(resolver: ContentResolver): Float = runCatching {
    Settings.Global.getFloat(resolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f)
}.getOrDefault(1f)

/** 可观察的系统动画缩放：设置变化（用户切换「移除动画」）时触发重组。 */
@Composable
fun rememberMotionDurationScale(): Float {
    val context = LocalContext.current
    val resolver = context.contentResolver
    var scale by remember(resolver) { mutableStateOf(readAnimatorDurationScale(resolver)) }
    DisposableEffect(resolver) {
        val observer = object : ContentObserver(Handler(Looper.getMainLooper())) {
            override fun onChange(selfChange: Boolean) {
                scale = readAnimatorDurationScale(resolver)
            }
        }
        runCatching {
            resolver.registerContentObserver(
                Settings.Global.getUriFor(Settings.Global.ANIMATOR_DURATION_SCALE),
                false,
                observer,
            )
        }
        onDispose { runCatching { resolver.unregisterContentObserver(observer) } }
    }
    return scale
}

/** 生成遵循系统动画缩放的动画规格（「移除动画」时返回 [snap]，直接到终态；否则按缩放后的 tween）。 */
@Composable
fun motionTweenSpec(baseMillis: Int): AnimationSpec<Float> {
    val scale = rememberMotionDurationScale()
    return remember(scale, baseMillis) {
        val millis = MotionPolicy.durationMillis(baseMillis, scale)
        if (millis <= 0) snap() else tween(durationMillis = millis)
    }
}

/** 系统「移除动画」时为 true，供调用方跳过一次性入场/闪烁动画。 */
@Composable
fun rememberReducedMotion(): Boolean = MotionPolicy.isReducedMotion(rememberMotionDurationScale())

package top.xlaw.fachuan.debug

import android.app.Activity
import android.content.Context
import android.hardware.display.DisplayManager
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.view.FrameMetrics
import android.view.Window
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.util.WeakHashMap
import kotlin.math.round
import kotlin.math.roundToLong

/** 按当前 UI 状态标签分桶统计的实时掉帧汇总（基于 Android SDK `Window.OnFrameMetricsAvailableListener`，零依赖）。 */
data class DebugJankSummary(
    val totalFrames: Long = 0L,
    val jankyFrames: Long = 0L,
    val frozenFrames: Long = 0L,
    val worstFrameMs: Int = 0,
    val stateJanks: Map<String, Long> = emptyMap(),
    val refreshRateHz: Float = 60f,
    val jankThresholdMs: Double = 16.67,
) {
    val jankPercent: Double
        get() = if (totalFrames == 0L) 0.0 else (jankyFrames * 100.0) / totalFrames
}

/**
 * 按刷新率计算 jank 单帧预算（纳秒）。
 *
 * 60Hz → 16_666_667ns，120Hz → 8_333_333ns。刷新率非法（<=0 / NaN / ∞）时回退
 * [JANK_THRESHOLD_NS]（60Hz 兼容值 16_670_000ns）。
 */
internal fun jankThresholdNsForRefreshRate(refreshRateHz: Float): Long {
    if (!refreshRateHz.isFinite() || refreshRateHz <= 0f) return DebugJankTracker.DEFAULT_JANK_THRESHOLD_NS
    return (1_000_000_000.0 / refreshRateHz).roundToLong()
}

object DebugJankTracker {
    internal const val DEFAULT_JANK_THRESHOLD_NS = 16_670_000L
    internal const val DEFAULT_REFRESH_RATE_HZ = 60f
    private const val FROZEN_THRESHOLD_NS = 700_000_000L

    private val lock = Any()
    private val listeners = WeakHashMap<Window, Window.OnFrameMetricsAvailableListener>()
    private val handlerThread by lazy {
        HandlerThread("fachuan-debug-jank").apply { start() }
    }
    private val metricsHandler by lazy { Handler(handlerThread.looper) }

    private var displayListener: DisplayManager.DisplayListener? = null
    private var displayManager: DisplayManager? = null

    @Volatile
    private var currentStateLabel: String = "login"

    /**
     * 设备刷新率在 [attach] 时读取一次（API 30+ 优先 `activity.display?.refreshRate`，
     * 否则 `windowManager.defaultDisplay.refreshRate`），此后通过
     * `DisplayManager.DisplayListener` 实时跟随显示模式变化（如 60↔120Hz 动态切换）；
     * attach 注册 / detach 注销。[detach] 不重置（设备属性）。
     */
    @Volatile
    private var refreshRateHz: Float = DEFAULT_REFRESH_RATE_HZ

    @Volatile
    private var activeThresholdNs: Long = DEFAULT_JANK_THRESHOLD_NS

    private var totalFrames = 0L
    private var jankyFrames = 0L
    private var frozenFrames = 0L
    private var worstFrameMs = 0
    private val stateJanks = LinkedHashMap<String, Long>()

    private val _summary = MutableStateFlow(DebugJankSummary())
    val summary: StateFlow<DebugJankSummary> = _summary.asStateFlow()

    fun updateStateLabel(snapshot: DebugShellSnapshot?, streaming: Boolean) {
        currentStateLabel = if (snapshot == null) {
            "login"
        } else {
            buildString {
                append(snapshot.selectedTab)
                append(if (snapshot.twoPane) "/2P" else "/1P")
                if (streaming) append("/SSE")
                if (snapshot.drawerOpen) append("/Drawer")
            }
        }
    }

    fun attach(activity: Activity) {
        val window = activity.window ?: return
        synchronized(lock) {
            if (listeners.containsKey(window)) return
            val listener = Window.OnFrameMetricsAvailableListener { _, frameMetrics, _ ->
                val totalNs = frameMetrics.getMetric(FrameMetrics.TOTAL_DURATION)
                if (totalNs > 0L) {
                    recordFrame(totalNs, currentStateLabel)
                }
            }
            val attached = runCatching {
                window.addOnFrameMetricsAvailableListener(listener, metricsHandler)
                listeners[window] = listener
                val rate = readRefreshRate(activity)
                if (rate > 0f) {
                    refreshRateHz = rate
                    activeThresholdNs = jankThresholdNsForRefreshRate(rate)
                    _summary.value = buildSummary()
                }
            }.isSuccess
            if (attached) registerDisplayListenerLocked(activity)
        }
    }

    fun detach(activity: Activity) {
        synchronized(lock) {
            val window = activity.window
            if (window != null) {
                val listener = listeners.remove(window)
                if (listener != null) {
                    runCatching { window.removeOnFrameMetricsAvailableListener(listener) }
                }
            }
            unregisterDisplayListenerLocked()
        }
    }

    private fun registerDisplayListenerLocked(activity: Activity) {
        if (displayListener != null) return
        val dm = activity.getSystemService(Context.DISPLAY_SERVICE) as? DisplayManager ?: return
        val listener = object : DisplayManager.DisplayListener {
            override fun onDisplayAdded(displayId: Int) = Unit

            override fun onDisplayRemoved(displayId: Int) = Unit

            override fun onDisplayChanged(displayId: Int) {
                val rate = runCatching { dm.getDisplay(displayId)?.refreshRate ?: 0f }
                    .getOrDefault(0f)
                onRefreshRateChanged(rate)
            }
        }
        runCatching {
            dm.registerDisplayListener(listener, metricsHandler)
            displayListener = listener
            displayManager = dm
        }
    }

    private fun unregisterDisplayListenerLocked() {
        val listener = displayListener
        val dm = displayManager
        displayListener = null
        displayManager = null
        if (listener != null && dm != null) {
            runCatching { dm.unregisterDisplayListener(listener) }
        }
    }

    /**
     * 刷新率变化时实时更新阈值与 summary 口径；非法值忽略，同值跳过，不清计数。
     * DisplayListener 回调与本方法和纯逻辑测试共用同一入口。
     */
    internal fun onRefreshRateChanged(rateHz: Float) {
        if (!rateHz.isFinite() || rateHz <= 0f) return
        synchronized(lock) {
            if (rateHz == refreshRateHz) return
            refreshRateHz = rateHz
            activeThresholdNs = jankThresholdNsForRefreshRate(rateHz)
            _summary.value = buildSummary()
        }
    }

    @Suppress("DEPRECATION")
    private fun readRefreshRate(activity: Activity): Float {
        val apiRate = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            activity.display?.refreshRate ?: 0f
        } else {
            0f
        }
        val rate = if (apiRate.isFinite() && apiRate > 0f) {
            apiRate
        } else {
            runCatching { activity.windowManager.defaultDisplay.refreshRate }.getOrDefault(0f)
        }
        return if (rate.isFinite() && rate > 0f) rate else 0f
    }

    /** 仅供测试注入刷新率；重置阈值与 summary 口径，不修改计数。 */
    internal fun setRefreshRateForTest(rateHz: Float) {
        synchronized(lock) {
            refreshRateHz = if (rateHz.isFinite() && rateHz > 0f) rateHz else DEFAULT_REFRESH_RATE_HZ
            activeThresholdNs = jankThresholdNsForRefreshRate(refreshRateHz)
            _summary.value = buildSummary()
        }
    }

    internal fun recordFrame(durationNs: Long, stateLabel: String, thresholdNs: Long = activeThresholdNs) {
        val durationMs = (durationNs / 1_000_000L).toInt()
        synchronized(lock) {
            totalFrames += 1L
            if (durationMs > worstFrameMs) worstFrameMs = durationMs
            if (durationNs >= thresholdNs) {
                jankyFrames += 1L
                stateJanks[stateLabel] = (stateJanks[stateLabel] ?: 0L) + 1L
            }
            if (durationNs >= FROZEN_THRESHOLD_NS) {
                frozenFrames += 1L
            }
            _summary.value = buildSummary()
        }
    }

    /** 只清计数；刷新率与阈值是设备口径，保持不变。 */
    fun reset() {
        synchronized(lock) {
            totalFrames = 0L
            jankyFrames = 0L
            frozenFrames = 0L
            worstFrameMs = 0
            stateJanks.clear()
            _summary.value = buildSummary()
        }
    }

    private fun buildSummary(): DebugJankSummary = DebugJankSummary(
        totalFrames = totalFrames,
        jankyFrames = jankyFrames,
        frozenFrames = frozenFrames,
        worstFrameMs = worstFrameMs,
        stateJanks = stateJanks.toMap(),
        refreshRateHz = refreshRateHz,
        jankThresholdMs = activeThresholdNs / 1_000_000.0,
    )

    fun formatJson(): String {
        val s = _summary.value
        return buildJsonObject {
            put("ok", true)
            put("totalFrames", s.totalFrames)
            put("jankyFrames", s.jankyFrames)
            put("frozenFrames", s.frozenFrames)
            put("jankPercent", ((s.jankPercent * 100.0).toInt() / 100.0))
            put("worstFrameMs", s.worstFrameMs)
            put("refreshRateHz", round(s.refreshRateHz * 10.0) / 10.0)
            put("jankThresholdMs", round(s.jankThresholdMs * 100.0) / 100.0)
            put(
                "byState",
                buildJsonObject {
                    s.stateJanks.entries
                        .sortedByDescending { it.value }
                        .take(8)
                        .forEach { (k, v) -> put(k, v) }
                },
            )
        }.toString()
    }
}

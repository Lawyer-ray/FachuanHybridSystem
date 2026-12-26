package top.xlaw.fachuan.debug

import android.app.Activity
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

/** 按当前 UI 状态标签分桶统计的实时掉帧汇总（基于 Android SDK `Window.OnFrameMetricsAvailableListener`，零依赖）。 */
data class DebugJankSummary(
    val totalFrames: Long = 0L,
    val jankyFrames: Long = 0L,
    val frozenFrames: Long = 0L,
    val worstFrameMs: Int = 0,
    val stateJanks: Map<String, Long> = emptyMap(),
) {
    val jankPercent: Double
        get() = if (totalFrames == 0L) 0.0 else (jankyFrames * 100.0) / totalFrames
}

object DebugJankTracker {
    private const val JANK_THRESHOLD_NS = 16_670_000L
    private const val FROZEN_THRESHOLD_NS = 700_000_000L

    private val lock = Any()
    private val listeners = WeakHashMap<Window, Window.OnFrameMetricsAvailableListener>()
    private val handlerThread by lazy {
        HandlerThread("fachuan-debug-jank").apply { start() }
    }
    private val metricsHandler by lazy { Handler(handlerThread.looper) }

    @Volatile
    private var currentStateLabel: String = "login"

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
            runCatching {
                window.addOnFrameMetricsAvailableListener(listener, metricsHandler)
                listeners[window] = listener
            }
        }
    }

    fun detach(activity: Activity) {
        val window = activity.window ?: return
        synchronized(lock) {
            val listener = listeners.remove(window) ?: return
            runCatching { window.removeOnFrameMetricsAvailableListener(listener) }
        }
    }

    internal fun recordFrame(durationNs: Long, stateLabel: String) {
        val durationMs = (durationNs / 1_000_000L).toInt()
        synchronized(lock) {
            totalFrames += 1L
            if (durationMs > worstFrameMs) worstFrameMs = durationMs
            if (durationNs >= JANK_THRESHOLD_NS) {
                jankyFrames += 1L
                stateJanks[stateLabel] = (stateJanks[stateLabel] ?: 0L) + 1L
            }
            if (durationNs >= FROZEN_THRESHOLD_NS) {
                frozenFrames += 1L
            }
            _summary.value = DebugJankSummary(
                totalFrames = totalFrames,
                jankyFrames = jankyFrames,
                frozenFrames = frozenFrames,
                worstFrameMs = worstFrameMs,
                stateJanks = stateJanks.toMap(),
            )
        }
    }

    fun reset() {
        synchronized(lock) {
            totalFrames = 0L
            jankyFrames = 0L
            frozenFrames = 0L
            worstFrameMs = 0
            stateJanks.clear()
            _summary.value = DebugJankSummary()
        }
    }

    fun formatJson(): String {
        val s = _summary.value
        return buildJsonObject {
            put("ok", true)
            put("totalFrames", s.totalFrames)
            put("jankyFrames", s.jankyFrames)
            put("frozenFrames", s.frozenFrames)
            put("jankPercent", ((s.jankPercent * 100.0).toInt() / 100.0))
            put("worstFrameMs", s.worstFrameMs)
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

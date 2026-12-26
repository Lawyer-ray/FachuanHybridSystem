package top.xlaw.fachuan.debug

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import kotlin.math.sqrt

/**
 * 仅 Debug 变体：参考 Square Seismic 思路的零依赖摇一摇监听器。
 * 仅在 Activity 前台 Resumed 期间注册加速度传感器，后台零耗电；支持在未登录/登录页免 adb 摇出调试台。
 */
internal class DebugShakeDetector(private val onShake: () -> Unit) : SensorEventListener {
    private var sensorManager: SensorManager? = null
    private var registered = false
    private var lastTriggerMs = 0L

    fun start(context: Context) {
        if (registered) return
        val manager = context.getSystemService(SensorManager::class.java) ?: return
        val accel = manager.getDefaultSensor(Sensor.TYPE_ACCELEROMETER) ?: return
        sensorManager = manager
        registered = manager.registerListener(this, accel, SensorManager.SENSOR_DELAY_UI)
    }

    fun stop() {
        if (!registered) return
        sensorManager?.unregisterListener(this)
        registered = false
    }

    override fun onSensorChanged(event: SensorEvent?) {
        val values = event?.values ?: return
        if (values.size < 3) return
        val gX = values[0] / SensorManager.GRAVITY_EARTH
        val gY = values[1] / SensorManager.GRAVITY_EARTH
        val gZ = values[2] / SensorManager.GRAVITY_EARTH
        val gForce = sqrt((gX * gX + gY * gY + gZ * gZ).toDouble())
        if (gForce >= SHAKE_THRESHOLD_G) {
            val now = System.currentTimeMillis()
            if (now - lastTriggerMs >= DEBOUNCE_MS) {
                lastTriggerMs = now
                onShake()
            }
        }
    }

    override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) = Unit

    companion object {
        private const val SHAKE_THRESHOLD_G = 2.6
        private const val DEBOUNCE_MS = 1_500L
    }
}

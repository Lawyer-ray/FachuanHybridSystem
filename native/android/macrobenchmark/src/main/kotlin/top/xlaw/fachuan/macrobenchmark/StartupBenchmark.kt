package top.xlaw.fachuan.macrobenchmark

import androidx.benchmark.macro.BaselineProfileMode
import androidx.benchmark.macro.CompilationMode
import androidx.benchmark.macro.FrameTimingMetric
import androidx.benchmark.macro.MacrobenchmarkScope
import androidx.benchmark.macro.StartupMode
import androidx.benchmark.macro.StartupTimingMetric
import androidx.benchmark.macro.junit4.MacrobenchmarkRule
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.uiautomator.By
import androidx.test.uiautomator.UiDevice
import androidx.test.uiautomator.Until
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/**
 * 应用级 Macrobenchmark（J2 / QUALITY §5，对标 Now in Android `StartupBenchmark`）。
 *
 * 场景：
 * 1. [coldStartup]：冷启动到首帧（`StartupTimingMetric` + `StartupMode.COLD`，`CompilationMode.Partial`
 *    与 `CompilationMode.None` 对照 Baseline Profile 收益）；
 * 2. [loginScreenFrameTiming]：首屏渲染 + 输入框聚焦（`FrameTimingMetric` 采样首帧后滚动/输入帧耗时）。
 *
 * **需真机/模拟器运行**（API 28+；模拟器可用 `-gpu swiftshader_indirect`，真机数据为准）：
 * `./gradlew :macrobenchmark:connectedBenchmarkReleaseAndroidTest`。
 * 本仓库 CI 无设备，该模块不进入 `android-ci.yml`，仅发版前/性能专项手工运行；
 * 结果写 `macrobenchmark/build/outputs/benchmarkData/`，详见 README「测试」节。
 */
@RunWith(AndroidJUnit4::class)
class StartupBenchmark {
    @get:Rule
    val benchmarkRule = MacrobenchmarkRule()

    @Test
    fun coldStartup() {
        benchmarkRule.measureRepeated(
            packageName = PACKAGE_NAME,
            metrics = listOf(StartupTimingMetric()),
            compilationMode = CompilationMode.Partial(baselineProfileMode = BaselineProfileMode.UseIfAvailable),
            iterations = ITERATIONS,
            startupMode = StartupMode.COLD,
            setupBlock = {
                pressHome()
            },
        ) {
            startActivityAndWait()
            val device = UiDevice.getInstance(InstrumentationRegistry.getInstrumentation())
            device.wait(Until.hasObject(By.textContains("法穿")), TIMEOUT_MS)
        }
    }

    @Test
    fun coldStartupWithoutBaselineProfile() {
        benchmarkRule.measureRepeated(
            packageName = PACKAGE_NAME,
            metrics = listOf(StartupTimingMetric()),
            compilationMode = CompilationMode.None(),
            iterations = ITERATIONS,
            startupMode = StartupMode.COLD,
            setupBlock = {
                pressHome()
            },
        ) {
            startActivityAndWait()
            val device = UiDevice.getInstance(InstrumentationRegistry.getInstrumentation())
            device.wait(Until.hasObject(By.textContains("法穿")), TIMEOUT_MS)
        }
    }

    @Test
    fun loginScreenFrameTiming() {
        benchmarkRule.measureRepeated(
            packageName = PACKAGE_NAME,
            metrics = listOf(FrameTimingMetric()),
            compilationMode = CompilationMode.Partial(baselineProfileMode = BaselineProfileMode.UseIfAvailable),
            iterations = ITERATIONS,
            startupMode = StartupMode.WARM,
            setupBlock = {
                pressHome()
                startActivityAndWait()
                val device = UiDevice.getInstance(InstrumentationRegistry.getInstrumentation())
                device.wait(Until.hasObject(By.textContains("法穿")), TIMEOUT_MS)
            },
        ) {
            // 首屏稳定后模拟一次输入框点击（键盘/焦点动画帧采样）
            val device = UiDevice.getInstance(InstrumentationRegistry.getInstrumentation())
            device.findObject(By.clazz("android.widget.EditText"))?.click()
            Thread.sleep(SETTLE_MS)
        }
    }

    companion object {
        const val PACKAGE_NAME = "top.xlaw.fachuan"
        private const val ITERATIONS = 5
        private const val TIMEOUT_MS = 5_000L
        private const val SETTLE_MS = 500L
    }
}

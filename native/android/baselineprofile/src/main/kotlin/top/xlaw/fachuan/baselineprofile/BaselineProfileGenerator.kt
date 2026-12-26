package top.xlaw.fachuan.baselineprofile

import androidx.benchmark.macro.junit4.BaselineProfileRule
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.uiautomator.By
import androidx.test.uiautomator.UiDevice
import androidx.test.uiautomator.Until
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/**
 * 应用级 Baseline Profile 生成规则（J2 / QUALITY §5）。
 *
 * 场景覆盖（冷启路径）：
 * 1. 冷启动到首帧与登录页渲染（`FachuanApp.onCreate → startKoin → MainActivity → FachuanTheme → LoginScreen`）；
 * 2. 未登录态输入框/按钮（首帧后首屏交互）。
 *
 * **需真机/模拟器生成**（API 28+，`./gradlew :baselineprofile:generateBaselineProfile` 或连接设备后
 * `./gradlew :baselineprofile:connectedBenchmarkReleaseAndroidTest`）；本仓库 CI 无设备，
 * 该模块不进入 `android-ci.yml`，仅在带设备的 nightly / 发版前手工运行。生成结果回写
 * `app/src/release/generated/baselineProfiles/`（`saveInSrc = true` + `mergeIntoMain = true`），
 * 由 release 构建合并进 `assets/dexopt/baseline.prof`。
 *
 * 说明：当前仅覆盖无需登录的冷启首屏场景（离线、确定性强，不依赖后端与测试账号）。
 * Bot 空态 / 切会话 / 流式滚动 / 抽屉 / 设置等登录后场景，待测试账号注入机制（Debug `fachuan-debug://login`
 * 需 `run-as` 读 token，instrumentation 进程无法直接读取）后再补；详见 README「测试」节。
 */
@RunWith(AndroidJUnit4::class)
class BaselineProfileGenerator {
    @get:Rule
    val rule = BaselineProfileRule()

    @Test
    fun coldStartLoginScreen() {
        rule.collect(
            packageName = PACKAGE_NAME,
            includeInStartupProfile = true,
        ) {
            // 冷启：pressHome 后启动 Activity，BaselineProfileRule 会先杀进程再测量
            pressHome()
            startActivityAndWait()

            // 首屏渲染后等待布局与 Compose 首帧稳定（LoginScreen 根 Scaffold + 账号/密码输入框）
            val device = UiDevice.getInstance(InstrumentationRegistry.getInstrumentation())
            device.wait(Until.hasObject(By.textContains("法穿")), TIMEOUT_MS)
            Thread.sleep(SETTLE_MS)
        }
    }

    companion object {
        const val PACKAGE_NAME = "top.xlaw.fachuan"
        private const val TIMEOUT_MS = 5_000L
        private const val SETTLE_MS = 1_500L
    }
}

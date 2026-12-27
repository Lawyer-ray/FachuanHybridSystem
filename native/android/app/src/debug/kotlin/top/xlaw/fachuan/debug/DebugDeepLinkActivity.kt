package top.xlaw.fachuan.debug

import android.app.Activity
import android.os.Bundle

/**
 * 仅 Debug 变体：承接外部 `fachuan-debug://` 调试深链的独立 Activity。
 *
 * 安全边界（安全审计 C-02）：
 * - 主入口 [top.xlaw.fachuan.MainActivity] 是 LAUNCHER 且 `exported=true`，**不再消费**
 *   `fachuan-debug://`（第三方 App 可显式拉起主入口，不能作为调试指令入口）；
 * - 本 Activity 单独声明 `fachuan-debug://` intent-filter，由 [DebugBridge.handleDebugIntent]
 *   解析指令并走 [DebugAuthGuard.Entry.DEEP_LINK] 鉴权：**所有深链指令**均须携带
 *   `?token=<fachuan_debug_token>`（adb / Maestro 由 `dev-device.sh` 自动从设备读取注入）；
 * - 未授权或无效指令静默丢弃，不向调用方回传任何内容。
 */
class DebugDeepLinkActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        appDebugBridge.handleDebugIntent(this, intent)
        finish()
    }
}

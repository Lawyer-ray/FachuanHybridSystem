package top.xlaw.fachuan.debug

import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import top.xlaw.fachuan.BuildConfig

/**
 * 仅 Debug 变体广播接收器：供 `adb shell am broadcast -a <applicationId>.DEBUG --es cmd ...`
 * 同步驱动真机调试动作，并通过 Ordered Broadcast 的 `resultData` 直接把 JSON 响应回传给宿主机 stdout，
 * 无需 `adb logcat -c` 与 `sleep` 盲等。
 *
 * 安全边界（安全审计 C-02）：`exported=true` 是为兼容 adb shell（无应用签名，无法命中 signature 级权限）；
 * 所有写状态 / 驱动界面 / 注入内容的指令都必须携带 `--es token <files/fachuan_debug_token>`，
 * 只读白名单（`dump_state` / `ui_tree` / `web_probe` / `tap_tag(click=false)` / `jank(reset=false)`）免 token。
 */
class DebugCommandReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        if (!BuildConfig.DEBUG) return
        if (intent?.action != DebugCommandParser.ACTION_DEBUG) return
        val command = DebugCommandParser.parseFromIntent(intent)
        if (command == null) {
            Log.w(TAG, "忽略无效 Debug 广播指令")
            resultCode = Activity.RESULT_CANCELED
            resultData = """{"ok":false,"error":"invalid_command"}"""
            return
        }
        val token = DebugCommandParser.extractToken(intent)
        if (!DebugAuthGuard.authorizeExternal(context, command, token, DebugAuthGuard.Entry.BROADCAST)) {
            Log.w(TAG, "拒绝未授权的高危 Debug 指令: ${command::class.simpleName}")
            resultCode = Activity.RESULT_CANCELED
            resultData = """{"ok":false,"error":"unauthorized"}"""
            return
        }
        // 日志只打印指令类型，不打印账号密码或 token 等敏感参数
        Log.i(TAG, "收到 Debug 指令: ${command::class.simpleName}")

        // 进程内纯 UI 树/点击/掉帧查询无需依赖 DebugHost 协程订阅，直接在主线程快速结算
        if (command is DebugCommand.UiTree || command is DebugCommand.TapTag || command is DebugCommand.Jank) {
            val pending = goAsync()
            receiverScope.launch {
                try {
                    val json = withTimeoutOrNull(COMMAND_TIMEOUT_MS) {
                        when (command) {
                            DebugCommand.UiTree -> DebugUiTreeInspector.dumpJson()

                            is DebugCommand.TapTag -> DebugUiTreeInspector.findAndOptionalClickJson(
                                query = command.query,
                                performClick = command.performClick,
                            )

                            is DebugCommand.Jank -> {
                                if (command.reset) DebugJankTracker.reset()
                                DebugJankTracker.formatJson()
                            }

                            else -> """{"ok":false}"""
                        }
                    } ?: """{"ok":false,"error":"timeout"}"""
                    pending.resultCode = Activity.RESULT_OK
                    pending.resultData = json
                } finally {
                    pending.finish()
                }
            }
            return
        }

        val pending = goAsync()
        receiverScope.launch {
            try {
                val reply = withTimeoutOrNull(COMMAND_TIMEOUT_MS) {
                    DebugCommandBus.emitAndAwait(command)
                }
                if (reply != null) {
                    pending.resultCode = Activity.RESULT_OK
                    pending.resultData = reply
                } else {
                    pending.resultCode = Activity.RESULT_CANCELED
                    pending.resultData = """{"ok":false,"error":"timeout_or_host_not_ready"}"""
                }
            } finally {
                pending.finish()
            }
        }
    }

    companion object {
        private const val TAG = "FachuanDebug"
        private const val COMMAND_TIMEOUT_MS = 3_500L
        private val receiverScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    }
}

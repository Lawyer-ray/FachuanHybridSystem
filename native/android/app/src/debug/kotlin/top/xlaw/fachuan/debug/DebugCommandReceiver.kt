package top.xlaw.fachuan.debug

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import top.xlaw.fachuan.BuildConfig

/**
 * 仅 Debug 变体广播接收器：供 `adb shell am broadcast -a top.xlaw.fachuan.DEBUG --es cmd ...`
 * 直接驱动真机调试动作（无需手动操作多步 UI）。
 */
class DebugCommandReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        if (!BuildConfig.DEBUG) return
        if (intent?.action != DebugCommandParser.ACTION_DEBUG) return
        val command = DebugCommandParser.parseFromIntent(intent)
        if (command == null) {
            Log.w(TAG, "忽略无效 Debug 广播指令")
            return
        }
        // 日志只打印指令类型，不打印账号密码等敏感参数
        Log.i(TAG, "收到 Debug 指令: ${command::class.simpleName}")
        DebugCommandBus.emit(command)
    }

    companion object {
        private const val TAG = "FachuanDebug"
    }
}

package top.xlaw.fachuan.debug

import android.content.Context
import java.io.File
import java.security.MessageDigest
import java.security.SecureRandom

/**
 * 仅 Debug 变体：保护高危外部调试指令（`set_env` / `login` / `logout` / `clear_cache`），
 * 防止同机第三方 App 向 `exported=true` 的调试入口静默投递指令篡改后端地址或清除数据。
 *
 * - Token 首次启动时随机生成并写入私有目录 `files/fachuan_debug_token`（仅本应用与 `adb shell run-as` 可读）；
 * - 应用内 `DebugSheet` 直接走进程内总线，无需 token；
 * - 低危 UI/只读检查指令（`nav` / `mock` / `theme` / `hud` / `dump_state` / `web_probe` / `ui_tree` / `tap_tag`）
 *   允许 Maestro `openLink` 与无 token 的只读命令直接调用。
 */
object DebugAuthGuard {
    private const val TOKEN_FILE = "fachuan_debug_token"
    private val lock = Any()

    @Volatile
    private var cachedToken: String? = null

    fun ensureToken(context: Context): String {
        cachedToken?.let { return it }
        synchronized(lock) {
            cachedToken?.let { return it }
            val file = File(context.applicationContext.filesDir, TOKEN_FILE)
            val existing = runCatching {
                if (file.exists()) file.readText().trim().takeIf { it.length >= 16 } else null
            }.getOrNull()
            if (existing != null) {
                cachedToken = existing
                return existing
            }
            val bytes = ByteArray(16)
            SecureRandom().nextBytes(bytes)
            val created = bytes.joinToString("") { "%02x".format(it) }
            runCatching { file.writeText(created) }
            cachedToken = created
            return created
        }
    }

    fun isHighRisk(command: DebugCommand): Boolean = when (command) {
        is DebugCommand.Login,
        DebugCommand.Logout,
        is DebugCommand.SetEnv,
        is DebugCommand.ClearCache,
        -> true

        else -> false
    }

    fun authorizeExternal(context: Context, command: DebugCommand, providedToken: String?): Boolean {
        if (!isHighRisk(command)) return true
        val expected = ensureToken(context)
        return verifyToken(providedToken, expected)
    }

    internal fun verifyToken(providedToken: String?, expectedToken: String): Boolean {
        val provided = providedToken?.trim().orEmpty()
        if (provided.isEmpty() || expectedToken.isEmpty()) return false
        return MessageDigest.isEqual(
            provided.toByteArray(Charsets.UTF_8),
            expectedToken.toByteArray(Charsets.UTF_8),
        )
    }
}

package top.xlaw.fachuan.debug

import android.content.Context
import java.io.File
import java.security.MessageDigest
import java.security.SecureRandom

/**
 * 仅 Debug 变体：保护外部调试入口（广播接收器与 `fachuan-debug://` 独立 Activity）。
 *
 * 安全模型（安全审计 C-02）：
 * - Token 首次启动时随机生成并写入私有目录 `files/fachuan_debug_token`（仅本应用与 `adb shell run-as` 可读，
 *   写盘后收紧为仅属主可读写）；
 * - 应用内 `DebugSheet` 直接走进程内总线，无需 token；
 * - **广播入口**：所有写状态 / 可驱动界面 / 可注入内容的指令一律要求 token——`login`、`logout`、`set_env`、
 *   `clear_cache`、`nav`、`mock`、`share`、`deeplink`、`theme`、`hud`、`web_reload`、`expire_token`、
 *   `tap_tag(click=true)`、`jank(reset=true)`；只有纯只读的 `dump_state` / `ui_tree` / `web_probe` /
 *   `tap_tag(click=false)`（仅返回坐标）与 `jank(reset=false)` 免 token；
 * - **`fachuan-debug://` 深链入口**：独立 [DebugDeepLinkActivity] 承接，**所有指令**都要求 token（该入口
 *   可被同机任意 App 隐式拉起，不再允许免 token 投递）。
 */
object DebugAuthGuard {
    private const val TOKEN_FILE = "fachuan_debug_token"
    private val lock = Any()

    /** 外部入口来源：广播接收器（adb / 同机 App）与 `fachuan-debug://` 独立 Activity。 */
    enum class Entry {
        BROADCAST,
        DEEP_LINK,
    }

    @Volatile
    private var cachedToken: String? = null

    /** 仅单测用：清除进程内 token 缓存，验证磁盘 token 文件重新生成 / 读取。 */
    internal fun resetTokenCacheForTest() {
        cachedToken = null
    }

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
            runCatching {
                file.writeText(created)
                // 双重防线：应用私有目录本身已隔离，仍显式收紧为仅属主可读写（0600 语义）。
                file.setReadable(false, false)
                file.setReadable(true, true)
                file.setWritable(false, false)
                file.setWritable(true, true)
                file.setExecutable(false, false)
            }
            cachedToken = created
            return created
        }
    }

    /**
     * 判断指令是否需要 token。取值穷举 [DebugCommand] 全部变体（无 `else` 分支，新增变体若未归类会编译失败）：
     * 只读指令在广播入口免 token；所有写状态 / 驱动 UI / 注入内容的指令均需 token；深链入口全部需 token。
     */
    fun isHighRisk(command: DebugCommand): Boolean = when (command) {
        is DebugCommand.Login,
        DebugCommand.Logout,
        is DebugCommand.SetEnv,
        is DebugCommand.Nav,
        is DebugCommand.DeepLink,
        is DebugCommand.Share,
        is DebugCommand.Theme,
        is DebugCommand.Mock,
        DebugCommand.ExpireToken,
        is DebugCommand.ClearCache,
        is DebugCommand.Hud,
        DebugCommand.WebReload,
        -> true

        DebugCommand.WebProbe,
        DebugCommand.DumpState,
        DebugCommand.UiTree,
        -> false

        is DebugCommand.TapTag -> command.performClick

        is DebugCommand.Jank -> command.reset
    }

    fun requiresToken(command: DebugCommand, entry: Entry = Entry.BROADCAST): Boolean =
        entry == Entry.DEEP_LINK || isHighRisk(command)

    /** 纯判定版本（不触碰 Android Context），供单测与入口层共用。 */
    internal fun authorize(
        command: DebugCommand,
        providedToken: String?,
        expectedToken: String,
        entry: Entry = Entry.BROADCAST,
    ): Boolean {
        if (!requiresToken(command, entry)) return true
        return verifyToken(providedToken, expectedToken)
    }

    fun authorizeExternal(
        context: Context,
        command: DebugCommand,
        providedToken: String?,
        entry: Entry = Entry.BROADCAST,
    ): Boolean {
        if (!requiresToken(command, entry)) return true
        return verifyToken(providedToken, ensureToken(context))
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

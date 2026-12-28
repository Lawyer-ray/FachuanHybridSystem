package top.xlaw.fachuan.deeplink

import android.content.Intent
import top.xlaw.fachuan.core.security.DeepLink

/**
 * 外部深链与通知点击的统一入口（对齐 REVIEW §8 Phase 2「`fachuan://`」与
 * lanes/backend-contract.md §9.2 / §16-13）。
 *
 * 所有输入都按不可信处理：解析完全委托 core `DeepLink` 的 scheme / 编码分隔符 /
 * 段白名单校验，只产出导航目的地，不携带也不执行任何动作参数；非法输入静默返回 null。
 */
object DeepLinkHandler {
    /**
     * 被视为「深链入站」的 Intent action 集合（对齐 Android 文档对 VIEW 的语义，并兼容 `am start -a VIEW` /
     * `am start -n <component> -d fachuan://…` 这两种不展开短名、或不带 action 的调试命令）：
     *
     * - `android.intent.action.VIEW`（正常外部深链）；
     * - 字面量 `"VIEW"`（`am start -a VIEW` 不会展开为 `android.intent.action.VIEW`，是 N-R4-08 的直接原因）；
     * - `android.intent.action.MAIN`（`am start -n <component> -d fachuan://…` 补全成 MAIN+LAUNCHER）；
     * - `null`（显式组件启动只携带 data）。
     *
     * 安全边界不变：即使 action 命中，仍由 [parse] 校验 `fachuan://` scheme 与路径白名单，且只产出导航目的地，
     * 不携带也不执行任何动作参数；通知（ACTION_APPROVAL/QUESTION/TASK_DONE）与分享（ACTION_SEND）不在此列。
     */
    fun isDeepLinkAction(action: String?): Boolean = action == null ||
        action.equals(Intent.ACTION_VIEW, ignoreCase = true) ||
        action.equals("VIEW", ignoreCase = true) ||
        action.equals(Intent.ACTION_MAIN, ignoreCase = true)

    /**
     * 仅解析 `fachuan://` 的 [Intent.data]；其他 scheme、缺 data 或不合法的 URL 返回 null。
     * 不弹错误、不记录 URL 原文。
     */
    fun parse(intent: Intent?): DeepLink.Destination? {
        val uri = intent?.data ?: return null
        if (!DeepLink.SCHEME.equals(uri.scheme, ignoreCase = true)) return null
        return DeepLink.parse(uri.toString())
    }

    /**
     * 入站深链解析（MainActivity 用）：action 命中 [isDeepLinkAction] 且 data 为合法 `fachuan://` 白名单路径才返回
     * 目的地；通知/分享等其它 action 携带 fachuan data 不视为深链。
     */
    fun parseIncoming(intent: Intent?): DeepLink.Destination? {
        if (intent == null || !isDeepLinkAction(intent.action)) return null
        return parse(intent)
    }

    /**
     * `fachuan://web/...` → Web Tab 可接受的站内路径。
     * 目的地已由 core 校验；这里再次拒绝非 `/` 开头、`//` 协议相对路径、反斜杠与控制字符
     * （同 Apple `AppModel.openInWeb` 的安全跳转约束）。
     * 前端只注册了 `/cases/:id`，没有 `/cases` 索引页（会落到通配首页），
     * 因此按列表页把它映射到 `/projects`。
     */
    fun routeToWeb(dest: DeepLink.Destination.Web): String {
        val path = dest.path
        if (!path.startsWith("/") || path.startsWith("//") || path.contains('\\')) return "/"
        if (path.any { it.code < 0x20 || it.code == 0x7f }) return "/"
        if (path == "/cases") return "/projects"
        return path
    }

    /**
     * 通知点击导航前的归属校验（REVIEW §6 / §8.2、lanes/backend-contract.md §16-13）：
     * 账号必须与当前登录账号一致，会话必须在当前账号已确认归属的会话集合中。
     * 只返回「是否允许导航」，不审批、不执行、不触发任何写操作。
     */
    fun validateNotificationNavigation(
        accountId: String?,
        sessionId: String?,
        currentAccountId: String?,
        ownedSessionIds: Set<String>,
    ): Boolean {
        if (accountId.isNullOrEmpty() || currentAccountId.isNullOrEmpty()) return false
        if (accountId != currentAccountId) return false
        if (sessionId.isNullOrEmpty() || sessionId.contains('/')) return false
        return sessionId in ownedSessionIds
    }
}

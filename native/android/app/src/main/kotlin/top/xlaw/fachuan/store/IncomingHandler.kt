package top.xlaw.fachuan.store

import top.xlaw.fachuan.IncomingIntent
import top.xlaw.fachuan.core.security.DeepLink

/**
 * 入站事件（深链 / 通知点击 / 分享）→ store 动作的纯路由层（不依赖 Android View，
 * 方便单测；Android Intent 解析已在 MainActivity 完成）。
 *
 * 安全边界（REVIEW §6 / §8 / lanes §9 / §10）：
 * - 深链只产出导航目的地，不携带动作参数；
 * - 通知点击校验账号 + 会话归属后才导航（从不直接审批/执行）；
 * - 分享文本只进本地草稿（协议标记由 OutgoingBuilder.validate 拒绝）。
 */
data class RoutedIncoming(
    val scope: SessionScopeAction = SessionScopeAction.None,
    val openSessionId: String? = null,
    val openWebPath: String? = null,
    val openTaskCenter: Boolean = false,
    val draftText: String? = null,
    val navigationAllowed: Boolean = true,
)

sealed interface SessionScopeAction {
    data object None : SessionScopeAction
    data object NewChat : SessionScopeAction
    data object TaskCenter : SessionScopeAction
    data object WechatIntake : SessionScopeAction

    /**
     * 保留类型但 [IncomingRouter] 不再产出：`fachuan://case/<id>` 改为打开 Web 案件详情页
     * （对齐 Apple `AppModel+Ecosystem.swift:143-147`）。
     */
    data class Case(val caseId: Int) : SessionScopeAction

    /** 保留类型但 [IncomingRouter] 不再产出：`fachuan://contract/<id>` 改为打开 Web 项目详情页。 */
    data class Contract(val contractId: Int) : SessionScopeAction
    data class Session(val sessionId: String) : SessionScopeAction
    data class Web(val path: String) : SessionScopeAction
}

object IncomingRouter {
    /**
     * 把 [IncomingIntent] 映射为可执行的路由动作。
     * `currentAccountId` 与 `ownedSessionIds` 用于通知点击的归属校验；不匹配时丢弃导航（navigationAllowed=false）。
     */
    fun route(incoming: IncomingIntent, currentAccountId: String?, ownedSessionIds: Set<String>): RoutedIncoming {
        incoming.notificationSessionId?.let { sessionId ->
            val allowed = top.xlaw.fachuan.deeplink.DeepLinkHandler.validateNotificationNavigation(
                accountId = incoming.notificationAccountId,
                sessionId = sessionId,
                currentAccountId = currentAccountId,
                ownedSessionIds = ownedSessionIds,
            )
            if (!allowed) return RoutedIncoming(navigationAllowed = false)
            return RoutedIncoming(
                scope = SessionScopeAction.Session(sessionId),
                openSessionId = sessionId,
            )
        }
        incoming.deepLink?.let { dest ->
            return when (dest) {
                is DeepLink.Destination.TaskCenter ->
                    RoutedIncoming(scope = SessionScopeAction.TaskCenter, openTaskCenter = true)

                is DeepLink.Destination.Session -> RoutedIncoming(
                    scope = SessionScopeAction.Session(dest.sessionId),
                    openSessionId = dest.sessionId,
                )

                // 对齐 Apple `AppModel+Ecosystem.swift:143-147`：案件/项目深链直接打开 Web 详情页，
                // 不再落到 Bot 新建草稿的归属选择。
                is DeepLink.Destination.CaseDetail -> {
                    val path = "/cases/${dest.caseId}"
                    RoutedIncoming(scope = SessionScopeAction.Web(path), openWebPath = path)
                }

                is DeepLink.Destination.ContractDetail -> {
                    val path = "/projects/${dest.contractId}"
                    RoutedIncoming(scope = SessionScopeAction.Web(path), openWebPath = path)
                }

                is DeepLink.Destination.Web -> RoutedIncoming(
                    scope = SessionScopeAction.Web(incoming.webPath ?: dest.path),
                    openWebPath = incoming.webPath ?: dest.path,
                )

                is DeepLink.Destination.WechatIntake -> RoutedIncoming(scope = SessionScopeAction.WechatIntake)

                is DeepLink.Destination.NewChat -> RoutedIncoming(scope = SessionScopeAction.NewChat)

                is DeepLink.Destination.ShareIntake -> RoutedIncoming()
            }
        }
        incoming.share?.let { share ->
            val text = listOfNotNull(
                share.subject?.takeIf { it.isNotBlank() },
                share.text?.takeIf { it.isNotBlank() },
            ).joinToString("\n").takeIf { it.isNotBlank() }
            return RoutedIncoming(scope = SessionScopeAction.NewChat, draftText = text)
        }
        return RoutedIncoming()
    }
}

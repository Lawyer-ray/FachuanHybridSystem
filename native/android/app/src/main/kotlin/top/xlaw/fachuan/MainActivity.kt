package top.xlaw.fachuan

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.runtime.mutableStateOf
import androidx.fragment.app.FragmentActivity
import top.xlaw.fachuan.core.security.DeepLink
import top.xlaw.fachuan.debug.appDebugBridge
import top.xlaw.fachuan.deeplink.DeepLinkHandler
import top.xlaw.fachuan.notify.NotificationChannels
import top.xlaw.fachuan.notify.PendingNotifier
import top.xlaw.fachuan.share.ShareIntake
import top.xlaw.fachuan.ui.FachuanRoot

/**
 * 单 Activity 壳（REVIEW §3 / §4）：Compose + Nav3，禁止 onBackPressed。
 *
 * 入站三路：
 * - `fachuan://` 深链（VIEW intent）：[DeepLinkHandler] 只产出导航目的地；
 * - 通知点击（[PendingNotifier] 的 PendingIntent）：只带 navigation extra，不直接审批/执行；
 * - 分享入站（ACTION_SEND / ACTION_SEND_MULTIPLE）：[ShareIntake] 解析文本与附件，进本地草稿。
 */
class MainActivity : FragmentActivity() {
    /** 入站事件（Compose 状态，Root 消费后清空）。 */
    private val incomingState = mutableStateOf<IncomingIntent?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        NotificationChannels.ensureChannels(this)
        // 仅首次启动消费 Intent，避免深浅色切换等配置重建时重复触发深链/分享
        if (savedInstanceState == null && !appDebugBridge.handleDebugIntent(this, intent)) {
            incomingState.value = parseIncoming(intent)
        }
        setContent {
            FachuanRoot(
                incoming = incomingState,
                onInjectIncoming = { injected ->
                    val parsed = parseIncoming(injected)
                    if (parsed != null) incomingState.value = parsed
                },
            )
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        if (appDebugBridge.handleDebugIntent(this, intent)) return
        val parsed = parseIncoming(intent)
        if (parsed != null) incomingState.value = parsed
    }

    private fun parseIncoming(intent: Intent?): IncomingIntent? {
        if (intent == null) return null
        val action = intent.action
        var deepLink: DeepLink.Destination? = null
        var webPath: String? = null
        var notifAccount: String? = null
        var notifSession: String? = null
        var sharePayload: ShareIntake.SharePayload? = null
        var shareUris: List<Uri> = emptyList()
        // N-R4-08：不仅认 ACTION_VIEW；`am start -a VIEW`（字面量短名，不展开）与 `-n <component> -d …`
        // （action 被补全为 MAIN/null）也按深链处理；目的地仍由 DeepLinkHandler 的白名单校验决定。
        if (DeepLinkHandler.isDeepLinkAction(action)) {
            val dest = DeepLinkHandler.parse(intent)
            if (dest != null) {
                deepLink = dest
                webPath = (dest as? DeepLink.Destination.Web)?.let { DeepLinkHandler.routeToWeb(it) }
            }
        }
        if (action == PendingNotifier.ACTION_APPROVAL ||
            action == PendingNotifier.ACTION_QUESTION ||
            action == PendingNotifier.ACTION_TASK_DONE
        ) {
            notifAccount = intent.getStringExtra(PendingNotifier.EXTRA_ACCOUNT_ID)
            notifSession = intent.getStringExtra(PendingNotifier.EXTRA_SESSION_ID)
        }
        if (action == Intent.ACTION_SEND || action == Intent.ACTION_SEND_MULTIPLE) {
            val payload = ShareIntake.parseIntent(intent)
            if (!payload.text.isNullOrBlank() || !payload.subject.isNullOrBlank() || payload.uris.isNotEmpty()) {
                sharePayload = payload
                shareUris = payload.uris
            }
        }
        val delivery = IncomingIntent(
            deepLink = deepLink,
            webPath = webPath,
            notificationAccountId = notifAccount,
            notificationSessionId = notifSession,
            share = sharePayload,
            shareUris = shareUris,
        )
        return if (delivery.hasAny()) delivery else null
    }
}

/** 从 Intent 解析出的入站事件聚合（只做数据承载；不执行任何写操作）。 */
data class IncomingIntent(
    val deepLink: DeepLink.Destination? = null,
    val webPath: String? = null,
    val notificationAccountId: String? = null,
    val notificationSessionId: String? = null,
    val share: ShareIntake.SharePayload? = null,
    val shareUris: List<Uri> = emptyList(),
) {
    fun hasAny(): Boolean = deepLink != null || notificationSessionId != null || share != null || shareUris.isNotEmpty()
}

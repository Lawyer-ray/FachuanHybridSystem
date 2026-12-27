package top.xlaw.fachuan.deeplink

import android.app.Application
import android.content.Intent
import android.net.Uri
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.annotation.Config
import top.xlaw.fachuan.core.security.DeepLink

/**
 * N-R4-08：`fachuan://task-center` 热态深链。
 *
 * R4 报告「`am start -a VIEW -d fachuan://task-center` 热态未跳转」的真相有两层：
 * 1. `am start -a VIEW` 的 action 不会展开成 `android.intent.action.VIEW`（Intent.parseCommandArgs 逐字 setAction），
 *    系统层解析不中 intent-filter（R5 用 `-a android.intent.action.VIEW -n …` 复验热态正常）；
 * 2. 客户端只认 `action == ACTION_VIEW`：带 `-n <component>` 时 action 可能是字面量 `"VIEW"`、`MAIN` 或 null，
 *    这些入口下会被 `parseIncoming` 静默丢弃 —— [DeepLinkHandler.parseIncoming] 现在一并按深链处理。
 */
@RunWith(AndroidJUnit4::class)
@Config(sdk = [35], application = Application::class)
class DeepLinkHandlerTest {
    private fun viewIntent(url: String, action: String? = Intent.ACTION_VIEW): Intent = Intent(action).apply {
        setDataAndType(Uri.parse(url), null)
    }

    @Test
    fun parsesTaskCenterForAllDeepLinkEntryActions() {
        val url = "fachuan://task-center"
        listOf(Intent.ACTION_VIEW, "VIEW", "view", Intent.ACTION_MAIN, null).forEach { action ->
            val dest = DeepLinkHandler.parseIncoming(viewIntent(url, action))
            assertEquals("action=$action 应解析为 TaskCenter", DeepLink.Destination.TaskCenter, dest)
        }
    }

    @Test
    fun rejectsNonDeepLinkActionsEvenWithFachuanData() {
        val url = "fachuan://task-center"
        // 通知 / 分享 action 携带 fachuan data 不视为深链（各自有独立解析路径）
        assertFalse(DeepLinkHandler.isDeepLinkAction(Intent.ACTION_SEND))
        assertFalse(DeepLinkHandler.isDeepLinkAction(Intent.ACTION_SEND_MULTIPLE))
        assertFalse(DeepLinkHandler.isDeepLinkAction("top.xlaw.fachuan.TASK_DONE"))
        assertNull(DeepLinkHandler.parseIncoming(viewIntent(url, Intent.ACTION_SEND)))
    }

    @Test
    fun rejectsOtherSchemesAndInvalidPaths() {
        assertNull(DeepLinkHandler.parseIncoming(viewIntent("https://task-center")))
        assertNull(DeepLinkHandler.parseIncoming(viewIntent("fachuan://task-center/extra")))
        assertNull(DeepLinkHandler.parseIncoming(Intent(Intent.ACTION_VIEW)))
        assertNull(DeepLinkHandler.parseIncoming(null))
        assertNull(DeepLinkHandler.parseIncoming(viewIntent("fachuan-debug://nav?target=bot")))
    }

    @Test
    fun parsesSessionAndWebWithShortActionToo() {
        assertEquals(
            DeepLink.Destination.Session("s-1"),
            DeepLinkHandler.parseIncoming(viewIntent("fachuan://session/s-1", "VIEW")),
        )
        assertEquals(
            DeepLink.Destination.Web("/projects/477"),
            DeepLinkHandler.parseIncoming(viewIntent("fachuan://web/projects/477", Intent.ACTION_MAIN)),
        )
        assertTrue(DeepLinkHandler.isDeepLinkAction("VIEW"))
        assertEquals(DeepLink.Destination.TaskCenter, DeepLinkHandler.parse(viewIntent("fachuan://task-center")))
    }
}

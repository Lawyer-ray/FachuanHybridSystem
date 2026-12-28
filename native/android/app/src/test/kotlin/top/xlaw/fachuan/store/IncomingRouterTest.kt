package top.xlaw.fachuan.store

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.IncomingIntent
import top.xlaw.fachuan.core.security.DeepLink

class IncomingRouterTest {
    @Test
    fun caseDetailRoutesToWebCaseDetail() {
        val routed = route(DeepLink.Destination.CaseDetail(515))
        val scope = routed.scope as SessionScopeAction.Web
        assertEquals("/cases/515", scope.path)
        assertEquals("/cases/515", routed.openWebPath)
    }

    @Test
    fun contractDetailRoutesToWebProjects() {
        val routed = route(DeepLink.Destination.ContractDetail(477))
        val scope = routed.scope as SessionScopeAction.Web
        assertEquals("/projects/477", scope.path)
        assertEquals("/projects/477", routed.openWebPath)
    }

    @Test
    fun sessionDeepLinkRoutesToSession() {
        val routed = route(DeepLink.Destination.Session("session-1"))
        assertEquals(SessionScopeAction.Session("session-1"), routed.scope)
        assertEquals("session-1", routed.openSessionId)
    }

    @Test
    fun webDeepLinkKeepsPathUnchanged() {
        val routed = route(DeepLink.Destination.Web("/projects/477"))
        assertEquals(SessionScopeAction.Web("/projects/477"), routed.scope)
        assertEquals("/projects/477", routed.openWebPath)
    }

    @Test
    fun taskCenterDeepLinkRoutesToTaskCenter() {
        // N-R4-08：`fachuan://task-center` 解析出来的 TaskCenter 目的地必须路由到任务中心动作，
        // 且 navigationAllowed=true（不依赖账号/会话归属，深链无会话 id）。
        val routed = route(DeepLink.Destination.TaskCenter)
        assertEquals(SessionScopeAction.TaskCenter, routed.scope)
        assertTrue(routed.openTaskCenter)
        assertTrue(routed.navigationAllowed)
        assertNull(routed.openSessionId)
        assertNull(routed.openWebPath)
    }

    @Test
    fun taskCenterFromRawUrlParsesAndRoutes() {
        // 端到端（纯逻辑层）：fachuan://task-center → DeepLink.parse → IncomingRouter.route
        val dest = DeepLink.parse("fachuan://task-center")
        assertEquals(DeepLink.Destination.TaskCenter, dest)
        val routed = IncomingRouter.route(
            IncomingIntent(deepLink = dest),
            currentAccountId = "account-1",
            ownedSessionIds = emptySet(),
        )
        assertEquals(SessionScopeAction.TaskCenter, routed.scope)
    }

    private fun route(dest: DeepLink.Destination): RoutedIncoming = IncomingRouter.route(
        IncomingIntent(deepLink = dest),
        currentAccountId = "account-1",
        ownedSessionIds = emptySet(),
    )
}

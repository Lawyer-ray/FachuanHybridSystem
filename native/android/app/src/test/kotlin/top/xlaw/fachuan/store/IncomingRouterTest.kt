package top.xlaw.fachuan.store

import org.junit.Assert.assertEquals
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

    private fun route(dest: DeepLink.Destination): RoutedIncoming = IncomingRouter.route(
        IncomingIntent(deepLink = dest),
        currentAccountId = "account-1",
        ownedSessionIds = emptySet(),
    )
}

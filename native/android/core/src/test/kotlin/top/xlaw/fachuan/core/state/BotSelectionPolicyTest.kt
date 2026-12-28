package top.xlaw.fachuan.core.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import top.xlaw.fachuan.core.model.AgentBot
import top.xlaw.fachuan.core.model.SessionScope

class BotSelectionPolicyTest {
    private fun bot(
        id: String,
        scopeOrigin: String = "global",
        scopeRefId: Int? = null,
        scopeTitle: String = "",
        name: String = "合同审查专家",
    ) = AgentBot(
        botId = id,
        name = name,
        agentKind = "pi",
        model = "kimi",
        scopeOrigin = scopeOrigin,
        scopeRefId = scopeRefId,
        scopeTitle = scopeTitle,
    )

    @Test
    fun contractScopedBotStartsDraftInThatContract() {
        val plan = botSelectionPlan(
            bot = bot("b-contract", scopeOrigin = "contract", scopeRefId = 18, scopeTitle = "设备采购"),
            currentSessionId = null,
            selectedScope = SessionScope.chat,
        )
        assertEquals("b-contract", plan.botId)
        assertEquals(SessionScope(SessionScope.Kind.Contract, 18, "设备采购"), plan.startDraftScope)
    }

    @Test
    fun caseScopedBotStartsDraftInThatCase() {
        val plan = botSelectionPlan(
            bot = bot("b-case", scopeOrigin = "case", scopeRefId = 7, scopeTitle = "某合同纠纷"),
            currentSessionId = "S-2",
            selectedScope = SessionScope.chat,
        )
        assertEquals("b-case", plan.botId)
        assertEquals(SessionScope(SessionScope.Kind.Case, 7, "某合同纠纷"), plan.startDraftScope)
    }

    @Test
    fun globalBotOnExistingSessionStartsNewDraftKeepingCurrentScope() {
        val currentScope = SessionScope(SessionScope.Kind.Contract, 18, "设备采购")
        val plan = botSelectionPlan(
            bot = bot("b-global"),
            currentSessionId = "S-1",
            selectedScope = currentScope,
        )
        assertEquals("b-global", plan.botId)
        assertEquals(currentScope, plan.startDraftScope)
    }

    @Test
    fun globalBotOnFreshDraftOnlySetsRecipientWithoutRestartingDraft() {
        val plan = botSelectionPlan(
            bot = bot("b-global"),
            currentSessionId = null,
            selectedScope = SessionScope.chat,
        )
        assertEquals("b-global", plan.botId)
        assertNull(plan.startDraftScope)
    }

    @Test
    fun scopeWithoutRefIdFallsBackToGlobalRules() {
        val onFresh = botSelectionPlan(
            bot = bot("b-bad", scopeOrigin = "contract", scopeRefId = null),
            currentSessionId = null,
            selectedScope = SessionScope.chat,
        )
        assertNull(onFresh.startDraftScope)
        assertEquals("b-bad", onFresh.botId)

        val onSession = botSelectionPlan(
            bot = bot("b-bad", scopeOrigin = "case", scopeRefId = null),
            currentSessionId = "S-1",
            selectedScope = SessionScope.chat,
        )
        assertEquals(SessionScope.chat, onSession.startDraftScope)
    }

    @Test
    fun blankBotIdNormalizesToNil() {
        val plan = botSelectionPlan(
            bot = bot("   "),
            currentSessionId = null,
            selectedScope = SessionScope.chat,
        )
        assertNull(plan.botId)
    }

    @Test
    fun atMostOneDraftRestartPerSelection() {
        val plan = botSelectionPlan(
            bot = bot("b-contract", scopeOrigin = "contract", scopeRefId = 18, scopeTitle = "设备采购"),
            currentSessionId = "S-old",
            selectedScope = SessionScope(SessionScope.Kind.Case, 7, "旧案件"),
        )
        assertEquals(SessionScope(SessionScope.Kind.Contract, 18, "设备采购"), plan.startDraftScope)
        assertEquals("b-contract", plan.botId)
    }

    @Test
    fun boundBotNameMatchesTrimmedAndRejectsMissingOrBlankName() {
        val bots = listOf(
            bot("b-1", name = "合同审查专家"),
            bot("b-2", name = "  "),
        )
        assertEquals("合同审查专家", boundBotName("b-1", bots))
        assertEquals("合同审查专家", boundBotName("  b-1 ", bots))
        assertNull(boundBotName("b-missing", bots))
        assertNull(boundBotName("", bots))
        assertNull(boundBotName("   ", bots))
        assertNull(boundBotName(null, bots))
        assertNull(boundBotName("b-2", bots))
    }
}

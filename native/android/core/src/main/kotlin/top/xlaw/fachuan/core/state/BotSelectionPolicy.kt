package top.xlaw.fachuan.core.state

import top.xlaw.fachuan.core.model.AgentBot
import top.xlaw.fachuan.core.model.SessionScope

/** 点选专业 Bot 后的纯决策结果：`startDraftScope` 非空表示需要新开本地草稿（已建会话不能改绑 Bot）。 */
data class BotSelectionPlan(val startDraftScope: SessionScope?, val botId: String?)

/**
 * 点选专业 Bot 的归属/收件人计划（对齐 Apple `CopilotScreen.botSelectionPlan`）：
 * - 带业务范围的 Bot（contract / case 且有 refId）→ 切到该范围的新本地草稿；
 * - 全局 Bot 且当前停在已建会话上 → 按当前归属开新本地草稿（`bot_id` 只在建会话时生效）；
 * - 已在新对话（`currentSessionId == nil`）且无范围 → 不重开草稿，只写收件人槽；
 * - `botId` trim 后空串归一为 null。
 */
fun botSelectionPlan(bot: AgentBot, currentSessionId: String?, selectedScope: SessionScope): BotSelectionPlan {
    val botId = bot.botId.trim().takeIf { it.isNotEmpty() }
    if (bot.scopeOrigin == "contract" && bot.scopeRefId != null) {
        return BotSelectionPlan(
            startDraftScope = SessionScope(SessionScope.Kind.Contract, bot.scopeRefId, bot.scopeTitle),
            botId = botId,
        )
    }
    if (bot.scopeOrigin == "case" && bot.scopeRefId != null) {
        return BotSelectionPlan(
            startDraftScope = SessionScope(SessionScope.Kind.Case, bot.scopeRefId, bot.scopeTitle),
            botId = botId,
        )
    }
    if (currentSessionId != null) {
        return BotSelectionPlan(startDraftScope = selectedScope, botId = botId)
    }
    return BotSelectionPlan(startDraftScope = null, botId = botId)
}

/** 会话头绑定的专业 Bot 名字（按 `session.botId` 在 bots 清单里查；查不到/空白名字返回 null 不显示）。 */
fun boundBotName(botId: String?, bots: List<AgentBot>): String? {
    val bound = botId?.trim().orEmpty()
    if (bound.isEmpty()) return null
    val matched = bots.firstOrNull { it.botId.trim() == bound }?.name?.trim()
    return matched?.takeIf { it.isNotEmpty() }
}

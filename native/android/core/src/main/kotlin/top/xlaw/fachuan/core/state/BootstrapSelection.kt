package top.xlaw.fachuan.core.state

import top.xlaw.fachuan.core.model.DraftKey

/**
 * 冷启动初始落地页决策（纯函数）：
 *
 * 1. `lastKey` 是仍存在的未发送本地草稿 → 留在新对话首页并恢复该本地草稿；
 * 2. 其它情况（无历史、上次停在历史会话、草稿已失效）→ 返回 [Choice.None]，默认停留在 Bot 初始新对话首页，
 *    不再在会话列表加载完后自动跳转到历史会话。
 *
 * 仅当编辑区还是初始空稿（revision == 0）时才调用，避免抢用户正在输入的内容。
 */
object BootstrapSelection {
    sealed class Choice {
        data class LocalDraft(val key: DraftKey) : Choice()
        data class Session(val sessionId: String) : Choice()
        data object None : Choice()
    }

    fun choose(lastKey: DraftKey?, localDraftKeys: Set<DraftKey>, sessionIds: List<String>): Choice {
        if (lastKey != null && lastKey.isLocal && lastKey in localDraftKeys) {
            return Choice.LocalDraft(lastKey)
        }
        return Choice.None
    }
}

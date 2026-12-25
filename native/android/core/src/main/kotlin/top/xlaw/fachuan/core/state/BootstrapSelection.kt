package top.xlaw.fachuan.core.state

import top.xlaw.fachuan.core.model.DraftKey

/**
 * 冷启动「上次草稿/会话」恢复决策（纯函数，对齐 Apple `AppModel.bootstrap`）：
 *
 * 1. `lastKey` 是仍存在的本地稿 → 回到该本地稿（例如用户上次停在「通用对话」草稿）；
 * 2. `lastKey` 是仍在会话列表里的会话 → 选中该会话；
 * 3. 否则 → 选列表第一个会话；
 * 4. 无会话 → 不选（保持当前新稿）。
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
        if (lastKey == null) {
            return sessionIds.firstOrNull()?.let { Choice.Session(it) } ?: Choice.None
        }
        if (lastKey.isLocal) {
            return if (lastKey in localDraftKeys) {
                Choice.LocalDraft(lastKey)
            } else {
                sessionIds.firstOrNull()?.let { Choice.Session(it) } ?: Choice.None
            }
        }
        val sessionId = lastKey.sessionId
        if (sessionId != null && sessionId in sessionIds) return Choice.Session(sessionId)
        return sessionIds.firstOrNull()?.let { Choice.Session(it) } ?: Choice.None
    }
}

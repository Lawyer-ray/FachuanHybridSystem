package top.xlaw.fachuan.ui.bot

import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.CopilotMessage

/** 消息列表滚动策略所需的最小快照（只含首尾消息与尾部流式状态，避免持有整份列表做 diff）。 */
data class ChatListScrollSnapshot(
    val count: Int = 0,
    val firstId: String? = null,
    val lastId: String? = null,
    val lastRole: ChatRole? = null,
    val lastContentLength: Int = 0,
    val lastStreaming: Boolean = false,
)

/** 列表的一次滚动观测（由 UI 从 `LazyListState` + 手势状态映射而来，纯数据便于单测）。 */
data class ChatScrollObservation(
    val isScrollInProgress: Boolean,
    val canScrollForward: Boolean,
    val isUserDragging: Boolean,
)

/** 列表内容变化后应执行的滚动动作。 */
sealed interface ChatScrollCommand {
    data object None : ChatScrollCommand

    /** 贴底：当前实现一律用非动画 `scrollToItem`，避免流式期间反复取消/重启动画。 */
    data class JumpToBottom(val animated: Boolean = false) : ChatScrollCommand
}

/**
 * 聊天消息列表「跟随底部」纯逻辑状态机（对齐 Apple `ChatScrollModel` 的口径，不依赖 Android/Compose）：
 * - 首次进入 / 切换会话（首尾消息同时变化）/ 清空后重新有消息：锁定贴底并直接跳底；
 * - 流式吐字、工具调用追加等尾部变化：仅在已锁定贴底时跟随；用户上翻即解锁，回到底部重新锁定；
 * - 历史 prepend（条数变多、首条变化、尾条不变）：不拽底，交给 LazyColumn 的 key 锚点保住阅读位置；
 * - 用户自己发出新消息（尾部新增 User 气泡）：强制贴底（发送后必须看到自己发出的内容）。
 *
 * 滚动去抖与 `scrollToItem` 的调用在 UI 层（`MessageList`）完成，这里只做可单测的判定。
 */
class ChatScrollFollowPolicy {
    /** 当前是否跟随底部（用户上翻后为 false）。 */
    var isFollowingBottom: Boolean = true
        private set

    private var userScrollSession: Boolean = false
    private var lastList: ChatListScrollSnapshot? = null

    /**
     * 喂入一次滚动观测：
     * - 用户拖动开始后进入「用户滚动会话」，期间只要离开底部就解锁、回到底部重新锁定；
     * - 用户手势/惯性结束后会话结束；
     * - 非用户滚动（程序化贴底、流式内容增长）只在其自然停在底部时重新锁定，不因内容变高而误解锁。
     */
    fun onScrollObservation(observation: ChatScrollObservation) {
        if (observation.isUserDragging) userScrollSession = true
        if (userScrollSession) {
            isFollowingBottom = !observation.canScrollForward
            if (!observation.isScrollInProgress && !observation.isUserDragging) {
                userScrollSession = false
            }
        } else if (!observation.isScrollInProgress && !observation.canScrollForward) {
            isFollowingBottom = true
        }
    }

    /** 程序化滚到底部或用户点击「回到底部」后锁定跟随。 */
    fun lockToBottom() {
        isFollowingBottom = true
        userScrollSession = false
    }

    /** 列表内容变化时调用；返回需要执行的滚动动作。 */
    fun onListChanged(next: ChatListScrollSnapshot): ChatScrollCommand {
        val previous = lastList
        lastList = next
        if (next.count == 0) {
            isFollowingBottom = true
            return ChatScrollCommand.None
        }
        if (previous == null || previous.count == 0) {
            isFollowingBottom = true
            return ChatScrollCommand.JumpToBottom(animated = false)
        }

        val firstChanged = next.firstId != previous.firstId
        val lastChanged = next.lastId != previous.lastId
        val countGrew = next.count > previous.count

        // 历史 prepend：条数变多、首条变化、尾条不变 → 保持用户当前阅读锚点
        if (countGrew && firstChanged && !lastChanged) {
            return ChatScrollCommand.None
        }

        // 首尾同时变化 = 切换会话或整表替换（如 reconcile 重载）：重置为贴底并立即跳底
        if (firstChanged && lastChanged) {
            isFollowingBottom = true
            return ChatScrollCommand.JumpToBottom(animated = false)
        }

        // 用户自己发出的新消息追加在尾部（store.send 会同时追加 user 气泡 + 流式 assistant 占位，
        // 因此尾部是 streaming=true 的 Assistant 且条数增长）：强制贴底，即使此前在翻历史
        val appendedBySend = countGrew && lastChanged && next.lastRole == ChatRole.Assistant && next.lastStreaming
        if (!firstChanged && appendedBySend) {
            isFollowingBottom = true
            return ChatScrollCommand.JumpToBottom(animated = false)
        }

        val tailChanged = countGrew ||
            lastChanged ||
            next.lastContentLength != previous.lastContentLength ||
            next.lastStreaming != previous.lastStreaming ||
            next.lastRole != previous.lastRole
        if (!tailChanged) return ChatScrollCommand.None

        return if (isFollowingBottom) {
            ChatScrollCommand.JumpToBottom(animated = false)
        } else {
            ChatScrollCommand.None
        }
    }
}

/** 把消息列表压缩成滚动策略快照（O(1)，不扫描整表）。 */
fun List<CopilotMessage>.toChatListScrollSnapshot(): ChatListScrollSnapshot {
    if (isEmpty()) return ChatListScrollSnapshot()
    val first = first()
    val last = last()
    return ChatListScrollSnapshot(
        count = size,
        firstId = first.id,
        lastId = last.id,
        lastRole = last.role,
        lastContentLength = last.content.length,
        lastStreaming = last.streaming,
    )
}

package top.xlaw.fachuan.ui.bot

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.CopilotMessage

/**
 * [ChatScrollFollowPolicy] 的 JVM 单测（纯逻辑，无 Android/Compose 依赖）：
 * 覆盖首次进会话跳底、流式贴底跟随、用户上翻解锁、回底重新锁定、历史 prepend 不拽底、
 * 发送新消息强制贴底、空列表重置。
 */
class ChatScrollFollowPolicyTest {
    private fun snapshot(
        count: Int,
        firstId: String? = "m0",
        lastId: String? = "m${count - 1}",
        lastRole: ChatRole? = ChatRole.Assistant,
        lastContentLength: Int = 0,
        lastStreaming: Boolean = false,
    ) = ChatListScrollSnapshot(
        count = count,
        firstId = firstId,
        lastId = lastId,
        lastRole = lastRole,
        lastContentLength = lastContentLength,
        lastStreaming = lastStreaming,
    )

    private fun msg(id: String, role: ChatRole, content: String = "", streaming: Boolean = false) = CopilotMessage(
        id = id,
        role = role,
        content = content,
        streaming = streaming,
    )

    @Test
    fun firstLoadJumpsToBottom() {
        val policy = ChatScrollFollowPolicy()
        val cmd = policy.onListChanged(snapshot(count = 5))
        assertEquals(ChatScrollCommand.JumpToBottom(animated = false), cmd)
        assertTrue(policy.isFollowingBottom)
    }

    @Test
    fun streamingDeltaFollowsWhenAtBottom() {
        val policy = ChatScrollFollowPolicy()
        policy.onListChanged(snapshot(count = 3, lastStreaming = true, lastContentLength = 10))
        val cmd = policy.onListChanged(
            snapshot(count = 3, lastId = "m2", lastStreaming = true, lastContentLength = 20),
        )
        assertEquals(ChatScrollCommand.JumpToBottom(animated = false), cmd)
        assertTrue(policy.isFollowingBottom)
    }

    @Test
    fun userScrollingUpUnlocksFollowingAndStopsStreamingFollow() {
        val policy = ChatScrollFollowPolicy()
        policy.onListChanged(snapshot(count = 3, lastStreaming = true, lastContentLength = 10))
        // 用户拖动离开底部：canScrollForward=true → 解锁
        policy.onScrollObservation(
            ChatScrollObservation(isScrollInProgress = true, canScrollForward = true, isUserDragging = true),
        )
        assertFalse(policy.isFollowingBottom)
        policy.onScrollObservation(
            ChatScrollObservation(isScrollInProgress = false, canScrollForward = true, isUserDragging = false),
        )
        assertFalse(policy.isFollowingBottom)

        val cmd = policy.onListChanged(
            snapshot(count = 3, lastId = "m2", lastStreaming = true, lastContentLength = 30),
        )
        assertEquals(ChatScrollCommand.None, cmd)
    }

    @Test
    fun scrollingBackToBottomRelocksFollowing() {
        val policy = ChatScrollFollowPolicy()
        policy.onListChanged(snapshot(count = 3, lastStreaming = true, lastContentLength = 10))
        policy.onScrollObservation(
            ChatScrollObservation(isScrollInProgress = true, canScrollForward = true, isUserDragging = true),
        )
        assertFalse(policy.isFollowingBottom)
        // 用户滑回底部（惯性结束时 canScrollForward=false）
        policy.onScrollObservation(
            ChatScrollObservation(isScrollInProgress = true, canScrollForward = false, isUserDragging = false),
        )
        assertTrue(policy.isFollowingBottom)
        val cmd = policy.onListChanged(
            snapshot(count = 3, lastId = "m2", lastStreaming = true, lastContentLength = 40),
        )
        assertEquals(ChatScrollCommand.JumpToBottom(animated = false), cmd)
    }

    @Test
    fun historyPrependDoesNotPullToBottom() {
        val policy = ChatScrollFollowPolicy()
        policy.onListChanged(snapshot(count = 5, firstId = "m10", lastId = "m14"))
        // 上翻读历史并解锁
        policy.onScrollObservation(
            ChatScrollObservation(isScrollInProgress = true, canScrollForward = true, isUserDragging = true),
        )
        assertEquals(ChatScrollCommand.None, policy.onListChanged(snapshot(count = 5, firstId = "m10", lastId = "m14")))
        // 历史 prepend：条数变多、首条变化、尾条不变 → 不拽底
        val cmd = policy.onListChanged(snapshot(count = 15, firstId = "m0", lastId = "m14"))
        assertEquals(ChatScrollCommand.None, cmd)
        assertFalse(policy.isFollowingBottom)
    }

    @Test
    fun historyPrependDoesNotReengageEvenWhenAtBottom() {
        val policy = ChatScrollFollowPolicy()
        policy.onListChanged(snapshot(count = 5, firstId = "m10", lastId = "m14"))
        // 即使在底部（默认跟随），历史 prepend 也不应触发滚动指令
        val cmd = policy.onListChanged(snapshot(count = 15, firstId = "m0", lastId = "m14"))
        assertEquals(ChatScrollCommand.None, cmd)
    }

    @Test
    fun sendingOwnMessageForcesBottomEvenWhenScrolledUp() {
        val policy = ChatScrollFollowPolicy()
        policy.onListChanged(snapshot(count = 5, firstId = "m10", lastId = "m14"))
        policy.onScrollObservation(
            ChatScrollObservation(isScrollInProgress = true, canScrollForward = true, isUserDragging = true),
        )
        assertFalse(policy.isFollowingBottom)
        // store.send 追加一条流式 assistant 占位在尾部 → 强制贴底
        val cmd = policy.onListChanged(
            snapshot(
                count = 7,
                firstId = "m10",
                lastId = "bubble-1",
                lastRole = ChatRole.Assistant,
                lastStreaming = true,
            ),
        )
        assertEquals(ChatScrollCommand.JumpToBottom(animated = false), cmd)
        assertTrue(policy.isFollowingBottom)
    }

    @Test
    fun switchingSessionResetsToBottom() {
        val policy = ChatScrollFollowPolicy()
        policy.onListChanged(snapshot(count = 5, firstId = "a0", lastId = "a4"))
        policy.onScrollObservation(
            ChatScrollObservation(isScrollInProgress = true, canScrollForward = true, isUserDragging = true),
        )
        assertFalse(policy.isFollowingBottom)
        // 首尾同时变化 = 切会话：跳底并重新锁定
        val cmd = policy.onListChanged(
            snapshot(count = 8, firstId = "b0", lastId = "b7", lastRole = ChatRole.User),
        )
        assertEquals(ChatScrollCommand.JumpToBottom(animated = false), cmd)
        assertTrue(policy.isFollowingBottom)
    }

    @Test
    fun toolRowAppendedFollowsOnlyWhenAtBottom() {
        val policy = ChatScrollFollowPolicy()
        policy.onListChanged(
            snapshot(count = 3, firstId = "m0", lastId = "m2", lastRole = ChatRole.Assistant, lastStreaming = true),
        )
        val appendTool = snapshot(
            count = 4,
            firstId = "m0",
            lastId = "tool-1",
            lastRole = ChatRole.Tool,
            lastStreaming = false,
        )
        assertEquals(ChatScrollCommand.JumpToBottom(animated = false), policy.onListChanged(appendTool))

        policy.onScrollObservation(
            ChatScrollObservation(isScrollInProgress = true, canScrollForward = true, isUserDragging = true),
        )
        val appendTool2 = snapshot(
            count = 5,
            firstId = "m0",
            lastId = "tool-2",
            lastRole = ChatRole.Tool,
            lastStreaming = false,
        )
        assertEquals(ChatScrollCommand.None, policy.onListChanged(appendTool2))
    }

    @Test
    fun clearingListResetsFollowState() {
        val policy = ChatScrollFollowPolicy()
        policy.onListChanged(snapshot(count = 3))
        policy.onScrollObservation(
            ChatScrollObservation(isScrollInProgress = true, canScrollForward = true, isUserDragging = true),
        )
        assertFalse(policy.isFollowingBottom)
        assertEquals(ChatScrollCommand.None, policy.onListChanged(ChatListScrollSnapshot()))
        assertTrue(policy.isFollowingBottom)
        // 清空后重新有消息 → 跳底
        assertEquals(
            ChatScrollCommand.JumpToBottom(animated = false),
            policy.onListChanged(snapshot(count = 1, firstId = "x", lastId = "x")),
        )
    }

    @Test
    fun lockToBottomReengagesAfterUserScroll() {
        val policy = ChatScrollFollowPolicy()
        policy.onListChanged(snapshot(count = 3))
        policy.onScrollObservation(
            ChatScrollObservation(isScrollInProgress = true, canScrollForward = true, isUserDragging = true),
        )
        policy.lockToBottom()
        assertTrue(policy.isFollowingBottom)
        val cmd = policy.onListChanged(
            snapshot(count = 3, lastId = "m2", lastStreaming = true, lastContentLength = 5),
        )
        assertEquals(ChatScrollCommand.JumpToBottom(animated = false), cmd)
    }

    @Test
    fun unchangedListYieldsNoCommand() {
        val policy = ChatScrollFollowPolicy()
        policy.onListChanged(snapshot(count = 3, lastStreaming = false, lastContentLength = 10))
        val cmd = policy.onListChanged(snapshot(count = 3, lastStreaming = false, lastContentLength = 10))
        assertEquals(ChatScrollCommand.None, cmd)
    }

    @Test
    fun snapshotUsesFirstAndLastElementsOnly() {
        val messages = listOf(
            msg("u1", ChatRole.User, "hello"),
            msg("a1", ChatRole.Assistant, "partial", streaming = true),
        )
        val snap = messages.toChatListScrollSnapshot()
        assertEquals(2, snap.count)
        assertEquals("u1", snap.firstId)
        assertEquals("a1", snap.lastId)
        assertEquals(ChatRole.Assistant, snap.lastRole)
        assertEquals(7, snap.lastContentLength)
        assertTrue(snap.lastStreaming)

        val empty = emptyList<CopilotMessage>().toChatListScrollSnapshot()
        assertEquals(ChatListScrollSnapshot(), empty)
    }
}

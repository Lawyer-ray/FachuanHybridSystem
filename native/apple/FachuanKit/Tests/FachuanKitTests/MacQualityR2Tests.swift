import Foundation
import Observation
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// macOS 质量审查 R2 · §6.3 测试空白补强（一）：
/// - `StreamingMessageBuffer`：混合 append 顺序、影子缓冲、等值守卫、延迟发布与大批量重建；
/// - 滚动状态机：`ChatScrollBottomState`、`ReadingAnchorStore`、`ChatScrollGeometryMetrics`、`ChatScrollModel` 未覆盖分支。
///
/// 只测纯逻辑/主线程状态，不触碰 SwiftUI 渲染或真实 NSEvent 流。
@MainActor
final class MacQualityR2Tests: XCTestCase {

    // MARK: - Helpers

    private final class ObservationFlag: @unchecked Sendable {
        private let lock = NSLock()
        private var marked = false

        func mark() {
            lock.lock()
            marked = true
            lock.unlock()
        }

        var isMarked: Bool {
            lock.lock()
            defer { lock.unlock() }
            return marked
        }
    }

    private func waitUntil(
        _ label: String,
        timeout: Duration = .seconds(2),
        _ condition: @MainActor () -> Bool
    ) async throws {
        let deadline = ContinuousClock.now + timeout
        while !condition() {
            if ContinuousClock.now > deadline {
                XCTFail("等待超时：\(label)")
                return
            }
            try await Task.sleep(for: .milliseconds(10))
        }
    }

    private func draftKey(_ sessionID: String, account: AccountNamespace) -> DraftKey {
        DraftKey(account: account, destination: .session(sessionID), scope: .chat)
    }

    // MARK: - StreamingMessageBuffer · 初始化与混合 append

    func testStreamingBufferInitialValuesMirrorToRawShadow() {
        let empty = StreamingMessageBuffer()
        XCTAssertEqual(empty.content, "")
        XCTAssertEqual(empty.thinking, "")
        XCTAssertFalse(empty.thinkingDone)
        XCTAssertEqual(empty.revision, 0)
        XCTAssertEqual(empty.rawContent, "")
        XCTAssertEqual(empty.rawThinking, "")
        XCTAssertFalse(empty.rawThinkingDone)
        XCTAssertFalse(empty.hasPendingUIUpdate)

        let seeded = StreamingMessageBuffer(content: "已有正文", thinking: "已有思考", thinkingDone: true)
        XCTAssertEqual(seeded.content, "已有正文")
        XCTAssertEqual(seeded.thinking, "已有思考")
        XCTAssertTrue(seeded.thinkingDone)
        XCTAssertEqual(seeded.rawContent, "已有正文")
        XCTAssertEqual(seeded.rawThinking, "已有思考")
        XCTAssertTrue(seeded.rawThinkingDone)
        XCTAssertEqual(seeded.revision, 0)
    }

    func testStreamingBufferMixedThinkingAndDeltaKeepsOrderAndDoneSemantics() {
        let buffer = StreamingMessageBuffer()

        // 1. 仅 thinking：rawThinkingDone=false，content 不动。
        buffer.append(thinking: "先看", delta: nil, publishToUI: true)
        XCTAssertEqual(buffer.thinking, "先看")
        XCTAssertEqual(buffer.rawThinking, "先看")
        XCTAssertFalse(buffer.thinkingDone)
        XCTAssertEqual(buffer.content, "")
        XCTAssertEqual(buffer.revision, 1)

        // 2. 同一帧同时给 thinking + delta：先拼 thinking，再拼 delta；delta 把 thinkingDone 置 true。
        buffer.append(thinking: "条款", delta: "第一条：", publishToUI: true)
        XCTAssertEqual(buffer.thinking, "先看条款")
        XCTAssertEqual(buffer.rawThinking, "先看条款")
        XCTAssertEqual(buffer.content, "第一条：")
        XCTAssertEqual(buffer.rawContent, "第一条：")
        XCTAssertTrue(buffer.thinkingDone)
        XCTAssertTrue(buffer.rawThinkingDone)
        XCTAssertEqual(buffer.revision, 2)

        // 3. 后续 delta 继续追加且顺序不丢不重。
        buffer.append(thinking: nil, delta: "违约责任。", publishToUI: true)
        buffer.append(thinking: nil, delta: "第二条：", publishToUI: true)
        XCTAssertEqual(buffer.content, "第一条：违约责任。第二条：")
        XCTAssertEqual(buffer.rawContent, buffer.content)
        XCTAssertEqual(buffer.thinking, "先看条款")
        XCTAssertEqual(buffer.thinkingDone, true)
        XCTAssertEqual(buffer.revision, 4)

        // 4. 正文之后再来 thinking：thinking 继续追加，并把 thinkingDone 重置为 false。
        buffer.append(thinking: "补充", delta: nil, publishToUI: true)
        XCTAssertEqual(buffer.thinking, "先看条款补充")
        XCTAssertFalse(buffer.thinkingDone)
        XCTAssertFalse(buffer.rawThinkingDone)
        XCTAssertEqual(buffer.content, "第一条：违约责任。第二条：", "追加 thinking 不得改动正文")
        XCTAssertEqual(buffer.revision, 5)
    }

    // MARK: - StreamingMessageBuffer · 空串/空值不产生写入、revision 不前进

    func testStreamingBufferEmptyChunksAreNoOpsAndDoNotAdvanceRevision() {
        let buffer = StreamingMessageBuffer()
        buffer.append(thinking: nil, delta: nil, publishToUI: true)
        buffer.append(thinking: "", delta: "", publishToUI: true)
        buffer.append(thinking: "", delta: nil, publishToUI: false)
        buffer.append(thinking: nil, delta: "", publishToUI: false)

        XCTAssertEqual(buffer.revision, 0)
        XCTAssertFalse(buffer.hasPendingUIUpdate)
        XCTAssertEqual(buffer.content, "")
        XCTAssertEqual(buffer.thinking, "")

        // 已经有待发布状态时，空 chunk 不得把 pending 清掉，也不得触发发布。
        let seeded = StreamingMessageBuffer(content: "x", thinking: "y", thinkingDone: true)
        seeded.append(thinking: nil, delta: "z", publishToUI: false)
        let revisionBeforeEmpty = seeded.revision
        seeded.append(thinking: "", delta: nil, publishToUI: false)
        XCTAssertEqual(seeded.revision, revisionBeforeEmpty)
        XCTAssertTrue(seeded.hasPendingUIUpdate)
        XCTAssertEqual(seeded.rawContent, "xz")
        XCTAssertEqual(seeded.content, "x")
    }

    // MARK: - StreamingMessageBuffer · 滚动中延迟发布与一次补齐

    func testStreamingBufferDefersPublicationMultipleTimesThenPublishesOnce() {
        let buffer = StreamingMessageBuffer()
        buffer.append(thinking: "思考一", delta: nil, publishToUI: true)
        let revisionBeforeScroll = buffer.revision

        // 连续 3 帧滚动中：raw 影子全部累积，UI 字段与 revision 保持冻结。
        buffer.append(thinking: nil, delta: "A", publishToUI: false)
        buffer.append(thinking: "思考二", delta: "B", publishToUI: false)
        buffer.append(thinking: nil, delta: "C", publishToUI: false)
        XCTAssertEqual(buffer.rawContent, "ABC")
        XCTAssertEqual(buffer.rawThinking, "思考一思考二")
        XCTAssertTrue(buffer.rawThinkingDone)
        XCTAssertEqual(buffer.content, "")
        XCTAssertEqual(buffer.thinking, "思考一")
        XCTAssertEqual(buffer.revision, revisionBeforeScroll)
        XCTAssertTrue(buffer.hasPendingUIUpdate)

        // 停滚：一次补齐所有内容，只前进一帧 revision。
        buffer.publishPendingIfNeeded()
        XCTAssertEqual(buffer.content, "ABC")
        XCTAssertEqual(buffer.thinking, "思考一思考二")
        XCTAssertTrue(buffer.thinkingDone)
        XCTAssertEqual(buffer.revision, revisionBeforeScroll + 1)
        XCTAssertFalse(buffer.hasPendingUIUpdate)

        // 没有 pending 时再次调用是严格 no-op。
        buffer.publishPendingIfNeeded()
        XCTAssertEqual(buffer.revision, revisionBeforeScroll + 1)
        XCTAssertEqual(buffer.content, "ABC")
    }

    func testStreamingBufferPublishesImmediatelyAfterPendingBatchWhenNextFramePublishesToUI() {
        let buffer = StreamingMessageBuffer()
        buffer.append(thinking: nil, delta: "滚动前", publishToUI: true)
        let revisionBeforeScroll = buffer.revision

        buffer.append(thinking: nil, delta: "滚动中", publishToUI: false)
        XCTAssertTrue(buffer.hasPendingUIUpdate)
        XCTAssertEqual(buffer.content, "滚动前")

        // 下一帧恢复 publishToUI=true：一次性把此前滚动期间的累积一起发布，pending 清除。
        buffer.append(thinking: nil, delta: "恢复后", publishToUI: true)
        XCTAssertEqual(buffer.content, "滚动前滚动中恢复后")
        XCTAssertEqual(buffer.rawContent, buffer.content)
        XCTAssertEqual(buffer.revision, revisionBeforeScroll + 1)
        XCTAssertFalse(buffer.hasPendingUIUpdate)
    }

    // MARK: - StreamingMessageBuffer · 等值守卫（不重复写未变化的 Observables）

    func testStreamingBufferThinkingOnlyAppendDoesNotRewriteContentObservation() {
        let buffer = StreamingMessageBuffer()
        buffer.append(thinking: nil, delta: "正文", publishToUI: true)

        let contentChanged = ObservationFlag()
        withObservationTracking {
            _ = buffer.content
        } onChange: {
            contentChanged.mark()
        }
        buffer.append(thinking: "只写思考", delta: nil, publishToUI: true)
        XCTAssertFalse(contentChanged.isMarked, "仅 thinking 变化时不得写入未变化的 content")
        XCTAssertEqual(buffer.content, "正文")

        let thinkingChanged = ObservationFlag()
        withObservationTracking {
            _ = buffer.thinking
        } onChange: {
            thinkingChanged.mark()
        }
        buffer.append(thinking: "再写一句", delta: nil, publishToUI: true)
        XCTAssertTrue(thinkingChanged.isMarked, "thinking 真正变化时必须触发观察失效")

        // thinkingDone 已是 true 时继续 append delta，不应重写 thinkingDone。
        buffer.append(thinking: nil, delta: "续写", publishToUI: true)
        let thinkingDoneChanged = ObservationFlag()
        withObservationTracking {
            _ = buffer.thinkingDone
        } onChange: {
            thinkingDoneChanged.mark()
        }
        buffer.append(thinking: nil, delta: "再续写", publishToUI: true)
        XCTAssertFalse(thinkingDoneChanged.isMarked, "thinkingDone 等值不得重复写入")
        XCTAssertTrue(buffer.thinkingDone)
    }

    // MARK: - StreamingMessageBuffer · 大批量追加/逐块重建一致性

    func testStreamingBufferLargeChunkedAppendMatchesRawShadow() {
        let buffer = StreamingMessageBuffer()
        let chunk = String(repeating: "合同条款审查。", count: 200)
        var expected = ""
        for index in 0..<25 {
            expected += chunk
            // 偶数帧延迟、奇数帧立即发布；最后一帧（24）落在延迟分支，需要 flush 收尾。
            buffer.append(thinking: nil, delta: chunk, publishToUI: !index.isMultiple(of: 2))
        }
        XCTAssertTrue(buffer.hasPendingUIUpdate)
        buffer.publishPendingIfNeeded()

        XCTAssertEqual(buffer.content.utf8.count, expected.utf8.count)
        XCTAssertEqual(buffer.content, expected)
        XCTAssertEqual(buffer.rawContent, expected)
        XCTAssertTrue(buffer.content.utf8.elementsEqual(buffer.rawContent.utf8))
        XCTAssertFalse(buffer.hasPendingUIUpdate)

        // 大块文本逐帧追加后 revision 只按真正 publish 的次数前进（奇数帧 12 次立即 + 1 次 flush）。
        XCTAssertEqual(buffer.revision, 12 + 1)
    }

    // MARK: - ChatScrollBottomState · 贴底/交互状态机

    func testScrollBottomStateSetAtBottomUsesEqualityGuard() {
        let state = ChatScrollBottomState()
        XCTAssertTrue(state.isAtBottom)
        XCTAssertFalse(state.isUserInteracting)

        let sameValue = ObservationFlag()
        withObservationTracking {
            _ = state.isAtBottom
        } onChange: {
            sameValue.mark()
        }
        state.setAtBottom(true)
        XCTAssertFalse(sameValue.isMarked, "setAtBottom 等值不得写入 @Observable 属性")

        let changed = ObservationFlag()
        withObservationTracking {
            _ = state.isAtBottom
        } onChange: {
            changed.mark()
        }
        state.setAtBottom(false)
        XCTAssertTrue(changed.isMarked)
        XCTAssertFalse(state.isAtBottom)
    }

    func testScrollBottomStateInteractionSourcesCombineAndNotifyOnlyOnTransitions() {
        let state = ChatScrollBottomState()
        var callbacks: [Bool] = []
        state.onInteractionChange = { callbacks.append($0) }

        state.setUserInteracting(true)
        XCTAssertTrue(state.isUserInteracting)
        XCTAssertEqual(callbacks, [true])

        // 滚轮在拖拽期间开始/结束：总交互态未翻转，不重复回调。
        state.setWheelInteracting(true)
        XCTAssertTrue(state.isUserInteracting)
        XCTAssertEqual(callbacks, [true])
        state.setWheelInteracting(false)
        XCTAssertTrue(state.isUserInteracting, "phase 仍为 true 时总交互态保持 true")
        XCTAssertEqual(callbacks, [true])

        state.setUserInteracting(false)
        XCTAssertFalse(state.isUserInteracting)
        XCTAssertEqual(callbacks, [true, false])

        // 仅滚轮。
        state.setWheelInteracting(true)
        state.setWheelInteracting(true)
        XCTAssertEqual(callbacks, [true, false, true])
        state.setWheelInteracting(false)
        XCTAssertEqual(callbacks, [true, false, true, false])
    }

    func testScrollBottomStateResetForSessionClearsInteractionAndNotifiesOnce() {
        let state = ChatScrollBottomState()
        state.setAtBottom(false)
        var callbacks: [Bool] = []
        state.onInteractionChange = { callbacks.append($0) }
        state.setUserInteracting(true)
        state.setWheelInteracting(true)
        XCTAssertEqual(callbacks, [true])

        state.resetForSession(atBottom: true)
        XCTAssertTrue(state.isAtBottom)
        XCTAssertFalse(state.isUserInteracting)
        XCTAssertEqual(callbacks, [true, false], "重置时无论几个交互源，只回调一次 false")

        // 本来就不在交互态时，reset 不再回调。
        state.resetForSession(atBottom: false)
        XCTAssertFalse(state.isAtBottom)
        XCTAssertEqual(callbacks, [true, false])
    }

    // MARK: - ChatScrollBottomState · 跟底节流与取消

    func testScrollBottomStateScheduleFollowIsImmediateThenThrottledAndCanBeCancelled() async throws {
        let state = ChatScrollBottomState()
        var calls = 0

        state.scheduleFollowBottom { calls += 1 }
        XCTAssertEqual(calls, 1, "sticky 在底部且无交互时首帧立即跟底")

        state.scheduleFollowBottom { calls += 1 }
        XCTAssertEqual(calls, 1, "66ms 节流窗口内第二次请求只排队")
        state.scheduleFollowBottom { calls += 1 }
        XCTAssertEqual(calls, 1, "同一节流窗口只保留一个 pending 任务")

        state.cancelPendingFollow()
        try await Task.sleep(for: .milliseconds(120))
        XCTAssertEqual(calls, 1, "取消后排队动作不得执行")

        // reset 清掉 lastFollowTime：下一次请求立即执行。
        state.resetForSession(atBottom: true)
        state.scheduleFollowBottom { calls += 1 }
        XCTAssertEqual(calls, 2)
    }

    func testScrollBottomStateThrottledFollowEventuallyFiresOnce() async throws {
        let state = ChatScrollBottomState()
        var calls = 0
        state.scheduleFollowBottom { calls += 1 }
        state.scheduleFollowBottom { calls += 1 }
        state.scheduleFollowBottom { calls += 1 }
        XCTAssertEqual(calls, 1)

        try await waitUntil("节流后的跟底动作执行") { calls == 2 }
        try await Task.sleep(for: .milliseconds(100))
        XCTAssertEqual(calls, 2, "同一窗口排队的动作只能执行一次")
    }

    func testScrollBottomStateSkipsFollowWhenScrolledUpOrUserInteracting() async throws {
        let state = ChatScrollBottomState()
        var calls = 0

        state.setAtBottom(false)
        state.scheduleFollowBottom { calls += 1 }
        XCTAssertEqual(calls, 0, "用户上翻离开底部后不得抢回滚动")

        state.setAtBottom(true)
        state.setUserInteracting(true)
        state.scheduleFollowBottom { calls += 1 }
        XCTAssertEqual(calls, 0, "用户手势进行中不得调度跟底")

        state.setWheelInteracting(true)
        state.setUserInteracting(false)
        state.scheduleFollowBottom { calls += 1 }
        XCTAssertEqual(calls, 0, "滚轮交互中也算 user interacting")

        state.setWheelInteracting(false)
        state.scheduleFollowBottom { calls += 1 }
        XCTAssertEqual(calls, 1)
        try await Task.sleep(for: .milliseconds(80))
        XCTAssertEqual(calls, 1)
    }

    // MARK: - ReadingAnchorStore · 非观察引用盒

    func testReadingAnchorStoreDefaultsIsolatesPerKeyAndIsIdempotent() {
        let account = AccountNamespace.temporary
        let store = ReadingAnchorStore()
        let keyA = draftKey("session-a", account: account)
        let keyB = draftKey("session-b", account: account)

        let initial = store.anchor(for: keyA)
        XCTAssertNil(initial.topID)
        XCTAssertTrue(initial.atBottom)

        store.setTopID("m1", for: keyA)
        store.setTopID("m1", for: keyA)
        store.setAtBottom(false, for: keyA)
        XCTAssertEqual(store.anchor(for: keyA).topID, "m1")
        XCTAssertFalse(store.anchor(for: keyA).atBottom)

        XCTAssertNil(store.anchor(for: keyB).topID, "不同会话互不影响")
        XCTAssertTrue(store.anchor(for: keyB).atBottom)

        // 写回底部只改 atBottom，不清掉 topID（调用方仍可知道上次阅读位置）。
        store.setAtBottom(true, for: keyA)
        XCTAssertEqual(store.anchor(for: keyA).topID, "m1")
        XCTAssertTrue(store.anchor(for: keyA).atBottom)
    }

    func testReadingAnchorStorePruneKeepsOnlyVisibleSessionKeys() {
        let account = AccountNamespace.temporary
        let store = ReadingAnchorStore()
        let keep = draftKey("keep", account: account)
        let drop = draftKey("drop", account: account)
        let local = DraftKey(account: account, destination: .local(UUID()), scope: .chat)

        store.setTopID("m1", for: keep)
        store.setTopID("m2", for: drop)
        store.setTopID("local-top", for: local)

        store.prune(keepingSessionIDs: ["keep"])
        XCTAssertEqual(store.anchor(for: keep).topID, "m1")
        XCTAssertNil(store.anchor(for: drop).topID, "已不可见会话的锚点被清理")
        XCTAssertTrue(store.anchor(for: drop).atBottom)
        XCTAssertNil(store.anchor(for: local).topID, "本地草稿 key 没有 sessionID，不在可见集合中")
    }

    // MARK: - ChatScrollGeometryMetrics · 阈值边界

    func testScrollGeometryMetricsDistanceShortContentAndThresholdBoundary() {
        let short = ChatScrollGeometryMetrics(
            contentHeight: 300,
            visibleMinY: 0,
            visibleMaxY: 700,
            visibleHeight: 700
        )
        XCTAssertEqual(short.distanceFromBottom, 0, "短内容距离夹到 0")
        XCTAssertTrue(short.isContentShort)
        XCTAssertTrue(short.isNearBottom)

        let atThreshold = ChatScrollGeometryMetrics(
            contentHeight: 1040,
            visibleMinY: 300,
            visibleMaxY: 1000,
            visibleHeight: 700
        )
        XCTAssertEqual(atThreshold.distanceFromBottom, 40, accuracy: 0.001)
        XCTAssertFalse(atThreshold.isContentShort)
        XCTAssertTrue(atThreshold.isNearBottom, "距底恰好 40pt 仍算贴底")

        let justBeyond = ChatScrollGeometryMetrics(
            contentHeight: 1041,
            visibleMinY: 300,
            visibleMaxY: 1000,
            visibleHeight: 700
        )
        XCTAssertEqual(justBeyond.distanceFromBottom, 41, accuracy: 0.001)
        XCTAssertFalse(justBeyond.isNearBottom, "距底 41pt 离开贴底区")

        let overscroll = ChatScrollGeometryMetrics(
            contentHeight: 1000,
            visibleMinY: 200,
            visibleMaxY: 1200,
            visibleHeight: 700
        )
        XCTAssertEqual(overscroll.distanceFromBottom, 0, "回弹 overscroll 不产生负距离")
    }

    // MARK: - ChatScrollModel · 未覆盖状态转换

    func testScrollModelScrollToBottomClearsBadgeAnchorsAndPersistsPosition() {
        var model = ChatScrollModel()
        let ids = ["m1", "m2", "m3"]
        _ = model.open(sessionID: "s1", availableIDs: ids)
        _ = model.userScrolled(
            atBottom: false,
            anchor: ChatScrollAnchor(id: "m2", offset: -30),
            availableIDs: ids
        )
        XCTAssertEqual(model.contentDidChange(availableIDs: ids + ["m4"]), [.showNewContentBadge(true)])

        XCTAssertEqual(
            model.scrollToBottom(),
            [.followBottom(animated: true), .showNewContentBadge(false)]
        )
        XCTAssertTrue(model.state.atBottom)
        XCTAssertNil(model.state.anchor)
        XCTAssertFalse(model.state.showsNewContentBadge)
        XCTAssertEqual(
            model.savedPosition(for: "s1"),
            ChatScrollPosition(anchor: nil, anchorIndex: model.state.anchorIndex, atBottom: true)
        )

        // 没有提示时只发 followBottom。
        XCTAssertEqual(model.scrollToBottom(), [.followBottom(animated: true)])
    }

    func testScrollModelContentDidChangeFollowsOnlyWhenAtBottom() {
        var model = ChatScrollModel()
        _ = model.open(sessionID: "s1", availableIDs: ["m1"])
        XCTAssertEqual(model.contentDidChange(availableIDs: ["m1", "m2"]), [.followBottom(animated: false)])

        _ = model.userScrolled(
            atBottom: false,
            anchor: ChatScrollAnchor(id: "m1", offset: -10),
            availableIDs: ["m1", "m2"]
        )
        XCTAssertEqual(model.contentDidChange(availableIDs: ["m1", "m2", "m3"]), [.showNewContentBadge(true)])
        XCTAssertFalse(model.state.atBottom)
        XCTAssertEqual(model.contentDidChange(availableIDs: ["m1", "m2", "m3"]), [])
        XCTAssertEqual(model.state.anchorIndex, 0, "上翻期间新消息到达不改变阅读锚点")
    }

    func testScrollModelUserScrolledBackToBottomDismissesBadgeAndClearsAnchor() {
        var model = ChatScrollModel()
        let ids = ["m1", "m2", "m3"]
        _ = model.open(sessionID: "s1", availableIDs: ids)
        _ = model.userScrolled(
            atBottom: false,
            anchor: ChatScrollAnchor(id: "m2", offset: -20),
            availableIDs: ids
        )
        _ = model.contentDidChange(availableIDs: ids)
        XCTAssertTrue(model.state.showsNewContentBadge)

        let actions = model.userScrolled(atBottom: true, anchor: nil, availableIDs: ids)
        XCTAssertEqual(actions, [.showNewContentBadge(false)])
        XCTAssertTrue(model.state.atBottom)
        XCTAssertNil(model.state.anchor)
        XCTAssertEqual(model.state.anchorIndex, 2)
        XCTAssertFalse(model.state.showsNewContentBadge)
    }

    func testScrollModelReleaseDropsSavedPositionAndResetsCurrentState() {
        var model = ChatScrollModel()
        _ = model.open(sessionID: "A", availableIDs: ["a1"])
        _ = model.userScrolled(
            atBottom: false,
            anchor: ChatScrollAnchor(id: "a1", offset: -8),
            availableIDs: ["a1"]
        )
        _ = model.open(sessionID: "B", availableIDs: ["b1"])
        _ = model.userScrolled(
            atBottom: false,
            anchor: ChatScrollAnchor(id: "b1", offset: -12),
            availableIDs: ["b1"]
        )

        model.release(sessionID: "A")
        XCTAssertNil(model.savedPosition(for: "A"))
        XCTAssertEqual(model.state.sessionID, "B", "释放非当前会话不重置当前会话状态")
        XCTAssertEqual(model.state.anchor, ChatScrollAnchor(id: "b1", offset: -12))

        model.release(sessionID: "B")
        XCTAssertNil(model.savedPosition(for: "B"))
        XCTAssertEqual(model.state, ChatScrollState(), "释放当前会话回到默认状态")
    }

    func testScrollModelOpenSavedNotAtBottomWithoutAnchorDoesNotJump() {
        var model = ChatScrollModel()
        _ = model.open(sessionID: "A", availableIDs: ["a1", "a2"])
        _ = model.userScrolled(atBottom: false, anchor: nil, availableIDs: ["a1", "a2"])
        XCTAssertNil(model.state.anchor)
        XCTAssertFalse(model.state.atBottom)

        _ = model.open(sessionID: "B", availableIDs: ["b1"])
        let restored = model.open(sessionID: "A", availableIDs: ["a1", "a2"])
        XCTAssertEqual(restored, [], "没有有效锚点且不贴底时不发任何动作，避免把用户拉回底部")
        XCTAssertFalse(model.state.atBottom)
        XCTAssertNil(model.state.anchor)
        XCTAssertEqual(model.state.sessionID, "A")
    }

    func testScrollModelNearestAnchorHelpersClampAndHandleEmpty() {
        XCTAssertNil(ChatScrollModel.nearestAnchorIndex(for: 0, count: 0))
        XCTAssertNil(ChatScrollModel.nearestAnchorID(for: 0, in: []))
        XCTAssertEqual(ChatScrollModel.nearestAnchorIndex(for: -5, count: 3), 0)
        XCTAssertEqual(ChatScrollModel.nearestAnchorIndex(for: 99, count: 3), 2)
        XCTAssertEqual(ChatScrollModel.nearestAnchorIndex(for: 1, count: 3), 1)
        XCTAssertEqual(ChatScrollModel.nearestAnchorID(for: 99, in: ["x", "y"]), "y")
    }

    func testScrollModelLoadOlderHistoryResolvesMissingAnchorToNearestValid() {
        var model = ChatScrollModel()
        _ = model.open(sessionID: "s1", availableIDs: ["m3", "m4"])
        _ = model.userScrolled(
            atBottom: false,
            anchor: ChatScrollAnchor(id: "m3", offset: -40),
            availableIDs: ["m3", "m4"]
        )
        _ = model.open(sessionID: "s2", availableIDs: ["x"])

        // 头插后 m3 仍在，但如果锚点 ID 已不存在，则按 anchorIndex 夹到最近有效元素。
        let actions = model.loadOlderHistory(
            availableIDs: ["m1", "m2", "m4"],
            anchor: ChatScrollAnchor(id: "m-missing", offset: -40)
        )
        // open(s2) 已把 A 的位置存下；loadOlderHistory 基于当前 state（s2，anchorIndex 默认 0）解析到 m1。
        XCTAssertEqual(actions, [.keepAnchor(id: "m1", offset: -40)])
        XCTAssertFalse(model.state.atBottom)
        XCTAssertEqual(model.state.anchor, ChatScrollAnchor(id: "m1", offset: -40))
    }
}

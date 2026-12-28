// 聊天滚动状态与自动跟底支持：
// - `ReadingAnchorStore`：按会话保存 `topID`/`atBottom` 的非观察引用盒，滚动写锚点零 SwiftUI 重绘；
// - `ChatScrollFollowPolicy`：纯函数判底与流式跟底决策（用户上翻立刻解锁，不与 NSScrollView 惯性打架）；
// - `ChatScrollBottomState` / `ScrollToBottomOverlayButton` / `ChatScrollTrackingModifier`：贴底悬浮钮与跨版本滚动跟踪。
import Foundation
import Observation
import SwiftUI
import FachuanKit
#if os(macOS)
import AppKit
#endif

/// 阅读位置（`topID` / `atBottom`）按会话保存在非观察引用盒中：
/// 滚动时更新锚点不触发 `BotChatView` 整树重绘。
@MainActor
final class ReadingAnchorStore {
    struct Anchor {
        var topID: String?
        var atBottom = true
    }

    private var storage: [DraftKey: Anchor] = [:]

    func anchor(for key: DraftKey) -> Anchor {
        storage[key] ?? Anchor()
    }

    func setTopID(_ topID: String, for key: DraftKey) {
        var next = storage[key] ?? Anchor()
        guard next.topID != topID else { return }
        next.topID = topID
        storage[key] = next
    }

    func setAtBottom(_ atBottom: Bool, for key: DraftKey) {
        var next = storage[key] ?? Anchor()
        guard next.atBottom != atBottom else { return }
        next.atBottom = atBottom
        storage[key] = next
    }

    func prune(keepingSessionIDs visible: Set<String>) {
        storage = storage.filter { visible.contains($0.key.sessionID ?? "") }
    }
}

/// 滚动几何快照（纯值类型，供 `ChatScrollFollowPolicy` 判底与流式跟底使用）。
struct ChatScrollGeometryMetrics: Equatable, Sendable {
    let contentHeight: CGFloat
    let visibleMinY: CGFloat
    let visibleMaxY: CGFloat
    let visibleHeight: CGFloat

    var distanceFromBottom: CGFloat {
        max(0, contentHeight - visibleMaxY)
    }

    var isContentShort: Bool {
        contentHeight <= visibleHeight + 4
    }

    var isNearBottom: Bool {
        isContentShort || distanceFromBottom <= ChatScrollFollowPolicy.bottomThreshold
    }
}

/// 滚动几何采样（用于减少 `onScrollGeometryChange` 跨帧回调频率）：
/// - 非流式完成态仅关心是否贴底（2 次/整段滚动，中间 0 回调）；
/// - 流式远底态（用户已上翻 > 120pt）坍缩为单一常量，33ms 尾部增长与用户继续滑动均 0 回调；
/// - 仅流式贴底区（距底 ≤ 120pt）保持 4pt 量化，保证用户上翻立刻解锁、贴底顺滑跟底。
enum ChatScrollTrackedSample: Equatable, Sendable {
    case idle(isNearBottom: Bool)
    case streamingNear(ChatScrollGeometryMetrics)
    case streamingFarFromBottom
}

/// 聊天滚动自动跟底决策（纯函数）：
/// - 杜绝动态切换 `.defaultScrollAnchor(.bottom / nil)` 与 `NSScrollView` 惯性打架；
/// - 用户一旦上翻（触控板 / 滚轮 / 拖动滚动条），立刻解除跟底并取消待发跟底任务；
/// - 仅在已贴底且非用户交互期间，内容向下增长才触发节流跟底。
enum ChatScrollFollowPolicy {
    static let bottomThreshold: CGFloat = 40
    static let streamingTrackZone: CGFloat = 120

    struct Decision: Equatable, Sendable {
        let isAtBottom: Bool
        let shouldFollowBottom: Bool
        let shouldCancelFollow: Bool
    }

    static func sample(
        contentHeight: CGFloat,
        visibleMinY: CGFloat,
        visibleMaxY: CGFloat,
        visibleHeight: CGFloat,
        isStreaming: Bool
    ) -> ChatScrollTrackedSample {
        let distanceFromBottom = max(0, contentHeight - visibleMaxY)
        let isContentShort = contentHeight <= visibleHeight + 4
        let isNearBottom = isContentShort || distanceFromBottom <= bottomThreshold
        if !isStreaming {
            return .idle(isNearBottom: isNearBottom)
        }
        if !isContentShort && distanceFromBottom > streamingTrackZone {
            return .streamingFarFromBottom
        }
        return .streamingNear(ChatScrollGeometryMetrics(
            contentHeight: (contentHeight / 4).rounded() * 4,
            visibleMinY: (visibleMinY / 4).rounded() * 4,
            visibleMaxY: (visibleMaxY / 4).rounded() * 4,
            visibleHeight: (visibleHeight / 4).rounded() * 4
        ))
    }

    static func evaluate(
        previous: ChatScrollGeometryMetrics?,
        current: ChatScrollGeometryMetrics,
        wasAtBottom: Bool,
        isUserInteracting: Bool
    ) -> Decision {
        let contentShrank = previous.map { current.contentHeight < $0.contentHeight - 2 } ?? false
        let scrolledUp = previous.map { current.visibleMinY < $0.visibleMinY - 2 } ?? false

        if current.isNearBottom {
            if scrolledUp && !contentShrank {
                return Decision(isAtBottom: true, shouldFollowBottom: false, shouldCancelFollow: true)
            }
            let contentGrew = previous.map { current.contentHeight > $0.contentHeight + 1 } ?? false
            let needsFollow = contentGrew && !current.isContentShort && !isUserInteracting && current.distanceFromBottom > 2
            return Decision(isAtBottom: true, shouldFollowBottom: needsFollow, shouldCancelFollow: false)
        }

        if isUserInteracting || (scrolledUp && !contentShrank) {
            return Decision(isAtBottom: false, shouldFollowBottom: false, shouldCancelFollow: true)
        }

        let contentGrew = previous.map { current.contentHeight > $0.contentHeight + 1 } ?? false
        if wasAtBottom {
            return Decision(isAtBottom: true, shouldFollowBottom: contentGrew, shouldCancelFollow: false)
        }
        return Decision(isAtBottom: false, shouldFollowBottom: false, shouldCancelFollow: false)
    }

    /// `onScrollGeometryChange` action 的一次可应用计划（纯值，供单测与同帧合并使用）。
    struct GeometryAction: Equatable, Sendable {
        /// false = 本次采样与上次量化结果完全相同，无需任何状态写（同帧重复回调第一道闸）。
        let shouldApply: Bool
        let isAtBottom: Bool
        let shouldFollowBottom: Bool
        let shouldCancelFollow: Bool

        static func noOp(isAtBottom: Bool) -> GeometryAction {
            GeometryAction(
                shouldApply: false,
                isAtBottom: isAtBottom,
                shouldFollowBottom: false,
                shouldCancelFollow: false
            )
        }
    }

    /// 把 `(previous, current)` 量化采样 + 当前状态折叠为一次计划。
    /// 语义与改造前 action 内联 switch 完全一致，只是把「同帧多次等值采样」显式短路为 `shouldApply == false`。
    static func geometryAction(
        previous: ChatScrollTrackedSample,
        current: ChatScrollTrackedSample,
        wasAtBottom: Bool,
        isUserInteracting: Bool
    ) -> GeometryAction {
        guard previous != current else { return .noOp(isAtBottom: wasAtBottom) }
        switch current {
        case .idle(let isNearBottom):
            return GeometryAction(
                shouldApply: true,
                isAtBottom: isNearBottom,
                shouldFollowBottom: false,
                shouldCancelFollow: true
            )
        case .streamingFarFromBottom:
            return GeometryAction(
                shouldApply: true,
                isAtBottom: false,
                shouldFollowBottom: false,
                shouldCancelFollow: true
            )
        case .streamingNear(let metrics):
            let prevMetrics: ChatScrollGeometryMetrics?
            if case .streamingNear(let prev) = previous {
                prevMetrics = prev
            } else {
                prevMetrics = nil
            }
            let decision = evaluate(
                previous: prevMetrics,
                current: metrics,
                wasAtBottom: wasAtBottom,
                isUserInteracting: isUserInteracting
            )
            return GeometryAction(
                shouldApply: true,
                isAtBottom: decision.isAtBottom,
                shouldFollowBottom: decision.shouldFollowBottom,
                shouldCancelFollow: decision.shouldCancelFollow
            )
        }
    }
}

/// 把 `onScrollGeometryChange` 同一帧内的多次回调合并为下一主线程轮次的一次状态写。
///
/// 为什么需要它（R2-008）：SwiftUI 在布局事务中调用 action 时，action 里同步写 `@Observable` 的
/// `ChatScrollBottomState.isAtBottom` 或经 `scheduleFollowBottom` 直接执行 `proxy.scrollTo`，都会
/// 再次触发布局 / 滚动几何变化，使 `OnScrollGeometryChange Modifier` 在同一帧内再次进入 action，
/// 系统打 Fault：`<OnScrollGeometryChange Modifier> tried to update multiple times per frame`。
/// 这里把「待应用闭包」放在非观察引用盒里（不触发视图失效）：
/// - `previous == current`（量化等值，含同帧重复采样）直接短路：不排队、不调度、零状态写；
/// - 同一帧/同一轮次内多次到达只保留最后一次（最终态取最新采样，与逐次应用等价，中间态本就被覆盖）；
/// - 首个到达者调度一次 `Task { @MainActor }`，在布局事务之外只应用一次，行为语义不变。
@MainActor
final class ChatScrollGeometryCoalescer {
    typealias Run = @MainActor () -> Void

    private var pendingRun: Run?
    private var scheduled = false
    private(set) var appliedCount = 0

    var hasPending: Bool { pendingRun != nil }
    var isScheduled: Bool { scheduled }

    func submit(previous: ChatScrollTrackedSample, current: ChatScrollTrackedSample, run: @escaping Run) {
        guard previous != current else { return }
        pendingRun = run
        guard !scheduled else { return }
        scheduled = true
        Task { @MainActor [weak self] in
            self?.flushPending()
        }
    }

    /// 应用最新待处理闭包（同一轮次只生效一次；无待处理则空操作）。
    func flushPending() {
        scheduled = false
        guard let run = pendingRun else { return }
        pendingRun = nil
        appliedCount += 1
        run()
    }
}

/// 仅由底部「回到底部 / 有新内容」悬浮钮订阅的贴底态；
/// 贴底切换与流式跟底节流都在此收敛，不触发消息行或侧栏重绘。
@MainActor
@Observable
final class ChatScrollBottomState {
    private(set) var isAtBottom = true
    @ObservationIgnored private var phaseInteracting = false
    @ObservationIgnored private var wheelInteracting = false
    @ObservationIgnored var isUserInteracting: Bool { phaseInteracting || wheelInteracting }
    @ObservationIgnored private var pendingFollowTask: Task<Void, Never>?
    @ObservationIgnored private var lastFollowTime: ContinuousClock.Instant?
    @ObservationIgnored var onInteractionChange: ((Bool) -> Void)?

    private static let followThrottle: Duration = .milliseconds(66)

    func resetForSession(atBottom: Bool) {
        cancelPendingFollow()
        let wasInteracting = isUserInteracting
        phaseInteracting = false
        wheelInteracting = false
        lastFollowTime = nil
        if isAtBottom != atBottom {
            isAtBottom = atBottom
        }
        if wasInteracting {
            onInteractionChange?(false)
        }
    }

    func setAtBottom(_ value: Bool) {
        if isAtBottom != value {
            isAtBottom = value
        }
    }

    func setUserInteracting(_ interacting: Bool) {
        let before = isUserInteracting
        phaseInteracting = interacting
        if isUserInteracting {
            cancelPendingFollow()
        }
        if before != isUserInteracting {
            onInteractionChange?(isUserInteracting)
        }
    }

    func setWheelInteracting(_ interacting: Bool) {
        let before = isUserInteracting
        wheelInteracting = interacting
        if isUserInteracting {
            cancelPendingFollow()
        }
        if before != isUserInteracting {
            onInteractionChange?(isUserInteracting)
        }
    }

    func cancelPendingFollow() {
        pendingFollowTask?.cancel()
        pendingFollowTask = nil
    }

    func scheduleFollowBottom(_ action: @escaping @MainActor () -> Void) {
        guard isAtBottom, !isUserInteracting else { return }
        let now = ContinuousClock.now
        if let last = lastFollowTime, now - last < Self.followThrottle {
            guard pendingFollowTask == nil else { return }
            let remaining = Self.followThrottle - (now - last)
            pendingFollowTask = Task { @MainActor [weak self] in
                try? await Task.sleep(for: remaining)
                guard let self, !Task.isCancelled else { return }
                self.pendingFollowTask = nil
                guard self.isAtBottom, !self.isUserInteracting else { return }
                self.lastFollowTime = ContinuousClock.now
                action()
            }
            return
        }
        lastFollowTime = now
        action()
    }
}

/// 仅订阅 `scrollState.isAtBottom` 的轻量悬浮按钮。
struct ScrollToBottomOverlayButton: View {
    let scrollState: ChatScrollBottomState
    let hasMessages: Bool
    let isStreaming: Bool
    let onTap: () -> Void

    var body: some View {
        if !scrollState.isAtBottom && hasMessages {
            Button(action: onTap) {
                HStack(spacing: 4) {
                    Image(systemName: "arrow.down")
                        .font(.system(size: 12, weight: .semibold))
                        .accessibilityHidden(true)
                    if isStreaming {
                        Text("有新内容")
                            .font(FachuanType.meta)
                    }
                }
                .foregroundStyle(FachuanColor.foreground)
                .padding(.horizontal, 10)
                .frame(minWidth: 30, minHeight: 30)
                .background(FachuanColor.card, in: Capsule())
                .overlay(Capsule().stroke(FachuanColor.border, lineWidth: 1))
                .shadow(color: Color.black.opacity(0.08), radius: 4, x: 0, y: 2)
            }
            .buttonStyle(.plain)
            .padding(.trailing, FachuanSpacing.lg)
            .padding(.bottom, 12)
            .accessibilityLabel("回到底部")
        }
    }
}

/// macOS 流式期硬件滚轮/触控板惯性监听器：
/// 仅在 `isStreaming == true` 期间挂载，实时捕获触控板双指滑动、惯性减速与离散鼠标滚轮事件，
/// 让流式文本 UI 发布在滑动期间自动让路、停滚立刻补齐（类似 `NSEventTrackingRunLoopMode`）。
#if os(macOS)
@MainActor
final class StreamingScrollWheelMonitor {
    private var monitor: Any?
    private var settleTask: Task<Void, Never>?
    private var onStateChange: ((Bool) -> Void)?

    func update(active: Bool, onStateChange: @escaping @MainActor (Bool) -> Void) {
        self.onStateChange = onStateChange
        if active {
            guard monitor == nil else { return }
            monitor = NSEvent.addLocalMonitorForEvents(matching: .scrollWheel) { [weak self] event in
                self?.handle(event)
                return event
            }
        } else {
            stop()
        }
    }

    func stop() {
        settleTask?.cancel()
        settleTask = nil
        if let monitor {
            NSEvent.removeMonitor(monitor)
            self.monitor = nil
        }
        onStateChange?(false)
    }

    private func handle(_ event: NSEvent) {
        let phase = event.phase
        let momentum = event.momentumPhase

        if momentum == .ended || momentum == .cancelled {
            settleTask?.cancel()
            settleTask = nil
            onStateChange?(false)
            return
        }

        if phase == .began || phase == .changed || momentum == .began || momentum == .changed {
            onStateChange?(true)
            scheduleSettle(after: .milliseconds(180))
            return
        }

        if phase == .ended || phase == .cancelled {
            // 手指离板后若无惯性接棒，65ms 内立刻恢复流式 UI 发布。
            scheduleSettle(after: .milliseconds(65))
            return
        }

        // 离散鼠标滚轮（phase / momentumPhase 均为空）
        if abs(event.scrollingDeltaY) > 0.01 || abs(event.scrollingDeltaX) > 0.01 {
            onStateChange?(true)
            scheduleSettle(after: .milliseconds(140))
        }
    }

    private func scheduleSettle(after delay: Duration) {
        settleTask?.cancel()
        settleTask = Task { @MainActor [weak self] in
            try? await Task.sleep(for: delay)
            guard let self, !Task.isCancelled else { return }
            self.settleTask = nil
            self.onStateChange?(false)
        }
    }
}
#endif

/// macOS 15+ / iOS 18+ 使用 `onScrollGeometryChange` + `onScrollPhaseChange` 精确识别用户上翻与流式增长；
/// macOS 14 / iOS 17 回退到尾部缓冲版本变化时的节流跟底，同样不动态切换 `defaultScrollAnchor`。
struct ChatScrollTrackingModifier: ViewModifier {
    let key: DraftKey
    let isCurrent: () -> Bool
    let isStreaming: Bool
    let streamTailVersion: Int
    let liveTailBuffer: StreamingMessageBuffer?
    let readingStore: ReadingAnchorStore
    let scrollState: ChatScrollBottomState
    let onFollowBottom: @MainActor () -> Void
    let onScrollInteractionChange: ((Bool) -> Void)?

    #if os(macOS)
    @State private var wheelMonitor = StreamingScrollWheelMonitor()
    #endif
    @State private var geometryCoalescer = ChatScrollGeometryCoalescer()

    func body(content: Content) -> some View {
        trackedContent(content)
            .onAppear {
                scrollState.onInteractionChange = onScrollInteractionChange
                #if os(macOS)
                wheelMonitor.update(active: isStreaming) { active in
                    scrollState.setWheelInteracting(active)
                }
                #endif
            }
            .onChange(of: isStreaming) { _, streaming in
                scrollState.onInteractionChange = onScrollInteractionChange
                #if os(macOS)
                wheelMonitor.update(active: streaming) { active in
                    scrollState.setWheelInteracting(active)
                }
                #endif
            }
            .onDisappear {
                #if os(macOS)
                wheelMonitor.stop()
                #endif
                scrollState.setUserInteracting(false)
                scrollState.onInteractionChange = nil
            }
    }

    @ViewBuilder
    private func trackedContent(_ content: Content) -> some View {
        if #available(macOS 15.0, iOS 18.0, *) {
            content
                .onScrollPhaseChange { _, newPhase in
                    scrollState.onInteractionChange = onScrollInteractionChange
                    scrollState.setUserInteracting(newPhase == .interacting || newPhase == .decelerating)
                }
                .onScrollGeometryChange(for: ChatScrollTrackedSample.self) { geo in
                    ChatScrollFollowPolicy.sample(
                        contentHeight: geo.contentSize.height,
                        visibleMinY: geo.visibleRect.minY,
                        visibleMaxY: geo.visibleRect.maxY,
                        visibleHeight: geo.visibleRect.height,
                        isStreaming: isStreaming
                    )
                } action: { previous, current in
                    guard isCurrent() else { return }
                    // R2-008：同帧多次回调合并在下一主线程轮次写一次；等值采样在 submit 内直接短路。
                    geometryCoalescer.submit(previous: previous, current: current) {
                        guard isCurrent() else { return }
                        let action = ChatScrollFollowPolicy.geometryAction(
                            previous: previous,
                            current: current,
                            wasAtBottom: scrollState.isAtBottom,
                            isUserInteracting: scrollState.isUserInteracting
                        )
                        guard action.shouldApply else { return }
                        if action.shouldCancelFollow {
                            scrollState.cancelPendingFollow()
                        }
                        scrollState.setAtBottom(action.isAtBottom)
                        readingStore.setAtBottom(action.isAtBottom, for: key)
                        if action.shouldFollowBottom {
                            scrollState.scheduleFollowBottom(onFollowBottom)
                        }
                    }
                }
        } else {
            let tailTick = liveTailBuffer?.revision ?? UInt64(max(0, streamTailVersion))
            content
                .onChange(of: tailTick) { _, _ in
                    guard isStreaming, isCurrent(), scrollState.isAtBottom, !scrollState.isUserInteracting else { return }
                    scrollState.scheduleFollowBottom(onFollowBottom)
                }
        }
    }
}

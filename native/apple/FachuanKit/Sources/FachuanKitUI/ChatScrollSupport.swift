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
                    switch current {
                    case .idle(let isNearBottom):
                        scrollState.cancelPendingFollow()
                        scrollState.setAtBottom(isNearBottom)
                        readingStore.setAtBottom(isNearBottom, for: key)
                    case .streamingFarFromBottom:
                        scrollState.cancelPendingFollow()
                        scrollState.setAtBottom(false)
                        readingStore.setAtBottom(false, for: key)
                    case .streamingNear(let metrics):
                        let prevMetrics: ChatScrollGeometryMetrics?
                        if case .streamingNear(let prev) = previous {
                            prevMetrics = prev
                        } else {
                            prevMetrics = nil
                        }
                        let decision = ChatScrollFollowPolicy.evaluate(
                            previous: prevMetrics,
                            current: metrics,
                            wasAtBottom: scrollState.isAtBottom,
                            isUserInteracting: scrollState.isUserInteracting
                        )
                        if decision.shouldCancelFollow {
                            scrollState.cancelPendingFollow()
                        }
                        scrollState.setAtBottom(decision.isAtBottom)
                        readingStore.setAtBottom(decision.isAtBottom, for: key)
                        if decision.shouldFollowBottom {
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

// 轮次大纲（长会话导航）+ 本轮输出速度小尾注（对齐 Web `TurnRail` / `TurnStatsView`）。
//
// - `TurnOutlineOverlayButton`：消息区右上角小胶囊，展开 `TurnOutlineListView` popover；
//   点击某一轮回调 `promptId`（由宿主复用 `pendingJumpMessageID` 滚到该轮提问）。
// - `TurnStatsFooterView`：输入区底部右侧一行小字（与「输出/输入 tokens」同一行）。
//   流式期每 250ms 刷新 `≈ N tok/s`；结束后切 `[≈] N tokens · 平均 M tok/s · 用时 Ss`。
//   数据来自 `TurnStatsLedger`（内存账，不存正文）；没有任何可展示数字时整段隐藏，不虚构。
import Foundation
import SwiftUI
import FachuanKit

// MARK: - 滚动跟踪（当前轮随滚动前移 + 显示门槛，对齐 Web MessageList.tsx / TurnRail.tsx）

/// 滚动坐标空间名与探针的共享常量（非 actor 隔离，供 `@Sendable` 几何变换闭包读取）。
public enum TurnOutlineScrollSpace {
    /// `ScrollView.coordinateSpace(.named(...))` 与各轮次锚点共用的坐标空间名。
    public static let name = "fachuan.botChat.scroll"
}

/// 轮次大纲的滚动跟踪器（非 `@Observable`）：
/// - 滚动钩子只往盒里写数字（O(1)、零 SwiftUI 失效），合并到下一主线程轮次算一次；
/// - 只有「可见性 / 当前轮」真的变了才回调 `onStateChange`，由宿主的小视图更新 `@State`，
///   不把滚动事件与流式更新打回 `BotChatView` 整树。
///
/// 语义对齐 Web `MessageList.tsx`：
/// - 显示门槛：`scrollTop > 60 && turns.length >= 4`（`TurnOutlineVisibility`）；
/// - 当前轮：文档顺序里**最后一个**已到达阅读线（顶部 +80pt）的提问锚点；
///   没有锚点到达阅读线时回退 `fallbackPromptId`（最后一条 user 消息）。
@MainActor
public final class TurnOutlineScrollTracker {
    public struct PublishedState: Equatable, Sendable {
        public var visible: Bool
        public var activePromptId: String?

        public init(visible: Bool = false, activePromptId: String? = nil) {
            self.visible = visible
            self.activePromptId = activePromptId
        }
    }

    private var scrollTop: Double = 0
    /// 提问锚点 id → 其在滚动视口坐标中的顶部 minY（离屏后被 LazyVStack 卸载的行保留最后一次观测值；
    /// 已滑出顶部上方时那个值仍是负数，继续满足「已到达阅读线」的语义，不会丢当前轮）。
    private var promptMinY: [String: Double] = [:]
    private var orderedPromptIds: [String] = []
    private var fallbackPromptId: String?
    private var lastPublished = PublishedState()
    private var recomputeScheduled = false
    /// 可见性 / 当前轮变化回调（宿主在 `onAppear` 设置、`onDisappear` 清空）。
    public var onStateChange: ((PublishedState) -> Void)?

    public init() {}

    /// 最近一次对外发布的状态（宿主 `onAppear` 用它做首帧同步）。
    public var publishedState: PublishedState { lastPublished }

    /// 更新目前滚出顶部的内容高度（0 = 贴顶；由 `onScrollGeometryChange` 或回退探针写入）。
    public func setScrollTop(_ value: Double) {
        let next = value.isFinite ? max(0, value) : 0
        guard next != scrollTop else { return }
        scrollTop = next
        scheduleRecompute()
    }

    /// 更新某个提问锚点在滚动视口坐标中的顶部 minY。
    public func setPromptMinY(_ minY: Double, promptId: String) {
        guard minY.isFinite else { return }
        if let existing = promptMinY[promptId], abs(existing - minY) < 0.5 { return }
        promptMinY[promptId] = minY
        scheduleRecompute()
    }

    /// 大纲轮次顺序（`TurnOutline.build` 的 promptId 顺序）与回退锚点。
    public func updateTurns(orderedPromptIds: [String], fallbackPromptId: String?) {
        guard orderedPromptIds != self.orderedPromptIds || fallbackPromptId != self.fallbackPromptId else { return }
        self.orderedPromptIds = orderedPromptIds
        self.fallbackPromptId = fallbackPromptId
        let allowed = Set(orderedPromptIds)
        promptMinY = promptMinY.filter { allowed.contains($0.key) }
        scheduleRecompute()
    }

    /// 切会话 / 清空（框架按 `SelectionEpoch` 隔离跟踪器；显式清空供测试与异常复位）。
    public func reset() {
        promptMinY.removeAll()
        scrollTop = 0
        orderedPromptIds.removeAll()
        fallbackPromptId = nil
        lastPublished = PublishedState()
        onStateChange?(lastPublished)
    }

    /// 按当前输入计算应发布的状态（纯函数入口，供单测与 `recompute` 共用）。
    public func currentState() -> PublishedState {
        Self.resolveState(
            scrollTop: scrollTop,
            promptMinY: promptMinY,
            orderedPromptIds: orderedPromptIds,
            fallbackPromptId: fallbackPromptId
        )
    }

    /// 纯函数：滚动位置 + 锚点 minY + 轮次顺序 → `(visible, activePromptId)`。
    nonisolated public static func resolveState(
        scrollTop: Double,
        promptMinY: [String: Double],
        orderedPromptIds: [String],
        fallbackPromptId: String?
    ) -> PublishedState {
        let visible = TurnOutlineVisibility.shouldShow(
            turnsCount: orderedPromptIds.count,
            scrolledUp: TurnOutlineVisibility.isScrolledUp(scrollTop: scrollTop)
        )
        guard visible else { return PublishedState(visible: false, activePromptId: nil) }
        let passed = promptMinY
            .filter { $0.value <= TurnOutlineVisibility.activeTopOffset }
            .map(\.key)
        let active = TurnOutlineActiveSelection.resolve(
            visiblePromptIds: passed,
            ordered: orderedPromptIds,
            fallback: fallbackPromptId
        )
        return PublishedState(visible: true, activePromptId: active)
    }

    /// 合帧：同一主线程轮次内多次几何回调只为一次重算（对应 Web 的 rAF 合帧）。
    private func scheduleRecompute() {
        guard !recomputeScheduled else { return }
        recomputeScheduled = true
        Task { @MainActor [weak self] in
            guard let self else { return }
            self.recomputeScheduled = false
            self.recompute()
        }
    }

    private func recompute() {
        let next = currentState()
        guard next != lastPublished else { return }
        lastPublished = next
        onStateChange?(next)
    }
}

/// 按 `SelectionEpoch` 隔离的跟踪器注册表（窗口内切会话/切草稿自动换新跟踪器，
/// 与 `TurnStatsLedger.shared` 同样是有界的进程级查找表；只存几何数字，不存正文）。
@MainActor
public final class TurnOutlineScrollRegistry {
    public static let shared = TurnOutlineScrollRegistry()
    public static let capacity = 16

    private var trackers: [SelectionEpoch?: TurnOutlineScrollTracker] = [:]
    private var order: [SelectionEpoch?] = []

    public init() {}

    public func tracker(for selection: SelectionEpoch?) -> TurnOutlineScrollTracker {
        if let existing = trackers[selection] {
            order.removeAll { $0 == selection }
            order.append(selection)
            return existing
        }
        let tracker = TurnOutlineScrollTracker()
        trackers[selection] = tracker
        order.append(selection)
        while order.count > Self.capacity {
            let oldest = order.removeFirst()
            trackers.removeValue(forKey: oldest)
        }
        return tracker
    }
}

/// 测量顶部内容相对滚动视口的 minY 的零尺寸探针（macOS 14 / iOS 17 回退路径）。
/// 挂在滚动内容最顶部（无额外 top padding），所以 `scrollTop = 0 - minY`（向下滚动时 minY 为负）。
public struct TurnOutlineScrollOffsetProbe: View {
    let tracker: TurnOutlineScrollTracker

    public init(tracker: TurnOutlineScrollTracker) {
        self.tracker = tracker
    }

    public var body: some View {
        if #available(macOS 15.0, iOS 18.0, *) {
            Color.clear.frame(height: 0)
        } else {
            GeometryReader { proxy in
                let minY = proxy.frame(in: .named(TurnOutlineScrollSpace.name)).minY
                Color.clear
                    .onAppear { tracker.setScrollTop(-minY) }
                    .onChange(of: minY) { _, value in
                        tracker.setScrollTop(-value)
                    }
            }
            .frame(height: 0)
            .allowsHitTesting(false)
        }
    }
}

/// macOS 15+ / iOS 18+ 使用 `onScrollGeometryChange` 直接取 `scrollTop = contentOffset.y + contentInsets.top`
/// （与 Web `el.scrollTop` 同口径，0 = 贴顶）。
struct TurnOutlineScrollGeometryObserver: ViewModifier {
    let tracker: TurnOutlineScrollTracker

    func body(content: Content) -> some View {
        if #available(macOS 15.0, iOS 18.0, *) {
            content.onScrollGeometryChange(for: Double.self) { geometry in
                geometry.contentOffset.y + geometry.contentInsets.top
            } action: { _, newValue in
                tracker.setScrollTop(newValue)
            }
        } else {
            content
        }
    }
}

/// 单个提问轮次的几何锚点：把该轮提问行顶部 minY（滚动视口坐标）写进跟踪器。
/// 零尺寸、不参与布局与命中测试；`onGeometryChange` 只在值变化时回调，滚动期间回调很轻。
public struct TurnOutlinePromptAnchor: View {
    public let promptId: String
    let tracker: TurnOutlineScrollTracker

    public init(promptId: String, tracker: TurnOutlineScrollTracker) {
        self.promptId = promptId
        self.tracker = tracker
    }

    public var body: some View {
        if #available(macOS 15.0, iOS 18.0, *) {
            Color.clear
                .frame(width: 0, height: 0)
                .onGeometryChange(for: Double.self) { proxy in
                    proxy.frame(in: .named(TurnOutlineScrollSpace.name)).minY
                } action: { _, minY in
                    tracker.setPromptMinY(minY, promptId: promptId)
                }
                .allowsHitTesting(false)
        } else {
            GeometryReader { proxy in
                let minY = proxy.frame(in: .named(TurnOutlineScrollSpace.name)).minY
                Color.clear
                    .onAppear { tracker.setPromptMinY(minY, promptId: promptId) }
                    .onChange(of: minY) { _, value in
                        tracker.setPromptMinY(value, promptId: promptId)
                    }
            }
            .frame(width: 0, height: 0)
            .allowsHitTesting(false)
        }
    }
}

/// 大纲入口的小视图宿主：自己持 `@State` 订阅跟踪器发布的状态，
/// 滚动越过轮次边界时只重绘这一小块（不把 `BotChatView` 整树拉进滚动回流）。
public struct TurnOutlineOverlayHost: View {
    public let turns: [TurnOutlineItem]
    public let fallbackPromptId: String?
    let tracker: TurnOutlineScrollTracker
    public let onJump: (String) -> Void

    @State private var published = TurnOutlineScrollTracker.PublishedState()

    public init(
        turns: [TurnOutlineItem],
        fallbackPromptId: String?,
        tracker: TurnOutlineScrollTracker,
        onJump: @escaping (String) -> Void
    ) {
        self.turns = turns
        self.fallbackPromptId = fallbackPromptId
        self.tracker = tracker
        self.onJump = onJump
    }

    public var body: some View {
        Group {
            if published.visible {
                TurnOutlineOverlayButton(
                    turns: turns,
                    activePromptId: published.activePromptId,
                    onJump: onJump
                )
            }
        }
        .onAppear {
            tracker.onStateChange = { next in
                if published != next { published = next }
            }
            tracker.updateTurns(orderedPromptIds: turns.map(\.promptId), fallbackPromptId: fallbackPromptId)
            published = tracker.publishedState
        }
        .onChange(of: turns) { _, newTurns in
            tracker.updateTurns(orderedPromptIds: newTurns.map(\.promptId), fallbackPromptId: fallbackPromptId)
        }
        .onDisappear {
            tracker.onStateChange = nil
        }
    }
}

/// 大纲入口胶囊：点击展开轮次列表 popover。
public struct TurnOutlineOverlayButton: View {
    public let turns: [TurnOutlineItem]
    /// 当前轮的用户消息 id（nil = 不高亮）。
    public let activePromptId: String?
    public let onJump: (String) -> Void

    @State private var isPresented = false

    public init(
        turns: [TurnOutlineItem],
        activePromptId: String? = nil,
        onJump: @escaping (String) -> Void
    ) {
        self.turns = turns
        self.activePromptId = activePromptId
        self.onJump = onJump
    }

    public var body: some View {
        Button {
            isPresented.toggle()
        } label: {
            HStack(spacing: 4) {
                Image(systemName: "list.number")
                    .font(.system(size: 11, weight: .medium))
                    .accessibilityHidden(true)
                Text("\(turns.count) 轮")
                    .fachuanFont(.meta, weight: .medium)
                    .monospacedDigit()
            }
            .foregroundStyle(FachuanColor.foreground)
            .padding(.horizontal, FachuanSpacing.sm)
            .frame(minHeight: 26)
            .background(FachuanColor.card, in: Capsule())
            .overlay(Capsule().stroke(FachuanColor.border, lineWidth: 1))
            .shadow(color: Color.black.opacity(0.06), radius: 3, x: 0, y: 1)
        }
        .buttonStyle(.plain)
        .accessibilityLabel("轮次大纲")
        .accessibilityHint("展开并跳转到指定轮次")
        .help("轮次大纲")
        .popover(isPresented: $isPresented, arrowEdge: .trailing) {
            TurnOutlineListView(
                turns: turns,
                activePromptId: activePromptId,
                onJump: { promptId in
                    isPresented = false
                    onJump(promptId)
                }
            )
        }
    }
}

/// 轮次大纲 popover 的版式纯函数（高度按实际行数收缩，短列表不留大片空白）。
public enum TurnOutlinePanelMetrics {
    public static let width: CGFloat = 348
    public static let padding: CGFloat = 10
    public static let headerHeight: CGFloat = 34
    public static let rowBaseHeight: CGFloat = 44
    public static let rowSpacing: CGFloat = 3
    public static let scrollMaxHeight: CGFloat = 360
    public static let maxVisibleRows = 12

    public static func rowHeight(textScale: CGFloat = 1) -> CGFloat {
        FachuanGeometryScale.scaled(rowBaseHeight, textScale: textScale)
    }

    public static func rowSpacing(textScale: CGFloat = 1) -> CGFloat {
        max(2, FachuanGeometryScale.scaled(rowSpacing, textScale: textScale))
    }

    /// 结果视口高度：按行数与行距精确累加，超过 12 行封顶 360（内部滚动）。
    public static func viewportHeight(turnCount: Int, textScale: CGFloat = 1) -> CGFloat {
        let count = max(0, turnCount)
        guard count > 0 else { return 0 }
        let row = rowHeight(textScale: textScale)
        let gap = rowSpacing(textScale: textScale)
        let raw = CGFloat(count) * row + CGFloat(max(0, count - 1)) * gap
        return min(raw, scrollMaxHeight)
    }

    /// popover 总高度 = 内边距 + 头部 + 视口（无固定 +82 留白）。
    public static func panelHeight(turnCount: Int, textScale: CGFloat = 1) -> CGFloat {
        let pad = FachuanGeometryScale.scaled(padding, textScale: textScale)
        let header = FachuanGeometryScale.scaled(headerHeight, textScale: textScale)
        let gap = rowSpacing(textScale: textScale)
        let viewport = viewportHeight(turnCount: turnCount, textScale: textScale)
        return pad * 2 + header + gap + viewport
    }
}

/// 轮次大纲列表（竖排：轮号 badge + 两行问题预览 + 提问时刻；长会话内部滚动）。
public struct TurnOutlineListView: View {
    public let turns: [TurnOutlineItem]
    public let activePromptId: String?
    public let onJump: (String) -> Void

    /// 超过这个轮数才内部滚动，短会话不出现第二条滚动条（对齐 Web `SCROLL_AFTER`）。
    static let scrollAfter = 12
    /// 每行高度（基准 44）：保留别名兼容旧读数。
    static let rowHeight = TurnOutlinePanelMetrics.rowBaseHeight

    @Environment(\.dismiss) private var dismiss
    @Environment(\.fachuanTextScale) private var textScale
    @State private var hoveredPromptId: String?

    public init(
        turns: [TurnOutlineItem],
        activePromptId: String? = nil,
        onJump: @escaping (String) -> Void
    ) {
        self.turns = turns
        self.activePromptId = activePromptId
        self.onJump = onJump
    }

    public var body: some View {
        let pad = FachuanGeometryScale.scaled(TurnOutlinePanelMetrics.padding, textScale: textScale)
        let headerH = FachuanGeometryScale.scaled(TurnOutlinePanelMetrics.headerHeight, textScale: textScale)
        let viewport = TurnOutlinePanelMetrics.viewportHeight(turnCount: turns.count, textScale: textScale)
        let gap = TurnOutlinePanelMetrics.rowSpacing(textScale: textScale)
        VStack(alignment: .leading, spacing: 0) {
            panelHeader(pad: pad, height: headerH)
            ScrollView {
                LazyVStack(alignment: .leading, spacing: gap) {
                    ForEach(turns) { turn in
                        row(for: turn)
                    }
                }
                .padding(.horizontal, pad)
                .padding(.top, gap)
                .padding(.bottom, pad)
            }
            .frame(height: viewport)
        }
        .frame(width: TurnOutlinePanelMetrics.width)
        .frame(height: TurnOutlinePanelMetrics.panelHeight(turnCount: turns.count, textScale: textScale))
        .accessibilityElement(children: .contain)
        .accessibilityLabel("轮次大纲")
    }

    private func panelHeader(pad: CGFloat, height: CGFloat) -> some View {
        VStack(spacing: 0) {
            HStack(spacing: 6) {
                Image(systemName: "list.number")
                    .fachuanFont(.meta, weight: .medium)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
                Text("轮次大纲")
                    .fachuanFont(.body, weight: .semibold)
                    .foregroundStyle(FachuanColor.foreground)
                Spacer(minLength: 4)
                Text("\(turns.count) 轮")
                    .fachuanFont(.micro, weight: .medium)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .monospacedDigit()
            }
            .padding(.horizontal, pad)
            .frame(height: height)
            Rectangle()
                .fill(FachuanColor.border.opacity(0.5))
                .frame(height: 0.5)
        }
    }

    @ViewBuilder
    private func row(for turn: TurnOutlineItem) -> some View {
        let isActive = turn.promptId == activePromptId
        let isHovered = hoveredPromptId == turn.promptId
        let rowH = TurnOutlinePanelMetrics.rowHeight(textScale: textScale)
        let shape = RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
        Button {
            onJump(turn.promptId)
            dismiss()
        } label: {
            HStack(alignment: .top, spacing: 8) {
                Text("\(turn.turn)")
                    .fachuanFont(.micro, weight: .medium)
                    .foregroundStyle(isActive ? FachuanColor.accentPillFg : FachuanColor.mutedForeground)
                    .monospacedDigit()
                    .frame(width: 22, height: 20)
                    .background(
                        isActive ? FachuanColor.accentPillBg : FachuanColor.muted.opacity(0.6),
                        in: RoundedRectangle(cornerRadius: FachuanRadius.tag + 2, style: .continuous)
                    )
                Text(turn.preview.isEmpty ? "（无内容）" : turn.preview)
                    .fachuanFont(.small, weight: isActive ? .semibold : nil)
                    .foregroundStyle(isActive ? FachuanColor.foreground : FachuanColor.mutedForeground)
                    .lineLimit(2)
                    .multilineTextAlignment(.leading)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 4)
                if let clock = TurnOutline.clockText(for: turn.at) {
                    Text(clock)
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .monospacedDigit()
                        .fixedSize()
                        .padding(.top, 2)
                }
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 6)
            .frame(maxWidth: .infinity, minHeight: rowH, alignment: .topLeading)
            .background(
                isActive ? FachuanColor.secondary : (isHovered ? FachuanColor.secondary.opacity(0.6) : Color.clear),
                in: shape
            )
            .overlay(alignment: .leading) {
                if isActive {
                    Capsule()
                        .fill(FachuanColor.accentPillFg)
                        .frame(width: 3)
                        .padding(.vertical, 7)
                }
            }
            .overlay {
                if isActive {
                    shape.strokeBorder(FachuanColor.accentPillFg.opacity(0.22), lineWidth: 0.6)
                }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering in
            if hovering { hoveredPromptId = turn.promptId }
            else if hoveredPromptId == turn.promptId { hoveredPromptId = nil }
        }
        .accessibilityLabel(accessibilityText(for: turn))
        .accessibilityAddTraits(isActive ? [.isSelected] : [])
        .help(tooltipText(for: turn))
    }

    private func accessibilityText(for turn: TurnOutlineItem) -> String {
        let preview = turn.preview.isEmpty ? "（无内容）" : turn.preview
        return "第 \(turn.turn) 轮，\(preview)"
    }

    private func tooltipText(for turn: TurnOutlineItem) -> String {
        let agents = turn.agents.map { ReviewSynthesisAgentLabel.label(for: $0) }.joined(separator: " / ")
        let header = agents.isEmpty ? "第 \(turn.turn) 轮" : "第 \(turn.turn) 轮 · \(agents)"
        return "\(header)\n\(turn.preview)"
    }
}

/// 消息区左下角的本轮输出速度尾注（Web `TurnStatsView` 的原生等价物）。
///
/// 数据读 `TurnStatsLedger`（非 `@Observable`）：流式期间只在 `TimelineView(.periodic 0.25s)`
/// 的叶子求值里轮询，不把 33ms 流式增量拉回大视图树；收尾后父视图因 `isStreaming` 翻转
/// 重绘一次，展示最终统计。
public struct TurnStatsFooterView: View {
    public let isStreaming: Bool
    /// 当前转录窗口（用于定位正在流式 / 最近一条回答气泡对应的轮次账）。
    public let messages: [CopilotMessage]
    /// 当前草稿/会话键（删除一轮/找不到气泡映射时按草稿键兜底）。
    public let draftKey: DraftKey?
    /// 账本（默认全局共享；单测可注入隔离实例）。
    let ledger: TurnStatsLedger
    /// 直接指定气泡 id（Equatable 边界外只传稳定 key，避免 messages 整数组参与判等）。
    private let directBubbleID: String?

    public init(
        isStreaming: Bool,
        messages: [CopilotMessage],
        draftKey: DraftKey?,
        ledger: TurnStatsLedger = .shared
    ) {
        self.isStreaming = isStreaming
        self.messages = messages
        self.draftKey = draftKey
        self.ledger = ledger
        self.directBubbleID = nil
    }

    /// footer 轻量入口：只持稳定气泡 id + 草稿键，不把 33ms 变化的 messages 拉进 Composer 判等。
    public init(
        isStreaming: Bool,
        bubbleID: String?,
        draftKey: DraftKey?,
        ledger: TurnStatsLedger = .shared
    ) {
        self.isStreaming = isStreaming
        self.messages = []
        self.draftKey = draftKey
        self.ledger = ledger
        self.directBubbleID = bubbleID
    }

    public var body: some View {
        if isStreaming {
            TimelineView(.periodic(from: .now, by: 0.25)) { context in
                if let stats = Self.statsForDisplay(
                    isStreaming: true, messages: messages, draftKey: draftKey, ledger: ledger, bubbleID: directBubbleID
                ), let text = TurnStatsFormatting.streamingText(for: stats, now: context.date) {
                    label(text)
                }
            }
        } else if let stats = Self.statsForDisplay(
            isStreaming: false, messages: messages, draftKey: draftKey, ledger: ledger, bubbleID: directBubbleID
        ), let text = TurnStatsFormatting.completedText(for: stats) {
            label(text)
        }
    }

    /// 纯数据选择（流式 / 结束两态），供 `body` 与单测共用：
    /// - 流式：仅当当前转录里有一条 `streaming` 的助手气泡且账本有它的轮次（多栏共享同一份）；
    /// - 结束：最近一条助手气泡对应的轮次（须已收尾），否则按草稿键取最近一轮已收尾的账。
    static func statsForDisplay(
        isStreaming: Bool,
        messages: [CopilotMessage],
        draftKey: DraftKey?,
        ledger: TurnStatsLedger,
        bubbleID: String? = nil
    ) -> TurnRunStats? {
        if let bubbleID {
            if isStreaming { return ledger.stats(forBubbleID: bubbleID) }
            if let stats = ledger.stats(forBubbleID: bubbleID), stats.doneAt != nil { return stats }
            if let key = draftKey, let latest = ledger.latestStats(for: key), latest.doneAt != nil { return latest }
            return nil
        }
        if isStreaming {
            guard let bubble = messages.last(where: { $0.role == .assistant && $0.streaming }) else { return nil }
            return ledger.stats(forBubbleID: bubble.id)
        }
        if let bubble = messages.last(where: { $0.role == .assistant }),
           let stats = ledger.stats(forBubbleID: bubble.id), stats.doneAt != nil {
            return stats
        }
        guard let key = draftKey, let stats = ledger.latestStats(for: key), stats.doneAt != nil else { return nil }
        return stats
    }

    private func label(_ text: String) -> some View {
        Text(text)
            .fachuanFont(.micro)
            .foregroundStyle(FachuanColor.mutedForeground)
            .monospacedDigit()
            .lineLimit(1)
            .fixedSize(horizontal: true, vertical: false)
            .accessibilityLabel(text)
    }

}

/// 分栏用量徽标（Web `LaneUsageChip` 的原生等价物）：挂在多答栏头，回答
/// 「这一栏花了多少、多快、缓存命中多少」。
///
/// 只展示**完成态**静态账（`requireDone` 默认 true）：流式期间由底部 `TurnStatsFooterView`
/// 承担，栏头不随高频增量重绘，也不打破 `EquatableMessageGroupRow` 的跳过边界；
/// 一个数都没有时不渲染（空徽标只是栏头多一块看不懂的小字）。
public struct LaneUsageChipView: View {
    public let kind: String
    public let stats: TurnLaneStats?
    public let model: String?

    public init(kind: String, stats: TurnLaneStats?, model: String? = nil) {
        self.kind = kind
        self.stats = stats
        self.model = model
    }

    public var body: some View {
        if let stats, let presentation = TurnStatsFormatting.laneUsageChip(stats, model: model) {
            Text(presentation.badge)
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .monospacedDigit()
                .lineLimit(1)
                .fixedSize(horizontal: true, vertical: false)
                .help(presentation.detail)
                .accessibilityLabel(presentation.detail.isEmpty ? presentation.badge : presentation.detail)
                .accessibilityIdentifier("laneUsageChip-\(kind.isEmpty ? "default" : kind)")
        }
    }
}

// 轮次大纲（长会话导航）+ 本轮输出速度小尾注（对齐 Web `TurnRail` / `TurnStatsView`）。
//
// - `TurnOutlineOverlayButton`：消息区右上角小胶囊，展开 `TurnOutlineListView` popover；
//   点击某一轮回调 `promptId`（由宿主复用 `pendingJumpMessageID` 滚到该轮提问）。
// - `TurnStatsFooterView`：消息区左下角一行小字。流式期每 250ms 刷新 `≈ N tok/s`；
//   结束后切 `[≈] N tokens · 平均 M tok/s · 用时 Ss`。数据来自 `TurnStatsLedger`（内存账，
//   不存正文）；没有任何可展示数字时整段隐藏，不虚构。
import Foundation
import SwiftUI
import FachuanKit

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

/// 轮次大纲列表（竖排：轮号 + 问题预览 + 提问时刻；长会话内部滚动）。
public struct TurnOutlineListView: View {
    public let turns: [TurnOutlineItem]
    public let activePromptId: String?
    public let onJump: (String) -> Void

    /// 超过这个轮数才内部滚动，短会话不出现第二条滚动条（对齐 Web `SCROLL_AFTER`）。
    static let scrollAfter = 12
    /// 每行高度估计，仅用于给 popover 一个收敛的初始高度。
    static let rowHeight: CGFloat = 30

    @Environment(\.dismiss) private var dismiss

    public init(
        turns: [TurnOutlineItem],
        activePromptId: String? = nil,
        onJump: @escaping (String) -> Void
    ) {
        self.turns = turns
        self.activePromptId = activePromptId
        self.onJump = onJump
    }

    private var panelHeight: CGFloat {
        let rows = min(max(turns.count, 1), 12)
        return CGFloat(rows) * Self.rowHeight + CGFloat(turns.count > Self.scrollAfter ? 20 : 82)
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            Text("轮次大纲")
                .fachuanFont(.meta, weight: .semibold)
                .foregroundStyle(FachuanColor.mutedForeground)
                .padding(.horizontal, FachuanSpacing.sm)
                .padding(.top, FachuanSpacing.sm)

            ScrollView {
                LazyVStack(alignment: .leading, spacing: 2) {
                    ForEach(turns) { turn in
                        row(for: turn)
                    }
                }
                .padding(.horizontal, FachuanSpacing.xs)
                .padding(.bottom, FachuanSpacing.xs)
            }
            .frame(maxHeight: turns.count > Self.scrollAfter ? 360 : nil)
        }
        .frame(width: 320)
        .frame(height: min(panelHeight, 372), alignment: .top)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("轮次大纲")
    }

    @ViewBuilder
    private func row(for turn: TurnOutlineItem) -> some View {
        let isActive = turn.promptId == activePromptId
        Button {
            onJump(turn.promptId)
            dismiss()
        } label: {
            HStack(spacing: 6) {
                Text("\(turn.turn)")
                    .fachuanFont(.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .monospacedDigit()
                    .frame(width: 20, alignment: .trailing)
                Text(turn.preview.isEmpty ? "（无内容）" : turn.preview)
                    .fachuanFont(.meta, weight: isActive ? .semibold : nil)
                    .foregroundStyle(isActive ? FachuanColor.foreground : FachuanColor.mutedForeground)
                    .lineLimit(1)
                    .truncationMode(.tail)
                Spacer(minLength: 0)
                if let clock = TurnOutline.clockText(for: turn.at) {
                    Text(clock)
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .monospacedDigit()
                }
            }
            .padding(.horizontal, 6)
            .padding(.vertical, 5)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                isActive ? FachuanColor.secondary : Color.clear,
                in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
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
    }

    public var body: some View {
        if isStreaming {
            TimelineView(.periodic(from: .now, by: 0.25)) { context in
                if let stats = Self.statsForDisplay(
                    isStreaming: true, messages: messages, draftKey: draftKey, ledger: ledger
                ), let text = TurnStatsFormatting.streamingText(for: stats, now: context.date) {
                    label(text)
                }
            }
        } else if let stats = Self.statsForDisplay(
            isStreaming: false, messages: messages, draftKey: draftKey, ledger: ledger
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
        ledger: TurnStatsLedger
    ) -> TurnRunStats? {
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
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(FachuanColor.card.opacity(0.9), in: Capsule())
            .overlay(Capsule().stroke(FachuanColor.border, lineWidth: 1))
            .accessibilityLabel(text)
    }

}

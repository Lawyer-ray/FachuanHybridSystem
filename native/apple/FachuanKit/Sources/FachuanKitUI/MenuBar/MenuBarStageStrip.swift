import SwiftUI
import FachuanKit

/// 法院短信 / 客户材料流程的五步进度条（解析 → 下载 → 匹配 → 重命名 → 通知；材料来源按 `stages` 自动适配步数）。
/// 状态由 `current`（已完成步数）与 `failedAt`（失败步骤下标，0 起）驱动。
public struct MenuBarStageStrip: View {
    public let stages: [String]
    public let current: Int
    public let failedAt: Int?
    public let message: String?
    public let theme: MenuBarTheme

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    public init(
        stages: [String],
        current: Int,
        failedAt: Int? = nil,
        message: String? = nil,
        theme: MenuBarTheme
    ) {
        self.stages = stages
        self.current = current
        self.failedAt = failedAt
        self.message = message
        self.theme = theme
    }

    public init(
        stages: [String],
        display: CourtSmsStageDisplay,
        message: String? = nil,
        theme: MenuBarTheme
    ) {
        self.init(
            stages: stages,
            current: display.current,
            failedAt: display.failedAt,
            message: message,
            theme: theme
        )
    }

    private enum NodeState {
        case done
        case active
        case failed
        case pending
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .top, spacing: 4) {
                ForEach(Array(stages.enumerated()), id: \.offset) { index, title in
                    node(title: title, index: index)
                }
            }
            if let message, !message.isEmpty {
                Text(message)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(9)
        .frame(maxWidth: .infinity, alignment: .leading)
        .menuBarCard(theme: theme, cornerRadius: FachuanRadius.card, strong: true)
        .animation(
            FachuanMotion.animation(.easeOut(duration: 0.24), reduceMotion: reduceMotion),
            value: ProgressSignature(current: current, failedAt: failedAt)
        )
        .accessibilityElement(children: .contain)
    }

    private struct ProgressSignature: Equatable {
        let current: Int
        let failedAt: Int?
    }

    private func nodeState(at index: Int) -> NodeState {
        if failedAt == index { return .failed }
        if index < current { return .done }
        if index == current, failedAt == nil, current < stages.count {
            return .active
        }
        return .pending
    }

    private func node(title: String, index: Int) -> some View {
        let state = nodeState(at: index)
        return VStack(spacing: 3) {
            Capsule()
                .fill(FachuanColor.border.opacity(0.65))
                .frame(height: 3.5)
                .overlay(alignment: .leading) {
                    GeometryReader { proxy in
                        Capsule()
                            .fill(tint(for: state))
                            .frame(width: max(0, proxy.size.width * fillFraction(for: state)))
                    }
                }
                .clipShape(Capsule())
            Text(title)
                .font(FachuanType.micro.weight(labelWeight(for: state)))
                .foregroundStyle(labelColor(for: state))
                .lineLimit(1)
                .minimumScaleFactor(0.75)
        }
        .frame(maxWidth: .infinity)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(title)，\(stateLabel(for: state))")
    }

    private func tint(for state: NodeState) -> Color {
        switch state {
        case .done: return FachuanColor.statusGreen
        case .active: return theme.accent(for: colorScheme)
        case .failed: return FachuanColor.statusRed
        case .pending: return FachuanColor.muted
        }
    }

    private func labelColor(for state: NodeState) -> Color {
        switch state {
        case .done: return FachuanColor.statusGreenFg
        case .active: return FachuanColor.foreground
        case .failed: return FachuanColor.statusRedFg
        case .pending: return FachuanColor.mutedForeground
        }
    }

    private func labelWeight(for state: NodeState) -> Font.Weight {
        switch state {
        case .done, .active, .failed: return .semibold
        case .pending: return .regular
        }
    }

    private func fillFraction(for state: NodeState) -> CGFloat {
        switch state {
        case .done, .failed: return 1
        case .active: return 0.65
        case .pending: return 0
        }
    }

    private func stateLabel(for state: NodeState) -> String {
        switch state {
        case .done: return "已完成"
        case .active: return "进行中"
        case .failed: return "失败"
        case .pending: return "未开始"
        }
    }
}

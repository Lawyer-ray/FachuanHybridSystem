// 输入区工具栏原子控件：草稿恢复菜单项、图标按钮样式、内联选择器标签、上下文用量环与底栏尾注。
import SwiftUI
import FachuanKit

/// 收进 `+` 菜单的本地草稿 / 历史未送达恢复条目（避免在输入框上方漂浮碍眼提示）。
public struct ComposerDraftMenuItem: Identifiable {
    public let id: String
    public let title: String
    public let action: () -> Void

    public init(id: String, title: String, action: @escaping () -> Void) {
        self.id = id
        self.title = title
        self.action = action
    }
}

// MARK: - 轻量化悬浮图标按钮样式

struct ComposerIconButtonStyle: ButtonStyle {
    var activeFill: Color? = nil
    var activeBorder: Color? = nil
    var cornerRadius: CGFloat = FachuanRadius.ctl

    func makeBody(configuration: Configuration) -> some View {
        HoverBody(
            configuration: configuration,
            activeFill: activeFill,
            activeBorder: activeBorder,
            cornerRadius: cornerRadius
        )
    }

    private struct HoverBody: View {
        let configuration: Configuration
        let activeFill: Color?
        let activeBorder: Color?
        let cornerRadius: CGFloat

        @Environment(\.accessibilityReduceMotion) private var reduceMotion
        @State private var isHovered = false

        var body: some View {
            let shape = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
            let fill: Color = {
                if configuration.isPressed { return FachuanColor.sidebarActive }
                if let activeFill { return activeFill }
                if isHovered { return FachuanColor.muted.opacity(0.9) }
                return .clear
            }()

            configuration.label
                .background(fill, in: shape)
                .overlay {
                    if let activeBorder {
                        shape.strokeBorder(activeBorder, lineWidth: 0.75)
                    }
                }
                .contentShape(shape)
                .onHover { isHovered = $0 }
                .animation(reduceMotion ? nil : .easeOut(duration: 0.12), value: isHovered)
        }
    }
}

// MARK: - 极简无箭头内联选择器

/// 底栏内联选择器字号/尺寸纯函数（R2-009）：让 100% → 160% 时文本字号、行高、最大宽与内边距等比放大。
/// 与 `FachuanScaledFontModifier` 同口径：先取 `@ScaledMetric`（系统 Dynamic Type）值，再乘应用内倍率
/// 并夹在 `FachuanTextScale.clampRange` 上取整；非有限倍率回退默认 1.0。
enum ComposerInlineMenuMetrics {
    static func resolvedDesignScale(_ textScale: CGFloat) -> CGFloat {
        let applied = textScale.isFinite ? textScale : FachuanTextScale.defaultValue
        return min(max(applied, FachuanTextScale.clampRange.lowerBound), FachuanTextScale.clampRange.upperBound)
    }

    static func resolvedFontSize(scaledMetaSize: CGFloat, textScale: CGFloat) -> CGFloat {
        let applied = resolvedDesignScale(textScale)
        let lower = scaledMetaSize * FachuanTextScale.clampRange.lowerBound
        let upper = scaledMetaSize * FachuanTextScale.clampRange.upperBound
        return min(max(scaledMetaSize * applied, lower), upper).rounded()
    }

    static func scaledDimension(_ base: CGFloat, textScale: CGFloat) -> CGFloat {
        base * resolvedDesignScale(textScale)
    }

    static func resolvedMaxTextWidth(_ base: CGFloat?, textScale: CGFloat) -> CGFloat? {
        base.map { scaledDimension($0, textScale: textScale) }
    }
}

/// 内联选择器标签。
///
/// R2-009 根因：macOS `.menuStyle(.borderlessButton)` 的 `Menu` label 会忽略通过 `ViewModifier`
/// （原 `.fachuanFont(.meta)`）施加的字体——实测把 `Text` 的 `.font` 包进自定义 modifier 后，
/// Menu label 在 1.0 / 1.6 倍率下测得的 fittingSize 完全不变（75×16），而直接写在 `Text` 上的
/// `.font(.system(size:))` 会随环境倍率 1.0→1.6 放大（66×14 → 97×21）。
/// 因此这里在视图自身读取 `\.fachuanTextScale` 与 `@ScaledMetric`，直接给 `Text` 设 `.font`，
/// 并同步放大行高 / `maxTextWidth` / 水平内边距，`ViewThatFits` 回落横向滚动时不截断文字。
struct ComposerInlineMenuLabel: View {
    let title: String
    let isDisabled: Bool
    let isPrimary: Bool
    var isSubtlePill: Bool = false
    var maxTextWidth: CGFloat? = nil

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.fachuanTextScale) private var textScale
    @ScaledMetric(relativeTo: .caption2) private var scaledMetaSize: CGFloat = FachuanTypeStyle.meta.baseSize
    @State private var isHovered = false

    private var designScale: CGFloat {
        ComposerInlineMenuMetrics.resolvedDesignScale(textScale)
    }

    private var labelFontSize: CGFloat {
        ComposerInlineMenuMetrics.resolvedFontSize(scaledMetaSize: scaledMetaSize, textScale: textScale)
    }

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: isSubtlePill ? FachuanRadius.pill : FachuanRadius.ctl, style: .continuous)
        let labelColor = isDisabled
            ? FachuanColor.mutedForeground
            : (isPrimary ? FachuanColor.foreground : FachuanColor.mutedForeground)
        let pillFill: Color = {
            if isSubtlePill {
                return FachuanColor.muted.opacity(isHovered && !isDisabled ? 1.0 : 0.72)
            }
            return isHovered && !isDisabled ? FachuanColor.muted.opacity(0.85) : Color.clear
        }()
        let scale = designScale

        Text(title)
            .font(.system(size: labelFontSize, weight: isPrimary ? .medium : .regular))
            .foregroundStyle(labelColor)
            .lineLimit(1)
            .truncationMode(.middle)
            .frame(
                maxWidth: ComposerInlineMenuMetrics.resolvedMaxTextWidth(maxTextWidth, textScale: textScale),
                alignment: .leading
            )
            .fixedSize(horizontal: true, vertical: false)
            .padding(.horizontal, (isSubtlePill ? 8 : 7) * scale)
            .frame(height: (isSubtlePill ? 22 : 26) * scale)
            .background(pillFill, in: shape)
            .overlay {
                if isSubtlePill {
                    shape.strokeBorder(
                        FachuanColor.border.opacity(isHovered && !isDisabled ? 0.95 : 0.65),
                        lineWidth: 0.6
                    )
                }
            }
            .contentShape(shape)
            .opacity(isDisabled ? 0.55 : 1)
            .onHover { isHovered = $0 }
            .animation(reduceMotion ? nil : .easeOut(duration: 0.12), value: isHovered)
    }
}

// MARK: - 圆形上下文用量进度环

struct ContextUsageRing: View {
    let contextUsage: ContextUsage?
    let isCompacting: Bool
    let isStreaming: Bool
    let onCompact: (() -> Void)?

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private func ringColor(for percent: Int) -> Color {
        if percent >= 90 { return FachuanColor.statusRed }
        if percent >= 70 { return FachuanColor.statusYellow }
        return FachuanColor.mutedForeground
    }

    private func helpText(usage: ContextUsage, percent: Int) -> String {
        if let detail = usage.tokenDetailText {
            return "上下文窗口占用：\(detail)（\(percent)%）· 点击手动压缩上下文"
        }
        return "上下文窗口占用 \(percent)% · 点击手动压缩上下文"
    }

    var body: some View {
        if isCompacting {
            HStack(spacing: 4) {
                ProgressView()
                    .controlSize(.mini)
                Text("压缩中")
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
            }
            .padding(.horizontal, 6)
            .frame(height: 28)
            .accessibilityElement(children: .combine)
            .accessibilityLabel("正在压缩上下文")
        } else if let usage = contextUsage, let percent = usage.percent {
            let clamped = CGFloat(min(100, max(0, percent))) / 100
            let progress = percent > 0 ? max(clamped, 0.04) : 0
            let stroke = ringColor(for: percent)

            Button {
                onCompact?()
            } label: {
                ZStack {
                    Circle()
                        .stroke(FachuanColor.border, lineWidth: 1.8)
                    Circle()
                        .trim(from: 0, to: progress)
                        .stroke(stroke, style: StrokeStyle(lineWidth: 1.8, lineCap: .round))
                        .rotationEffect(.degrees(-90))
                        .animation(reduceMotion ? nil : .easeOut(duration: 0.25), value: percent)
                }
                .frame(width: 17, height: 17)
                .frame(width: 28, height: 28)
            }
            .buttonStyle(ComposerIconButtonStyle())
            .disabled(onCompact == nil || isCompacting || isStreaming)
            .accessibilityIdentifier("bot.composer.context")
            .accessibilityLabel("上下文用量 \(percent)%")
            .accessibilityValue("\(percent)%")
            .help(helpText(usage: usage, percent: percent))
        }
    }
}

// MARK: - 按需极简尾注（左侧后台提示，右侧输出/输入 tokens + 轮次速度统计）

struct ComposerDisclaimerFooter: View {
    let bgMode: Bool
    let outputTokens: Int
    let inputTokens: Int
    /// 当前轮次统计挂点（稳定气泡 id；nil 时只显示 output/input 左下角旧位置的回退）。
    var turnStatsBubbleID: String? = nil
    var turnStatsDraftKey: DraftKey? = nil
    var isStreaming: Bool = false
    var ledger: TurnStatsLedger = .shared

    private var turnStatsText: String? {
        guard outputTokens > 0 else { return nil }
        if inputTokens > 0 { return "输出 \(outputTokens) tokens · 输入 \(inputTokens)" }
        return "输出 \(outputTokens) tokens"
    }

    private var showsFooter: Bool {
        bgMode || turnStatsText != nil || turnStatsBubbleID != nil
    }

    var body: some View {
        if showsFooter {
            HStack(alignment: .firstTextBaseline, spacing: FachuanSpacing.sm) {
                if bgMode {
                    HStack(spacing: 4) {
                        Image(systemName: "clock.badge.checkmark")
                            .font(.system(size: 10, weight: .medium))
                            .foregroundStyle(FachuanColor.accentPillFg)
                            .accessibilityHidden(true)
                        Text("后台任务完成后将自动通知；高危写回操作仍会等你确认")
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .lineLimit(1)
                    }
                }
                Spacer(minLength: 0)
                // 右侧统计组：与 Web ComposerFooter 一致靠右，不飘到左边。
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    if let bubbleID = turnStatsBubbleID {
                        TurnStatsFooterView(
                            isStreaming: isStreaming,
                            bubbleID: bubbleID,
                            draftKey: turnStatsDraftKey,
                            ledger: ledger
                        )
                    }
                    if let stats = turnStatsText {
                        Text(stats)
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .monospacedDigit()
                            .lineLimit(1)
                            .fixedSize(horizontal: true, vertical: false)
                    }
                }
                .layoutPriority(1)
            }
            .fachuanMetadataScale()
            .padding(.horizontal, 6)
            .padding(.top, 5)
            .padding(.bottom, 8)
        }
    }
}

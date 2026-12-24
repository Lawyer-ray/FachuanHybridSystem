// 空态欢迎画布：静态径向点阵背景 + 时间感知称呼 + 居中悬浮输入槽 + 彩色圆点快捷胶囊。
import Foundation
import SwiftUI
import FachuanKit

public struct ChatEmptyStateView<ComposerSlot: View>: View {
    public let userName: String?
    public let currentScope: SessionScope?
    public let scopeContextText: String
    public let quickPrompts: [QuickPromptCard]
    public let quickPromptAction: QuickPromptAction
    public let quickPromptHint: String?
    public let promptsDisabled: Bool
    public let maxReadingWidth: CGFloat
    public let showsCenteredComposer: Bool
    public let scopePendingCount: Int
    public let scopeRunningCount: Int
    public let scopeIntakeCount: Int
    public let onOpenInWeb: (() -> Void)?
    public let onOpenCaseContext: (() -> Void)?
    public let onQuickPrompt: (QuickPromptCard) -> Void
    @ViewBuilder public let composerSlot: () -> ComposerSlot

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.colorSchemeContrast) private var colorSchemeContrast
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var hoveredPromptID: String?

    private var dotPalette: [Color] {
        [
            FachuanColor.statusPurple,
            FachuanColor.statusYellow,
            FachuanColor.statusBlue,
            FachuanColor.statusGreen,
        ]
    }

    public init(
        userName: String?,
        currentScope: SessionScope?,
        scopeContextText: String,
        quickPrompts: [QuickPromptCard],
        quickPromptAction: QuickPromptAction,
        quickPromptHint: String?,
        promptsDisabled: Bool,
        maxReadingWidth: CGFloat,
        showsCenteredComposer: Bool,
        scopePendingCount: Int = 0,
        scopeRunningCount: Int = 0,
        scopeIntakeCount: Int = 0,
        onOpenInWeb: (() -> Void)? = nil,
        onOpenCaseContext: (() -> Void)? = nil,
        onQuickPrompt: @escaping (QuickPromptCard) -> Void,
        @ViewBuilder composerSlot: @escaping () -> ComposerSlot
    ) {
        self.userName = userName
        self.currentScope = currentScope
        self.scopeContextText = scopeContextText
        self.quickPrompts = quickPrompts
        self.quickPromptAction = quickPromptAction
        self.quickPromptHint = quickPromptHint
        self.promptsDisabled = promptsDisabled
        self.maxReadingWidth = maxReadingWidth
        self.showsCenteredComposer = showsCenteredComposer
        self.scopePendingCount = scopePendingCount
        self.scopeRunningCount = scopeRunningCount
        self.scopeIntakeCount = scopeIntakeCount
        self.onOpenInWeb = onOpenInWeb
        self.onOpenCaseContext = onOpenCaseContext
        self.onQuickPrompt = onQuickPrompt
        self.composerSlot = composerSlot
    }

    private var hasBusinessScope: Bool {
        guard let scope = currentScope else { return false }
        return scope.kind != .chat
    }

    private var scopedTitle: String {
        switch currentScope?.kind {
        case .caseGroup: return "在本案中提问"
        case .contract: return "在本委托中提问"
        default: return fachuanGreeting(userName: userName)
        }
    }

    private var scopedSubtitle: String? {
        switch currentScope?.kind {
        case .caseGroup: return "已关联本案材料；直接提问或拖入文件开始。"
        case .contract: return "已关联本委托材料；直接提问或拖入文件开始。"
        default: return nil
        }
    }

    public var body: some View {
        ZStack {
            AtmosphericDotBackdrop(isDark: colorScheme == .dark)
                .allowsHitTesting(false)
                .accessibilityHidden(true)

            GeometryReader { proxy in
                ScrollView {
                    VStack(spacing: FachuanSpacing.lg) {
                        if showsCenteredComposer {
                            Spacer(minLength: FachuanSpacing.md)
                        }

                        heroHeader

                        if let scope = currentScope, scope.kind != .chat {
                            CaseSituationCard(
                                scope: scope,
                                pendingCount: scopePendingCount,
                                runningCount: scopeRunningCount,
                                recentIntakeCount: scopeIntakeCount,
                                onOpenInWeb: onOpenInWeb,
                                onOpenContext: onOpenCaseContext
                            )
                        }

                        if showsCenteredComposer {
                            composerSlot()
                                .frame(maxWidth: maxReadingWidth)
                                .frame(maxWidth: .infinity)
                        }

                        quickPromptPills

                        if let hint = quickPromptHint {
                            Text(hint)
                                .font(FachuanType.micro)
                                .foregroundStyle(FachuanColor.mutedForeground)
                                .multilineTextAlignment(.center)
                        }

                        if !showsCenteredComposer {
                            Text(compactInputHint)
                                .font(FachuanType.micro)
                                .foregroundStyle(FachuanColor.mutedForeground)
                                .multilineTextAlignment(.center)
                        }

                        if showsCenteredComposer {
                            Spacer(minLength: FachuanSpacing.xl)
                        }
                    }
                    .padding(.horizontal, FachuanSpacing.lg)
                    .padding(.vertical, showsCenteredComposer ? FachuanSpacing.xl : FachuanSpacing.xxl)
                    .frame(maxWidth: .infinity)
                    .frame(minHeight: showsCenteredComposer ? proxy.size.height : nil, alignment: .center)
                }
                #if os(iOS)
                .scrollDismissesKeyboard(.interactively)
                #endif
            }
        }
    }

    private var heroHeader: some View {
        VStack(spacing: FachuanSpacing.sm) {
            FachuanOrb(size: 32)

            if hasBusinessScope {
                HStack(spacing: 5) {
                    Image(systemName: currentScope?.kind == .caseGroup ? "briefcase" : "square.stack")
                        .font(FachuanType.micro)
                        .accessibilityHidden(true)
                    Text(scopeContextText)
                        .fachuanFont(.micro, weight: .medium)
                        .lineLimit(1)
                }
                .foregroundStyle(FachuanColor.accentPillFg)
                .padding(.horizontal, 10)
                .padding(.vertical, 4)
                .background(FachuanColor.accentPillBg, in: Capsule())
            }

            Text(hasBusinessScope ? scopedTitle : fachuanGreeting(userName: userName))
                .fachuanFont(.display, weight: .semibold)
                .foregroundStyle(FachuanColor.foreground)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)

            if let subtitle = scopedSubtitle {
                Text(subtitle)
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: min(maxReadingWidth, 640))
    }

    private var quickPromptPills: some View {
        QuickPromptFlowLayout(spacing: FachuanSpacing.sm, lineSpacing: FachuanSpacing.sm) {
            ForEach(Array(quickPrompts.enumerated()), id: \.element.id) { index, item in
                let dotColor = dotPalette[index % dotPalette.count]
                let isHovered = hoveredPromptID == item.id
                let increaseContrast = colorSchemeContrast == .increased
                Button {
                    onQuickPrompt(item)
                } label: {
                    HStack(spacing: 7) {
                        Circle()
                            .fill(dotColor)
                            .frame(width: 6, height: 6)
                            .accessibilityHidden(true)
                        Text(item.label)
                            .fachuanFont(.small, weight: .medium)
                            .foregroundStyle(FachuanColor.foreground)
                            .lineLimit(1)
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .background(
                        isHovered ? FachuanColor.sidebarHover : FachuanColor.card,
                        in: Capsule()
                    )
                    .overlay(
                        Capsule().strokeBorder(
                            increaseContrast
                                ? FachuanColor.borderStrong
                                : (isHovered ? FachuanColor.borderStrong.opacity(0.6) : FachuanColor.border.opacity(0.85)),
                            lineWidth: increaseContrast ? 1.5 : 0.75
                        )
                    )
                    .shadow(
                        color: Color.black.opacity(colorScheme == .dark ? 0.24 : 0.045),
                        radius: isHovered ? 6 : 3,
                        x: 0,
                        y: isHovered ? 2 : 1
                    )
                    .contentShape(Capsule())
                }
                .buttonStyle(.plain)
                .disabled(promptsDisabled)
                #if os(macOS)
                .onHover { hovered in
                    hoveredPromptID = hovered ? item.id : (hoveredPromptID == item.id ? nil : hoveredPromptID)
                }
                .animation(FachuanMotion.animation(.easeOut(duration: 0.14), reduceMotion: reduceMotion), value: isHovered)
                #endif
                .help(quickPromptHint ?? item.prompt)
                .accessibilityLabel(item.label)
                .accessibilityHint(quickPromptAction == .prefill ? "插入到输入框" : "直接发送")
            }
        }
        .frame(maxWidth: maxReadingWidth)
    }

    private var compactInputHint: String {
        #if os(macOS)
        "也可以直接在下方输入框输入问题，按 ⌘↩ 发送"
        #else
        "也可以直接在下方输入框输入问题，点发送即可"
        #endif
    }
}

// MARK: - Static Radial Dot-Matrix Atmospheric Backdrop

private struct AtmosphericDotBackdrop: View {
    let isDark: Bool

    var body: some View {
        Canvas { context, size in
            let step: CGFloat = 22
            let center = CGPoint(x: size.width * 0.5, y: size.height * 0.46)
            let maxRadius = max(120, min(size.width, size.height) * 0.52)
            let baseAlpha: Double = isDark ? 0.22 : 0.45
            let dotSize: CGFloat = 1.6

            var y = step * 0.5
            while y < size.height {
                var x = step * 0.5
                while x < size.width {
                    let dx = x - center.x
                    let dy = y - center.y
                    let dist = sqrt(dx * dx + dy * dy)
                    if dist < maxRadius {
                        let falloff = 1.0 - (dist / maxRadius)
                        let alpha = baseAlpha * falloff * falloff
                        if alpha > 0.015 {
                            let rect = CGRect(
                                x: x - dotSize * 0.5,
                                y: y - dotSize * 0.5,
                                width: dotSize,
                                height: dotSize
                            )
                            context.fill(
                                Path(ellipseIn: rect),
                                with: .color(FachuanColor.border.opacity(alpha))
                            )
                        }
                    }
                    x += step
                }
                y += step
            }
        }
    }
}

// MARK: - Centered Wrapping Flow Layout for Quick-Action Pills

private struct QuickPromptFlowLayout: Layout {
    let spacing: CGFloat
    let lineSpacing: CGFloat

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let maxWidth = proposal.width ?? .infinity
        let rows = computeRows(maxWidth: maxWidth, subviews: subviews)
        var height: CGFloat = 0
        var width: CGFloat = 0
        for (idx, row) in rows.enumerated() {
            if idx > 0 { height += lineSpacing }
            height += row.height
            width = max(width, row.width)
        }
        return CGSize(width: min(width, maxWidth), height: height)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let rows = computeRows(maxWidth: bounds.width, subviews: subviews)
        var y = bounds.minY
        for row in rows {
            var x = bounds.minX + max(0, (bounds.width - row.width) * 0.5)
            for item in row.items {
                let yOffset = (row.height - item.size.height) * 0.5
                item.subview.place(
                    at: CGPoint(x: x, y: y + yOffset),
                    proposal: ProposedViewSize(item.size)
                )
                x += item.size.width + spacing
            }
            y += row.height + lineSpacing
        }
    }

    private struct RowItem {
        let subview: LayoutSubview
        let size: CGSize
    }

    private struct Row {
        var items: [RowItem] = []
        var width: CGFloat = 0
        var height: CGFloat = 0
    }

    private func computeRows(maxWidth: CGFloat, subviews: Subviews) -> [Row] {
        var rows: [Row] = []
        var current = Row()
        for subview in subviews {
            let size = subview.sizeThatFits(.unspecified)
            let needed = current.items.isEmpty ? size.width : current.width + spacing + size.width
            if !current.items.isEmpty && needed > maxWidth {
                rows.append(current)
                current = Row()
            }
            current.width = current.items.isEmpty ? size.width : current.width + spacing + size.width
            current.height = max(current.height, size.height)
            current.items.append(RowItem(subview: subview, size: size))
        }
        if !current.items.isEmpty {
            rows.append(current)
        }
        return rows
    }
}

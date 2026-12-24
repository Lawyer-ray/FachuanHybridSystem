// 法穿 BOT 首页：对齐 Codex / Antigravity 纯净画布与克制留白，保留法穿自有松鼠品牌标识与法律工作台快捷入口。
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
    public let isBackgroundMode: Bool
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
        isBackgroundMode: Bool = false,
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
        self.isBackgroundMode = isBackgroundMode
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

    private var heroContentWidth: CGFloat {
        min(maxReadingWidth, 680)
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
        GeometryReader { proxy in
            ScrollView {
                VStack(spacing: 0) {
                    if showsCenteredComposer {
                        Spacer(minLength: FachuanSpacing.xl)
                    }

                    VStack(spacing: showsCenteredComposer ? 20 : FachuanSpacing.lg) {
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
                            .frame(maxWidth: heroContentWidth)
                        }

                        if showsCenteredComposer {
                            VStack(spacing: 12) {
                                composerSlot()
                                    .frame(maxWidth: heroContentWidth)
                                    .frame(maxWidth: .infinity)

                                quickPromptPills
                            }
                        } else {
                            quickPromptPills
                        }

                        if let hint = quickPromptHint {
                            Text(hint)
                                .fachuanFont(.micro)
                                .foregroundStyle(FachuanColor.mutedForeground)
                                .multilineTextAlignment(.center)
                        }

                        if !showsCenteredComposer {
                            Text(compactInputHint)
                                .fachuanFont(.micro)
                                .foregroundStyle(FachuanColor.mutedForeground)
                                .multilineTextAlignment(.center)
                        }
                    }
                    .padding(.bottom, showsCenteredComposer ? 44 : 0)

                    if showsCenteredComposer {
                        Spacer(minLength: FachuanSpacing.xl)

                        if isBackgroundMode {
                            ComposerDisclaimerFooter(bgMode: true, outputTokens: 0, inputTokens: 0)
                                .frame(maxWidth: heroContentWidth)
                                .padding(.bottom, 12)
                        }
                    }
                }
                .padding(.horizontal, FachuanSpacing.lg)
                .padding(.top, showsCenteredComposer ? FachuanSpacing.lg : FachuanSpacing.xxl)
                .padding(.bottom, showsCenteredComposer ? 0 : FachuanSpacing.xl)
                .frame(maxWidth: .infinity)
                .frame(minHeight: showsCenteredComposer ? proxy.size.height : nil, alignment: .center)
            }
            .scrollIndicators(.never)
            #if os(iOS)
            .scrollDismissesKeyboard(.interactively)
            #endif
        }
    }

    private var heroHeader: some View {
        VStack(spacing: 10) {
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

                Text(scopedTitle)
                    .fachuanFont(.display, weight: .semibold)
                    .foregroundStyle(FachuanColor.foreground)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                // 法穿自有品牌锚点：克制清透的松鼠标记 + 居中双字重问候
                SquirrelPet(size: 38)
                greetingHeading
            }

            if let subtitle = scopedSubtitle {
                Text(subtitle)
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: heroContentWidth)
    }

    @ViewBuilder
    private var greetingHeading: some View {
        let parts = fachuanGreetingParts(userName: userName)
        if let highlight = parts.highlight {
            (Text(parts.lead).fontWeight(.regular) + Text(highlight).fontWeight(.semibold))
                .fachuanFont(.display)
                .foregroundStyle(FachuanColor.foreground)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
        } else {
            Text(parts.lead)
                .fachuanFont(.display, weight: .medium)
                .foregroundStyle(FachuanColor.foreground)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    // 单色锌灰极简法律快捷胶囊（拒绝花哨彩色圆点，对齐法穿克制气质）
    private var quickPromptPills: some View {
        QuickPromptFlowLayout(spacing: 8, lineSpacing: FachuanSpacing.sm) {
            ForEach(quickPrompts) { item in
                let isHovered = hoveredPromptID == item.id
                let increaseContrast = colorSchemeContrast == .increased
                Button {
                    onQuickPrompt(item)
                } label: {
                    HStack(spacing: 5) {
                        Image(systemName: item.icon)
                            .font(.system(size: 11, weight: .regular))
                            .foregroundStyle(isHovered ? FachuanColor.foreground : FachuanColor.mutedForeground)
                            .accessibilityHidden(true)
                        Text(item.label)
                            .fachuanFont(.small, weight: .regular)
                            .foregroundStyle(FachuanColor.foreground)
                            .lineLimit(1)
                    }
                    .padding(.horizontal, 11)
                    .padding(.vertical, 6)
                    .background(
                        isHovered ? FachuanColor.muted : FachuanColor.card,
                        in: Capsule()
                    )
                    .overlay(
                        Capsule().strokeBorder(
                            increaseContrast
                                ? FachuanColor.borderStrong
                                : (isHovered ? FachuanColor.borderStrong.opacity(0.55) : FachuanColor.border.opacity(0.75)),
                            lineWidth: increaseContrast ? 1.5 : 0.75
                        )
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
        .frame(maxWidth: heroContentWidth)
    }

    private var compactInputHint: String {
        #if os(macOS)
        "也可以直接在下方输入框输入问题，按 ⌘↩ 发送"
        #else
        "也可以直接在下方输入框输入问题，点发送即可"
        #endif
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

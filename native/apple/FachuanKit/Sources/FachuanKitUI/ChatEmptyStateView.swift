// BOT 首页迎宾画布：外围流线字符氛围底纹（中心清透留白）+ 双字重时间感知问候 + 视觉居中悬浮输入槽 + 精致彩色圆点快捷胶囊 + 底边常驻免责提示。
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

    /// 首页聚焦宽度：在宽屏 macOS 上收拢至舒适的 660pt，避免输入框被拉成过宽的横条。
    private var heroContentWidth: CGFloat {
        min(maxReadingWidth, 660)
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
            AtmosphericTypographicWaveBackdrop(
                isDark: colorScheme == .dark,
                increaseContrast: colorSchemeContrast == .increased
            )
            .allowsHitTesting(false)
            .accessibilityHidden(true)

            GeometryReader { proxy in
                ScrollView {
                    VStack(spacing: 0) {
                        if showsCenteredComposer {
                            Spacer(minLength: FachuanSpacing.xl)
                        }

                        VStack(spacing: showsCenteredComposer ? 18 : FachuanSpacing.lg) {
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
                                VStack(spacing: 14) {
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
                        // 光学重心微上移（约 43% 处），比机械 50% 更舒展轻盈
                        .padding(.bottom, showsCenteredComposer ? 40 : 0)

                        if showsCenteredComposer {
                            Spacer(minLength: FachuanSpacing.xl)

                            ComposerDisclaimerFooter(
                                bgMode: isBackgroundMode,
                                outputTokens: 0,
                                inputTokens: 0
                            )
                            .frame(maxWidth: heroContentWidth)
                            .padding(.bottom, 12)
                        }
                    }
                    .padding(.horizontal, FachuanSpacing.lg)
                    .padding(.top, showsCenteredComposer ? FachuanSpacing.lg : FachuanSpacing.xxl)
                    .padding(.bottom, showsCenteredComposer ? 0 : FachuanSpacing.xl)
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

    private var quickPromptPills: some View {
        QuickPromptFlowLayout(spacing: 10, lineSpacing: FachuanSpacing.sm) {
            ForEach(Array(quickPrompts.enumerated()), id: \.element.id) { index, item in
                let dotColor = dotPalette[index % dotPalette.count]
                let isHovered = hoveredPromptID == item.id
                let increaseContrast = colorSchemeContrast == .increased
                Button {
                    onQuickPrompt(item)
                } label: {
                    HStack(spacing: 6) {
                        Circle()
                            .fill(dotColor)
                            .frame(width: 5.5, height: 5.5)
                            .accessibilityHidden(true)
                        Text(item.label)
                            .fachuanFont(.small, weight: .regular)
                            .foregroundStyle(FachuanColor.foreground)
                            .lineLimit(1)
                    }
                    .padding(.horizontal, 12)
                    .padding(.vertical, 6)
                    .background(
                        isHovered ? FachuanColor.sidebarHover : FachuanColor.card,
                        in: Capsule()
                    )
                    .overlay(
                        Capsule().strokeBorder(
                            increaseContrast
                                ? FachuanColor.borderStrong
                                : (isHovered ? FachuanColor.borderStrong.opacity(0.55) : FachuanColor.border.opacity(0.8)),
                            lineWidth: increaseContrast ? 1.5 : 0.75
                        )
                    )
                    .shadow(
                        color: Color.black.opacity(colorScheme == .dark ? 0.24 : (isHovered ? 0.065 : 0.035)),
                        radius: isHovered ? 6 : 3,
                        x: 0,
                        y: isHovered ? 2 : 1
                    )
                    .offset(y: isHovered ? -0.5 : 0)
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

// MARK: - 静态外围字符流波底纹（中心大面积清透留白，外缘微弱法律/数据纹理，零动画零干扰）

private struct AtmosphericTypographicWaveBackdrop: View {
    let isDark: Bool
    let increaseContrast: Bool

    private static let glyphs: [String] = [
        "·", "·", "·", "○", "0", "1", "§", "3", "7", "A", "+", "·", "◇", "法", "条", "案", "·", "2", "6",
    ]

    var body: some View {
        if increaseContrast {
            EmptyView()
        } else {
            Canvas(opaque: false, rendersAsynchronously: true) { context, size in
                guard size.width > 240, size.height > 200 else { return }

                // 清透光晕中心对齐问候语与悬浮输入框所在区域
                let haloCenter = CGPoint(x: size.width * 0.5, y: size.height * 0.43)
                let haloRx = max(220, min(size.width * 0.42, 370))
                let haloRy = max(135, min(size.height * 0.28, 210))

                // 扫掠弧线原点置于画布左下方，营造自然向外舒展的层次感
                let waveOrigin = CGPoint(x: size.width * 0.16, y: size.height * 1.12)
                let maxR = hypot(size.width * 1.1, size.height * 1.25)
                let ringStep: CGFloat = 22
                let maxAlpha: Double = isDark ? 0.11 : 0.14
                let baseColor = isDark ? Color.white : Color(red: 0.24, green: 0.25, blue: 0.32)

                let resolvedGlyphs: [GraphicsContext.ResolvedText] = Self.glyphs.map { ch in
                    context.resolve(
                        Text(ch)
                            .font(.system(size: ch == "·" ? 11 : 8.5, weight: .regular, design: .monospaced))
                            .foregroundStyle(baseColor)
                    )
                }

                var ringIndex = 0
                var radius: CGFloat = 90
                while radius < maxR {
                    let arcSpacing: CGFloat = 20
                    let angleStep = Double(arcSpacing / max(radius, 60))
                    var angle = -Double.pi * 0.58
                    let endAngle = Double.pi * 0.08
                    var stepIndex = 0

                    while angle < endAngle {
                        let waveOffset = sin(angle * 3.0 + Double(ringIndex) * 0.35) * 8.0
                        let r = radius + CGFloat(waveOffset)
                        let px = waveOrigin.x + CGFloat(cos(angle)) * r
                        let py = waveOrigin.y + CGFloat(sin(angle)) * r

                        if px >= 12 && px <= size.width - 12 && py >= 12 && py <= size.height - 12 {
                            // 距离中心清透区的归一化椭圆距离（<= 0.92 内彻底净空，保证正文和卡片绝对纯净）
                            let nx = (px - haloCenter.x) / haloRx
                            let ny = (py - haloCenter.y) / haloRy
                            let ellipseDist = sqrt(nx * nx + ny * ny)

                            if ellipseDist > 0.92 {
                                let haloFade = min(1.0, (ellipseDist - 0.92) / 0.55)
                                // 四周最外缘柔和收尾，不生硬切边
                                let edgeMargin = min(
                                    min(px, size.width - px) / 56.0,
                                    min(py, size.height - py) / 48.0
                                )
                                let edgeFade = max(0.0, min(1.0, Double(edgeMargin)))
                                // 丝带式疏密波纹，让局部更透气
                                let ribbon = 0.45 + 0.55 * sin(Double(ringIndex) * 0.42 - angle * 2.2)
                                let alpha = maxAlpha * haloFade * edgeFade * ribbon

                                if alpha > 0.015 {
                                    let hash = (ringIndex &* 31 &+ stepIndex &* 17)
                                    let glyphIndex = abs(hash) % resolvedGlyphs.count
                                    context.opacity = alpha
                                    context.draw(resolvedGlyphs[glyphIndex], at: CGPoint(x: px, y: py), anchor: .center)
                                }
                            }
                        }

                        angle += angleStep
                        stepIndex += 1
                    }

                    radius += ringStep
                    ringIndex += 1
                }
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

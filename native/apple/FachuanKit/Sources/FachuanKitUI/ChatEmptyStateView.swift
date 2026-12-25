// 法穿 BOT 首页：less is more · 平静中带着高级。
// 静谧建筑几何底纹 + 微光瓷釉松鼠徽章 + 宋体编辑风双字重问候 + 悬浮居中输入框 + 极简玻璃态快捷胶囊。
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
    public let enabledSkillsCount: Int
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
    @State private var isMedallionHovered = false
    @State private var isRevealed = false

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
        enabledSkillsCount: Int = 0,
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
        self.enabledSkillsCount = enabledSkillsCount
        self.scopePendingCount = scopePendingCount
        self.scopeRunningCount = scopeRunningCount
        self.scopeIntakeCount = scopeIntakeCount
        self.onOpenInWeb = onOpenInWeb
        self.onOpenCaseContext = onOpenCaseContext
        self.onQuickPrompt = onQuickPrompt
        self.composerSlot = composerSlot
    }

    /// 首页顶部克制状态眉标：纯真实日期 + 真实已启用技能数，零伪造指标。
    public static func homeStatusEyebrow(
        enabledSkillsCount: Int,
        now: Date = Date(),
        calendar: Calendar = .current
    ) -> String {
        let month = calendar.component(.month, from: now)
        let day = calendar.component(.day, from: now)
        let weekdays = ["", "星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"]
        let weekdayIdx = calendar.component(.weekday, from: now)
        let weekday = (1...7).contains(weekdayIdx) ? weekdays[weekdayIdx] : ""
        let dateText = weekday.isEmpty ? "\(month)月\(day)日" : "\(month)月\(day)日 \(weekday)"
        if enabledSkillsCount > 0 {
            return "\(dateText) · \(enabledSkillsCount) 项技能就绪"
        }
        return "\(dateText) · 法律工作台"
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
        let visible = reduceMotion || isRevealed
        GeometryReader { proxy in
            ZStack {
                if showsCenteredComposer {
                    BotHomeAtmosphere(
                        colorScheme: colorScheme,
                        increaseContrast: colorSchemeContrast == .increased
                    )
                    .allowsHitTesting(false)
                }

                ScrollView {
                    VStack(spacing: 0) {
                        if showsCenteredComposer {
                            Spacer(minLength: FachuanSpacing.xl)
                        }

                        VStack(spacing: showsCenteredComposer ? 22 : FachuanSpacing.lg) {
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
                                    ZStack {
                                        composerAmbientHalo
                                        composerSlot()
                                            .frame(maxWidth: heroContentWidth)
                                            .frame(maxWidth: .infinity)
                                    }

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
                        .padding(.bottom, showsCenteredComposer ? 48 : 0)
                        .opacity(visible ? 1 : 0)
                        .offset(y: visible ? 0 : 8)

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
        .onAppear {
            guard !isRevealed else { return }
            FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.34)) {
                isRevealed = true
            }
        }
    }

    // MARK: - Hero Header (瓷釉微光徽章 + 极静日期眉标 + 宋体编辑风问候)

    private var heroHeader: some View {
        VStack(spacing: 12) {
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
                    .fachuanFont(showsCenteredComposer ? .hero : .display, weight: .semibold, design: .serif)
                    .tracking(-0.3)
                    .foregroundStyle(FachuanColor.foreground)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                brandMedallion
                statusEyebrow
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

    private var brandMedallion: some View {
        let isDark = colorScheme == .dark
        let increaseContrast = colorSchemeContrast == .increased
        let medallionFill = RadialGradient(
            colors: isDark
                ? [Color(red: 0.19, green: 0.19, blue: 0.25), Color(red: 0.12, green: 0.12, blue: 0.16)]
                : [Color.white, Color(red: 0.96, green: 0.96, blue: 0.985)],
            center: UnitPoint(x: 0.34, y: 0.22),
            startRadius: 2,
            endRadius: 42
        )
        let rimGradient = LinearGradient(
            colors: isDark
                ? [Color.white.opacity(0.20), Color.white.opacity(0.04)]
                : [Color.white, FachuanColor.border.opacity(0.95)],
            startPoint: .top,
            endPoint: .bottom
        )
        let outerRingColor = isDark
            ? Color.white.opacity(isMedallionHovered ? 0.14 : 0.07)
            : Color(red: 0.22, green: 0.22, blue: 0.32).opacity(isMedallionHovered ? 0.14 : 0.065)

        return ZStack {
            if !increaseContrast {
                // 极细外环轨道，悬停时微幅舒展
                Circle()
                    .strokeBorder(outerRingColor, lineWidth: 0.65)
                    .frame(width: 72, height: 72)
                    .scaleEffect(isMedallionHovered && !reduceMotion ? 1.045 : 1.0)
                    .animation(FachuanMotion.animation(.easeOut(duration: 0.24), reduceMotion: reduceMotion), value: isMedallionHovered)
            }

            Circle()
                .fill(medallionFill)
                .frame(width: 58, height: 58)
                .overlay(
                    Circle().strokeBorder(
                        increaseContrast ? AnyShapeStyle(FachuanColor.borderStrong) : AnyShapeStyle(rimGradient),
                        lineWidth: increaseContrast ? 1.5 : 0.75
                    )
                )
                .shadow(
                    color: Color(red: 0.96, green: 0.66, blue: 0.26).opacity(isDark ? 0.12 : 0.08),
                    radius: 16,
                    x: 0,
                    y: 4
                )
                .shadow(
                    color: Color.black.opacity(isDark ? 0.36 : 0.06),
                    radius: 10,
                    x: 0,
                    y: 4
                )

            SquirrelPet(size: 36)
        }
        .frame(width: 72, height: 72)
        #if os(macOS)
        .onHover { isMedallionHovered = $0 }
        #endif
    }

    private var statusEyebrow: some View {
        HStack(spacing: 6) {
            ZStack {
                Circle()
                    .fill(FachuanColor.statusGreen.opacity(colorScheme == .dark ? 0.26 : 0.20))
                    .frame(width: 9, height: 9)
                Circle()
                    .fill(FachuanColor.statusGreen)
                    .frame(width: 4.5, height: 4.5)
            }
            .accessibilityHidden(true)

            Text(Self.homeStatusEyebrow(enabledSkillsCount: enabledSkillsCount))
                .fachuanFont(.meta, weight: .medium)
                .tracking(0.35)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(1)
        }
        .padding(.top, 2)
    }

    @ViewBuilder
    private var greetingHeading: some View {
        let parts = fachuanGreetingParts(userName: userName)
        let style: FachuanTypeStyle = showsCenteredComposer ? .hero : .display
        if let highlight = parts.highlight {
            (Text(parts.lead).fontWeight(.regular) + Text(highlight).fontWeight(.semibold))
                .fachuanFont(style, design: .serif)
                .tracking(-0.35)
                .foregroundStyle(FachuanColor.foreground)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
        } else {
            Text(parts.lead)
                .fachuanFont(style, weight: .medium, design: .serif)
                .tracking(-0.35)
                .foregroundStyle(FachuanColor.foreground)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    // 居中输入框背后的微光托盘：赋予卡片丝绒般的悬浮景深
    @ViewBuilder
    private var composerAmbientHalo: some View {
        if colorSchemeContrast != .increased {
            let isDark = colorScheme == .dark
            Ellipse()
                .fill(
                    RadialGradient(
                        colors: isDark
                            ? [
                                Color(red: 0.44, green: 0.40, blue: 0.84).opacity(0.11),
                                Color(red: 0.94, green: 0.66, blue: 0.28).opacity(0.03),
                                Color.clear,
                            ]
                            : [
                                Color(red: 0.36, green: 0.36, blue: 0.62).opacity(0.045),
                                Color(red: 0.94, green: 0.68, blue: 0.30).opacity(0.025),
                                Color.clear,
                            ],
                        center: .center,
                        startRadius: 12,
                        endRadius: 280
                    )
                )
                .frame(maxWidth: heroContentWidth + 80, minHeight: 150, maxHeight: 170)
                .blur(radius: 22)
                .allowsHitTesting(false)
        }
    }

    // 单色锌灰静谧玻璃快捷胶囊：克制、轻盈、微浮悬停反馈
    private var quickPromptPills: some View {
        QuickPromptFlowLayout(spacing: 10, lineSpacing: FachuanSpacing.sm) {
            ForEach(quickPrompts) { item in
                let isHovered = hoveredPromptID == item.id
                let increaseContrast = colorSchemeContrast == .increased
                let isDark = colorScheme == .dark
                Button {
                    onQuickPrompt(item)
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: item.icon)
                            .font(.system(size: 11, weight: .regular))
                            .foregroundStyle(isHovered ? FachuanColor.foreground : FachuanColor.mutedForeground)
                            .accessibilityHidden(true)
                        Text(item.label)
                            .fachuanFont(.small, weight: isHovered ? .medium : .regular)
                            .foregroundStyle(FachuanColor.foreground)
                            .lineLimit(1)
                    }
                    .padding(.horizontal, 13)
                    .padding(.vertical, 7)
                    .background(
                        isHovered
                            ? FachuanColor.card
                            : FachuanColor.card.opacity(isDark ? 0.76 : 0.88),
                        in: Capsule()
                    )
                    .overlay(
                        Capsule().strokeBorder(
                            increaseContrast
                                ? FachuanColor.borderStrong
                                : (isHovered
                                    ? FachuanColor.borderStrong.opacity(isDark ? 0.55 : 0.45)
                                    : FachuanColor.border.opacity(isDark ? 0.72 : 0.82)),
                            lineWidth: increaseContrast ? 1.5 : 0.7
                        )
                    )
                    .shadow(
                        color: Color.black.opacity(
                            isHovered
                                ? (isDark ? 0.28 : 0.07)
                                : (isDark ? 0.14 : 0.03)
                        ),
                        radius: isHovered ? 8 : 3,
                        x: 0,
                        y: isHovered ? 3 : 1
                    )
                    .offset(y: isHovered && !reduceMotion ? -1.5 : 0)
                    .contentShape(Capsule())
                }
                .buttonStyle(.plain)
                .disabled(promptsDisabled)
                #if os(macOS)
                .onHover { hovered in
                    hoveredPromptID = hovered ? item.id : (hoveredPromptID == item.id ? nil : hoveredPromptID)
                }
                .animation(FachuanMotion.animation(.easeOut(duration: 0.16), reduceMotion: reduceMotion), value: isHovered)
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
        "也可以直接在下方输入框输入问题，按 ↵ 发送"
        #else
        "也可以直接在下方输入框输入问题，点发送即可"
        #endif
    }
}

// MARK: - Quiet Luxury Atmospheric Canvas (丝绒环境光 + 静态精密建筑几何线)

private struct BotHomeAtmosphere: View {
    let colorScheme: ColorScheme
    let increaseContrast: Bool

    var body: some View {
        let isDark = colorScheme == .dark
        ZStack {
            // 第一层：极低饱和双色天光（暖松鼠琥珀 + 暮色靛蓝，克制而有空间层次）
            GeometryReader { geo in
                let w = geo.size.width
                let h = geo.size.height
                let span = max(w, h)

                RadialGradient(
                    colors: isDark
                        ? [Color(red: 0.96, green: 0.66, blue: 0.26).opacity(0.055), Color.clear]
                        : [Color(red: 0.96, green: 0.70, blue: 0.32).opacity(0.058), Color.clear],
                    center: UnitPoint(x: 0.44, y: 0.29),
                    startRadius: 10,
                    endRadius: span * 0.48
                )

                RadialGradient(
                    colors: isDark
                        ? [Color(red: 0.45, green: 0.40, blue: 0.88).opacity(0.088), Color.clear]
                        : [Color(red: 0.36, green: 0.36, blue: 0.74).opacity(0.048), Color.clear],
                    center: UnitPoint(x: 0.58, y: 0.45),
                    startRadius: 12,
                    endRadius: span * 0.54
                )
            }

            // 第二层：静态精密同心弧线 + 建筑基准十字星（零动画零 CPU；高对比度模式自动隐藏）
            if !increaseContrast {
                Canvas { context, size in
                    let center = CGPoint(x: size.width * 0.5, y: size.height * 0.42)
                    let ink = isDark ? Color.white : Color(red: 0.14, green: 0.15, blue: 0.24)
                    let minDim = min(size.width, size.height)
                    let scale = max(0.82, min(1.18, minDim / 760))

                    // 三重克制同心基准弧
                    let rings: [(radius: CGFloat, alpha: Double)] = [
                        (168 * scale, isDark ? 0.055 : 0.042),
                        (294 * scale, isDark ? 0.068 : 0.052),
                        (432 * scale, isDark ? 0.042 : 0.032),
                    ]
                    for ring in rings {
                        let rect = CGRect(
                            x: center.x - ring.radius,
                            y: center.y - ring.radius,
                            width: ring.radius * 2,
                            height: ring.radius * 2
                        )
                        context.stroke(
                            Path(ellipseIn: rect),
                            with: .color(ink.opacity(ring.alpha)),
                            lineWidth: 0.6
                        )
                    }

                    // 纵横发丝基准轴
                    let axisAlpha = isDark ? 0.045 : 0.034
                    let hSpan = min(size.width * 0.44, 480 * scale)
                    let vSpan = min(size.height * 0.40, 340 * scale)

                    var hLine = Path()
                    hLine.move(to: CGPoint(x: center.x - hSpan, y: center.y))
                    hLine.addLine(to: CGPoint(x: center.x + hSpan, y: center.y))
                    context.stroke(hLine, with: .color(ink.opacity(axisAlpha)), lineWidth: 0.55)

                    var vLine = Path()
                    vLine.move(to: CGPoint(x: center.x, y: center.y - vSpan))
                    vLine.addLine(to: CGPoint(x: center.x, y: center.y + vSpan))
                    context.stroke(vLine, with: .color(ink.opacity(axisAlpha)), lineWidth: 0.55)

                    // 中环四向精密定位十字星 `+`
                    let midR = 294 * scale
                    let tickAlpha = isDark ? 0.16 : 0.13
                    let arm: CGFloat = 4.5
                    let anchors = [
                        CGPoint(x: center.x - midR, y: center.y),
                        CGPoint(x: center.x + midR, y: center.y),
                        CGPoint(x: center.x, y: center.y - midR),
                        CGPoint(x: center.x, y: center.y + midR),
                    ]
                    for pt in anchors {
                        var cross = Path()
                        cross.move(to: CGPoint(x: pt.x - arm, y: pt.y))
                        cross.addLine(to: CGPoint(x: pt.x + arm, y: pt.y))
                        cross.move(to: CGPoint(x: pt.x, y: pt.y - arm))
                        cross.addLine(to: CGPoint(x: pt.x, y: pt.y + arm))
                        context.stroke(
                            cross,
                            with: .color(ink.opacity(tickAlpha)),
                            style: StrokeStyle(lineWidth: 0.85, lineCap: .round)
                        )
                    }
                }
                // 外缘渐隐蒙版：让几何线在周边自然消散入纯白/深空画布
                .mask {
                    RadialGradient(
                        colors: [Color.black, Color.black.opacity(0.85), Color.clear],
                        center: UnitPoint(x: 0.5, y: 0.42),
                        startRadius: 80,
                        endRadius: 520
                    )
                }
            }
        }
        .ignoresSafeArea()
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

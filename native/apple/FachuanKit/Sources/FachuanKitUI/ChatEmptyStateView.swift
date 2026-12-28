// 法穿 BOT 新建会话页（首页空态）：平静克制、轴线严整的法律 AI 工作台。
// 静谧双柔光画布 + 精致品牌工作台微标 + 清晰主问候与能力引导 + 悬浮输入卡 + 与输入卡严丝合缝对齐的 2×2 / 3 列快捷启动卡片网格。
import Foundation
import SwiftUI
import FachuanKit

/// 新建会话页快捷启动网格的纯布局决策（供视图与单测共享）。
public enum ChatEmptyStateLayout {
    /// 根据卡片数量与可用宽度决定列数：
    /// - 宽屏居中态：3 张卡（本案/本委托）排 3 列一行，4 张卡（通用）排 2×2 平衡矩阵；
    /// - 窄屏 / iOS：宽度 ≥ 520 排 2 列，否则单列堆叠。
    public static func gridColumnCount(itemCount: Int, contentWidth: CGFloat, centered: Bool) -> Int {
        guard itemCount > 1 else { return 1 }
        if centered && contentWidth >= 600 {
            return itemCount == 3 ? 3 : 2
        }
        return contentWidth >= 520 ? 2 : 1
    }
}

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
    @Environment(\.fachuanTextScale) private var textScale
    @State private var hoveredPromptID: String?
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
        ChatLayoutPolicy.heroContentWidth(readingWidth: maxReadingWidth)
    }

    /// 首页主问候：极简一句，「{称呼}，想聊点什么？」/「想聊点什么？」。
    static func homeGreetingTitle(userName: String?) -> String {
        let trimmed = (userName ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "想聊点什么？" }
        return "\(fachuanLawyerAddressee(from: trimmed))，想聊点什么？"
    }

    private var scopedTitle: String {
        switch currentScope?.kind {
        case .caseGroup: return "在本案中提问"
        case .contract: return "在本委托中提问"
        default: return Self.homeGreetingTitle(userName: userName)
        }
    }

    private var heroSubtitle: String {
        switch currentScope?.kind {
        case .caseGroup: return "已关联本案材料；直接提问、输入 @ 引用文件，或从下方快捷入口开始"
        case .contract: return "已关联本委托材料；直接提问、输入 @ 引用文件，或从下方快捷入口开始"
        default: return "拖入合同或卷宗即可解析 · 输入 @ 引用案卷材料 · / 调用技能"
        }
    }

    public var body: some View {
        let visible = reduceMotion || isRevealed
        GeometryReader { proxy in
            let availableColumnWidth = min(heroContentWidth, max(280, proxy.size.width - FachuanSpacing.lg * 2))
            ZStack {
                if showsCenteredComposer {
                    GeminiGlowBackdrop(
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

                        VStack(spacing: showsCenteredComposer ? 20 : FachuanSpacing.lg) {
                            heroHeader

                            if let scope = currentScope, scope.kind != .chat {
                                CaseSituationCard(
                                    scope: scope,
                                    pendingCount: scopePendingCount,
                                    runningCount: scopeRunningCount,
                                    recentIntakeCount: scopeIntakeCount,
                                    onOpenInWeb: onOpenInWeb,
                                    onOpenContext: onOpenCaseContext,
                                    expandsToContainer: true
                                )
                                .frame(maxWidth: heroContentWidth)
                            }

                            if showsCenteredComposer {
                                VStack(spacing: 14) {
                                    composerSlot()
                                        .frame(maxWidth: heroContentWidth)

                                    quickPromptGrid(availableWidth: availableColumnWidth)
                                        .frame(maxWidth: heroContentWidth)
                                }
                            } else {
                                quickPromptGrid(availableWidth: availableColumnWidth)
                                    .frame(maxWidth: heroContentWidth)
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
                        .frame(maxWidth: .infinity)
                        // 光学居中：底部比顶部多留 44pt，使视觉重心略高于几何中线。
                        .padding(.bottom, showsCenteredComposer ? 44 : 0)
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
            FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.30)) {
                isRevealed = true
            }
        }
    }

    // MARK: - Hero 头部（精致工作台微标 + 主问候 + 一行能力引导）

    private var heroHeader: some View {
        VStack(spacing: 10) {
            if hasBusinessScope {
                HStack(spacing: 6) {
                    Image(systemName: currentScope?.kind == .caseGroup ? "briefcase" : "square.stack")
                        .fachuanFont(.micro, weight: .medium)
                        .accessibilityHidden(true)
                    Text(scopeContextText)
                        .fachuanFont(.micro, weight: .medium)
                        .lineLimit(1)
                }
                .foregroundStyle(FachuanColor.accentPillFg)
                .padding(.horizontal, 11)
                .padding(.vertical, 4)
                .background(FachuanColor.accentPillBg, in: Capsule())
            } else {
                workbenchBadge
            }

            greetingHeading

            Text(heroSubtitle)
                .fachuanFont(.small)
                .foregroundStyle(FachuanColor.mutedForeground)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: heroContentWidth)
        .padding(.bottom, 4)
    }

    /// 极轻盈的品牌工作台微标（真实技能就绪数，零虚构数据）。
    private var workbenchBadge: some View {
        HStack(spacing: 6) {
            FachuanOrb(size: 16)
            Text("法穿工作台")
                .fachuanFont(.micro, weight: .medium)
                .foregroundStyle(FachuanColor.foreground.opacity(0.82))
            if enabledSkillsCount > 0 {
                Text("·")
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
                Text("\(enabledSkillsCount) 项技能就绪")
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
        }
        .padding(.horizontal, 11)
        .padding(.vertical, 4.5)
        .background(
            FachuanColor.card.opacity(colorScheme == .dark ? 0.72 : 0.85),
            in: Capsule()
        )
        .overlay(
            Capsule()
                .strokeBorder(
                    colorSchemeContrast == .increased
                        ? FachuanColor.borderStrong
                        : FachuanColor.border.opacity(0.8),
                    lineWidth: colorSchemeContrast == .increased ? 1.25 : 0.75
                )
        )
    }

    @ViewBuilder
    private var greetingHeading: some View {
        Text(scopedTitle)
            .fachuanFont(showsCenteredComposer ? .hero : .display, weight: .semibold)
            .tracking(-0.35)
            .foregroundStyle(FachuanColor.foreground)
            .multilineTextAlignment(.center)
            .minimumScaleFactor(0.82)
            .lineLimit(2)
            .fixedSize(horizontal: false, vertical: true)
    }

    // MARK: - 与输入卡严格同宽的快捷启动卡片网格（2×2 通用 / 3 列业务）

    private func quickPromptGrid(availableWidth: CGFloat) -> some View {
        let columnCount = ChatEmptyStateLayout.gridColumnCount(
            itemCount: quickPrompts.count,
            contentWidth: availableWidth,
            centered: showsCenteredComposer
        )
        let columns = Array(repeating: GridItem(.flexible(), spacing: 10, alignment: .top), count: columnCount)

        return LazyVGrid(columns: columns, alignment: .leading, spacing: 10) {
            ForEach(quickPrompts) { item in
                let isHovered = hoveredPromptID == item.id
                EmptyQuickPromptCardView(
                    item: item,
                    isHovered: isHovered,
                    isDisabled: promptsDisabled,
                    textScale: textScale,
                    quickPromptAction: quickPromptAction,
                    tooltip: quickPromptHint ?? item.prompt,
                    onTap: { onQuickPrompt(item) }
                )
                #if os(macOS)
                .onHover { hovered in
                    hoveredPromptID = hovered ? item.id : (hoveredPromptID == item.id ? nil : hoveredPromptID)
                }
                .animation(FachuanMotion.animation(.easeOut(duration: 0.14), reduceMotion: reduceMotion), value: isHovered)
                #endif
            }
        }
        .frame(maxWidth: .infinity)
    }

    private var compactInputHint: String {
        #if os(macOS)
        "也可以直接在下方输入框输入问题，按 ↵ 发送"
        #else
        "也可以直接在下方输入框输入问题，点发送即可"
        #endif
    }
}

// MARK: - 单张法务快捷启动卡片

private struct EmptyQuickPromptCardView: View {
    let item: QuickPromptCard
    let isHovered: Bool
    let isDisabled: Bool
    let textScale: CGFloat
    let quickPromptAction: QuickPromptAction
    let tooltip: String
    let onTap: () -> Void
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.colorSchemeContrast) private var colorSchemeContrast
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var iconPalette: (bg: Color, fg: Color) {
        switch item.id {
        case "followups", "evidence-gaps":
            return (FachuanColor.statusBlueBg, FachuanColor.statusBlueFg)
        case "deadlines", "timeline":
            return (FachuanColor.statusYellowBg, FachuanColor.statusYellowFg)
        case "contract-review":
            return (FachuanColor.statusPurpleBg, FachuanColor.statusPurpleFg)
        case "contract-draft", "draft-terms":
            return (FachuanColor.statusGreenBg, FachuanColor.statusGreenFg)
        default:
            return (FachuanColor.muted, FachuanColor.mutedForeground)
        }
    }

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
        let increaseContrast = colorSchemeContrast == .increased
        let iconSize = FachuanGeometryScale.scaled(32, textScale: textScale)
        let cardMinHeight = FachuanGeometryScale.scaled(60, textScale: textScale)
        let palette = iconPalette

        Button(action: onTap) {
            HStack(alignment: .center, spacing: 12) {
                RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                    .fill(palette.bg)
                    .frame(width: iconSize, height: iconSize)
                    .overlay {
                        Image(systemName: item.icon)
                            .fachuanFont(.small, weight: .medium)
                            .foregroundStyle(palette.fg)
                            .accessibilityHidden(true)
                    }

                VStack(alignment: .leading, spacing: 2) {
                    Text(item.label)
                        .fachuanFont(.body, weight: .medium)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                    if !item.subtitle.isEmpty {
                        Text(item.subtitle)
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .lineLimit(1)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)

                Image(systemName: "arrow.up.right")
                    .fachuanFont(.micro, weight: .medium)
                    // a11y-allow-nontext-alpha: 卡片箭头装饰图标（SC 1.4.11 非文本 3:1）
                    .foregroundStyle(isHovered ? FachuanColor.foreground.opacity(0.75) : FachuanColor.mutedForeground.opacity(0.32))
                    .offset(
                        x: (!reduceMotion && isHovered) ? 1.5 : 0,
                        y: (!reduceMotion && isHovered) ? -1.5 : 0
                    )
                    .accessibilityHidden(true)
            }
            .padding(.horizontal, 13)
            .padding(.vertical, 11)
            .frame(maxWidth: .infinity, minHeight: cardMinHeight, alignment: .leading)
            .background(
                (isHovered || increaseContrast)
                    ? FachuanColor.card
                    : FachuanColor.card.opacity(colorScheme == .dark ? 0.70 : 0.86),
                in: shape
            )
            .overlay(
                shape.strokeBorder(
                    increaseContrast
                        ? FachuanColor.borderStrong
                        : (isHovered ? FachuanColor.borderStrong.opacity(0.50) : FachuanColor.border.opacity(0.85)),
                    lineWidth: increaseContrast ? 1.5 : (isHovered ? 1.0 : 0.75)
                )
            )
            .shadow(
                color: Color.black.opacity(
                    isHovered
                        ? (colorScheme == .dark ? 0.28 : 0.065)
                        : (colorScheme == .dark ? 0.14 : 0.025)
                ),
                radius: isHovered ? 10 : 3,
                x: 0,
                y: isHovered ? 3 : 1
            )
            .contentShape(shape)
        }
        .buttonStyle(.plain)
        .disabled(isDisabled)
        .opacity(isDisabled ? 0.52 : 1)
        .help(tooltip)
        .accessibilityLabel(item.subtitle.isEmpty ? item.label : "\(item.label)，\(item.subtitle)")
        .accessibilityHint(quickPromptAction == .prefill ? "插入到输入框" : "直接发送")
    }
}

// MARK: - 静谧流体极光背景（低功耗 24fps 缓动 Canvas + 径向渐隐微点阵，Reduce Motion / 高对比 / 非活跃态自动静帧）

private struct GeminiGlowBackdrop: View {
    let colorScheme: ColorScheme
    let increaseContrast: Bool

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        if increaseContrast {
            Color.clear
        } else {
            let paused = reduceMotion || scenePhase != .active
            TimelineView(.animation(minimumInterval: 1.0 / 24.0, paused: paused)) { context in
                let t = reduceMotion ? 0.0 : context.date.timeIntervalSinceReferenceDate
                ambientCanvas(time: t)
            }
            .ignoresSafeArea()
        }
    }

    private func ambientCanvas(time t: TimeInterval) -> some View {
        let isDark = colorScheme == .dark
        // 极慢谐波周期（22–36s），如呼吸般缓慢漂移，优雅且不分散注意力
        let blueX = 0.34 + 0.08 * sin(t * 0.21)
        let blueY = 0.30 + 0.07 * cos(t * 0.17)
        let warmX = 0.67 + 0.07 * cos(t * 0.16)
        let warmY = 0.56 + 0.08 * sin(t * 0.19 + 1.2)
        let irisX = 0.50 + 0.09 * sin(t * 0.13 + 2.4)
        let irisY = 0.42 + 0.06 * cos(t * 0.23 + 0.6)
        let breathe = 0.92 + 0.08 * sin(t * 0.28)

        return ZStack {
            Canvas { ctx, size in
                let span = max(size.width, size.height)
                guard span > 0 else { return }

                // 1) 静谧蓝宝石主光团
                drawGlow(
                    in: &ctx,
                    center: CGPoint(x: size.width * blueX, y: size.height * blueY),
                    radius: span * 0.46 * breathe,
                    color: isDark
                        ? Color(red: 0.34, green: 0.48, blue: 0.96).opacity(0.13)
                        : Color(red: 0.34, green: 0.53, blue: 0.98).opacity(0.085)
                )

                // 2) 温润香槟金侧光团
                drawGlow(
                    in: &ctx,
                    center: CGPoint(x: size.width * warmX, y: size.height * warmY),
                    radius: span * 0.42 * (1.0 / breathe),
                    color: isDark
                        ? Color(red: 0.90, green: 0.64, blue: 0.42).opacity(0.085)
                        : Color(red: 0.96, green: 0.72, blue: 0.48).opacity(0.075)
                )

                // 3) 淡鸢尾紫中景晕染
                drawGlow(
                    in: &ctx,
                    center: CGPoint(x: size.width * irisX, y: size.height * irisY),
                    radius: span * 0.36,
                    color: isDark
                        ? Color(red: 0.60, green: 0.48, blue: 0.96).opacity(0.085)
                        : Color(red: 0.60, green: 0.50, blue: 0.94).opacity(0.055)
                )

                // 4) 极细建筑微点阵（仅在中心区域若隐若现，边缘完全融进画布）
                let step: CGFloat = 28
                let cx = size.width * 0.5
                let cy = size.height * 0.44
                let maxDist = min(size.width, size.height) * 0.56
                guard maxDist > 0 else { return }
                let dotRGB: Color = isDark ? Color.white : Color(red: 0.25, green: 0.28, blue: 0.38)
                let baseAlpha: Double = isDark ? 0.065 : 0.048

                var y = step * 0.5
                while y < size.height {
                    var x = step * 0.5
                    while x < size.width {
                        let dx = x - cx
                        let dy = y - cy
                        let norm = sqrt(dx * dx + dy * dy) / maxDist
                        if norm < 1.0 {
                            let falloff = pow(1.0 - norm, 1.8)
                            let shimmer = 0.85 + 0.15 * sin(t * 0.45 + Double(x + y) * 0.008)
                            let rect = CGRect(x: x - 0.75, y: y - 0.75, width: 1.5, height: 1.5)
                            ctx.fill(
                                Path(ellipseIn: rect),
                                with: .color(dotRGB.opacity(baseAlpha * falloff * shimmer))
                            )
                        }
                        x += step
                    }
                    y += step
                }
            }
        }
    }

    private func drawGlow(in ctx: inout GraphicsContext, center: CGPoint, radius: CGFloat, color: Color) {
        let gradient = Gradient(colors: [color, color.opacity(0.35), Color.clear])
        ctx.fill(
            Path(ellipseIn: CGRect(
                x: center.x - radius,
                y: center.y - radius,
                width: radius * 2,
                height: radius * 2
            )),
            with: .radialGradient(
                gradient,
                center: center,
                startRadius: 0,
                endRadius: radius
            )
        )
    }
}

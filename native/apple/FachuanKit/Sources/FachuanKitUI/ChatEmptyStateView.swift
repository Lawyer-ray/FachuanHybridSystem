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
    @Environment(\.fachuanTextScale) private var textScaleEnvironment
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
        ChatLayoutPolicy.heroContentWidth(readingWidth: maxReadingWidth)
    }

    /// 首页主问候（Gemini 风）：极简一句，「{称呼}，想聊点什么？」/「想聊点什么？」。
    static func homeGreetingTitle(userName: String?) -> String {
        let trimmed = (userName ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "想聊点什么？" }
        return "\(fachuanLawyerAddressee(from: trimmed))，想聊点什么？"
    }

    /// 快捷建议列宽：与输入卡左缘对齐，宽屏 360–420。
    private var suggestionColumnWidth: CGFloat {
        min(max(heroContentWidth, 360), 420)
    }

    private var scopedTitle: String {
        switch currentScope?.kind {
        case .caseGroup: return "在本案中提问"
        case .contract: return "在本委托中提问"
        default: return Self.homeGreetingTitle(userName: userName)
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
                                VStack(spacing: 16) {
                                    composerSlot()
                                        .frame(maxWidth: heroContentWidth)
                                        .frame(maxWidth: .infinity)

                                    quickPromptPills
                                        .frame(maxWidth: .infinity, alignment: .center)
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
                    .fachuanFont(showsCenteredComposer ? .hero : .display, weight: .semibold)
                    .tracking(-0.2)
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
        // 标题与输入卡间距 20–24（Gemini 节奏）。
        .padding(.bottom, 6)
    }

    @ViewBuilder
    private var greetingHeading: some View {
        Text(scopedTitle)
            .fachuanFont(showsCenteredComposer ? .hero : .display, weight: .semibold)
            .tracking(-0.2)
            .foregroundStyle(FachuanColor.foreground)
            .multilineTextAlignment(.center)
            .minimumScaleFactor(0.82)
            .lineLimit(2)
            .fixedSize(horizontal: false, vertical: true)
    }

    // Gemini 风快捷建议：竖排左对齐列表（icon + 文本，hover 整行淡填充，无外框胶囊）。
    private var quickPromptPills: some View {
        let rowHeight = FachuanGeometryScale.scaled(36, textScale: _emptyStateTextScale)
        return VStack(alignment: .leading, spacing: 3) {
            ForEach(quickPrompts) { item in
                let isHovered = hoveredPromptID == item.id
                Button {
                    onQuickPrompt(item)
                } label: {
                    HStack(spacing: 10) {
                        Image(systemName: item.icon)
                            .font(.system(size: 14, weight: .regular))
                            .foregroundStyle(isHovered ? FachuanColor.foreground : FachuanColor.mutedForeground)
                            .frame(width: 18, alignment: .center)
                            .accessibilityHidden(true)
                        Text(item.label)
                            .fachuanFont(.body, weight: isHovered ? .medium : .regular)
                            .foregroundStyle(FachuanColor.foreground)
                            .lineLimit(1)
                        Spacer(minLength: 0)
                    }
                    .padding(.horizontal, 12)
                    .frame(height: rowHeight)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(
                        isHovered ? FachuanColor.secondary : Color.clear,
                        in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                    )
                    .contentShape(Rectangle())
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
        .frame(maxWidth: suggestionColumnWidth)
    }

    private var _emptyStateTextScale: CGFloat {
        textScaleEnvironment
    }

    private var compactInputHint: String {
        #if os(macOS)
        "也可以直接在下方输入框输入问题，按 ↵ 发送"
        #else
        "也可以直接在下方输入框输入问题，点发送即可"
        #endif
    }
}

// MARK: - Gemini-style Soft Glow Backdrop (极淡两团 radial 渐变，无环无线)

private struct GeminiGlowBackdrop: View {
    let colorScheme: ColorScheme
    let increaseContrast: Bool

    var body: some View {
        if increaseContrast {
            Color.clear
        } else {
            let isDark = colorScheme == .dark
            GeometryReader { geo in
                let span = max(geo.size.width, geo.size.height)
                ZStack {
                    RadialGradient(
                        colors: isDark
                            ? [Color(red: 0.37, green: 0.42, blue: 0.96).opacity(0.10), Color.clear]
                            : [Color(red: 0.38, green: 0.50, blue: 0.98).opacity(0.075), Color.clear],
                        center: UnitPoint(x: 0.36, y: 0.30),
                        startRadius: 8,
                        endRadius: span * 0.42
                    )
                    RadialGradient(
                        colors: isDark
                            ? [Color(red: 0.87, green: 0.48, blue: 0.72).opacity(0.055), Color.clear]
                            : [Color(red: 0.94, green: 0.66, blue: 0.78).opacity(0.05), Color.clear],
                        center: UnitPoint(x: 0.68, y: 0.52),
                        startRadius: 8,
                        endRadius: span * 0.38
                    )
                }
            }
            .ignoresSafeArea()
        }
    }
}

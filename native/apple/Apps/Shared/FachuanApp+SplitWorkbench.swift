// MAC-06 宽屏并排工作台：`Bot｜并排(⌘3)｜Web` 三态中的并排容器（左 Web 右原生 Bot 同屏）。
// 本文件只提供三态枚举、可用宽度判据、可拖拽分隔条容器与窗口宽度回读；FachuanApp.swift 的接线由主控完成。
import SwiftUI
import FachuanKitUI

// MARK: - 三态与可用宽度

/// 宽屏并排工作台的顶层三态（rawValue 与 `fachuanSwitchTab` 通知的 `tab` 字段同口径）。
enum FachuanSplitTab: String, Hashable, CaseIterable, Identifiable {
    case bot
    case split
    case web

    var id: String { rawValue }

    /// 顶栏切换器标签。
    var title: String {
        switch self {
        case .bot: return "Bot"
        case .split: return "并排"
        case .web: return "Web"
        }
    }

    /// 该态是否需要挂载/保留 Web 页面（Web 与并排都要，避免切态销毁 WKWebView）。
    var showsWeb: Bool { self != .bot }

    /// 该态下原生 Bot 是否参与布局（Bot 与并排都要）。
    var showsBot: Bool { self != .web }
}

/// 并排态可用的窗口最小宽度（再窄两侧都挤不下，切换器折叠回 Bot｜Web 两态）。
let fachuanSplitMinimumWidth: CGFloat = 1360

/// 窗口宽度是否足够展开「并排」三态（用真实窗口宽度调用）。
func fachuanSplitAvailable(width: CGFloat) -> Bool {
    width.isFinite && width >= fachuanSplitMinimumWidth
}

// MARK: - 分隔条几何

/// 并排工作台分隔条纯几何：默认左侧 Web 占比 0.5，拖拽夹在 0.25...0.75。
enum FachuanSplitLayout {
    static let defaultRatio: CGFloat = 0.5
    static let ratioRange: ClosedRange<CGFloat> = 0.25...0.75
    /// 分隔条命中宽度（可视发丝线只有 1pt，命中区放大到 9pt 才好抓）。
    static let dividerHitWidth: CGFloat = 9
    static let dividerLineWidth: CGFloat = 1
    /// 无障碍 / 键盘步进一次调整的占比增量。
    static let ratioStep: CGFloat = 0.05

    /// 夹进 `ratioRange`；非有限值回落默认 0.5。
    static func clampedRatio(_ ratio: CGFloat) -> CGFloat {
        guard ratio.isFinite else { return defaultRatio }
        return min(max(ratio, ratioRange.lowerBound), ratioRange.upperBound)
    }

    /// 拖拽：起始占比 + 水平位移 / 总宽度，再夹进 `ratioRange`。
    static func draggedRatio(start: CGFloat, translation: CGFloat, totalWidth: CGFloat) -> CGFloat {
        guard totalWidth.isFinite, totalWidth > 0, translation.isFinite else { return clampedRatio(start) }
        return clampedRatio(start + translation / totalWidth)
    }

    /// 按占比算出左侧 Web 的像素宽度（总宽度非法时返回 0）。
    static func webWidth(totalWidth: CGFloat, ratio: CGFloat) -> CGFloat {
        guard totalWidth.isFinite, totalWidth > 0 else { return 0 }
        return totalWidth * clampedRatio(ratio)
    }
}

// MARK: - 窗口宽度回读

private struct FachuanWindowWidthReader: ViewModifier {
    @Binding var width: CGFloat

    func body(content: Content) -> some View {
        content.background(
            GeometryReader { proxy in
                Color.clear
                    .onAppear { width = proxy.size.width }
                    .onChange(of: proxy.size.width) { _, newWidth in width = newWidth }
            }
        )
    }
}

extension View {
    /// 把承载视图的实时宽度写回 `width`（主控据此调 `fachuanSplitAvailable(width:)` 折叠三态切换器）。
    func fachuanWindowWidth(_ width: Binding<CGFloat>) -> some View {
        modifier(FachuanWindowWidthReader(width: width))
    }
}

// MARK: - 并排工作台容器

/// 左 Web 右原生 Bot 的同屏并排容器。
///
/// - `splitRatio` 是左侧 Web 的宽度占比（默认 0.5；拖动分隔条夹在 `FachuanSplitLayout.ratioRange`）；
/// - 两侧内容由调用方注入（通常是 `webTab` 与 `botTab`），本容器不持有任何业务状态；
/// - 隐私护盾开启时整块退化为中性遮罩，不渲染任何一侧内容（锁屏 / 生物识别锁期间不露底）。
struct FachuanSplitWorkbench<Bot: View, Web: View>: View {
    private let bot: Bot
    private let web: Web
    @State private var splitRatio: CGFloat
    @State private var dragStartRatio: CGFloat?
    @State private var isDividerHovered = false
    @Environment(\.fachuanPrivacyShielded) private var environmentPrivacyShielded
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    init(
        splitRatio: CGFloat = FachuanSplitLayout.defaultRatio,
        @ViewBuilder bot: () -> Bot,
        @ViewBuilder web: () -> Web
    ) {
        self.bot = bot()
        self.web = web()
        _splitRatio = State(initialValue: FachuanSplitLayout.clampedRatio(splitRatio))
    }

    /// 与既有隐私锁同源：壳层注入的环境值，或运行时桥的全局锁态。
    private var isPrivacyShielded: Bool {
        environmentPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
    }

    var body: some View {
        Group {
            if isPrivacyShielded {
                privacyCover
            } else {
                workbench
            }
        }
        .onChange(of: isPrivacyShielded) { _, shielded in
            if shielded { dragStartRatio = nil }
        }
    }

    private var workbench: some View {
        GeometryReader { proxy in
            let webWidth = FachuanSplitLayout.webWidth(totalWidth: proxy.size.width, ratio: splitRatio)
            HStack(spacing: 0) {
                web
                    .frame(width: webWidth)
                    .clipped()
                splitDivider(totalWidth: proxy.size.width)
                bot
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .clipped()
            }
            .frame(width: proxy.size.width, height: proxy.size.height, alignment: .leading)
        }
        .background(FachuanColor.background)
    }

    private func splitDivider(totalWidth: CGFloat) -> some View {
        let isActive = dragStartRatio != nil || isDividerHovered
        return ZStack {
            Color.clear
            Rectangle()
                .fill(isActive ? FachuanColor.borderStrong : FachuanColor.border)
                .frame(width: FachuanSplitLayout.dividerLineWidth)
        }
        .frame(width: FachuanSplitLayout.dividerHitWidth)
        .frame(maxHeight: .infinity)
        .contentShape(Rectangle())
        .gesture(
            DragGesture(minimumDistance: 0, coordinateSpace: .global)
                .onChanged { value in
                    let start = dragStartRatio ?? splitRatio
                    if dragStartRatio == nil { dragStartRatio = start }
                    splitRatio = FachuanSplitLayout.draggedRatio(
                        start: start,
                        translation: value.translation.width,
                        totalWidth: totalWidth
                    )
                }
                .onEnded { _ in dragStartRatio = nil }
        )
        #if os(macOS)
        .onHover { isDividerHovered = $0 }
        #endif
        .animation(
            FachuanMotion.animation(.easeOut(duration: 0.12), reduceMotion: reduceMotion),
            value: isActive
        )
        .accessibilityElement()
        .accessibilityLabel("调整并排分栏宽度")
        .accessibilityValue("网页占比 \(Int((splitRatio * 100).rounded()))%")
        .accessibilityAdjustableAction { direction in
            switch direction {
            case .increment:
                splitRatio = FachuanSplitLayout.clampedRatio(splitRatio + FachuanSplitLayout.ratioStep)
            case .decrement:
                splitRatio = FachuanSplitLayout.clampedRatio(splitRatio - FachuanSplitLayout.ratioStep)
            @unknown default:
                break
            }
        }
        .accessibilityIdentifier("splitWorkbench.divider")
    }

    /// 隐私护盾下的中性遮罩：不暴露两侧任何业务内容。
    private var privacyCover: some View {
        ZStack {
            FachuanColor.background
            Image(systemName: "eye.slash")
                .font(FachuanType.title)
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityHidden(true)
        }
        .ignoresSafeArea()
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("隐私保护中，内容已隐藏")
        .accessibilityIdentifier("splitWorkbench.privacyCover")
    }
}

// MARK: - 零重建三态宿主（Bot / 并排 / Web 共用稳定视图树身份，绝不销毁 WKWebView）

struct FachuanWorkbenchHost<Bot: View, Web: View>: View {
    let mode: FachuanSplitTab
    let webMounted: Bool
    let isInteractive: Bool
    private let bot: Bot
    private let web: Web
    @State private var splitRatio: CGFloat = FachuanSplitLayout.defaultRatio
    @State private var dragStartRatio: CGFloat?
    @State private var isDividerHovered = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    init(
        mode: FachuanSplitTab,
        webMounted: Bool,
        isInteractive: Bool,
        @ViewBuilder bot: () -> Bot,
        @ViewBuilder web: () -> Web
    ) {
        self.mode = mode
        self.webMounted = webMounted
        self.isInteractive = isInteractive
        self.bot = bot()
        self.web = web()
    }

    var body: some View {
        GeometryReader { proxy in
            let totalWidth = max(1, proxy.size.width)
            let totalHeight = max(1, proxy.size.height)
            let splitWebW = FachuanSplitLayout.webWidth(totalWidth: totalWidth, ratio: splitRatio)
            let dividerW = FachuanSplitLayout.dividerHitWidth
            let splitBotW = max(1, totalWidth - splitWebW - dividerW)
            let botW = mode == .split ? splitBotW : totalWidth
            let botOffsetX = mode == .split ? splitWebW + dividerW : 0
            let webW = mode == .split ? splitWebW : totalWidth
            let botActive = isInteractive && mode.showsBot
            let webActive = isInteractive && mode.showsWeb

            ZStack(alignment: .topLeading) {
                bot
                    .frame(width: botW, height: totalHeight)
                    .clipped()
                    .offset(x: botOffsetX)
                    .opacity(1)
                    .allowsHitTesting(botActive)
                    .accessibilityHidden(!botActive)
                    .disabled(!botActive)

                if webMounted || mode.showsWeb {
                    web
                        .frame(width: webW, height: totalHeight)
                        .clipped()
                        .opacity(mode == .bot ? 0 : 1)
                        .allowsHitTesting(webActive)
                        .accessibilityHidden(!webActive)
                        .disabled(!webActive)
                        .transition(.opacity)
                }

                if mode == .split {
                    splitDivider(totalWidth: totalWidth)
                        .frame(height: totalHeight)
                        .offset(x: splitWebW)
                }
            }
            .frame(width: totalWidth, height: totalHeight, alignment: .topLeading)
        }
    }

    private func splitDivider(totalWidth: CGFloat) -> some View {
        let isActive = dragStartRatio != nil || isDividerHovered
        return ZStack {
            Color.clear
            Rectangle()
                .fill(isActive ? FachuanColor.borderStrong : FachuanColor.border)
                .frame(width: FachuanSplitLayout.dividerLineWidth)
        }
        .frame(width: FachuanSplitLayout.dividerHitWidth)
        .contentShape(Rectangle())
        .gesture(
            DragGesture(minimumDistance: 0, coordinateSpace: .global)
                .onChanged { value in
                    let start = dragStartRatio ?? splitRatio
                    if dragStartRatio == nil { dragStartRatio = start }
                    splitRatio = FachuanSplitLayout.draggedRatio(
                        start: start, translation: value.translation.width, totalWidth: totalWidth
                    )
                }
                .onEnded { _ in dragStartRatio = nil }
        )
        #if os(macOS)
        .onHover { isDividerHovered = $0 }
        #endif
        .animation(
            FachuanMotion.animation(.easeOut(duration: 0.12), reduceMotion: reduceMotion),
            value: isActive
        )
        .accessibilityElement()
        .accessibilityLabel("调整并排分栏宽度")
        .accessibilityValue("网页占比 \(Int((splitRatio * 100).rounded()))%")
        .accessibilityAdjustableAction { direction in
            switch direction {
            case .increment:
                splitRatio = FachuanSplitLayout.clampedRatio(splitRatio + FachuanSplitLayout.ratioStep)
            case .decrement:
                splitRatio = FachuanSplitLayout.clampedRatio(splitRatio - FachuanSplitLayout.ratioStep)
            @unknown default:
                break
            }
        }
        .accessibilityIdentifier("splitWorkbench.divider")
    }
}

// MARK: - 便捷构造

extension View {
    /// 以当前视图为右侧原生 Bot 面板，左侧放 `web` 内容，组成可拖拽分隔条的并排工作台。
    func fachuanSplitWorkbench<Web: View>(@ViewBuilder web: () -> Web) -> some View {
        FachuanSplitWorkbench(bot: { self }, web: web)
    }
}

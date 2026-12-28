import Foundation
import SwiftUI
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// macOS R4 真机深测 UI 残留修复守护：
/// - R4-001 轮次大纲 popover 4 行全部可见（视口公式计入 LazyVStack 的 top gap + bottom pad，行高真实收敛）；
/// - R4-002 160% 侧栏理想宽 304→348，且 `SidebarColumnWidthSync` 让既有 NSSplitView 真正跟随字号；
/// - R4-004 160% 侧栏 footer 不裁切不重叠（头像随字号缩放、副标在大倍率隐藏、高度由纯函数兜底）。
final class MacR4FixesTests: XCTestCase {
    private static let appleRoot: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent() // FachuanKitTests
        .deletingLastPathComponent() // Tests
        .deletingLastPathComponent() // FachuanKit
        .deletingLastPathComponent() // apple

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: Self.appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    private func uiSource(_ file: String) throws -> String {
        try source("FachuanKit/Sources/FachuanKitUI/\(file)")
    }

    // MARK: - R4-001 轮次大纲：4 行/12 行高度与源码自洽

    func testOutlineFourRowsFitWithoutScrollAndTwelveRowsCapAt360() {
        let metrics = TurnOutlinePanelMetrics.self
        // 行高足够装下两行 12pt 预览（30pt 文本 + 12pt 上下内边距 = 42pt）与 20pt 轮号 badge。
        XCTAssertGreaterThanOrEqual(metrics.rowBaseHeight, 48, "100% 下两行预览 + 上下 padding 需 ≥48")
        let four = metrics.viewportHeight(turnCount: 4)
        let fourExpected = 4 * metrics.rowHeight() + 4 * metrics.rowSpacing() + metrics.panelPadding()
        XCTAssertEqual(four, fourExpected, accuracy: 0.001, "4 行视口必须覆盖 4 行内容 + 顶部 gap + 底部 pad")
        XCTAssertLessThan(four, metrics.scrollMaxHeight, "4 行不触发内部滚动")
        XCTAssertEqual(metrics.panelHeight(turnCount: 4),
                       metrics.headerTotalHeight() + four, accuracy: 0.001)
        // 160%：两行 19pt 预览（46pt）+ 放大后的上下 padding 仍在 rowHeight 内。
        let row160 = metrics.rowHeight(textScale: 1.6)
        let verticalPad160 = FachuanGeometryScale.scaled(6, textScale: 1.6)
        XCTAssertGreaterThanOrEqual(row160, 46 + verticalPad160 * 2, "160% 两行预览不溢出固定行高")
        XCTAssertGreaterThanOrEqual(metrics.viewportHeight(turnCount: 4, textScale: 1.6),
                                    metrics.scrollContentHeight(turnCount: 4, textScale: 1.6))
        // 12 行封顶 360 视口；13 行不再增长。
        XCTAssertEqual(metrics.viewportHeight(turnCount: 12), metrics.scrollMaxHeight)
        XCTAssertEqual(metrics.panelHeight(turnCount: 13), metrics.panelHeight(turnCount: 12), accuracy: 0.001)
    }

    func testOutlineViewLazyVStackPaddingIsIncludedInViewportFormula() throws {
        let src = try uiSource("TurnOutlineView.swift")
        let metrics = try uiSource("TurnOutlinePanelMetrics.swift")
        XCTAssertTrue(metrics.contains("CGFloat(count) * row + CGFloat(count - 1) * gap + gap + pad"),
                      "scrollContentHeight 必须含 LazyVStack 的 top gap 与 bottom pad")
        XCTAssertTrue(metrics.contains("min(scrollContentHeight(turnCount: turnCount, textScale: textScale), scrollMaxHeight)"))
        XCTAssertTrue(src.contains(".padding(.top, gap)"))
        XCTAssertTrue(src.contains(".padding(.bottom, pad)"))
        XCTAssertTrue(src.contains("panelHeader(pad: pad, height: headerH)"), "头部仍含 0.5pt 分隔线（headerTotalHeight 计入）")
        // 保留公开 API 与现有视觉/行为。
        XCTAssertTrue(metrics.contains("public static func viewportHeight(turnCount: Int, textScale: CGFloat = 1)"))
        XCTAssertTrue(metrics.contains("public static func panelHeight(turnCount: Int, textScale: CGFloat = 1)"))
        XCTAssertTrue(metrics.contains("public static func rowHeight(textScale: CGFloat = 1)"))
        XCTAssertTrue(metrics.contains("public static func rowSpacing(textScale: CGFloat = 1)"))
        XCTAssertTrue(src.contains("static let scrollAfter = 12"))
        XCTAssertTrue(src.contains("accessibilityAddTraits(isActive ? [.isSelected] : [])"))
        XCTAssertTrue(src.contains("Capsule()") && src.contains("frame(width: 3)"))
    }

    // MARK: - R4-002 160% 侧栏宽

    func testSidebarIdealWidthScalesTo348AndDecisionUsesIt() {
        let policy = ChatLayoutPolicy.default
        XCTAssertEqual(policy.scaledSidebarIdealWidth(textScale: 1.6), 348, accuracy: 0.001)
        let decision = ChatLayout.decide(width: 1800, sidebarPreferred: true,
                                         sidebarPreferredWidth: 312, textScale: 1.6)
        XCTAssertEqual(decision.sidebarWidth, 348, accuracy: 0.001, "持久化 312 在 160% 下被抬到 348")
        XCTAssertGreaterThanOrEqual(decision.sidebarMaximumWidth, decision.sidebarWidth)
        let normal = ChatLayout.decide(width: 1800, sidebarPreferred: true,
                                       sidebarPreferredWidth: 312, textScale: 1.0)
        XCTAssertEqual(normal.sidebarWidth, 312, accuracy: 0.001, "100% 保留用户偏好 312")
    }

    func testBotChatViewWiresTextScaleAndSyncsExistingSplitColumn() throws {
        let chat = try uiSource("BotChatView.swift")
        let observer = try uiSource("BotChatView+SidebarColumnSync.swift")
        let sync = try uiSource("SidebarColumnWidthSync.swift")
        XCTAssertTrue(chat.contains("textScale: textScale)"), "decide 传入界面字号倍率")
        XCTAssertTrue(chat.contains("min(layoutDecision.sidebarWidth, layoutDecision.sidebarMaximumWidth)"),
                      "sidebarColumnIdealWidth 取 layoutDecision.sidebarWidth")
        XCTAssertTrue(chat.contains(".background(sidebarColumnWidthObserver)"))
        XCTAssertTrue(observer.contains("SidebarColumnWidthSync("), "字号变化时把既有 NSSplitView divider 对齐到新 ideal")
        XCTAssertTrue(observer.contains("textScale: textScale,\n                idealWidth: sidebarColumnIdealWidth"),
                      "sync 同时观察 textScale 与 idealWidth")
        XCTAssertTrue(sync.contains("split.setPosition(desired, ofDividerAt: index)"),
                      "AppKit 只在列创建时读 ideal；需显式 setPosition 才生效")
    }

    #if os(macOS)
    @MainActor
    func testSidebarColumnWidthSyncUpdatesRealSplitViewOnScaleChange() {
        _ = NSApplication.shared
        let window = NSWindow(contentRect: NSRect(x: -20_000, y: -20_000, width: 1200, height: 800),
                              styleMask: [.titled, .resizable], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        defer { window.close() }
        let hosting = NSHostingController(rootView: AnyView(SidebarSyncHarness(textScale: 1.0, ideal: 304)))
        window.contentViewController = hosting
        window.setContentSize(NSSize(width: 1200, height: 800))
        window.orderBack(nil)

        func contentWidth() -> CGFloat {
            guard let split = Self.firstSplitView(in: hosting.view) else { return -1 }
            if let controller = split.delegate as? NSSplitViewController,
               let item = controller.splitViewItems.first {
                return item.viewController.view.frame.width
            }
            return split.arrangedSubviews.first?.frame.width ?? -1
        }
        func pump(until condition: () -> Bool, timeout: TimeInterval = 3) {
            let deadline = Date().addingTimeInterval(timeout)
            while Date() < deadline {
                hosting.view.layoutSubtreeIfNeeded()
                RunLoop.main.run(until: Date().addingTimeInterval(0.02))
                if condition() { return }
            }
        }
        pump { contentWidth() > 0 }
        XCTAssertEqual(contentWidth(), 304, accuracy: 1.5, "100% 初始侧栏内容宽 304")

        hosting.rootView = AnyView(SidebarSyncHarness(textScale: 1.6, ideal: 348))
        pump { abs(contentWidth() - 348) < 1.5 }
        XCTAssertEqual(contentWidth(), 348, accuracy: 1.5, "160% 字号变化后既有分栏列宽被同步到 348")
    }

    @MainActor
    private static func firstSplitView(in view: NSView) -> NSSplitView? {
        if let split = view as? NSSplitView { return split }
        for subview in view.subviews {
            if let found = firstSplitView(in: subview) { return found }
        }
        return nil
    }
    #endif

    // MARK: - R4-004 侧栏 footer 160% 不裁切

    func testSidebarFooterHeightAlwaysFitsScaledAvatarAndText() {
        let metrics = SessionSidebarFooterMetrics.self
        // 100%：保持 34pt 不变（既有视觉）。
        XCTAssertEqual(metrics.footerHeight(textScale: 1.0), 34, accuracy: 0.001)
        XCTAssertTrue(metrics.showsSubtitle(textScale: 1.0))
        XCTAssertEqual(metrics.avatarSize(textScale: 1.0), 24, accuracy: 0.001)
        // 160%：隐藏副标（只留姓名一行），头像随几何曲线放大到 30pt，高度能装下内容。
        XCTAssertFalse(metrics.showsSubtitle(textScale: 1.6), "160% 两行 19pt+16pt 会挤在 42.5pt 内贴边裁切→改单行")
        XCTAssertGreaterThan(metrics.avatarSize(textScale: 1.6), 24, "头像随字号放大")
        for scale in [CGFloat(0.9), 1.0, 1.2, 1.35, 1.4, 1.6, 1.65] {
            let height = metrics.footerHeight(textScale: scale)
            let content = max(metrics.avatarSize(textScale: scale), metrics.accountTextHeight(textScale: scale))
            XCTAssertGreaterThanOrEqual(height, content + metrics.verticalPadding(textScale: scale) * 2 - 0.001,
                                        "footer 高度 \(scale) 必须装下缩放后的头像/文字 + 上下内边距")
            XCTAssertGreaterThanOrEqual(height, FachuanGeometryScale.scaled(34, textScale: scale) - 0.001)
        }
        // 160% 单行姓名（19pt×1.25=23.75）与 30pt 头像 + 上下 3.75pt padding（37.5）都装在 42.5 内。
        let footer160 = metrics.footerHeight(textScale: 1.6)
        XCTAssertEqual(footer160, FachuanGeometryScale.scaled(34, textScale: 1.6), accuracy: 0.001)
        XCTAssertGreaterThanOrEqual(footer160, metrics.avatarSize(textScale: 1.6) + metrics.verticalPadding(textScale: 1.6) * 2)
        XCTAssertGreaterThanOrEqual(footer160, metrics.accountTextHeight(textScale: 1.6) + metrics.verticalPadding(textScale: 1.6) * 2)
    }

    func testSidebarFooterSourceUsesMinHeightScaledAvatarAndConditionalSubtitle() throws {
        let footer = try uiSource("SessionSidebarFooter.swift")
        XCTAssertFalse(footer.contains("frame(height: footerControlHeight)"),
                       "不再用固定 height 裁切两行文字")
        XCTAssertTrue(footer.contains(".frame(minHeight: footerControlHeight)"),
                      "改 minHeight，内容更高时撑开")
        XCTAssertTrue(footer.contains("FachuanAvatar(name: userName, size: accountAvatarSize)"),
                      "footer 头像尺寸随 textScale 缩放")
        XCTAssertTrue(footer.contains("SessionSidebarFooterMetrics.showsSubtitle(textScale: textScale)"),
                      "160% 副标「个人」隐藏")
        XCTAssertTrue(footer.contains("SessionSidebarFooterMetrics.footerHeight(textScale: textScale)"))
        XCTAssertTrue(footer.contains(".padding(.vertical, accountVerticalPadding)"))
        // 设置按钮仍与 footer 高度对齐。
        XCTAssertTrue(footer.contains(".frame(width: footerControlHeight, height: footerControlHeight)"))
    }
}

#if os(macOS)
/// 与 `BotChatView` 侧栏列同构的最小 harness：只验证 `SidebarColumnWidthSync` 对真实 NSSplitView 的效果。
private struct SidebarSyncHarness: View {
    let textScale: CGFloat
    let ideal: CGFloat
    @State private var visibility: NavigationSplitViewVisibility = .all

    var body: some View {
        NavigationSplitView(columnVisibility: $visibility) {
            Color.clear
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .navigationSplitViewColumnWidth(min: 272, ideal: ideal, max: 420)
                .background(SidebarColumnWidthSync(textScale: textScale, idealWidth: ideal,
                                                   minimumWidth: 272, maximumWidth: 420))
        } detail: {
            Color.clear
        }
    }
}
#endif

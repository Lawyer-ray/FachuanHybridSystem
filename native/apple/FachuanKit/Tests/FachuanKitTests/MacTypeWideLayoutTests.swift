import Foundation
import SwiftUI
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// Mac 排版 / 宽屏布局 / 放大字号打磨（R4 owner 反馈）：
/// - 分角色字号缩放曲线：正文线性可读，标题类阻尼（1.6 不再硬放大到 42/34/29）；
/// - 几何随字号小步放大（行高/内边距 100%→160% 最多 ×1.25）；
/// - 宽屏正文列响应式放宽（常规 780 不变，超宽 ≥1440 放宽到 1060 < Web 1152）与侧栏 textScale 联动；
/// - overlay 对齐正文列（overlayInset）；
/// - TurnStats 归位到 Composer footer 右侧（不再挂滚动区左下角）；
/// - 轮次大纲 popover 按内容收缩（无 +82 空白、4 行紧贴、>12 行封顶 360）；
/// - 首页空态 Gemini 风（无 serif、无圆徽章/日期眉标、竖排快捷建议）；
/// - SessionFindSheet 紧凑重设计（精确高度、命中高亮分段、单行信息条、⌘G/⇧⌘G 保留）；
/// - 设置页 menu Picker 固定宽 frame 必带 alignment: .trailing。
final class MacTypeWideLayoutTests: XCTestCase {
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

    // MARK: - 1. 分角色字号阻尼曲线

    func testDampedHeadlineCurveKeepsBodyLinearAndDampsLargeTitles() {
        // 1.0 精确等于 baseSize（全部 8 档）。
        let styles: [FachuanTypeStyle] = [.micro, .meta, .small, .body, .lead, .title, .display, .hero]
        for style in styles {
            XCTAssertEqual(FachuanType.scaledSize(style, textScale: 1.0), style.baseSize)
        }
        // 正文/说明类线性到 1.6（可读性优先）。
        XCTAssertEqual(FachuanType.scaledSize(.body, textScale: 1.6), 21) // 20.8 → 21
        XCTAssertEqual(FachuanType.scaledSize(.lead, textScale: 1.6), 22) // 22.4 → 22
        XCTAssertEqual(FachuanType.scaledSize(.small, textScale: 1.6), 19) // 19.2 → 19
        // 大标题类阻尼：1.6 时 < 线性。
        let hero = FachuanType.scaledSize(.hero, textScale: 1.6)
        let display = FachuanType.scaledSize(.display, textScale: 1.6)
        let title = FachuanType.scaledSize(.title, textScale: 1.6)
        XCTAssertEqual(hero, 33, "hero 26 → 33（线性 42）")
        XCTAssertEqual(display, 26, "display 21 → 26（线性 34）")
        XCTAssertEqual(title, 23, "title 18 → 23（线性 29）")
        XCTAssertLessThan(hero, CGFloat(26 * 1.6).rounded())
        XCTAssertLessThan(display, CGFloat(21 * 1.6).rounded())
        XCTAssertLessThan(title, CGFloat(18 * 1.6).rounded())
        // 层级仍单调：h1(23) >= h2(22) >= body(21)。
        XCTAssertGreaterThanOrEqual(FachuanType.scaledSize(baseSize: 18, textScale: 1.6), FachuanType.scaledSize(baseSize: 14, textScale: 1.6))
        XCTAssertGreaterThanOrEqual(FachuanType.scaledSize(baseSize: 14, textScale: 1.6), FachuanType.scaledSize(.body, textScale: 1.6))
        // baseSize 入口（Markdown builder 18 标题）同样阻尼。
        XCTAssertEqual(FachuanType.scaledSize(baseSize: 18, textScale: 1.6), 23)
        XCTAssertEqual(FachuanType.scaledSize(baseSize: 26, textScale: 1.6), 33)
        // 非有限输入回退 1.0。
        XCTAssertEqual(FachuanType.scaledSize(.hero, textScale: .nan), 26)
        XCTAssertEqual(FachuanType.scaledSize(.hero, textScale: .infinity), 26)
    }

    func testGeometryScaleGrowsSmallAndIsCapped() {
        XCTAssertEqual(FachuanGeometryScale.resolved(1.0), 1.0)
        XCTAssertEqual(FachuanGeometryScale.resolved(0.9), 1.0, "缩小不压行高")
        XCTAssertEqual(FachuanGeometryScale.scaled(30, textScale: 1.0), 30)
        let atSixteen = FachuanGeometryScale.resolved(1.6)
        XCTAssertLessThanOrEqual(atSixteen, FachuanGeometryScale.maximum, "160% 行高最多 ×1.25")
        XCTAssertGreaterThan(atSixteen, 1.0)
        XCTAssertGreaterThan(
            FachuanGeometryScale.scaled(30, textScale: 1.6),
            FachuanGeometryScale.scaled(30, textScale: 1.0)
        )
        XCTAssertEqual(FachuanGeometryScale.resolved(.nan), 1.0)
        XCTAssertEqual(FachuanGeometryScale.resolved(.infinity), 1.0)
    }

    // MARK: - 2. 宽屏响应式阅读宽度 + 侧栏放大

    func testChatLayoutReadingWidthStays780AtNormalWidths() {
        // 常规/中屏宽度不变（既有断言保持 780/753）。
        XCTAssertEqual(ChatLayout.decide(width: 1340, sidebarPreferred: true).readingWidth, 780)
        XCTAssertEqual(ChatLayout.decide(width: 785, sidebarPreferred: true).readingWidth, 753)
        XCTAssertEqual(ChatLayout.decide(width: 1400, sidebarPreferred: true).readingWidth, 780)
    }

    func testChatLayoutWidensReadingColumnOnUltraWideWindows() {
        let policy = ChatLayoutPolicy.default
        XCTAssertEqual(policy.maxReadingWidth, 780)
        XCTAssertGreaterThan(policy.maxWideReadingWidth, 780)
        XCTAssertLessThanOrEqual(policy.maxWideReadingWidth, 1152, "不超过 Web max-w-6xl 1152 的可读上限")

        let ultraWide = ChatLayout.decide(width: 2000, sidebarPreferred: true)
        XCTAssertEqual(ultraWide.readingWidth, policy.maxWideReadingWidth, "2000pt 窗口正文列放宽到宽屏上限")
        XCTAssertGreaterThan(ultraWide.readingWidth, 780)
        XCTAssertLessThan(ultraWide.readingWidth, ultraWide.chatWidth)

        // 1440 阈值以上开始放宽：1560 已放宽；1400（未达阈值）仍在 780。
        let wideStart = ChatLayout.decide(width: 1560, sidebarPreferred: true)
        XCTAssertGreaterThan(wideStart.readingWidth, 780)
        XCTAssertEqual(ChatLayout.decide(width: 1400, sidebarPreferred: true).readingWidth, 780)

        // 三栏停靠（2000 宽 + inspector）：仍按可用宽（窗口 2000）放宽且不超过 chatWidth-32。
        let withInspector = ChatLayout.decide(width: 2000, sidebarPreferred: true, inspectorOpen: true)
        XCTAssertTrue(withInspector.canShowInspector)
        XCTAssertGreaterThan(withInspector.readingWidth, 780)
        XCTAssertLessThanOrEqual(withInspector.readingWidth, withInspector.chatWidth - 32 + 0.001)
    }

    func testChatLayoutSidebarScalesWithTextScale() {
        let policy = ChatLayoutPolicy.default
        XCTAssertEqual(policy.scaledSidebarIdealWidth(textScale: 1.0), policy.sidebarIdealWidth)
        let atSixteen = policy.scaledSidebarIdealWidth(textScale: 1.6)
        XCTAssertGreaterThan(atSixteen, 304)
        XCTAssertGreaterThanOrEqual(atSixteen, 340)
        XCTAssertLessThanOrEqual(atSixteen, policy.scaledSidebarMaximumWidth(textScale: 1.6))

        let normal = ChatLayout.decide(width: 1400, sidebarPreferred: true, textScale: 1.0)
        let large = ChatLayout.decide(width: 1400, sidebarPreferred: true, textScale: 1.6)
        XCTAssertGreaterThan(large.sidebarWidth, normal.sidebarWidth)
        XCTAssertGreaterThan(large.sidebarMaximumWidth, normal.sidebarMaximumWidth)
        // 窄窗仍夹紧，不把聊天压到 520 以下。
        let narrowLarge = ChatLayout.decide(width: 900, sidebarPreferred: true, textScale: 1.6)
        XCTAssertGreaterThanOrEqual(narrowLarge.chatWidth, policy.chatMinimumWidth)
        XCTAssertLessThanOrEqual(narrowLarge.sidebarWidth, narrowLarge.sidebarMaximumWidth)
    }

    func testOverlayInsetAlignsToReadingColumn() {
        // 宽屏 2000、正文 1060 → 左右留白 470。
        XCTAssertEqual(ChatLayout.overlayInset(containerWidth: 2000, readingWidth: 1060), 470, accuracy: 0.001)
        // 窄屏 780、正文 780 → 退回最小水平 padding 16。
        XCTAssertEqual(ChatLayout.overlayInset(containerWidth: 780, readingWidth: 780), 16, accuracy: 0.001)
        // 非有限输入安全回落。
        XCTAssertEqual(ChatLayout.overlayInset(containerWidth: .nan, readingWidth: 780), 16)
        XCTAssertEqual(ChatLayout.overlayInset(containerWidth: 1200, readingWidth: .infinity), 16)
    }

    func testHeroContentWidthFollowsResponsiveReadingWidth() {
        XCTAssertEqual(ChatLayout.heroContentWidth(readingWidth: 780), 760)
        XCTAssertEqual(ChatLayout.heroContentWidth(readingWidth: 900), 860)
        XCTAssertEqual(ChatLayout.heroContentWidth(readingWidth: 1060), 860, "宽屏 hero 上限 860")
        XCTAssertLessThanOrEqual(ChatLayout.heroContentWidth(readingWidth: 1060), 1060)
    }

    // MARK: - 3. TurnStats 归位 + Composer footer 合并

    @MainActor
    func testTurnStatsFooterMovedOutOfScrollBottomLeadingIntoComposerFooter() throws {
        let stream = try uiSource("BotChatView+MessageStream.swift")
        XCTAssertFalse(stream.contains(".overlay(alignment: .bottomLeading)"), "滚动区左下角不再挂孤立统计胶囊")
        XCTAssertFalse(stream.contains("TurnStatsFooterView("), "TurnStatsFooterView 由 Composer footer 承接")
        XCTAssertTrue(stream.contains("overlayTrailingInset"), "overlay 对齐正文列右缘")
        XCTAssertTrue(stream.contains("TurnOutlineOverlayHost("))

        let controls = try uiSource("ComposerToolbarControls.swift")
        XCTAssertTrue(controls.contains("TurnStatsFooterView("), "统计移入 ComposerDisclaimerFooter 右侧")
        XCTAssertTrue(controls.contains("Spacer(minLength: 0)"), "notice 左、统计右（靠右对齐）")
        // footer 中 TurnStatsFooterView 在 Spacer 之后（右侧统计组）。
        if let spacerRange = controls.range(of: "Spacer(minLength: 0)"),
           let statsRange = controls.range(of: "TurnStatsFooterView(") {
            XCTAssertLessThan(spacerRange.lowerBound, statsRange.lowerBound)
        }
        XCTAssertTrue(controls.contains("turnStatsBubbleID"), "footer 用稳定气泡 id 作 key，不把 messages 放进 Equatable")

        // 视图装配测试：statsForDisplay 直接用 bubbleID 也能查到流式/完成账。
        let ledger = TurnStatsLedger()
        let turnID = UUID()
        let start = Date(timeIntervalSince1970: 1_000)
        ledger.register(turnID: turnID, userID: "u1", bubbleIDs: ["b1"], draftKey: nil)
        ledger.recordDelta(turnID: turnID, chunks: ["你好"], at: start)
        XCTAssertNotNil(TurnStatsFooterView.statsForDisplay(
            isStreaming: true, messages: [], draftKey: nil, ledger: ledger, bubbleID: "b1"
        ))
        ledger.recordDone(turnID: turnID, at: start.addingTimeInterval(2))
        XCTAssertNotNil(TurnStatsFooterView.statsForDisplay(
            isStreaming: false, messages: [], draftKey: nil, ledger: ledger, bubbleID: "b1"
        ))
        XCTAssertNil(TurnStatsFooterView.statsForDisplay(
            isStreaming: false, messages: [], draftKey: nil, ledger: ledger, bubbleID: "missing"
        ))
    }

    func testComposerWidthFollowsEffectiveReadingWidthNotHardcoded780() throws {
        let composer = try uiSource("ComposerView.swift")
        XCTAssertFalse(composer.contains(".frame(maxWidth: 780)"), "Composer 不再写死 780")
        XCTAssertTrue(composer.contains(".frame(maxWidth: maxContentWidth)"))
        let chat = try uiSource("BotChatView.swift")
        XCTAssertTrue(chat.contains("var effectiveReadingWidth: CGFloat"))
        XCTAssertTrue(chat.contains("layoutDecision.readingWidth"))
        XCTAssertTrue(chat.contains("textScale: textScale"), "decide 传入界面字号倍率")
        XCTAssertFalse(chat.contains("frame(maxWidth: layoutPolicy.maxReadingWidth)"), "横幅/审批条统一有效阅读宽")
        let composerHost = try uiSource("BotChatView+Composer.swift")
        XCTAssertFalse(composerHost.contains("layoutPolicy.maxReadingWidth"))
        XCTAssertTrue(composerHost.contains("maxContentWidth: effectiveReadingWidth"))
        let export = try uiSource("BotChatView+ExportAndAttachments.swift")
        XCTAssertFalse(export.contains("layoutPolicy.maxReadingWidth"))
    }

    // MARK: - 4. 轮次大纲 popover 按内容收缩 + 重设计

    func testOutlinePanelMetricsShrinksToContentWithoutBlankTail() {
        let metrics = TurnOutlinePanelMetrics.self
        // R4-001：视口高度必须把 LazyVStack 的 `.padding(.top, gap)` 与 `.padding(.bottom, pad)` 计入，
        // 否则 4 行内容 > 视口、第 4 行被挤出且出现内部滚动条。
        let pad = metrics.panelPadding()
        let gap = metrics.rowSpacing()
        let row = metrics.rowHeight()
        let fourContent = 4 * row + 4 * gap + pad
        XCTAssertEqual(metrics.scrollContentHeight(turnCount: 4), fourContent, accuracy: 0.001)
        XCTAssertEqual(metrics.viewportHeight(turnCount: 4), fourContent, accuracy: 0.001)
        XCTAssertGreaterThanOrEqual(metrics.viewportHeight(turnCount: 4), fourContent, "4 行内容必须全部落在视口内")
        // popover 总高 = 头部（含 0.5pt 分隔线）+ 视口，与 4 行实际内容差 ≤ 1pt。
        let expectedFour = metrics.headerTotalHeight() + fourContent
        let four = metrics.panelHeight(turnCount: 4)
        XCTAssertEqual(four, expectedFour, accuracy: 0.001)
        XCTAssertLessThanOrEqual(abs(four - (metrics.headerHeight + 0.5 + fourContent)), 1, "4 行总高紧贴内容")
        XCTAssertLessThan(four, 340, "4 行 popover 紧贴内容，无 +82 固定留白")
        // 12 行：恰好 360 视口封顶（含行距与底部 pad），总高不再爆炸。
        let twelve: CGFloat = metrics.panelHeight(turnCount: 12)
        let expectedTwelve: CGFloat = metrics.headerTotalHeight() + metrics.scrollMaxHeight
        XCTAssertEqual(metrics.viewportHeight(turnCount: 12), metrics.scrollMaxHeight)
        XCTAssertEqual(twelve, expectedTwelve, accuracy: 0.001)
        // 13 行：封顶不再增长（内部滚动）。
        XCTAssertEqual(metrics.panelHeight(turnCount: 13), twelve, accuracy: 0.001)
        XCTAssertLessThanOrEqual(metrics.viewportHeight(turnCount: 20), 360)
        // 0 行安全。
        XCTAssertEqual(metrics.viewportHeight(turnCount: 0), 0)
        // 字号联动：160% 下行高/间隙小步放大但受几何曲线封顶；视口公式同步放大仍 ≥ 4 行内容。
        XCTAssertGreaterThan(metrics.rowHeight(textScale: 1.6), metrics.rowHeight(textScale: 1.0))
        let maxRowHeight: CGFloat = CGFloat(metrics.rowBaseHeight) * CGFloat(FachuanGeometryScale.maximum) + 0.001
        XCTAssertLessThanOrEqual(metrics.rowHeight(textScale: 1.6), maxRowHeight)
        let fourAt160 = metrics.viewportHeight(turnCount: 4, textScale: 1.6)
        let fourContentAt160 = metrics.scrollContentHeight(turnCount: 4, textScale: 1.6)
        XCTAssertEqual(fourAt160, fourContentAt160, accuracy: 0.001)
        XCTAssertEqual(metrics.panelHeight(turnCount: 4, textScale: 1.6),
                       metrics.headerTotalHeight(textScale: 1.6) + fourAt160, accuracy: 0.001)
    }

    func testOutlineListSourceUsesAdaptiveHeightAndRedesignedRow() throws {
        let src = try uiSource("TurnOutlineView.swift")
        let metrics = try uiSource("TurnOutlinePanelMetrics.swift")
        XCTAssertFalse(src.contains("+ 82"), "不再有 +82 固定留白")
        XCTAssertFalse(src.contains("frame(height: min(panelHeight, 372)"), "不再用 372 固定大 frame")
        XCTAssertFalse(src.contains("+ CGFloat(turns.count > Self.scrollAfter ? 20 : 82)"), "旧 panelHeight 公式已删除")
        XCTAssertTrue(src.contains("TurnOutlinePanelMetrics.panelHeight(turnCount: turns.count, textScale: textScale)"))
        // R4-001 源码守卫：`viewportHeight` 含 LazyVStack 的 top gap + bottom pad，公式与视图自洽。
        XCTAssertTrue(metrics.contains("scrollContentHeight(turnCount: turnCount, textScale: textScale), scrollMaxHeight"))
        XCTAssertTrue(metrics.contains("CGFloat(count) * row + CGFloat(count - 1) * gap + gap + pad"))
        XCTAssertTrue(src.contains(".padding(.top, gap)"))
        XCTAssertTrue(src.contains(".padding(.bottom, pad)"))
        XCTAssertTrue(src.contains("FachuanColor.border.opacity(0.5)"), "头部下方 1px 分隔")
        XCTAssertTrue(src.contains("fachuanFont(.small, weight: isActive ? .semibold : nil)"), "预览升 small 且可两行")
        XCTAssertTrue(src.contains("lineLimit(2)"), "预览可读两行")
        XCTAssertTrue(src.contains("FachuanColor.accentPillBg"), "轮号 badge 语义色")
        XCTAssertTrue(src.contains("onHover"), "行 hover 态")
        XCTAssertTrue(src.contains("Capsule()") && src.contains("frame(width: 3)"), "active 左侧 3pt 强调条")
        // 保留行为：clock / tooltip / a11y / jump。
        XCTAssertTrue(src.contains("TurnOutline.clockText(for: turn.at)"))
        XCTAssertTrue(src.contains("第 \\(turn.turn) 轮"))
        XCTAssertTrue(src.contains("accessibilityAddTraits(isActive ? [.isSelected] : [])"))
    }

    // MARK: - 5. 新建会话页（轴线对齐的工作台卡片网格空态）

    @MainActor
    func testEmptyStateRemovesSerifMedallionAndEyebrowAndUsesGeminiGreeting() throws {
        let src = try uiSource("ChatEmptyStateView.swift")
        XCTAssertFalse(src.contains("design: .serif"), "首页标题去掉宋体")
        XCTAssertFalse(src.contains("brandMedallion"), "去掉旧圆徽章")
        XCTAssertFalse(src.contains("statusEyebrow"), "去掉旧日期眉标")
        XCTAssertFalse(src.contains("BotHomeAtmosphere"), "旧同心圆 Canvas 已移除")
        XCTAssertTrue(src.contains("GeminiGlowBackdrop"), "极淡双 radial 光晕背景")
        XCTAssertTrue(src.contains("workbenchBadge"), "精致品牌工作台微标")
        XCTAssertTrue(src.contains("quickPromptGrid("), "快捷启动卡改为与输入卡同宽的多列卡片网格")
        XCTAssertTrue(src.contains("EmptyQuickPromptCardView("))
        XCTAssertFalse(src.contains("suggestionColumnWidth"), "不再把快捷建议缩成 420 窄列导致与输入卡错位")
        XCTAssertFalse(src.contains("QuickPromptFlowLayout"), "旧横排胶囊流式布局已移除")
        XCTAssertTrue(src.contains("expandsToContainer: true"), "业务态势卡在首页同宽对齐")
        // 网格列数纯函数：宽屏通用 4 卡 → 2×2，本案 3 卡 → 3 列一行，窄屏自动折列。
        XCTAssertEqual(ChatEmptyStateLayout.gridColumnCount(itemCount: 4, contentWidth: 760, centered: true), 2)
        XCTAssertEqual(ChatEmptyStateLayout.gridColumnCount(itemCount: 3, contentWidth: 760, centered: true), 3)
        XCTAssertEqual(ChatEmptyStateLayout.gridColumnCount(itemCount: 4, contentWidth: 540, centered: false), 2)
        XCTAssertEqual(ChatEmptyStateLayout.gridColumnCount(itemCount: 4, contentWidth: 390, centered: false), 1)
        XCTAssertEqual(ChatEmptyStateLayout.gridColumnCount(itemCount: 1, contentWidth: 760, centered: true), 1)
        // 所有预设快捷卡都有非空动作副标题，提升新建会话页信息密度与可读性。
        XCTAssertTrue(BotChatView.homeQuickPrompts(for: nil).allSatisfy { !$0.subtitle.isEmpty })
        XCTAssertTrue(BotChatView.scopeQuickPrompts.allSatisfy { !$0.subtitle.isEmpty })
        // 问候文案纯函数。
        XCTAssertEqual(ChatEmptyStateView<EmptyView>.homeGreetingTitle(userName: nil), "想聊点什么？")
        XCTAssertEqual(ChatEmptyStateView<EmptyView>.homeGreetingTitle(userName: "  "), "想聊点什么？")
        XCTAssertEqual(ChatEmptyStateView<EmptyView>.homeGreetingTitle(userName: "示例名"), "示律师，想聊点什么？")
        // 保留公开 API（既有 MacUIRedesignTests 钉住的问候/眉标函数仍在）。
        XCTAssertNotNil(fachuanGreetingParts(userName: "示例名").highlight)
        let eyebrow = ChatEmptyStateView<EmptyView>.homeStatusEyebrow(enabledSkillsCount: 0)
        XCTAssertTrue(eyebrow.contains("法律工作台"))
    }

    func testSidebarGeometryScalesWithTextScale() throws {
        let nav = try uiSource("SessionSidebarNav.swift")
        XCTAssertFalse(nav.contains("frame(height: 30)"), "导航行高随字号（navRowHeight）")
        XCTAssertTrue(nav.contains("FachuanGeometryScale.scaled(34, textScale: textScale)"))
        let row = try uiSource("SessionSidebarRow.swift")
        XCTAssertTrue(row.contains("FachuanGeometryScale.scaled(7, textScale: textScale)"), "会话行垂直 padding 随倍率")
        XCTAssertFalse(row.contains("strokeBorder(FachuanColor.border.opacity(0.6)"), "当前行仅柔和填充，不再重描边")
        let footer = try uiSource("SessionSidebarFooter.swift")
        XCTAssertTrue(footer.contains("footerControlHeight"))
        XCTAssertFalse(footer.contains("frame(height: 32)"))
        let header = try uiSource("ChatHeaderBar.swift")
        XCTAssertTrue(header.contains("FachuanGeometryScale.scaled(46, textScale: textScale)"))
    }

    // MARK: - 6. SessionFindSheet 紧凑重设计

    func testSessionFindSheetLayoutHeightsShrinkToContent() {
        let empty: CGFloat = SessionFindLayout.sheetHeight(hitCount: 0)
        let pad: CGFloat = CGFloat(SessionFindLayout.panelPadding) * 2
        let spacing: CGFloat = CGFloat(SessionFindLayout.sectionSpacing) * 3
        let chrome: CGFloat = pad
            + CGFloat(SessionFindLayout.searchBarHeight)
            + CGFloat(SessionFindLayout.infoRowHeight)
            + CGFloat(SessionFindLayout.footerHeight)
            + spacing
        let expectedEmpty: CGFloat = chrome + CGFloat(SessionFindLayout.emptyStateHeight)
        XCTAssertEqual(empty, expectedEmpty, accuracy: 0.001)
        XCTAssertLessThanOrEqual(empty, 190, "未输入时整张 sheet 约 176，不再被系统撑成 480×300")
        let three: CGFloat = SessionFindLayout.sheetHeight(hitCount: 3)
        let expectedThree: CGFloat = chrome + SessionFindLayout.resultsHeight(hitCount: 3)
        XCTAssertEqual(three, expectedThree, accuracy: 0.001)
        XCTAssertLessThanOrEqual(three, 320, "3 条结果约 300 左右，无大块留白")
        let many: CGFloat = SessionFindLayout.sheetHeight(hitCount: 30)
        let expectedMany: CGFloat = chrome + CGFloat(SessionFindLayout.resultsMaxHeight)
        XCTAssertEqual(many, expectedMany, accuracy: 0.001)
        XCTAssertGreaterThan(SessionFindLayout.sheetHeight(hitCount: 1, textScale: 1.6), SessionFindLayout.sheetHeight(hitCount: 1, textScale: 1.0))
    }

    func testSessionFindHighlightSegmentsPreserveOriginalCase() {
        let segments = SessionFindLayout.highlightedSegments(snippet: "合同审查的Contract要点", keyword: "contract")
        XCTAssertEqual(segments.map(\.text).joined(), "合同审查的Contract要点")
        XCTAssertEqual(segments.filter(\.isMatch).map(\.text), ["Contract"], "保留原文大小写")
        XCTAssertEqual(segments.first?.isMatch, false)
        let multi = SessionFindLayout.highlightedSegments(snippet: "abcABCabc", keyword: "ABC")
        XCTAssertEqual(multi.filter(\.isMatch).count, 3, "大小写不敏感命中 3 处（abc/ABC/abc）")
        XCTAssertEqual(multi.map(\.text).joined(), "abcABCabc")
        XCTAssertEqual(SessionFindLayout.highlightedSegments(snippet: "无命中", keyword: "xyz").map(\.text), ["无命中"])
        XCTAssertTrue(SessionFindLayout.highlightedSegments(snippet: "", keyword: "x").isEmpty)
        XCTAssertEqual(SessionFindLayout.highlightedSegments(snippet: "abc", keyword: "").first?.isMatch, false)
    }

    func testSessionFindSnippetAndIndexBadge() {
        let body = "前言" + String(repeating: "甲", count: 40) + "合同审查" + String(repeating: "乙", count: 50) + "结尾"
        let snippet = SessionFindLayout.snippet(in: body, keyword: "合同审查")
        XCTAssertNotNil(snippet)
        XCTAssertTrue(snippet?.contains("合同审查") ?? false)
        XCTAssertLessThan(snippet?.count ?? 0, body.count)
        XCTAssertNil(SessionFindLayout.snippet(in: "没有关键字", keyword: "合同"))
        XCTAssertNil(SessionFindLayout.snippet(in: body, keyword: "   "))

        XCTAssertEqual(SessionFindLayout.indexBadgeText(index: 2, count: 8), "3 / 8")
        XCTAssertEqual(SessionFindLayout.indexBadgeText(index: 99, count: 3), "3 / 3")
        XCTAssertNil(SessionFindLayout.indexBadgeText(index: 0, count: 0))
        XCTAssertEqual(SessionFindLayout.noMatchText(), "无匹配")
        XCTAssertEqual(SessionFindLayout.hitCountText(3), "找到 3 处")
        XCTAssertEqual(SessionFindLayout.scopeText(loadedCount: 8), "已加载 8 条 · 仅当前会话")
    }

    func testSessionFindSheetSourceUsesRedesignedComponentsAndKeepsShortcuts() throws {
        let src = try uiSource("SessionFindSheet.swift")
        // 键盘行为不变（现有 MacR1RoutesErrorFindTests 守卫也仍成立）。
        XCTAssertTrue(src.contains(".keyboardShortcut(\"g\", modifiers: .command)"))
        XCTAssertTrue(src.contains(".keyboardShortcut(\"g\", modifiers: [.command, .shift])"))
        XCTAssertTrue(src.contains(".keyboardShortcut(.cancelAction)"))
        // 字号跟随主窗口。
        XCTAssertFalse(src.contains(".font(FachuanType."), "全部改用 .fachuanFont 跟随界面字号")
        XCTAssertTrue(src.contains(".fachuanFont(.body)"))
        // 精确高度 + 单行信息条 + 高亮 + 清除按钮 + 导航图标按钮。
        XCTAssertTrue(src.contains("SessionFindLayout.sheetHeight(hitCount: list.count, textScale: textScale)"))
        XCTAssertTrue(src.contains("SessionFindLayout.highlightedSegments("))
        XCTAssertTrue(src.contains("piece.backgroundColor = FachuanColor.statusYellowBg"))
        XCTAssertTrue(src.contains("xmark.circle.fill"), "输入有内容时显示清除按钮")
        XCTAssertTrue(src.contains("SessionFindLayout.navButtonSize"), "上下按钮 26×26 圆形")
        XCTAssertFalse(src.contains("Button(\"上一个\")"))
        XCTAssertFalse(src.contains("Button(\"下一个\")"))
        XCTAssertTrue(src.contains("SessionFindLayout.scopeText(loadedCount: messages.count)"))
        XCTAssertTrue(src.contains("private func infoRow("), "范围 + 命中合并成单行信息条")
        XCTAssertFalse(src.contains("private var scopeRow"))
        XCTAssertFalse(src.contains("private func resultsHeader"))
        XCTAssertTrue(src.contains("SessionFindResultRow("))
        XCTAssertTrue(src.contains("onHover"), "结果行 hover 态")
        XCTAssertTrue(src.contains("Capsule()") && src.contains("frame(width: 3)"), "选中行左侧 3pt 强调条")
        XCTAssertTrue(src.contains("lineLimit(2)"))
        XCTAssertTrue(src.contains("accessibilityAddTraits(isActive ? [.isSelected] : [])"))
        // 结果行内部及整行必须严格垂直居中，杜绝单行结果贴顶、下方大片灰空白。
        XCTAssertTrue(src.contains("HStack(alignment: .center, spacing: 8)"), "结果行内图标与文案垂直居中")
        XCTAssertTrue(src.contains("minHeight: SessionFindLayout.rowHeight, alignment: .leading)"), "结果行整体垂直居中左对齐")
        XCTAssertFalse(src.contains("alignment: .topLeading"), "不得使用 .topLeading 把单行搜索结果顶到行上方")
        // 清空搜索后 index 重置、回到紧凑空态（hits 派生为空）。
        XCTAssertTrue(src.contains(".onChange(of: query) { _, _ in index = 0 }"))
        // 去掉违和的 command 空态图标与笨重系统弹窗关闭钮，补齐键盘导航与显式浮层关闭回调。
        XCTAssertFalse(src.contains("\"command\""), "空态不再显示莫名其妙的 ⌘ 图标")
        XCTAssertFalse(src.contains(".controlSize(.small)"), "底栏不再放笨重系统灰底关闭钮")
        XCTAssertTrue(src.contains("public let onDismiss: (() -> Void)?"))
        XCTAssertTrue(src.contains(".onKeyPress(keys: [.upArrow, .downArrow, .escape])"))
        XCTAssertTrue(src.contains(".onSubmit {"))
        XCTAssertTrue(src.contains("ScrollViewReader { proxy in"))
        XCTAssertTrue(src.contains("SessionFindKeycap("))
        XCTAssertTrue(src.contains("SessionFindSuggestionChip("))
    }

    func testSessionFindUsesDismissibleOverlayOnMacOS() throws {
        let sheets = try uiSource("BotChatView+Sheets.swift")
        XCTAssertTrue(sheets.contains("#if os(iOS)\n            .sheet(isPresented: $showFind)"), "macOS 不再用点灰底关不掉的原生 .sheet")
        XCTAssertTrue(sheets.contains("else if showFind {\n                    macOSFindOverlay\n                }"))

        let composer = try uiSource("BotChatView+Composer.swift")
        XCTAssertTrue(composer.contains("var macOSFindOverlay: some View"))
        XCTAssertTrue(composer.contains("dismissFindOverlay()"))
        XCTAssertTrue(composer.contains(".onTapGesture {\n                    dismissFindOverlay()\n                }"), "点击灰色遮罩区域立即关闭查找")
        XCTAssertTrue(composer.contains(".onTapGesture {}"), "卡片内空白点击不穿透到遮罩误关")
    }

    // MARK: - 7. 设置页 Picker 对齐

    func testSettingsPickersUseTrailingAlignedFixedWidth() throws {
        assertPickersTrailingAligned("Apps/macOS/SettingsView+WorkspaceAndPrivacy.swift")
        assertPickersTrailingAligned("Apps/macOS/SettingsView+AccountAndGeneral.swift")
        let primitives = try source("Apps/macOS/SettingsViewPrimitives.swift")
        XCTAssertTrue(primitives.contains("trailingAlignment: Alignment = .trailing"))
        XCTAssertTrue(primitives.contains("trailingControlWidth: CGFloat = 168"))
        XCTAssertTrue(primitives.contains(".frame(minWidth: 0, alignment: SettingsLayout.trailingAlignment)"))
        XCTAssertTrue(primitives.contains("@ViewBuilder let trailing: () -> Trailing"))
    }

    /// 源码守卫：设置页所有带固定宽 frame 的 Picker 都必须显式 `alignment: SettingsLayout.trailingAlignment`
    /// （或 `.trailing`），避免 NSPopUpButton 在固定宽 frame 内居中绘制造成右缘缩进。
    private func assertPickersTrailingAligned(_ relativePath: String) {
        do {
            let src = try source(relativePath)
            let lines = src.components(separatedBy: "\n")
            for (index, line) in lines.enumerated() where line.contains("Picker(") {
                var cursor = index + 1
                var widthFrameLine: String?
                while cursor < lines.count {
                    let trimmed = lines[cursor].trimmingCharacters(in: .whitespaces)
                    if trimmed.hasPrefix("SettingsRow(") || trimmed.hasPrefix("Picker(") { break }
                    if trimmed.contains(".frame(width:") {
                        widthFrameLine = trimmed
                        break
                    }
                    cursor += 1
                }
                if let widthFrameLine {
                    let aligned = widthFrameLine.contains("alignment: SettingsLayout.trailingAlignment")
                        || widthFrameLine.contains("alignment: .trailing")
                    XCTAssertTrue(
                        aligned,
                        "\(relativePath):\(index + 1) 的 Picker 固定宽 frame 必须 trailing 对齐：\(widthFrameLine)"
                    )
                }
            }
        } catch {
            XCTFail("读取 \(relativePath) 失败：\(error)")
        }
    }
}

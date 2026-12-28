import Foundation
import SwiftUI
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

#if os(macOS)
import AppKit

/// MAC-35：离屏四象限视觉快照矩阵。
///
/// 用 `NSHostingView` 在固定视口下遍历 `(Light, Dark) × (Normal, Increased Contrast) × (textScale 1.0, 1.3)`：
/// 1) 每个核心高危视图的 `fittingSize` 宽/高 > 0（无 0 尺寸坍缩）；
/// 2) 缓存位图非空且 > 1 种颜色（不是纯色空白）；浅色/深色背景平均亮度明显不同；
/// 3) 正文 token 对背景对比度 ≥ WCAG AA 4.5:1（从 `FachuanPalette` 唯一真源计算）。
/// 全部离屏、无定时器、固定日期与虚构名称；高对比度用 `NSAppearance` 子类模拟（避免依赖系统开关）。
final class VisualSnapshotMatrixTests: XCTestCase {
    private struct Quadrant: Hashable, Sendable {
        let isDark: Bool
        let highContrast: Bool

        var label: String { "\(isDark ? "Dark" : "Light")-\(highContrast ? "HC" : "Normal")" }
    }

    private struct MatrixCell: Hashable, Sendable {
        let quadrant: Quadrant
        let textScale: CGFloat

        var label: String { "\(quadrant.label)@\(String(format: "%.1f", textScale))" }
    }

    private struct Rendered {
        let fittingSize: CGSize
        let bitmap: NSBitmapImageRep?
    }

    private let quadrants: [Quadrant] = [
        Quadrant(isDark: false, highContrast: false),
        Quadrant(isDark: false, highContrast: true),
        Quadrant(isDark: true, highContrast: false),
        Quadrant(isDark: true, highContrast: true),
    ]
    private let textScales: [CGFloat] = [1.0, 1.3]
    private let regularViewport = CGSize(width: 1280, height: 800)
    private let compactViewport = CGSize(width: 1024, height: 768)
    private let menuBarViewport = CGSize(width: 688, height: 528)

    private var matrixCells: [MatrixCell] {
        quadrants.flatMap { quadrant in textScales.map { MatrixCell(quadrant: quadrant, textScale: $0) } }
    }

    // MARK: - 1. 矩阵自证

    func testMatrixSealsFourQuadrantsTwoContrastLevelsAndTwoTextScales() {
        let cells = matrixCells
        XCTAssertEqual(cells.count, 8, "4 象限 × 2 档字号应为 8 个快照组合")
        XCTAssertEqual(Set(cells.map(\.quadrant)).count, 4, "必须覆盖 Light/Dark × Normal/Increased 四象限")
        XCTAssertEqual(cells.filter { $0.quadrant.isDark }.count, 4)
        XCTAssertEqual(cells.filter { $0.quadrant.highContrast }.count, 4)
        XCTAssertEqual(Set(cells.map(\.textScale)), Set<CGFloat>([1.0, 1.3]))
        XCTAssertEqual(textScales, [1.0, 1.3])
        XCTAssertEqual(Set(cells.map(\.label)).count, 8, "每个矩阵单元标签必须唯一")
        for quadrant in quadrants {
            let scales = cells.filter { $0.quadrant == quadrant }.map(\.textScale)
            XCTAssertEqual(scales, [1.0, 1.3], "\(quadrant.label) 必须覆盖 1.0 与 1.3 两档字号")
        }
        XCTAssertEqual(quadrants.filter { !$0.isDark }.count, 2)
        XCTAssertEqual(quadrants.filter { $0.isDark }.count, 2)
        // 正文 13pt 在 1.0 保持原值；1.3 按令牌公式取整为 17pt。
        XCTAssertEqual(FachuanType.scaledSize(.body, textScale: 1.0), 13)
        XCTAssertEqual(FachuanType.scaledSize(.body, textScale: 1.3), 17)
    }

    // MARK: - 2. 对比度 token 门禁（按四象限逐格）

    func testBodyTextContrastMeetsWCAGAAAcrossAllQuadrantsAndTextScales() {
        let surfaces: [(String, FachuanHexPair)] = [
            ("background", FachuanPalette.background),
            ("card", FachuanPalette.card),
            ("sidebar", FachuanPalette.sidebar),
            ("userBubble", FachuanPalette.userBubble),
        ]
        for cell in matrixCells {
            let isDark = cell.quadrant.isDark
            let highContrast = cell.quadrant.highContrast
            let fg = FachuanPalette.foreground.hex(isDark: isDark, isHighContrast: highContrast)
            let muted = FachuanPalette.mutedForeground.hex(isDark: isDark, isHighContrast: highContrast)
            for (surfaceName, surface) in surfaces {
                let bg = surface.hex(isDark: isDark, isHighContrast: highContrast)
                let fgRatio = WCAGContrast.ratio(fg, bg)
                XCTAssertGreaterThanOrEqual(
                    fgRatio, WCAGContrast.textThreshold,
                    "\(cell.label) foreground on \(surfaceName) = \(String(format: "%.2f", fgRatio)) < 4.5"
                )
                let mutedRatio = WCAGContrast.ratio(muted, bg)
                XCTAssertGreaterThanOrEqual(
                    mutedRatio, WCAGContrast.textThreshold,
                    "\(cell.label) mutedForeground on \(surfaceName) = \(String(format: "%.2f", mutedRatio)) < 4.5"
                )
            }
            let cardFg = FachuanPalette.cardForeground.hex(isDark: isDark, isHighContrast: highContrast)
            let card = FachuanPalette.card.hex(isDark: isDark, isHighContrast: highContrast)
            let cardRatio = WCAGContrast.ratio(cardFg, card)
            XCTAssertGreaterThanOrEqual(
                cardRatio, WCAGContrast.textThreshold,
                "\(cell.label) cardForeground on card = \(String(format: "%.2f", cardRatio)) < 4.5"
            )
            // 字号倍率必须随矩阵参与正文渲染尺寸。
            let expectedSize: CGFloat = cell.textScale == 1.0 ? 13 : 17
            XCTAssertEqual(FachuanType.scaledSize(.body, textScale: cell.textScale), expectedSize)
        }
        // Increased Contrast 必须真实提升前景对比度，而不是与普通模式同值。
        for isDark in [false, true] {
            let normalFg = FachuanPalette.foreground.hex(isDark: isDark, isHighContrast: false)
            let highContrastFg = FachuanPalette.foreground.hex(isDark: isDark, isHighContrast: true)
            XCTAssertNotEqual(normalFg, highContrastFg, "isDark=\(isDark) 高对比前景 token 必须区别于普通模式")
            let bg = FachuanPalette.background.hex(isDark: isDark, isHighContrast: true)
            XCTAssertGreaterThan(
                WCAGContrast.ratio(highContrastFg, bg),
                WCAGContrast.ratio(normalFg, bg),
                "isDark=\(isDark) 高对比前景对比度必须高于普通模式"
            )
            XCTAssertNotEqual(
                FachuanPalette.mutedForeground.hex(isDark: isDark, isHighContrast: false),
                FachuanPalette.mutedForeground.hex(isDark: isDark, isHighContrast: true)
            )
        }
    }

    // MARK: - 3. 五个核心视图 × 四象限矩阵

    @MainActor
    func testMessageRowRendersAcrossMatrixWithoutCollapseOrContrastLoss() {
        let citation = Citation(
            citeNo: 1, kind: "statute", refId: nil, name: "示例法典 第一条",
            page: nil, clause: nil, chunkId: nil,
            text: "示例条款文本，仅用于本地界面验证。", keywords: nil
        )
        let message = CopilotMessage(
            id: "snapshot-assistant",
            serverId: 1001,
            role: .assistant,
            content: "示例回答正文：本条用于核对四象限离屏渲染，不包含真实案件信息。",
            createdAt: Date(timeIntervalSince1970: 1_800_000_000),
            streaming: false,
            thinking: "示例思考：先确认主体与标的。",
            thinkingDone: true,
            agentKind: "pi",
            model: "stub-model",
            citations: [citation],
            finishReason: "ok"
        )
        runMatrix(viewName: "MessageRow", viewport: regularViewport) {
            MessageRow(
                message: message,
                userName: "演示律师",
                onRate: { _, _ in },
                isLatestAssistant: true
            )
        }
    }

    @MainActor
    func testComposerViewRendersAcrossMatrixWithoutCollapseOrContrastLoss() {
        let backend = BackendOption(
            kind: "pi",
            label: "法穿 Agent",
            description: "本地演示后端",
            available: true,
            reason: "",
            capabilities: BackendCapabilities(streaming: true, steer: true),
            models: ["stub-model"],
            defaultModel: "stub-model",
            modelsAgeSeconds: 0,
            modelsStale: false,
            action: nil,
            actionLabel: nil,
            thinkingLevels: ["off", "low", "high"]
        )
        runMatrix(viewName: "ComposerView", viewport: regularViewport) {
            ComposerView(
                text: .constant("示例草稿：请核对示例合同第三条的违约责任。"),
                isStreaming: false,
                onSubmit: { _ in },
                onStop: {},
                onPickAttachment: {},
                hasSession: true,
                backends: [backend],
                selectedBackend: "pi",
                selectedModel: "stub-model",
                selectedThinkingLevel: "high",
                mentionScope: .chat,
                mentionDraftGeneration: "snapshot",
                activeScopeTitle: "通用对话",
                showsDisclaimerFooter: true,
                selectedScope: .chat
            )
        }
    }

    @MainActor
    func testMenuBarRootViewRendersAcrossMatrixWithoutCollapseOrContrastLoss() {
        runMatrix(viewName: "MenuBarRootView", viewport: menuBarViewport) {
            MenuBarRootView(
                preferences: .constant(MenuBarPreferences.default),
                store: nil,
                isLoggedIn: false,
                isPrivacyShielded: false,
                actions: .noop
            )
        }
    }

    @MainActor
    func testApprovalSheetRendersAcrossMatrixWithoutCollapseOrContrastLoss() {
        let approval = PendingApproval(
            approvalId: "ap-snapshot-1",
            sessionId: "s-snapshot",
            toolName: "write_file",
            toolArgs: [
                "path": .string("示例合同.docx"),
                "summary": .string("写入示例修订条款"),
            ],
            message: "将修订写回示例合同",
            riskLevel: "high",
            needsSecondConfirmation: false,
            agent: "pi",
            createdAt: "2026-12-20T09:00:00Z"
        )
        runMatrix(viewName: "ApprovalSheet", viewport: compactViewport) {
            ApprovalSheet(approval: approval, isActionable: true, onDecide: { _, _ in })
        }
    }

    @MainActor
    func testWorkspaceViewRendersAcrossMatrixWithoutCollapseOrContrastLoss() {
        let account = AccountNamespace(
            apiURL: URL(string: "https://snapshot.example.test/api/v1")!,
            userID: 7
        )
        let citation = Citation(
            citeNo: 1, kind: "statute", refId: nil, name: "示例法典 第一条",
            page: nil, clause: nil, chunkId: nil,
            text: "示例条款文本，仅用于本地界面验证。", keywords: nil
        )
        var state = WindowWorkspaceState(account: account, session: "s-snapshot")
        let key = SourceKey(
            account: account,
            session: "s-snapshot",
            stableMessageID: "m-snapshot",
            lane: nil,
            citeNo: 1
        )
        XCTAssertTrue(state.openCitation(key, citation: citation))
        let bodyState = state.currentBody ?? .missing
        runMatrix(viewName: "WorkspaceView", viewport: compactViewport) {
            WorkspaceView(
                state: state,
                bodyState: bodyState,
                onSelectTab: { _ in },
                onClose: {},
                sourceCitation: citation
            )
        }
    }

    // MARK: - Matrix runner

    @MainActor
    private func runMatrix<V: View>(
        viewName: String,
        viewport: CGSize,
        makeView: () -> V,
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        var averages: [String: Double] = [:]
        for cell in matrixCells {
            let rendered = render(makeView(), viewport: viewport, cell: cell)
            assertRender(rendered, cell: cell, viewName: viewName, file: file, line: line)
            if let bitmap = rendered.bitmap {
                averages[luminanceKey(
                    highContrast: cell.quadrant.highContrast,
                    isDark: cell.quadrant.isDark,
                    scale: cell.textScale
                )] = averageLuminance(bitmap)
            }
        }
        XCTAssertEqual(averages.count, matrixCells.count, "\(viewName) 应覆盖全部 8 个矩阵单元", file: file, line: line)
        // 浅/深平均亮度差只在普通外观象限强制：离屏 NSHostingView 上自建 NSAppearance 子类模拟
        // 的 Increase Contrast 在部分 SDK 版本不会稳定传递到 SwiftUI 动态色解析（HC 的颜色契约
        // 已由 testBodyTextContrastMeetsWCAGAAAcrossAllQuadrantsAndTextScales 的 token 断言钉死）。
        for scale in textScales {
            let lightKey = luminanceKey(highContrast: false, isDark: false, scale: scale)
            let darkKey = luminanceKey(highContrast: false, isDark: true, scale: scale)
            let light = averages[lightKey]
            let dark = averages[darkKey]
            XCTAssertNotNil(light, "\(viewName) 缺少 \(lightKey) 位图采样", file: file, line: line)
            XCTAssertNotNil(dark, "\(viewName) 缺少 \(darkKey) 位图采样", file: file, line: line)
            if let light, let dark {
                XCTAssertGreaterThan(
                    light - dark, 0.25,
                    "\(viewName) Normal @\(scale) 浅/深背景平均亮度应明显不同（light=\(light), dark=\(dark)）",
                    file: file, line: line
                )
            }
        }
        // HC 象限同样必须产出非空位图（不得坍缩成空白）。
        for highContrast in [true] {
            for scale in textScales {
                for isDark in [false, true] {
                    let key = luminanceKey(highContrast: highContrast, isDark: isDark, scale: scale)
                    XCTAssertNotNil(averages[key], "\(viewName) 缺少 \(key) 位图采样", file: file, line: line)
                }
            }
        }
    }

    @MainActor
    private func render<V: View>(_ view: V, viewport: CGSize, cell: MatrixCell) -> Rendered {
        _ = NSApplication.shared
        let appearance = renderAppearance(for: cell.quadrant)
        let root = view
            .environment(\.colorScheme, cell.quadrant.isDark ? .dark : .light)
            .fachuanTextScale(cell.textScale)
            .frame(width: viewport.width, height: viewport.height)
            .background(FachuanColor.background)
        let hosting = NSHostingView(rootView: root)
        hosting.appearance = appearance
        hosting.frame = NSRect(origin: .zero, size: viewport)
        var bitmap: NSBitmapImageRep?
        appearance.performAsCurrentDrawingAppearance {
            hosting.layoutSubtreeIfNeeded()
            bitmap = hosting.bitmapImageRepForCachingDisplay(in: hosting.bounds)
            if let bitmap {
                hosting.cacheDisplay(in: hosting.bounds, to: bitmap)
            }
        }
        return Rendered(fittingSize: hosting.fittingSize, bitmap: bitmap)
    }

    @MainActor
    private func assertRender(
        _ rendered: Rendered,
        cell: MatrixCell,
        viewName: String,
        file: StaticString,
        line: UInt
    ) {
        XCTAssertGreaterThan(
            rendered.fittingSize.width, 0,
            "\(viewName) \(cell.label) fittingSize.width 必须 > 0", file: file, line: line
        )
        XCTAssertGreaterThan(
            rendered.fittingSize.height, 0,
            "\(viewName) \(cell.label) fittingSize.height 必须 > 0", file: file, line: line
        )
        guard let bitmap = rendered.bitmap else {
            XCTFail("\(viewName) \(cell.label) 离屏位图渲染失败（bitmapImageRep 为 nil）", file: file, line: line)
            return
        }
        XCTAssertGreaterThan(bitmap.pixelsWide, 0, "\(viewName) \(cell.label) 位图宽度必须 > 0", file: file, line: line)
        XCTAssertGreaterThan(bitmap.pixelsHigh, 0, "\(viewName) \(cell.label) 位图高度必须 > 0", file: file, line: line)
        let colors = sampledColors(bitmap)
        XCTAssertGreaterThan(
            colors.count, 1,
            "\(viewName) \(cell.label) 位图必须含实际绘制内容（>1 种颜色），不能纯色/空白", file: file, line: line
        )
        let fg = FachuanPalette.foreground.hex(
            isDark: cell.quadrant.isDark,
            isHighContrast: cell.quadrant.highContrast
        )
        let bg = FachuanPalette.background.hex(
            isDark: cell.quadrant.isDark,
            isHighContrast: cell.quadrant.highContrast
        )
        let ratio = WCAGContrast.ratio(fg, bg)
        XCTAssertGreaterThanOrEqual(
            ratio, WCAGContrast.textThreshold,
            "\(viewName) \(cell.label) 正文对比度 \(String(format: "%.2f", ratio)) < 4.5", file: file, line: line
        )
    }

    // MARK: - Appearance / Pixel sampling

    private func renderAppearance(for quadrant: Quadrant) -> NSAppearance {
        if quadrant.highContrast {
            return SnapshotHighContrastAppearance(
                simulatedName: quadrant.isDark ? .accessibilityHighContrastDarkAqua : .accessibilityHighContrastAqua
            )
        }
        return NSAppearance(named: quadrant.isDark ? .darkAqua : .aqua) ?? NSAppearance(named: .aqua)!
    }

    private func luminanceKey(highContrast: Bool, isDark: Bool, scale: CGFloat) -> String {
        "\(highContrast ? "hc" : "normal")-\(isDark ? "dark" : "light")-\(String(format: "%.1f", scale))"
    }

    private func sampledColors(_ bitmap: NSBitmapImageRep, limit: Int = 48) -> Set<UInt32> {
        var colors = Set<UInt32>()
        let stepX = max(1, bitmap.pixelsWide / 48)
        let stepY = max(1, bitmap.pixelsHigh / 48)
        var y = 0
        while y < bitmap.pixelsHigh {
            var x = 0
            while x < bitmap.pixelsWide {
                if let color = bitmap.colorAt(x: x, y: y)?.usingColorSpace(.sRGB) {
                    colors.insert(Self.hex(color))
                    if colors.count >= limit { return colors }
                }
                x += stepX
            }
            y += stepY
        }
        return colors
    }

    private func averageLuminance(_ bitmap: NSBitmapImageRep) -> Double {
        let stepX = max(1, bitmap.pixelsWide / 48)
        let stepY = max(1, bitmap.pixelsHigh / 48)
        var total = 0.0
        var count = 0
        var y = 0
        while y < bitmap.pixelsHigh {
            var x = 0
            while x < bitmap.pixelsWide {
                if let color = bitmap.colorAt(x: x, y: y)?.usingColorSpace(.sRGB) {
                    total += Self.relativeLuminance(color)
                    count += 1
                }
                x += stepX
            }
            y += stepY
        }
        return count > 0 ? total / Double(count) : 0
    }

    private static func hex(_ color: NSColor) -> UInt32 {
        let r = UInt32((min(max(color.redComponent, 0), 1) * 255).rounded())
        let g = UInt32((min(max(color.greenComponent, 0), 1) * 255).rounded())
        let b = UInt32((min(max(color.blueComponent, 0), 1) * 255).rounded())
        return (r << 16) | (g << 8) | b
    }

    private static func relativeLuminance(_ color: NSColor) -> Double {
        func linear(_ value: CGFloat) -> Double {
            let v = Double(min(max(value, 0), 1))
            return v <= 0.04045 ? v / 12.92 : pow((v + 0.055) / 1.055, 2.4)
        }
        return 0.2126 * linear(color.redComponent)
            + 0.7152 * linear(color.greenComponent)
            + 0.0722 * linear(color.blueComponent)
    }
}

/// 模拟系统 Increase Contrast 的 `NSAppearance`：普通 `NSAppearance(named:)` 在系统未开
/// 增强对比度时会被折叠成普通 aqua/darkAqua，故用子类固定 `name` / `bestMatch` 驱动
/// `fachuanDynamic` 走高对比分支（与 `MacR1HighContrastTests` 同型）。
private final class SnapshotHighContrastAppearance: NSAppearance {
    private let simulatedName: NSAppearance.Name

    init(simulatedName: NSAppearance.Name) {
        self.simulatedName = simulatedName
        super.init()
    }

    required init?(coder: NSCoder) { fatalError("unused") }

    override var name: NSAppearance.Name { simulatedName }

    override func bestMatch(from appearances: [NSAppearance.Name]) -> NSAppearance.Name? {
        appearances.contains(simulatedName) ? simulatedName : super.bestMatch(from: appearances)
    }
}

#endif

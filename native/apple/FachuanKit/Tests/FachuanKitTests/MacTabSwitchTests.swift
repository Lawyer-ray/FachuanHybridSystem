import XCTest
@testable import FachuanKitUI

/// macOS 顶层 Bot / Web / 设置互切的回归守卫。
///
/// 2026-12-24 修复的三条根因，每条用源码断言钉住，防止再退回「硬切」：
/// 1. `macOSTabs` 没有任何 animation 事务，`.opacity(active ? 1 : 0)` 是 1 帧硬切；
/// 2. `WebContentView.updateNSView` 在切回 Bot 的瞬间就 `webView.isHidden = !isActive`，
///    即使加了淡出动画，`isHidden` 也不参与 SwiftUI 的 opacity 插值 → 第一帧就消失；
/// 3. 同源 cookie 在 http 页面被 `.secure: "FALSE"` 误标成 Secure（`HTTPCookie(properties:)`
///    只认键是否出现），`document.cookie` 读不到 → token 注不进 localStorage → 首切 Web
///    先落 `/login` 再 reload 一次（白闪 + 双倍加载）。
final class MacTabSwitchTests: XCTestCase {
    /// `.../FachuanKit/Tests/FachuanKitTests/MacTabSwitchTests.swift` → `.../native/apple`
    private static let appleRoot: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent() // FachuanKitTests
        .deletingLastPathComponent() // Tests
        .deletingLastPathComponent() // FachuanKit
        .deletingLastPathComponent() // apple

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: Self.appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    private func body(of text: String, from startMarker: String, to endMarker: String) throws -> String {
        let start = try XCTUnwrap(text.range(of: startMarker), "找不到起点：\(startMarker)")
        let tail = text[start.upperBound...]
        let end = try XCTUnwrap(tail.range(of: endMarker), "找不到终点：\(endMarker)")
        return String(tail[..<end.lowerBound])
    }

    // MARK: - 1. 标签切换必须有真正的透明度过渡

    func testMacOSTabsAnimatesTabAndSettingsTransitions() throws {
        let text = try source("Apps/Shared/FachuanApp.swift")
        let macOSTabs = try body(of: text, from: "private var macOSTabs: some View {", to: "private var tabSwitcher: some View {")
        XCTAssertTrue(
            macOSTabs.contains(".animation(FachuanMotion.animation(FachuanMotion.tabSwitch, reduceMotion: reduceMotion), value: selectedTab)"),
            "macOSTabs 必须用 FachuanMotion.tabSwitch + reduceMotion 门控动画 selectedTab"
        )
        XCTAssertTrue(
            macOSTabs.contains(".animation(FachuanMotion.animation(FachuanMotion.tabSwitch, reduceMotion: reduceMotion), value: showingSettings)"),
            "设置页进出也要走同一档位动画（SettingsView 的 .transition(.opacity) 之前没有事务）"
        )
        XCTAssertTrue(
            macOSTabs.contains("FachuanWorkbenchHost("),
            "Bot / 并排 / Web 三态必须共用 FachuanWorkbenchHost 稳定视图树，避免切态销毁 WKWebView"
        )
        let splitSource = try source("Apps/Shared/FachuanApp+SplitWorkbench.swift")
        let hostBody = try body(of: splitSource, from: "struct FachuanWorkbenchHost", to: "private func splitDivider")
        XCTAssertTrue(
            hostBody.contains(".transition(.opacity)"),
            "Web 是首次打开才插入的视图，必须带 .transition(.opacity)，否则插入不走透明度插值"
        )
    }

    func testTabContentKeepsBotOpaqueUnderneath() throws {
        let splitSource = try source("Apps/Shared/FachuanApp+SplitWorkbench.swift")
        let hostBody = try body(of: splitSource, from: "struct FachuanWorkbenchHost", to: "private func splitDivider")
        XCTAssertTrue(
            hostBody.contains("let botActive = isInteractive && mode.showsBot"),
            "FachuanWorkbenchHost 应区分「可见」与「可交互（未打开设置）」两种状态"
        )
        XCTAssertTrue(
            hostBody.contains(".opacity(1)"),
            "Bot 必须常驻底层不透明：避免侧栏毛玻璃吃到整窗实底，也避免淡入淡出时露窗口背板"
        )
        XCTAssertTrue(
            hostBody.contains(".allowsHitTesting(botActive)") && hostBody.contains(".allowsHitTesting(webActive)"),
            "非激活或打开设置页时不得可交互"
        )
    }

    func testTabSwitchMotionTokenIsGatedAndShort() throws {
        let motion = try source("FachuanKit/Sources/FachuanKitUI/Motion.swift")
        XCTAssertTrue(motion.contains("public static var tabSwitch: Animation"), "缺少 tabSwitch 令牌")
        XCTAssertTrue(motion.contains("public static let tabSwitchDuration: Double = 0.16"), "tabSwitch 时长应保持在 0.16s 档（高频切换）")
        // 原位断言：令牌是纯透明度曲线，不带位移/弹簧（高频切换按 HIG 克制）。
        XCTAssertTrue(motion.contains(".easeInOut(duration: tabSwitchDuration)"))
    }

    // MARK: - 2. WebView 的 isHidden 必须等淡出播完

    func testWebContentViewDefersHiddenUntilFadeOutCompletes() throws {
        let webTabText = try source("Apps/Shared/WebTabView.swift")
        let updateNSView = try body(of: webTabText, from: "func updateNSView(_ webView: WKWebView, context: Context) {", to: "static func dismantleNSView")
        XCTAssertTrue(
            updateNSView.contains("context.coordinator.updateVisibility(isActive: isActive, reduceMotion: reduceMotion, webView: webView)"),
            "updateNSView 必须交给 coordinator 决策 isHidden（切回 Bot 要延迟，切到 Web 要立即）；"
                + "直接 `webView.isHidden = !isActive` 会让淡出动画第一帧就消失"
        )
        XCTAssertFalse(
            updateNSView.contains("webView.isHidden = !isActive"),
            "不得在 updateNSView 里同步设 isHidden（会退回硬切）"
        )

        let coordinatorText = try source("Apps/Shared/WebViewCoordinator.swift")
        let visibility = try body(of: coordinatorText, from: "func updateVisibility(isActive: Bool, reduceMotion: Bool, webView: WKWebView) {", to: "/// 写同源 cookie")
        XCTAssertTrue(visibility.contains("FachuanMotion.tabSwitchDuration"), "延迟隐藏必须复用同一动效时长，避免两处漂移")
        XCTAssertTrue(visibility.contains("if reduceMotion"), "Reduce Motion 下必须立即隐藏，不排延迟任务")
        XCTAssertTrue(visibility.contains("hideTask?.cancel()"), "快速来回切换必须能取消在途的隐藏任务")
    }

    // MARK: - 3. 同源 cookie 不得在 http 页面带上 `.secure` 键

    func testHttpSameOriginCookieIsNotMarkedSecure() throws {
        let coordinatorText = try source("Apps/Shared/WebViewCoordinator.swift")
        let applyTokens = try body(of: coordinatorText, from: "func applyTokens(", to: "guard webView.url != nil else {")
        XCTAssertFalse(
            applyTokens.contains(".secure: isSecure ? \"TRUE\" : \"FALSE\""),
            "HTTPCookie(properties:) 只认 .secure 键是否出现，写 \"FALSE\" 仍得 isSecure=true；"
                + "http 页面（本地 dev :5090）读不到 Secure cookie 会触发 didFinish 的 reload 补写"
        )
        XCTAssertTrue(
            applyTokens.contains("if isSecure { properties[.secure] = \"TRUE\" }"),
            "只有 https 才应写入 .secure 键"
        )
    }

    // MARK: - 4. 首次加载白屏必须被原生底遮住，且就绪后才撤

    func testFirstLoadCoverClearsOnContentOrFailure() throws {
        let webTabText = try source("Apps/Shared/WebTabView.swift")
        let delegatesText = try source("Apps/Shared/WebViewCoordinator+Delegates.swift")
        XCTAssertTrue(webTabText.contains("if !firstLoad.isReady {"), "必须有首次加载遮罩分支")
        XCTAssertTrue(webTabText.contains("WebFirstLoadCoverView()"), "缺少加载遮罩视图")
        XCTAssertTrue(delegatesText.contains("beginFirstContentPoll(webView: webView)"), "didFinish 后必须探测 SPA 是否已经挂出内容")
        XCTAssertTrue(delegatesText.contains("didFailProvisionalNavigation"), "导航失败时必须撤掉遮罩，不能无限挡屏")
        XCTAssertTrue(webTabText.contains("try? await Task.sleep(for: .seconds(8))"), "必须有兜底超时（遮罩不能永远盖着）")
        // 遮罩文案必须进 catalog（zh-Hans == key 且有 en 译文）。
        let catalog = try source("Apps/Shared/Localizable.xcstrings")
        XCTAssertTrue(catalog.contains("\"正在载入网页\""), "遮罩无障碍文案应进 Localizable.xcstrings")
    }
}

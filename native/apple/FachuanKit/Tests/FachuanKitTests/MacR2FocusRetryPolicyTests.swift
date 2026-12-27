import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// R2-001（P1，MAC-R1-007 回归）：macOS 主窗点「新对话」后 Composer 不获焦点。
///
/// 根因：`ComposerNativeEditor.Coordinator.applyFocusWhenReady` 只在 25×60ms≈1.44s 预算内轮询
/// `window.isKeyWindow && attachedSheet == nil`；窗口非 key 时预算耗尽后 `finishRetryBudget(windowWasReady: false)`
/// 保留令牌但此后无任何触发（不监听 `NSWindow.didBecomeKeyNotification`）→ 令牌悬空、焦点永久丢失。
/// 修复：监听 `tv.window` 的 `didBecomeKey`（仅本窗口 object），窗口变 key 且令牌未消费时重试；
/// 视图上下窗（`viewDidMoveToWindow`）也重新绑定观察者并补一次检查；dismantle 时移除。
///
/// 这里钉住纯策略 `ComposerFocusRetryPolicy` 的状态机，再用源码守卫锁住 Coordinator / `FachuanApp` 的接线。
final class MacR2FocusRetryPolicyTests: XCTestCase {
    // MARK: - 窗口就绪判定（不抢其它窗口焦点 / 等 sheet 关闭）

    func testWindowReadyRequiresKeyWindowAndNoAttachedSheet() {
        XCTAssertTrue(ComposerFocusRetryPolicy.windowReady(isKeyWindow: true, hasAttachedSheet: false))
        XCTAssertFalse(
            ComposerFocusRetryPolicy.windowReady(isKeyWindow: false, hasAttachedSheet: false),
            "窗口非 key 时不得 makeFirstResponder（不抢其它窗口焦点）"
        )
        XCTAssertFalse(
            ComposerFocusRetryPolicy.windowReady(isKeyWindow: true, hasAttachedSheet: true),
            "模态 sheet 附着时不抢焦点，等 sheet 关闭"
        )
        XCTAssertFalse(ComposerFocusRetryPolicy.windowReady(isKeyWindow: false, hasAttachedSheet: true))
    }

    // MARK: - 预算耗尽 → 窗口变 key → 重试成功并消费令牌（R2-001 核心回归）

    func testBudgetExhaustedOnNonKeyWindowKeepsTokenAndBecameKeyRetrySucceeds() {
        var gate = ComposerFocusGate()
        let token = UUID()

        // 1) 新对话后窗口非 key（后台驱动 / 新窗尚未变 key）：预算耗尽，令牌保留、不消费。
        ComposerFocusRetryPolicy.finishBudget(
            gate: &gate, token: token, windowWasReady: false, hasMarkedText: false
        )
        XCTAssertTrue(
            gate.wantsFocus(token: token, isEnabled: true, hasMarkedText: false),
            "窗口未就绪不得消费令牌（旧实现保留令牌却无后续触发 → 焦点永久丢失）"
        )

        // 2) 窗口变 key：didBecomeKey 重试判定放行（本窗口已 key、无 sheet、启用、非组词、令牌未消费）。
        XCTAssertTrue(ComposerFocusRetryPolicy.shouldRetryAfterWindowBecameKey(
            gate: gate,
            token: token,
            isEnabled: true,
            hasMarkedText: false,
            isKeyWindow: true,
            hasAttachedSheet: false
        ))

        // 3) 重试成功 → 消费令牌；之后同令牌不再重复抢焦点。
        gate.markHandled(token)
        XCTAssertFalse(ComposerFocusRetryPolicy.shouldRetryAfterWindowBecameKey(
            gate: gate,
            token: token,
            isEnabled: true,
            hasMarkedText: false,
            isKeyWindow: true,
            hasAttachedSheet: false
        ), "同一令牌只消费一次")
        XCTAssertFalse(gate.wantsFocus(token: token, isEnabled: true, hasMarkedText: false))

        // 4) 新对话再发新令牌：重新允许。
        let next = UUID()
        XCTAssertTrue(ComposerFocusRetryPolicy.shouldRetryAfterWindowBecameKey(
            gate: gate,
            token: next,
            isEnabled: true,
            hasMarkedText: false,
            isKeyWindow: true,
            hasAttachedSheet: false
        ), "新令牌（新对话 / 切回 Bot）重新触发")
    }

    func testBecameKeyRetryRespectsGuards() {
        var gate = ComposerFocusGate()
        let token = UUID()

        // 禁用态不抢
        XCTAssertFalse(ComposerFocusRetryPolicy.shouldRetryAfterWindowBecameKey(
            gate: gate, token: token, isEnabled: false, hasMarkedText: false,
            isKeyWindow: true, hasAttachedSheet: false
        ))
        // IME 组词中不抢（等组词结束后的下一次视图更新）
        XCTAssertFalse(ComposerFocusRetryPolicy.shouldRetryAfterWindowBecameKey(
            gate: gate, token: token, isEnabled: true, hasMarkedText: true,
            isKeyWindow: true, hasAttachedSheet: false
        ), "组词中不得打断输入法")
        // 无令牌 / nil 令牌不抢
        XCTAssertFalse(ComposerFocusRetryPolicy.shouldRetryAfterWindowBecameKey(
            gate: gate, token: nil, isEnabled: true, hasMarkedText: false,
            isKeyWindow: true, hasAttachedSheet: false
        ))
        XCTAssertFalse(ComposerFocusRetryPolicy.shouldRetryAfterWindowBecameKey(
            gate: gate, token: UUID(), isEnabled: true, hasMarkedText: false,
            isKeyWindow: false, hasAttachedSheet: false
        ))
        // 查找 sheet 还开着（attachedSheet）时不抢：等 onChange(of: showFind) 重发令牌
        XCTAssertFalse(ComposerFocusRetryPolicy.shouldRetryAfterWindowBecameKey(
            gate: gate, token: token, isEnabled: true, hasMarkedText: false,
            isKeyWindow: true, hasAttachedSheet: true
        ))
        // 以上守卫均不消费令牌：合法条件下仍可重试
        XCTAssertTrue(gate.wantsFocus(token: token, isEnabled: true, hasMarkedText: false))
    }

    func testBudgetExhaustedOnReadyWindowStillConsumesToken() {
        // 窗口已 key 但 makeFirstResponder 始终失败：按既有契约消费令牌，避免迟到抢焦点。
        var gate = ComposerFocusGate()
        let token = UUID()
        ComposerFocusRetryPolicy.finishBudget(
            gate: &gate, token: token, windowWasReady: true, hasMarkedText: false
        )
        XCTAssertFalse(ComposerFocusRetryPolicy.shouldRetryAfterWindowBecameKey(
            gate: gate, token: token, isEnabled: true, hasMarkedText: false,
            isKeyWindow: true, hasAttachedSheet: false
        ))
    }

    func testBudgetExhaustedDuringMarkedTextKeepsToken() {
        var gate = ComposerFocusGate()
        let token = UUID()
        ComposerFocusRetryPolicy.finishBudget(
            gate: &gate, token: token, windowWasReady: true, hasMarkedText: true
        )
        XCTAssertTrue(gate.wantsFocus(token: token, isEnabled: true, hasMarkedText: false),
                      "组词态不消费令牌，组词结束后仍可聚焦")
    }

    // MARK: - 源码守卫（headless CI 拿不到 key window 时的可机检契约）

    private static let appleRoot = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent() // FachuanKitTests
        .deletingLastPathComponent() // Tests
        .deletingLastPathComponent() // FachuanKit
        .deletingLastPathComponent() // apple

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: Self.appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    /// R2-001：Coordinator 必须监听 `NSWindow.didBecomeKeyNotification`（只订阅本窗口 object），
    /// 变 key 时按 `ComposerFocusRetryPolicy` 重试；dismantle 时移除观察者并取消在途任务。
    func testCoordinatorObservesOwnWindowDidBecomeKeyAndRetries() throws {
        let editor = try source("FachuanKit/Sources/FachuanKitUI/ComposerNativeEditor+macOS.swift")
        XCTAssertTrue(
            editor.contains("NSWindow.didBecomeKeyNotification"),
            "必须监听 NSWindow.didBecomeKeyNotification（旧实现预算耗尽后无任何触发）"
        )
        XCTAssertTrue(
            editor.contains("object: window"),
            "只订阅 tv.window 这一个窗口，不全局监听"
        )
        XCTAssertTrue(
            editor.contains("window === (note.object as? NSWindow)"),
            "回调再核 note.object 就是当前编辑器所在窗口"
        )
        XCTAssertTrue(
            editor.contains("shouldRetryAfterWindowBecameKey("),
            "didBecomeKey 重试必须走纯策略守卫（key / sheet / 禁用 / IME / 令牌）"
        )
        XCTAssertTrue(
            editor.contains("ComposerFocusRetryPolicy.windowReady("),
            "makeFirstResponder 前必须经 windowReady 守卫（只在 isKeyWindow 且无 sheet 时）"
        )
        XCTAssertTrue(
            editor.contains("removeObserver(self, name: NSWindow.didBecomeKeyNotification"),
            "换窗口 / 离开窗口 / dismantle 必须移除通知观察者"
        )
        XCTAssertTrue(
            editor.contains("static func dismantleNSView(_ nsView: ComposerNSScrollView, coordinator: Coordinator)"),
            "SwiftUI 拆除编辑器时要 dismantle（取消任务 + 移除观察者）"
        )
        XCTAssertTrue(
            editor.contains("override func viewDidMoveToWindow()"),
            "上下窗时重新绑定观察者（updateNSView 不一定在刚附着时被调用）"
        )
        XCTAssertFalse(
            editor.contains("window.attachedSheet == nil, window.isKeyWindow else { continue }\n                windowWasReady = true"),
            "旧的内联就绪判定应已替换为 ComposerFocusRetryPolicy.windowReady"
        )
    }

    /// R2-005：主窗必须是单实例 `Window("法穿", id: "main")`（不是 `WindowGroup`），
    /// 独立办案窗口 `WindowGroup("独立办案窗口", id: "secondary-bot")` 保持不动。
    func testFachuanAppUsesSingleInstanceWindowForMainWindow() throws {
        let app = try source("Apps/Shared/FachuanApp.swift")
        XCTAssertTrue(
            app.contains("Window(\"法穿\", id: \"main\")"),
            "主窗必须用单实例 Window scene（macOS 13+）"
        )
        XCTAssertFalse(
            app.contains("WindowGroup(\"法穿\", id: \"main\")"),
            "旧 WindowGroup 会在深链 / 状态恢复时多开 main-AppWindow-2"
        )
        XCTAssertTrue(
            app.contains("WindowGroup(\"独立办案窗口\", id: \"secondary-bot\")"),
            "独立办案窗口仍允许多开（secondary-bot WindowGroup 不受影响）"
        )
        XCTAssertTrue(
            app.contains("openWindow(id: \"main\")"),
            "openWindow(id: \"main\") 对单实例 Window 仍是带回 / 重显主窗的入口"
        )
    }

    /// R2-005：主窗判定统一走 `MainWindowMatcher.isMain`（不再只认旧 `main-AppWindow` 前缀）。
    func testMainWindowLookupUsesSharedMatcher() throws {
        let bridge = try source("Apps/Shared/OpenEventBridge.swift")
        XCTAssertTrue(bridge.contains("enum MainWindowMatcher"))
        XCTAssertTrue(bridge.contains("static func isMain(windowID: String?, title: String?) -> Bool"))
        XCTAssertTrue(bridge.contains("MainWindowMatcher.isMain(windowID: $0.identifier?.rawValue, title: $0.title)"))
        XCTAssertFalse(
            bridge.contains("$0.identifier?.rawValue.hasPrefix(\"main-AppWindow\") == true"),
            "OpenEventBridge 不得再只用旧 WindowGroup 前缀匹配（Window scene 的 identifier 是 main）"
        )
        let app = try source("Apps/Shared/FachuanApp.swift")
        XCTAssertTrue(app.contains("MainWindowMatcher.isMain(windowID: $0.identifier?.rawValue, title: $0.title)"))
        XCTAssertFalse(
            app.contains("$0.identifier?.rawValue.hasPrefix(\"main-AppWindow\") == true"),
            "菜单栏 showMainWindow 不得再只用旧前缀匹配"
        )
    }
}

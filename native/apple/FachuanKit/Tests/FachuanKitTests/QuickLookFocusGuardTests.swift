import XCTest
@testable import FachuanKitUI
#if os(macOS)
import AppKit
#endif

/// MAC-02 全局空格键 QuickLook 速览：
/// 焦点守卫 / IME 组词 / 隐私锁 / 无选中 / 全组合矩阵 / 注入面板 fake 生命周期 / 源码守卫。
/// 全部虚构数据（示例甲公司），不触碰真实 `QLPreviewPanel.shared()`，避免无宿主 xctest 崩溃。
final class QuickLookFocusGuardTests: XCTestCase {
    private static let appleRoot: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent() // FachuanKitTests
        .deletingLastPathComponent() // Tests
        .deletingLastPathComponent() // FachuanKit
        .deletingLastPathComponent() // apple

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: Self.appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    private func shouldTrigger(
        isTextInputFocused: Bool = false,
        hasMarkedText: Bool = false,
        isPrivacyShielded: Bool = false,
        hasSelection: Bool = true
    ) -> Bool {
        QuickLookSpaceGuard.shouldTriggerQuickLook(
            isTextInputFocused: isTextInputFocused,
            hasMarkedText: hasMarkedText,
            isPrivacyShielded: isPrivacyShielded,
            hasSelection: hasSelection
        )
    }

    private func decide(
        isPanelOpen: Bool = false,
        isTextInputFocused: Bool = false,
        hasMarkedText: Bool = false,
        isPrivacyShielded: Bool = false,
        hasSelection: Bool = true
    ) -> QuickLookSpaceAction {
        QuickLookSpaceDecision.decide(
            isPanelOpen: isPanelOpen,
            isTextInputFocused: isTextInputFocused,
            hasMarkedText: hasMarkedText,
            isPrivacyShielded: isPrivacyShielded,
            hasSelection: hasSelection
        )
    }

    // MARK: - 1. 文本输入获焦按空格不触发

    func testTextInputFocusedSpaceDoesNotTriggerQuickLook() {
        XCTAssertFalse(shouldTrigger(isTextInputFocused: true))
        XCTAssertEqual(decide(isTextInputFocused: true), .ignore)
        // 即使面板已开，文本输入获焦时空格仍归输入法/文本，不触发 QuickLook。
        XCTAssertEqual(decide(isPanelOpen: true, isTextInputFocused: true), .ignore)
    }

    // MARK: - 2. IME hasMarkedText 按空格不触发

    func testIMEMarkedTextSpaceDoesNotTriggerQuickLook() {
        XCTAssertFalse(shouldTrigger(hasMarkedText: true))
        XCTAssertEqual(decide(hasMarkedText: true), .ignore)
        XCTAssertEqual(decide(isPanelOpen: true, hasMarkedText: true), .ignore)
    }

    // MARK: - 3. 名单选中且无焦点 → 触发

    func testSelectionWithoutTextFocusTriggersQuickLook() {
        XCTAssertTrue(shouldTrigger())
        XCTAssertEqual(decide(), .openPanel)
        // 面板已开且通过门禁：再按空格是关闭。
        XCTAssertEqual(decide(isPanelOpen: true), .closePanel)
    }

    // MARK: - 4. 隐私锁 → 永不触发

    func testPrivacyShieldedSpaceNeverTriggersQuickLook() {
        XCTAssertFalse(shouldTrigger(isPrivacyShielded: true))
        XCTAssertEqual(decide(isPrivacyShielded: true), .ignore)
        // 隐私锁是硬门禁：即使面板已开也不接受空格触发（收起由 privacyShieldChanged 负责）。
        XCTAssertEqual(decide(isPanelOpen: true, isPrivacyShielded: true), .ignore)
    }

    // MARK: - 5. 无选中不触发

    func testNoSelectionDoesNotTriggerQuickLookButClosesOpenPanel() {
        XCTAssertFalse(shouldTrigger(hasSelection: false))
        XCTAssertEqual(decide(hasSelection: false), .ignore)
        // 面板已开时再按空格始终关闭（即使选中项已经消失）。
        XCTAssertEqual(decide(isPanelOpen: true, hasSelection: false), .closePanel)
    }

    // MARK: - 6. standard 全组合矩阵（16 组）

    func testStandardCombinationMatrix() {
        var triggered = 0
        for text in [false, true] {
            for marked in [false, true] {
                for privacy in [false, true] {
                    for selection in [false, true] {
                        let expected = !text && !marked && !privacy && selection
                        let canOwn = !text && !marked && !privacy
                        let context = "text=\(text) marked=\(marked) privacy=\(privacy) selection=\(selection)"
                        XCTAssertEqual(
                            shouldTrigger(
                                isTextInputFocused: text,
                                hasMarkedText: marked,
                                isPrivacyShielded: privacy,
                                hasSelection: selection
                            ),
                            expected,
                            context
                        )
                        XCTAssertEqual(
                            decide(
                                isPanelOpen: false,
                                isTextInputFocused: text,
                                hasMarkedText: marked,
                                isPrivacyShielded: privacy,
                                hasSelection: selection
                            ),
                            expected ? .openPanel : .ignore,
                            context
                        )
                        XCTAssertEqual(
                            decide(
                                isPanelOpen: true,
                                isTextInputFocused: text,
                                hasMarkedText: marked,
                                isPrivacyShielded: privacy,
                                hasSelection: selection
                            ),
                            canOwn ? .closePanel : .ignore,
                            context
                        )
                        if shouldTrigger(
                            isTextInputFocused: text,
                            hasMarkedText: marked,
                            isPrivacyShielded: privacy,
                            hasSelection: selection
                        ) {
                            triggered += 1
                        }
                    }
                }
            }
        }
        XCTAssertEqual(triggered, 1, "16 组组合里仅「无文本焦点 + 无组词 + 未锁屏 + 有选中」触发")
    }

    // MARK: - 7. 隐私锁 / 空格切换 · 注入面板协议 fake（不触碰 QLPreviewPanel 单例）

    #if os(macOS)
    @MainActor
    private final class FakeQuickLookPanel: QuickLookPanelControlling {
        var isVisible: Bool
        var currentPreviewItemIndex: Int
        private(set) var orderOutCount = 0
        private(set) var lastOrderOutSender: Any?

        init(isVisible: Bool = false, currentPreviewItemIndex: Int = 0) {
            self.isVisible = isVisible
            self.currentPreviewItemIndex = currentPreviewItemIndex
        }

        func orderOut(_ sender: Any?) {
            orderOutCount += 1
            lastOrderOutSender = sender
            isVisible = false
        }
    }

    @MainActor
    func testPrivacyShieldOrdersOutInjectedPanel() {
        let panel = FakeQuickLookPanel(isVisible: true)
        XCTAssertTrue(QuickLookPanelControl.applyPrivacyShield(isShielded: true, panel: panel))
        XCTAssertEqual(panel.orderOutCount, 1)
        XCTAssertFalse(panel.isVisible)
        XCTAssertNil(panel.lastOrderOutSender)

        // 非锁屏不动作；无面板（共享面板尚未创建）也不崩。
        XCTAssertFalse(QuickLookPanelControl.applyPrivacyShield(isShielded: false, panel: panel))
        XCTAssertEqual(panel.orderOutCount, 1)
        XCTAssertFalse(QuickLookPanelControl.applyPrivacyShield(isShielded: true, panel: nil))
    }

    @MainActor
    func testHandleSpaceTogglesInjectedPanelAndRespectsHardGuards() {
        let panel = FakeQuickLookPanel(isVisible: false)
        var openCount = 0
        let openPanel: @MainActor () -> Void = { openCount += 1 }

        // 未开 + 通过门禁 + 有选中 → 弹出。
        XCTAssertEqual(
            QuickLookPanelControl.handleSpace(
                isTextInputFocused: false,
                hasMarkedText: false,
                isPrivacyShielded: false,
                hasSelection: true,
                panel: panel,
                onOpen: openPanel
            ),
            .openPanel
        )
        XCTAssertEqual(openCount, 1)
        XCTAssertEqual(panel.orderOutCount, 0)

        // 已开 → 关闭（即使本轮无选中）。
        panel.isVisible = true
        XCTAssertEqual(
            QuickLookPanelControl.handleSpace(
                isTextInputFocused: false,
                hasMarkedText: false,
                isPrivacyShielded: false,
                hasSelection: false,
                panel: panel,
                onOpen: openPanel
            ),
            .closePanel
        )
        XCTAssertEqual(panel.orderOutCount, 1)
        XCTAssertEqual(openCount, 1)

        // 文本输入 / IME 组词 / 隐私锁任一命中：不打开也不关闭。
        panel.isVisible = false
        for (text, marked, privacy) in [(true, false, false), (false, true, false), (false, false, true)] {
            XCTAssertEqual(
                QuickLookPanelControl.handleSpace(
                    isTextInputFocused: text,
                    hasMarkedText: marked,
                    isPrivacyShielded: privacy,
                    hasSelection: true,
                    panel: panel,
                    onOpen: openPanel
                ),
                .ignore
            )
        }
        XCTAssertEqual(openCount, 1)
        XCTAssertEqual(panel.orderOutCount, 1)
    }

    @MainActor
    func testFocusGuardClassifiesTextResponders() {
        XCTAssertTrue(QuickLookFocusGuard.isTextInputFirstResponder(NSTextView(frame: .zero)))
        XCTAssertTrue(QuickLookFocusGuard.isTextInputFirstResponder(ComposerNSTextView(frame: .zero)))
        XCTAssertTrue(QuickLookFocusGuard.isTextInputFirstResponder(NSTextField(frame: .zero)))
        XCTAssertFalse(QuickLookFocusGuard.isTextInputFirstResponder(NSView(frame: .zero)))
        XCTAssertFalse(QuickLookFocusGuard.isTextInputFirstResponder(nil))
        XCTAssertFalse(QuickLookFocusGuard.isTextInputFirstResponder(NSObject()))
    }

    @MainActor
    func testIMEMarkedTextResponderIsDetectedAndBlocksQuickLook() {
        let textView = NSTextView(frame: .zero)
        XCTAssertFalse(FachuanKeyboardComposing.isComposing(firstResponder: textView))
        textView.setMarkedText(
            "celue",
            selectedRange: NSRange(location: 6, length: 0),
            replacementRange: NSRange(location: NSNotFound, length: 0)
        )
        XCTAssertTrue(textView.hasMarkedText())
        XCTAssertTrue(FachuanKeyboardComposing.isComposing(firstResponder: textView))
        XCTAssertFalse(shouldTrigger(
            hasMarkedText: FachuanKeyboardComposing.isComposing(firstResponder: textView)
        ))
        textView.unmarkText()
        XCTAssertFalse(FachuanKeyboardComposing.isComposing(firstResponder: textView))
    }
    #endif

    // MARK: - 8. 源码守卫：协调器接线与 iOS no-op

    func testCoordinatorSourceKeepsHardGuardsAndPrivacyCleanup() throws {
        let coordinator = try source("Apps/macOS/QuickLookPanelCoordinator.swift")
        XCTAssertTrue(coordinator.hasPrefix("#if os(macOS)"), "协调器必须全包 #if os(macOS)")
        XCTAssertTrue(coordinator.contains("QLPreviewPanelDataSource"))
        XCTAssertTrue(coordinator.contains("QLPreviewPanelDelegate"))
        XCTAssertTrue(coordinator.contains("private let proxy = QuickLookPanelProxy()"), "代理必须被单例强引用保活")
        XCTAssertTrue(coordinator.contains("proxy.coordinator = self"), "代理弱引用回 coordinator")
        XCTAssertTrue(coordinator.contains("acceptsPreviewPanelControl(_ panel: QLPreviewPanel?)"))
        XCTAssertTrue(coordinator.contains("beginPreviewPanelControl(_ panel: QLPreviewPanel?)"))
        XCTAssertTrue(coordinator.contains("endPreviewPanelControl(_ panel: QLPreviewPanel?)"))
        XCTAssertTrue(coordinator.contains("func handleSpaceKey("))
        XCTAssertTrue(coordinator.contains("QuickLookFocusGuard.isTextInputFirstResponder(responder)"))
        XCTAssertTrue(coordinator.contains("FachuanKeyboardComposing.isComposing(firstResponder: responder)"))
        XCTAssertTrue(coordinator.contains("func beginPreview("))
        XCTAssertTrue(coordinator.contains("func endPreview()"))
        XCTAssertTrue(coordinator.contains("func moveSelection(delta: Int)"))
        XCTAssertTrue(coordinator.contains("func privacyShieldChanged(isShielded: Bool)"))
        XCTAssertTrue(coordinator.contains("QuickLookPanelControl.applyPrivacyShield(isShielded: true, panel: panel)"))
        XCTAssertTrue(coordinator.contains("panel.orderOut(nil)"))
        XCTAssertTrue(coordinator.contains("panel.reloadData()"))
        XCTAssertTrue(coordinator.contains("panel.refreshCurrentPreviewItem()"))
        XCTAssertTrue(coordinator.contains("removeItem(at: directory)"), "结束/锁屏必须清理临时解密目录")

        // 隐私锁入口内部必须串起 orderOut、解绑数据源与清空临时解密文件。
        let privacyStart = try XCTUnwrap(coordinator.range(of: "func privacyShieldChanged(isShielded: Bool)"))
        let privacyBody = String(coordinator[privacyStart.lowerBound...])
        XCTAssertTrue(privacyBody.contains("QuickLookPanelControl.applyPrivacyShield(isShielded: true, panel: panel)"))
        XCTAssertTrue(privacyBody.contains("detachPanel(panel)"))
        XCTAssertTrue(privacyBody.contains("clearSession()"))
    }

    func testSpaceModifierSourceKeepsIOSNoOpAndPureGuard() throws {
        let modifier = try source("FachuanKit/Sources/FachuanKitUI/QuickLookSpaceModifier.swift")
        XCTAssertTrue(modifier.contains("public enum QuickLookSpaceGuard"))
        XCTAssertTrue(modifier.contains("public static func shouldTriggerQuickLook("))
        XCTAssertTrue(modifier.contains("func fachuanQuickLookOnSpace("))
        XCTAssertTrue(modifier.contains("#if os(macOS)"))
        XCTAssertTrue(modifier.contains("#else"), "iOS 分支必须 no-op，保证双端编译")
        XCTAssertTrue(modifier.contains("QuickLookSpaceGuard.shouldTriggerQuickLook("))
        XCTAssertTrue(modifier.contains("NSEvent.addLocalMonitorForEvents"), "空格监听限定在宿主窗口")
        XCTAssertFalse(modifier.contains("Image(systemName:"), "无图标，不触发 SourceGuard 图标分类")
    }
}

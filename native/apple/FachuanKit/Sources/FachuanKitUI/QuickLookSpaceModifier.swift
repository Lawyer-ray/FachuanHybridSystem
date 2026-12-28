// MAC-02：全局空格键 QuickLook 速览守卫 + SwiftUI 挂载 modifier。
// 纯值守卫与可注入面板协议供无宿主单测；AppKit 真实现只在 macOS 编译，iOS 退化为 no-op。
import SwiftUI

/// 空格键能否被 QuickLook 接管的纯值守卫（四道硬门禁）：
/// - 文本输入获焦（Composer / 搜索框 / NSTextField / NSTextView）→ 不触发；
/// - IME 组词中（`hasMarkedText`）→ 不触发；
/// - 隐私锁生效 → 不触发；
/// - 当前没有选中项 → 不触发。
/// 只有前三者全部为 false 且 `hasSelection == true` 才返回 true。
public enum QuickLookSpaceGuard {
    /// 空格键归属判定（不含选中态）：前三道硬门禁全部放行才允许 QuickLook 接管空格。
    public static func canOwnSpaceKey(
        isTextInputFocused: Bool,
        hasMarkedText: Bool,
        isPrivacyShielded: Bool
    ) -> Bool {
        !isTextInputFocused && !hasMarkedText && !isPrivacyShielded
    }

    public static func shouldTriggerQuickLook(
        isTextInputFocused: Bool,
        hasMarkedText: Bool,
        isPrivacyShielded: Bool,
        hasSelection: Bool
    ) -> Bool {
        guard canOwnSpaceKey(
            isTextInputFocused: isTextInputFocused,
            hasMarkedText: hasMarkedText,
            isPrivacyShielded: isPrivacyShielded
        ) else { return false }
        return hasSelection
    }
}

/// 空格键速览动作：面板已开→关闭；未开且通过全部门禁且有选中→弹出；其余忽略。
public enum QuickLookSpaceAction: Equatable, Sendable {
    case openPanel
    case closePanel
    case ignore
}

/// 空格键切换的纯值裁决（供无宿主单测与协调器共用）。
public enum QuickLookSpaceDecision {
    public static func decide(
        isPanelOpen: Bool,
        isTextInputFocused: Bool,
        hasMarkedText: Bool,
        isPrivacyShielded: Bool,
        hasSelection: Bool
    ) -> QuickLookSpaceAction {
        guard QuickLookSpaceGuard.canOwnSpaceKey(
            isTextInputFocused: isTextInputFocused,
            hasMarkedText: hasMarkedText,
            isPrivacyShielded: isPrivacyShielded
        ) else { return .ignore }
        if isPanelOpen { return .closePanel }
        return hasSelection ? .openPanel : .ignore
    }
}

public extension View {
    /// MAC-02：给宿主视图挂「空格键速览」监听。
    ///
    /// 参数全部为纯值与 `@MainActor` 闭包，不依赖任何 Store / AppModel；
    /// 壳层在 `onTrigger` 中接到 `QuickLookPanelCoordinator.handleSpaceKey(...)`。
    /// macOS 上以宿主窗口为范围挂本地 keyDown 监听，并实时复核第一响应者与 IME 组词态；
    /// iOS 上是 no-op，保证双端编译。
    func fachuanQuickLookOnSpace(
        isTextInputFocused: Bool,
        hasMarkedText: Bool = false,
        isPrivacyShielded: Bool,
        hasSelection: Bool,
        onTrigger: @escaping @MainActor () -> Void
    ) -> some View {
        modifier(FachuanQuickLookSpaceModifier(
            isTextInputFocused: isTextInputFocused,
            hasMarkedText: hasMarkedText,
            isPrivacyShielded: isPrivacyShielded,
            hasSelection: hasSelection,
            onTrigger: onTrigger
        ))
    }
}

private struct FachuanQuickLookSpaceModifier: ViewModifier {
    let isTextInputFocused: Bool
    let hasMarkedText: Bool
    let isPrivacyShielded: Bool
    let hasSelection: Bool
    let onTrigger: @MainActor () -> Void

    func body(content: Content) -> some View {
        #if os(macOS)
        content.background(
            QuickLookSpaceKeyBridge(
                configuration: QuickLookSpaceKeyConfiguration(
                    isTextInputFocused: isTextInputFocused,
                    hasMarkedText: hasMarkedText,
                    isPrivacyShielded: isPrivacyShielded,
                    hasSelection: hasSelection,
                    onTrigger: onTrigger
                )
            )
            .frame(width: 0, height: 0)
            .allowsHitTesting(false)
            .accessibilityHidden(true)
        )
        #else
        content
        #endif
    }
}

#if os(macOS)
import AppKit
import QuickLookUI

/// macOS 第一响应者焦点守卫：文本输入控件（含 Composer 原生编辑器）永远独占空格。
public enum QuickLookFocusGuard {
    /// 当前第一响应者是否属于文本输入类（NSTextView / NSTextField / Composer 编辑器 / NSTextInputClient）。
    @MainActor
    public static func isTextInputFirstResponder(_ responder: Any?) -> Bool {
        guard let responder else { return false }
        if responder is NSTextView || responder is NSTextField { return true }
        if responder is ComposerNSTextView || responder is ComposerNSScrollView { return true }
        if responder is NSTextInputClient { return true }
        if let view = responder as? NSView {
            var ancestor: NSView? = view
            while let node = ancestor {
                if node is NSTextView || node is NSTextField || node is ComposerNSScrollView {
                    return true
                }
                ancestor = node.superview
            }
        }
        return false
    }
}

/// QLPreviewPanel 的最小可注入面：生产环境由系统共享面板满足，无宿主单测注入 fake。
@MainActor
public protocol QuickLookPanelControlling: AnyObject {
    var isVisible: Bool { get }
    var currentPreviewItemIndex: Int { get }
    func orderOut(_ sender: Any?)
}

extension QLPreviewPanel: QuickLookPanelControlling {}

/// 空格 / 隐私锁的面板动作策略：不直接触碰 `QLPreviewPanel.shared()` 单例，注入 fake 即可断言。
@MainActor
public enum QuickLookPanelControl {
    /// 隐私锁联动：遮罩生效时立刻收起面板；返回是否执行了收起。
    @discardableResult
    public static func applyPrivacyShield(
        isShielded: Bool,
        panel: (any QuickLookPanelControlling)?
    ) -> Bool {
        guard isShielded, let panel else { return false }
        panel.orderOut(nil)
        return true
    }

    /// 空格切换：硬门禁（文本输入 / IME 组词 / 隐私锁）→ `.ignore`；面板已开→关闭；
    /// 未开且通过门禁且有选中→调用 `onOpen` 并返回 `.openPanel`。
    @discardableResult
    public static func handleSpace(
        isTextInputFocused: Bool,
        hasMarkedText: Bool,
        isPrivacyShielded: Bool,
        hasSelection: Bool,
        panel: (any QuickLookPanelControlling)?,
        onOpen: @MainActor () -> Void
    ) -> QuickLookSpaceAction {
        let action = QuickLookSpaceDecision.decide(
            isPanelOpen: panel?.isVisible ?? false,
            isTextInputFocused: isTextInputFocused,
            hasMarkedText: hasMarkedText,
            isPrivacyShielded: isPrivacyShielded,
            hasSelection: hasSelection
        )
        switch action {
        case .closePanel:
            panel?.orderOut(nil)
        case .openPanel:
            onOpen()
        case .ignore:
            break
        }
        return action
    }
}

/// 空格监听配置：纯值 + `@MainActor` 动作。
private struct QuickLookSpaceKeyConfiguration {
    var isTextInputFocused: Bool
    var hasMarkedText: Bool
    var isPrivacyShielded: Bool
    var hasSelection: Bool
    var onTrigger: @MainActor () -> Void
}

/// 把本地 keyDown 监听限定在挂载视图所在窗口；离开窗口 / dismantle 时移除监听。
private struct QuickLookSpaceKeyBridge: NSViewRepresentable {
    let configuration: QuickLookSpaceKeyConfiguration

    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeNSView(context: Context) -> QuickLookWindowProbeView {
        let view = QuickLookWindowProbeView()
        view.onWindowChange = { [weak coordinator = context.coordinator] window in
            coordinator?.attach(to: window)
        }
        context.coordinator.update(configuration)
        return view
    }

    func updateNSView(_ nsView: QuickLookWindowProbeView, context: Context) {
        context.coordinator.update(configuration)
        if let window = nsView.window {
            context.coordinator.attach(to: window)
        }
    }

    static func dismantleNSView(_ nsView: QuickLookWindowProbeView, coordinator: Coordinator) {
        coordinator.stop()
    }

    @MainActor
    final class Coordinator {
        private var monitor: Any?
        private weak var hostWindow: NSWindow?
        private var configuration: QuickLookSpaceKeyConfiguration?

        func update(_ configuration: QuickLookSpaceKeyConfiguration) {
            self.configuration = configuration
        }

        func attach(to window: NSWindow?) {
            hostWindow = window
            if window == nil {
                removeMonitor()
            } else {
                installMonitorIfNeeded()
            }
        }

        func stop() {
            removeMonitor()
            hostWindow = nil
            configuration = nil
        }

        private func installMonitorIfNeeded() {
            guard monitor == nil else { return }
            monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] event in
                guard let self else { return event }
                return self.handle(event)
            }
        }

        private func removeMonitor() {
            if let monitor {
                NSEvent.removeMonitor(monitor)
                self.monitor = nil
            }
        }

        /// 空格键本地监听：仅处理宿主窗口内的无修饰键（不含 Shift/⌘/⌃/⌥）单次按下；
        /// 实时复核第一响应者与 IME 组词态，任一硬门禁命中都原样放行事件给文本输入。
        private func handle(_ event: NSEvent) -> NSEvent? {
            guard let configuration else { return event }
            guard event.keyCode == 49, !event.isARepeat else { return event }
            let blocking: NSEvent.ModifierFlags = [.command, .control, .option, .shift]
            let flags = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
            guard flags.intersection(blocking).isEmpty else { return event }
            guard let hostWindow, event.window === hostWindow else { return event }
            let responder = hostWindow.firstResponder
            let textFocused = configuration.isTextInputFocused
                || QuickLookFocusGuard.isTextInputFirstResponder(responder)
            let composing = configuration.hasMarkedText
                || FachuanKeyboardComposing.isComposing(firstResponder: responder)
            let shouldTrigger = QuickLookSpaceGuard.shouldTriggerQuickLook(
                isTextInputFocused: textFocused,
                hasMarkedText: composing,
                isPrivacyShielded: configuration.isPrivacyShielded,
                hasSelection: configuration.hasSelection
            )
            guard shouldTrigger else { return event }
            configuration.onTrigger()
            return nil
        }
    }
}

/// 捕获 SwiftUI 视图当前所在 NSWindow（进窗 / 离窗时同步监听器）。
private final class QuickLookWindowProbeView: NSView {
    var onWindowChange: (@MainActor (NSWindow?) -> Void)?

    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        onWindowChange?(window)
    }
}
#endif

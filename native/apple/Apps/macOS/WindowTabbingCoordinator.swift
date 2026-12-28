#if os(macOS)
import AppKit
import FachuanKitUI

/// MAC-03：原生窗口标签栏（⌘T）与窗口置顶（⌃⌘P）的 AppKit 协调器。
///
/// 纯值 `WindowPinState` / `WindowPinLevel` 在 `FachuanKitUI/SplitConversationContainer.swift`，
/// 跨端可单测；本文件只做 `NSWindow` / `NSWindowTabGroup` 的薄桥接。
@MainActor
final class WindowTabbingCoordinator {
    static let shared = WindowTabbingCoordinator()
    private var configured = false

    private init() {}

    /// 允许系统原生窗口标签栏（`NSWindow.allowsAutomaticWindowTabbing = true`）；幂等。
    func configure() {
        guard !configured else { return }
        configured = true
        NSWindow.allowsAutomaticWindowTabbing = true
    }

    /// 把 `newWindow` 并入 `window` 所在标签组（`window.tabGroup?.addWindow`）；
    /// 目标窗尚未形成 tabGroup 时退回 `addTabbedWindow`，保证始终成功并入。
    @discardableResult
    func addTab(to window: NSWindow, newWindow: NSWindow, ordered: NSWindow.OrderingMode = .above) -> Bool {
        configure()
        if let group = window.tabGroup {
            group.addWindow(newWindow)
        } else {
            window.addTabbedWindow(newWindow, ordered: ordered)
        }
        newWindow.makeKeyAndOrderFront(nil)
        return true
    }

    /// 构造同组标签窗口：`makeWindow` 负责构造内容窗口；`window == nil` 时退化为独立窗口。
    @discardableResult
    func addTab(to window: NSWindow?, makeWindow: () -> NSWindow) -> NSWindow {
        configure()
        let newWindow = makeWindow()
        if let window {
            addTab(to: window, newWindow: newWindow)
        } else {
            newWindow.makeKeyAndOrderFront(nil)
        }
        return newWindow
    }

    /// 切换窗口置顶（floating ↔ normal），返回切换后的纯值状态。
    @discardableResult
    func togglePin(window: NSWindow) -> WindowPinState {
        let next = WindowPinState(isPinned: window.level == .floating).toggled
        apply(next, to: window)
        return next
    }

    func setPinned(_ pinned: Bool, window: NSWindow) {
        apply(WindowPinState(isPinned: pinned), to: window)
    }

    func isPinned(window: NSWindow) -> Bool {
        WindowPinState(level: window.level == .floating ? .floating : .normal).isPinned
    }

    func pinState(for window: NSWindow) -> WindowPinState {
        WindowPinState(isPinned: isPinned(window: window))
    }

    private func apply(_ state: WindowPinState, to window: NSWindow) {
        window.level = state.isPinned ? .floating : .normal
    }
}
#endif

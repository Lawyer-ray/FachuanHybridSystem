#if os(macOS)
import AppKit
import Foundation
import FachuanKit

/// 标题栏 Proxy Icon 协调器（MAC-01）：
/// - 仅在成果区已把原件落到受管临时缓存或会话已绑定明确案件时设置 `NSWindow.representedURL`；
/// - 退出 / 切走（窗口失焦、App 失活）/ 上锁（隐私遮罩）立即置 `nil`，绝不在标题栏残留案名/文书路径；
/// - 标题栏路径弹出菜单展示「客户 ▸ 合同 ▸ 案件 ▸ 文书」层级（纯值 `WindowProxyPath` 在 FachuanKit）。
@MainActor
final class WindowProxyCoordinator: NSObject {
    static let shared = WindowProxyCoordinator()

    private weak var trackedWindow: NSWindow?
    private var currentPath: WindowProxyPath?
    private var isPrivacyShielded = false
    private weak var observedWindow: NSWindow?

    private override init() {
        super.init()
    }

    /// 应用/更新标题栏 Proxy Icon；path 为空、隐私遮罩生效或页面已切走时立即清除。
    func apply(_ path: WindowProxyPath?, to window: NSWindow) {
        guard !isPrivacyShielded, let path, !path.isEmpty, let url = path.representedURL else {
            if trackedWindow === window { clear() }
            return
        }
        if let previous = trackedWindow, previous !== window {
            previous.representedURL = nil
        }
        stopObserving()
        trackedWindow = window
        currentPath = path
        window.representedURL = url
        window.isDocumentEdited = false
        startObserving(window: window)
    }

    /// 退出 / 切走 / 上锁立即置 nil（幂等）。
    func clear() {
        trackedWindow?.representedURL = nil
        trackedWindow = nil
        currentPath = nil
        stopObserving()
    }

    /// 隐私遮罩同源联动：上锁立即清除，且上锁期间 `apply` 不会重新写入路径。
    func privacyShieldChanged(isShielded: Bool) {
        isPrivacyShielded = isShielded
        if isShielded { clear() }
    }

    /// 标题栏路径快捷层级菜单：客户 ▸ 合同 ▸ 案件 ▸ 文书（仅非空段，每段一项）。
    /// `onSelect` 为空时各项置灰，仅展示层级。
    func documentPathMenu(
        for path: WindowProxyPath,
        onSelect: (@MainActor (String) -> Void)? = nil
    ) -> NSMenu {
        let menu = NSMenu()
        menu.autoenablesItems = false
        populate(menu, with: path, onSelect: onSelect)
        return menu
    }

    /// 供宿主 `NSWindowDelegate.window(_:shouldPopUpDocumentPathMenu:)` 调用：
    /// 有可信路径时把传入菜单替换为层级菜单并返回 true；无路径/上锁时清空 representedURL 并返回 false。
    func window(_ window: NSWindow, shouldPopUpDocumentPathMenu menu: NSMenu) -> Bool {
        guard !isPrivacyShielded, let path = currentPath, !path.isEmpty, trackedWindow === window else {
            if trackedWindow == nil || trackedWindow === window {
                window.representedURL = nil
            }
            return false
        }
        menu.removeAllItems()
        menu.autoenablesItems = false
        populate(menu, with: path, onSelect: nil)
        return true
    }

    // MARK: - 菜单构造

    private func populate(
        _ menu: NSMenu,
        with path: WindowProxyPath,
        onSelect: (@MainActor (String) -> Void)?
    ) {
        for segment in path.menuLabels {
            let item = NSMenuItem(title: segment, action: nil, keyEquivalent: "")
            item.isEnabled = onSelect != nil
            if let onSelect {
                let target = WindowPathMenuTarget(segment: segment, onSelect: onSelect)
                item.target = target
                item.representedObject = target
                item.action = #selector(WindowPathMenuTarget.perform(_:))
            }
            applyTitle(segment, to: item)
            menu.addItem(item)
        }
    }

    /// [macOS 27] 回归防护：动态菜单项标题补 attributedTitle，避免被截断
    /// （对齐 `SelectableMarkdownView.swift:454` 的 MarkEdit #1794 兜底）。
    private func applyTitle(_ title: String, to item: NSMenuItem) {
        item.title = title
        if #available(macOS 27.0, *) {
            item.attributedTitle = NSAttributedString(string: title)
        }
    }

    // MARK: - 生命周期观察（退出 / 切走即清）

    private func startObserving(window: NSWindow) {
        let center = NotificationCenter.default
        center.addObserver(self, selector: #selector(handleClear(_:)),
                           name: NSWindow.didResignKeyNotification, object: window)
        center.addObserver(self, selector: #selector(handleClear(_:)),
                           name: NSWindow.willCloseNotification, object: window)
        center.addObserver(self, selector: #selector(handleClear(_:)),
                           name: NSApplication.willResignActiveNotification, object: nil)
        center.addObserver(self, selector: #selector(handleClear(_:)),
                           name: NSApplication.willTerminateNotification, object: nil)
        observedWindow = window
    }

    private func stopObserving() {
        let center = NotificationCenter.default
        center.removeObserver(self, name: NSWindow.didResignKeyNotification, object: observedWindow)
        center.removeObserver(self, name: NSWindow.willCloseNotification, object: observedWindow)
        center.removeObserver(self, name: NSApplication.willResignActiveNotification, object: nil)
        center.removeObserver(self, name: NSApplication.willTerminateNotification, object: nil)
        observedWindow = nil
    }

    @objc private func handleClear(_ notification: Notification) {
        clear()
    }
}

@MainActor
private final class WindowPathMenuTarget: NSObject {
    private let segment: String
    private let onSelect: @MainActor (String) -> Void

    init(segment: String, onSelect: @escaping @MainActor (String) -> Void) {
        self.segment = segment
        self.onSelect = onSelect
    }

    @objc func perform(_ sender: Any?) {
        onSelect(segment)
    }
}
#endif

#if os(macOS)
import AppKit
import Foundation
import FachuanKit

/// Dock 右键菜单动作（壳层在 `applicationDockMenu(_:)` 中路由）。
public enum DockMenuAction: Equatable, Sendable {
    case openMainWindow
    case newIndependentWindow
    case newChat
    case openSession(String)
    case openCourtSms
    case openInbox
    case openFinance
}

/// Dock 最近会话/案件快捷项（纯值；标题只在解锁且未上锁时进入菜单）。
public struct DockRecentItem: Equatable, Sendable, Identifiable {
    public let id: String
    public let title: String
    public let subtitle: String

    public init(id: String, title: String, subtitle: String = "") {
        self.id = id
        self.title = title
        self.subtitle = subtitle
    }
}

/// Dock 右键菜单构造器（MAC-01）。
///
/// 隐私守卫：`isPrivacyShielded == true` 或未登录时，绝不读取/列出最近会话标题，
/// 仅显示「打开主窗口 / 新建独立办案窗口」；解锁态才追加待审批与待认领汇总灰字头、
/// 最近 3 条活跃会话/案件快捷跳转，以及新建对话与三页签入口。
@MainActor
public enum DockMenuBuilder {
    public static func buildMenu(
        isPrivacyShielded: Bool,
        isLoggedIn: Bool,
        pendingCount: Int,
        unclaimedCount: Int,
        recentItems: [DockRecentItem],
        onAction: @escaping @MainActor (DockMenuAction) -> Void
    ) -> NSMenu? {
        let visibility = DockMenuVisibility.resolve(isPrivacyShielded: isPrivacyShielded, isLoggedIn: isLoggedIn)
        let menu = NSMenu()
        menu.autoenablesItems = false
        addItem(to: menu, title: "打开主窗口", symbol: "macwindow",
                action: .openMainWindow, onAction: onAction)
        addItem(to: menu, title: "新建独立办案窗口", symbol: "macwindow.badge.plus",
                action: .newIndependentWindow, onAction: onAction)
        // 隐私锁 / 未登录：到此返回，绝不触碰 recentItems（不泄露案名/会话标题）。
        guard visibility.showsSummary else { return menu }

        menu.addItem(.separator())
        let summary = NSMenuItem()
        summary.isEnabled = false
        setTitle("待审批 \(max(pendingCount, 0)) · 待认领 \(max(unclaimedCount, 0))", on: summary)
        menu.addItem(summary)

        let recents = Array(recentItems.prefix(visibility.maxRecentItems))
        if !recents.isEmpty {
            menu.addItem(.separator())
            for recent in recents {
                let title = recent.subtitle.isEmpty ? recent.title : "\(recent.title) — \(recent.subtitle)"
                addItem(to: menu, title: title, symbol: "bubble.left",
                        action: .openSession(recent.id), onAction: onAction)
            }
        }

        menu.addItem(.separator())
        addItem(to: menu, title: "新建对话", symbol: "square.and.pencil",
                action: .newChat, onAction: onAction)
        addItem(to: menu, title: "打开法院短信", symbol: "envelope",
                action: .openCourtSms, onAction: onAction)
        addItem(to: menu, title: "打开收件箱", symbol: "tray",
                action: .openInbox, onAction: onAction)
        addItem(to: menu, title: "打开收款发票", symbol: "yensign.circle",
                action: .openFinance, onAction: onAction)
        return menu
    }

    private static func addItem(
        to menu: NSMenu,
        title: String,
        symbol: String,
        action: DockMenuAction,
        onAction: @escaping @MainActor (DockMenuAction) -> Void
    ) {
        let item = NSMenuItem(
            title: title,
            action: #selector(DockMenuActionTarget.perform(_:)),
            keyEquivalent: ""
        )
        let target = DockMenuActionTarget(action: action, onAction: onAction)
        // NSMenuItem.target 是 weak：由 representedObject 强引用保活，动作在主线程派发。
        item.target = target
        item.representedObject = target
        item.image = NSImage(systemSymbolName: symbol, accessibilityDescription: nil)
        setTitle(title, on: item)
        menu.addItem(item)
    }

    /// [macOS 27] 回归防护：仅设 title 的动态菜单项会被截断，27 上补 attributedTitle
    /// （对齐 `SelectableMarkdownView.swift:454` 的 MarkEdit #1794 兜底）。
    private static func setTitle(_ title: String, on item: NSMenuItem) {
        item.title = title
        if #available(macOS 27.0, *) {
            item.attributedTitle = NSAttributedString(string: title)
        }
    }
}

@MainActor
private final class DockMenuActionTarget: NSObject {
    private let action: DockMenuAction
    private let onAction: @MainActor (DockMenuAction) -> Void

    init(action: DockMenuAction, onAction: @escaping @MainActor (DockMenuAction) -> Void) {
        self.action = action
        self.onAction = onAction
    }

    @objc func perform(_ sender: Any?) {
        onAction(action)
    }
}
#endif

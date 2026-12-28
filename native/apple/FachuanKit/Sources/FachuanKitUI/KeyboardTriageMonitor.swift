// MAC-04：菜单栏 / 任务中心无鼠批处理键盘流（J/K/E/U/Space/Enter/1/2/3）+ 快捷键自定义纯值模型。
// FachuanKitUI 双端可编译：AppKit 本地监听与 QuickLookFocusGuard / FachuanKeyboardComposing 复用只在 macOS 编译；
// 纯值守卫、二次确认裁决与快捷键冲突判定全部可无宿主单测。
import Foundation
import SwiftUI
#if os(macOS)
import AppKit
#endif

// MARK: - 批处理键盘流（纯值）

public enum KeyboardTriageKey: Equatable, Sendable {
    case j, k, e, u, space, enter, digit1, digit2, digit3, delete, escape, arrowDown, arrowUp

    /// 从 `NSEvent.charactersIgnoringModifiers` / `KeyPress` 字符映射；未列出的按键返回 nil（不拦截）。
    public init?(character: String) {
        switch character {
        case "j", "J": self = .j
        case "k", "K": self = .k
        case "e", "E": self = .e
        case "u", "U": self = .u
        case " ", "\u{00A0}": self = .space
        case "\r", "\n", "\u{3}": self = .enter
        case "1": self = .digit1
        case "2": self = .digit2
        case "3": self = .digit3
        case "\u{7F}", "\u{8}", "\u{F728}": self = .delete
        case "\u{1B}": self = .escape
        case "\u{F701}": self = .arrowDown
        case "\u{F700}": self = .arrowUp
        default: return nil
        }
    }
}

public enum KeyboardTriageAction: Equatable, Sendable {
    case next
    case previous
    case quickLook
    case confirm
    case archive
    case toggleRead
    case switchTab(Int)
    /// 二次确认待决时按 `⌫` / `Esc` 取消（不执行破坏性操作）。
    case cancelConfirm
}

public struct KeyboardTriageEvent: Equatable, Sendable {
    public var key: KeyboardTriageKey
    public var isTextInputFocused: Bool
    public var hasMarkedText: Bool
    public var isPrivacyShielded: Bool
    public var isConfirmPending: Bool

    public init(key: KeyboardTriageKey, isTextInputFocused: Bool = false, hasMarkedText: Bool = false,
                isPrivacyShielded: Bool = false, isConfirmPending: Bool = false) {
        self.key = key; self.isTextInputFocused = isTextInputFocused; self.hasMarkedText = hasMarkedText
        self.isPrivacyShielded = isPrivacyShielded; self.isConfirmPending = isConfirmPending
    }

    public var isHandled: Bool {
        KeyboardTriageGuard.shouldHandleKey(
            key: key, isTextInputFocused: isTextInputFocused, hasMarkedText: hasMarkedText,
            isPrivacyShielded: isPrivacyShielded, isConfirmPending: isConfirmPending
        )
    }

    public var action: KeyboardTriageAction? {
        KeyboardTriageGuard.action(
            for: key, isTextInputFocused: isTextInputFocused, hasMarkedText: hasMarkedText,
            isPrivacyShielded: isPrivacyShielded, isConfirmPending: isConfirmPending
        )
    }
}

/// 批处理键盘守卫（纯值）：
/// - 文本输入获焦（搜索框 / Composer）→ 永不拦截，j/k/e 照常输入；
/// - IME 组词中（hasMarkedText）→ 永不拦截；
/// - 隐私锁生效 → 永不拦截；
/// - 二次确认待决 → 只放行 `Enter`（确认）与 `⌫` / `Esc`（取消），其余键一律不拦截也不改选择。
public enum KeyboardTriageGuard {
    public static func shouldHandleKey(
        key: KeyboardTriageKey,
        isTextInputFocused: Bool,
        hasMarkedText: Bool,
        isPrivacyShielded: Bool,
        isConfirmPending: Bool
    ) -> Bool {
        guard !isTextInputFocused, !hasMarkedText, !isPrivacyShielded else { return false }
        if isConfirmPending {
            switch key {
            case .enter, .escape, .delete: return true
            default: return false
            }
        }
        switch key {
        case .j, .k, .e, .u, .space, .enter, .digit1, .digit2, .digit3, .arrowDown, .arrowUp: return true
        case .delete, .escape: return false
        }
    }

    public static func action(
        for key: KeyboardTriageKey,
        isTextInputFocused: Bool,
        hasMarkedText: Bool,
        isPrivacyShielded: Bool,
        isConfirmPending: Bool
    ) -> KeyboardTriageAction? {
        guard shouldHandleKey(
            key: key, isTextInputFocused: isTextInputFocused, hasMarkedText: hasMarkedText,
            isPrivacyShielded: isPrivacyShielded, isConfirmPending: isConfirmPending
        ) else { return nil }
        if isConfirmPending {
            switch key {
            case .enter: return .confirm
            case .escape, .delete: return .cancelConfirm
            default: return nil
            }
        }
        switch key {
        case .j, .arrowDown: return .next
        case .k, .arrowUp: return .previous
        case .space: return .quickLook
        case .enter: return .confirm
        case .e: return .archive
        case .u: return .toggleRead
        case .digit1: return .switchTab(0)
        case .digit2: return .switchTab(1)
        case .digit3: return .switchTab(2)
        case .delete, .escape: return nil
        }
    }
}

/// 破坏性操作（驳回 / 删除）的二次确认裁决：
/// 非确认态按 Enter 只 `.arm`（进入确认态，绝不直接执行）；确认态再按 Enter 才 `.execute`；
/// 确认态按 `⌫` / `Esc` → `.cancel`；非破坏性项按 Enter 直接 `.execute`。
public enum KeyboardTriageConfirmation {
    public enum Outcome: Equatable, Sendable {
        case arm
        case execute
        case cancel
        case ignore
    }

    public static func decide(key: KeyboardTriageKey, isDestructive: Bool, isConfirmPending: Bool) -> Outcome {
        if isConfirmPending {
            switch key {
            case .enter: return .execute
            case .delete, .escape: return .cancel
            default: return .ignore
            }
        }
        guard key == .enter else { return .ignore }
        return isDestructive ? .arm : .execute
    }
}

// MARK: - 键盘监听（可注入处理器）

@MainActor
public final class KeyboardTriageMonitor {
    public struct Context: Equatable, Sendable {
        public var isPrivacyShielded: Bool
        public var isConfirmPending: Bool

        public init(isPrivacyShielded: Bool = false, isConfirmPending: Bool = false) {
            self.isPrivacyShielded = isPrivacyShielded
            self.isConfirmPending = isConfirmPending
        }
    }

    private let context: @MainActor () -> Context
    private let handler: @MainActor (KeyboardTriageAction) -> Void
    #if os(macOS)
    private var eventMonitor: Any?
    private weak var hostWindow: NSWindow?
    #endif

    public init(
        context: @escaping @MainActor () -> Context = { Context() },
        handler: @escaping @MainActor (KeyboardTriageAction) -> Void
    ) {
        self.context = context
        self.handler = handler
    }

    /// 纯值入口（双端可测）：按当前上下文裁决并派发；未通过门禁返回 nil 且不回调。
    @discardableResult
    public func handle(key: KeyboardTriageKey, isTextInputFocused: Bool, hasMarkedText: Bool) -> KeyboardTriageAction? {
        let current = context()
        guard let action = KeyboardTriageGuard.action(
            for: key, isTextInputFocused: isTextInputFocused, hasMarkedText: hasMarkedText,
            isPrivacyShielded: current.isPrivacyShielded, isConfirmPending: current.isConfirmPending
        ) else { return nil }
        handler(action)
        return action
    }
}

#if os(macOS)
public extension KeyboardTriageMonitor {
    /// 在宿主窗口上挂本地 keyDown 监听；仅响应宿主窗口、无 ⌘/⌃/⌥ 修饰的按键。
    func attach(to window: NSWindow?) {
        hostWindow = window
        if window == nil { stop() } else { installEventMonitorIfNeeded() }
    }

    func stop() {
        if let eventMonitor { NSEvent.removeMonitor(eventMonitor); self.eventMonitor = nil }
        hostWindow = nil
    }
}

private extension KeyboardTriageMonitor {
    func installEventMonitorIfNeeded() {
        guard eventMonitor == nil else { return }
        eventMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] event in
            guard let self else { return event }
            return self.handleKeyDownEvent(event)
        }
    }

    func handleKeyDownEvent(_ event: NSEvent) -> NSEvent? {
        guard let hostWindow, event.window === hostWindow else { return event }
        let blocking: NSEvent.ModifierFlags = [.command, .control, .option]
        let flags = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
        guard flags.intersection(blocking).isEmpty else { return event }
        guard let characters = event.charactersIgnoringModifiers,
              let key = KeyboardTriageKey(character: characters) else { return event }
        if event.isARepeat, key == .space || key == .enter || key == .delete || key == .escape { return event }
        let responder = hostWindow.firstResponder
        let current = context()
        guard let action = KeyboardTriageGuard.action(
            for: key,
            isTextInputFocused: QuickLookFocusGuard.isTextInputFirstResponder(responder),
            hasMarkedText: FachuanKeyboardComposing.isComposing(firstResponder: responder),
            isPrivacyShielded: current.isPrivacyShielded,
            isConfirmPending: current.isConfirmPending
        ) else { return event }
        handler(action)
        return nil
    }
}
#endif

public extension View {
    /// MAC-04：把 `KeyboardTriageMonitor` 挂到当前视图所在窗口（MenuBarRootView / TaskCenterView）。
    func fachuanKeyboardTriage(monitor: KeyboardTriageMonitor) -> some View {
        modifier(FachuanKeyboardTriageModifier(monitor: monitor))
    }
}

private struct FachuanKeyboardTriageModifier: ViewModifier {
    let monitor: KeyboardTriageMonitor

    func body(content: Content) -> some View {
        #if os(macOS)
        content.background(
            KeyboardTriageWindowProbe(monitor: monitor)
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
private struct KeyboardTriageWindowProbe: NSViewRepresentable {
    let monitor: KeyboardTriageMonitor

    func makeCoordinator() -> Coordinator { Coordinator(monitor: monitor) }

    func makeNSView(context: Context) -> KeyboardTriageProbeNSView {
        let view = KeyboardTriageProbeNSView()
        view.onWindowChange = { [weak coordinator = context.coordinator] window in
            coordinator?.attach(to: window)
        }
        return view
    }

    func updateNSView(_ nsView: KeyboardTriageProbeNSView, context: Context) {
        if let window = nsView.window { context.coordinator.attach(to: window) }
    }

    static func dismantleNSView(_ nsView: KeyboardTriageProbeNSView, coordinator: Coordinator) {
        coordinator.stop()
    }

    @MainActor
    final class Coordinator {
        private let monitor: KeyboardTriageMonitor
        init(monitor: KeyboardTriageMonitor) { self.monitor = monitor }
        func attach(to window: NSWindow?) { monitor.attach(to: window) }
        func stop() { monitor.stop() }
    }
}

private final class KeyboardTriageProbeNSView: NSView {
    var onWindowChange: (@MainActor (NSWindow?) -> Void)?

    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        onWindowChange?(window)
    }
}
#endif

// MARK: - 快捷键自定义纯值模型（Apps/macOS ShortcutCustomizationStore 与单测共用）

/// Carbon 标准修饰位（与 `cmdKey/shiftKey/optionKey/controlKey` 数值一致，不含 Fn 等高位的附加位）。
public struct ShortcutModifiers: OptionSet, Hashable, Codable, Sendable {
    public let rawValue: Int
    public init(rawValue: Int) { self.rawValue = rawValue }
    public init(from decoder: Decoder) throws { self.rawValue = try decoder.singleValueContainer().decode(Int.self) }
    public func encode(to encoder: Encoder) throws { var container = encoder.singleValueContainer(); try container.encode(rawValue) }

    public static let command = ShortcutModifiers(rawValue: 0x0100)
    public static let shift = ShortcutModifiers(rawValue: 0x0200)
    public static let option = ShortcutModifiers(rawValue: 0x0800)
    public static let control = ShortcutModifiers(rawValue: 0x1000)
    public static let standardMask: ShortcutModifiers = [.command, .shift, .option, .control]
}

/// macOS 虚拟键码（Carbon `kVK_*` 数值）与展示标签。
public enum ShortcutKey {
    public static let space = 49, k = 40, n = 45, f = 3, i = 34, t = 17, period = 47, digit1 = 18, digit2 = 19

    public static func label(for keyCode: Int) -> String {
        switch keyCode {
        case 49: return "Space"
        case 3: return "F"
        case 4: return "H"
        case 17: return "T"
        case 18: return "1"
        case 19: return "2"
        case 20: return "3"
        case 34: return "I"
        case 40: return "K"
        case 45: return "N"
        case 47: return "."
        case 0: return "A"; case 1: return "S"; case 2: return "D"; case 5: return "G"; case 6: return "Z"; case 7: return "X"
        case 8: return "C"; case 9: return "V"; case 11: return "B"; case 12: return "Q"; case 13: return "W"; case 14: return "E"
        case 15: return "R"; case 16: return "Y"; case 31: return "O"; case 32: return "U"; case 35: return "P"; case 37: return "L"
        case 38: return "J"; case 46: return "M"
        default: return "Key\(keyCode)"
        }
    }
}

public struct ShortcutBinding: Codable, Equatable, Hashable, Sendable {
    public var keyCode: Int
    public var modifiers: ShortcutModifiers

    public init(keyCode: Int, modifiers: ShortcutModifiers) {
        self.keyCode = keyCode
        self.modifiers = modifiers.intersection(.standardMask)
    }

    public init(keyCode: Int, carbonModifiers: Int) {
        self.init(keyCode: keyCode, modifiers: ShortcutModifiers(rawValue: carbonModifiers))
    }

    public var carbonModifiers: Int { modifiers.rawValue }

    /// 至少含 ⌘ / ⌃ / ⌥ 之一；仅 Shift 或无修饰键会抢走普通输入，不允许绑定。
    public var hasRequiredModifier: Bool { !modifiers.intersection([.command, .control, .option]).isEmpty }
    public var isValid: Bool { keyCode >= 0 && hasRequiredModifier }

    public var displayString: String {
        var text = ""
        if modifiers.contains(.control) { text += "⌃" }
        if modifiers.contains(.option) { text += "⌥" }
        if modifiers.contains(.shift) { text += "⇧" }
        if modifiers.contains(.command) { text += "⌘" }
        return text + ShortcutKey.label(for: keyCode)
    }
}

public enum ShortcutAction: String, CaseIterable, Identifiable, Codable, Sendable {
    case quickAsk, openOmnibar, newSession, stopGeneration, openTaskCenter
    case findInSession, focusSearch, toggleInspector, switchToBot, switchToWeb

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .quickAsk: return "全局速问"
        case .openOmnibar: return "全局 Omnibar"
        case .newSession: return "新建会话"
        case .stopGeneration: return "停止生成"
        case .openTaskCenter: return "任务中心"
        case .findInSession: return "在当前会话查找"
        case .focusSearch: return "聚焦会话搜索"
        case .toggleInspector: return "显示 / 隐藏成果区"
        case .switchToBot: return "切换到 Bot"
        case .switchToWeb: return "切换到 Web"
        }
    }

    /// 仅「全局速问」需要 Carbon 全局热键；其余为窗口内局部快捷键。
    public var isGlobalHotKey: Bool { self == .quickAsk }

    /// 默认绑定与现有 `Commands.swift` / `GlobalHotKeyManager` 一致；设置页重置即回到此值。
    public var defaultBinding: ShortcutBinding {
        switch self {
        case .quickAsk: return ShortcutBinding(keyCode: ShortcutKey.space, modifiers: [.option])
        case .openOmnibar: return ShortcutBinding(keyCode: ShortcutKey.k, modifiers: [.command])
        case .newSession: return ShortcutBinding(keyCode: ShortcutKey.n, modifiers: [.command])
        case .stopGeneration: return ShortcutBinding(keyCode: ShortcutKey.period, modifiers: [.command])
        case .openTaskCenter: return ShortcutBinding(keyCode: ShortcutKey.t, modifiers: [.command, .shift])
        case .findInSession: return ShortcutBinding(keyCode: ShortcutKey.f, modifiers: [.command])
        case .focusSearch: return ShortcutBinding(keyCode: ShortcutKey.f, modifiers: [.command, .option])
        case .toggleInspector: return ShortcutBinding(keyCode: ShortcutKey.i, modifiers: [.command, .option])
        case .switchToBot: return ShortcutBinding(keyCode: ShortcutKey.digit1, modifiers: [.command])
        case .switchToWeb: return ShortcutBinding(keyCode: ShortcutKey.digit2, modifiers: [.command])
        }
    }

    public static var defaultBindings: [ShortcutAction: ShortcutBinding] {
        var result: [ShortcutAction: ShortcutBinding] = [:]
        for action in allCases { result[action] = action.defaultBinding }
        return result
    }
}

/// 系统符号热键条目（由 macOS 壳层从 `HotKeyConflictProbe.enabledSymbolicHotKeys()` 映射而来）。
public struct ShortcutSystemHotKey: Equatable, Sendable {
    public let keyCode: Int
    public let carbonModifiers: Int

    public init(keyCode: Int, carbonModifiers: Int) {
        self.keyCode = keyCode
        self.carbonModifiers = carbonModifiers
    }
}

public enum ShortcutConflict: Equatable, Sendable {
    case none
    case missingModifier
    case systemReserved
    case blockedBySystem
    case duplicate(ShortcutAction)
}

/// 快捷键冲突判定纯值策略（与 `HotKeyConflictProbe` 同口径，兼容 Carbon 位与 NSEvent 位两种 plist 原始值）。
public enum ShortcutConflictPolicy {
    public static let standardModifierMask = 0x0100 | 0x0200 | 0x0800 | 0x1000
    public static let nsEventModifierMask = (1 << 20) | (1 << 19) | (1 << 18) | (1 << 17)

    public static func nsEventModifiers(fromCarbon modifiers: Int) -> Int {
        var result = 0
        if modifiers & 0x0100 != 0 { result |= 1 << 20 }
        if modifiers & 0x0200 != 0 { result |= 1 << 17 }
        if modifiers & 0x0800 != 0 { result |= 1 << 19 }
        if modifiers & 0x1000 != 0 { result |= 1 << 18 }
        return result
    }

    public static func conflictsWithSystemSymbolicHotKey(
        _ binding: ShortcutBinding,
        systemHotKeys: [ShortcutSystemHotKey]
    ) -> Bool {
        let targetCarbon = binding.carbonModifiers & standardModifierMask
        let targetNSEvent = nsEventModifiers(fromCarbon: targetCarbon)
        for entry in systemHotKeys where entry.keyCode == binding.keyCode {
            if entry.carbonModifiers & standardModifierMask == targetCarbon { return true }
            if entry.carbonModifiers & nsEventModifierMask == targetNSEvent { return true }
        }
        return false
    }

    public static func conflict(
        for binding: ShortcutBinding,
        action: ShortcutAction,
        allBindings: [ShortcutAction: ShortcutBinding],
        systemHotKeys: [ShortcutSystemHotKey]? = nil,
        optionOnlyBlockedBySandbox: Bool = false
    ) -> ShortcutConflict {
        guard binding.isValid else { return .missingModifier }
        if let systemHotKeys, conflictsWithSystemSymbolicHotKey(binding, systemHotKeys: systemHotKeys) {
            return .systemReserved
        }
        if optionOnlyBlockedBySandbox { return .blockedBySystem }
        for other in ShortcutAction.allCases where other != action {
            if allBindings[other] == binding { return .duplicate(other) }
        }
        return .none
    }
}

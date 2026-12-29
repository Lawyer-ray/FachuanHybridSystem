#if os(macOS)
import AppKit
import Foundation
import Observation
import SwiftUI
import FachuanKit
import FachuanKitUI

/// MAC-04：用户自定义快捷键存储（全局速问默认 ⌥Space + 核心局部快捷键）。
///
/// 纯值 `ShortcutBinding` / `ShortcutConflictPolicy` 放在 FachuanKitUI（可被 FachuanKitTests 直接覆盖）；
/// 本文件只负责 `UserDefaults` 持久化（键前缀 `fachuan.shortcut.*`）、`HotKeyConflictProbe` / `NSEvent`
/// 冲突探测与 `@Observable` 状态。默认绑定与现有 `Commands.swift` / `GlobalHotKeyManager` 一致，重置即回默认。
@MainActor
@Observable
final class ShortcutCustomizationStore {
    static let keyPrefix = "fachuan.shortcut."
    static let shared = ShortcutCustomizationStore()

    private let defaults: UserDefaults
    private(set) var overrides: [ShortcutAction: ShortcutBinding] = [:]
    private(set) var lastConflict: ShortcutConflict?

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        loadOverrides()
    }

    /// 生效键位：有合法覆盖用覆盖，否则回默认。
    func binding(for action: ShortcutAction) -> ShortcutBinding {
        overrides[action] ?? action.defaultBinding
    }

    /// 供 `Commands.swift` 动态绑定菜单栏快捷键（实时反映设置页自定义键位）。
    func keyboardShortcut(for action: ShortcutAction) -> KeyboardShortcut {
        let b = binding(for: action)
        var mods: EventModifiers = []
        if b.modifiers.contains(.command) { mods.insert(.command) }
        if b.modifiers.contains(.shift) { mods.insert(.shift) }
        if b.modifiers.contains(.option) { mods.insert(.option) }
        if b.modifiers.contains(.control) { mods.insert(.control) }
        return KeyboardShortcut(Self.keyEquivalent(for: b.keyCode), modifiers: mods)
    }

    private static func keyEquivalent(for keyCode: Int) -> KeyEquivalent {
        switch keyCode {
        case 49: return .space
        case 47: return KeyEquivalent(".")
        case 18: return KeyEquivalent("1")
        case 19: return KeyEquivalent("2")
        case 20: return KeyEquivalent("3")
        default:
            let label = ShortcutKey.label(for: keyCode).lowercased()
            if label.count == 1, let ch = label.first { return KeyEquivalent(ch) }
            return KeyEquivalent("k")
        }
    }

    func effectiveBindings() -> [ShortcutAction: ShortcutBinding] {
        var result = ShortcutAction.defaultBindings
        for (action, binding) in overrides { result[action] = binding }
        return result
    }

    func isCustomized(_ action: ShortcutAction) -> Bool {
        guard let override = overrides[action] else { return false }
        return override != action.defaultBinding
    }

    /// 校验并写入：冲突时拒绝覆盖旧值并返回冲突原因；成功返回 `.none`。
    @discardableResult
    func setBinding(_ binding: ShortcutBinding, for action: ShortcutAction) -> ShortcutConflict {
        let conflict = Self.evaluate(
            binding,
            for: action,
            allBindings: effectiveBindings(),
            systemHotKeys: Self.currentSystemHotKeys()
        )
        lastConflict = conflict
        guard conflict == .none else { return conflict }
        overrides[action] = binding
        persist(binding, for: action)
        if action == .quickAsk {
            GlobalHotKeyManager.shared.retryRegistration()
        }
        return .none
    }

    /// 恢复单个动作的默认键位（删除对应 `fachuan.shortcut.*` 覆盖）。
    func reset(_ action: ShortcutAction) {
        overrides.removeValue(forKey: action)
        defaults.removeObject(forKey: Self.storageKey(for: action))
        lastConflict = nil
        if action == .quickAsk {
            GlobalHotKeyManager.shared.retryRegistration()
        }
    }

    /// 恢复全部默认（清除所有 `fachuan.shortcut.*` 覆盖）。
    func resetAll() {
        for action in ShortcutAction.allCases {
            defaults.removeObject(forKey: Self.storageKey(for: action))
        }
        overrides.removeAll()
        lastConflict = nil
        GlobalHotKeyManager.shared.retryRegistration()
    }

    /// 系统符号热键探测：读 `HotKeyConflictProbe.enabledSymbolicHotKeys()`；nil 表示系统未给出结果。
    static func currentSystemHotKeys() -> [ShortcutSystemHotKey]? {
        HotKeyConflictProbe.enabledSymbolicHotKeys()?.map {
            ShortcutSystemHotKey(keyCode: $0.keyCode, carbonModifiers: $0.carbonModifiers)
        }
    }

    /// 纯值校验入口：系统保留冲突 + 沙盒 Option 限制 + 重复绑定 + 缺修饰键。
    static func evaluate(
        _ binding: ShortcutBinding,
        for action: ShortcutAction,
        allBindings: [ShortcutAction: ShortcutBinding],
        systemHotKeys: [ShortcutSystemHotKey]?
    ) -> ShortcutConflict {
        let optionOnlyBlocked = action.isGlobalHotKey
            && HotKeyConflictProbe.isBlockedBySandboxOptionBug(carbonModifiers: binding.carbonModifiers)
        return ShortcutConflictPolicy.conflict(
            for: binding,
            action: action,
            allBindings: allBindings,
            systemHotKeys: systemHotKeys,
            optionOnlyBlockedBySandbox: optionOnlyBlocked
        )
    }

    /// 设置页录制器：把 `NSEvent.keyDown` 转成纯值 `ShortcutBinding`（冲突判定统一走 `setBinding`）。
    static func binding(from event: NSEvent) -> ShortcutBinding {
        let flags = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
        var modifiers: ShortcutModifiers = []
        if flags.contains(.command) { modifiers.insert(.command) }
        if flags.contains(.option) { modifiers.insert(.option) }
        if flags.contains(.control) { modifiers.insert(.control) }
        if flags.contains(.shift) { modifiers.insert(.shift) }
        return ShortcutBinding(keyCode: Int(event.keyCode), modifiers: modifiers)
    }

    static func conflictMessage(_ conflict: ShortcutConflict) -> String? {
        switch conflict {
        case .none: return nil
        case .missingModifier: return "请至少包含 ⌘、⌃ 或 ⌥ 之一"
        case .systemReserved: return "与系统保留快捷键冲突"
        case .blockedBySystem: return "系统限制：macOS 15.0 / 15.1 沙盒下仅 Option 的全局热键不可用"
        case .duplicate(let other): return "与「\(other.title)」重复"
        }
    }

    private static func storageKey(for action: ShortcutAction) -> String {
        keyPrefix + action.rawValue
    }

    private func persist(_ binding: ShortcutBinding, for action: ShortcutAction) {
        guard let data = try? JSONEncoder().encode(binding) else { return }
        defaults.set(data, forKey: Self.storageKey(for: action))
    }

    private func loadOverrides() {
        var loaded: [ShortcutAction: ShortcutBinding] = [:]
        for action in ShortcutAction.allCases {
            guard let data = defaults.data(forKey: Self.storageKey(for: action)),
                  let binding = try? JSONDecoder().decode(ShortcutBinding.self, from: data),
                  binding.isValid else { continue }
            loaded[action] = binding
        }
        overrides = loaded
    }
}
#endif

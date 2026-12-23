#if os(macOS)
import Carbon.HIToolbox
import Foundation

/// macOS 全局热键冲突预检与注册结果分类（只读，不注册热键）。
public enum HotKeyConflictProbe {
    /// 本仓固定的全局热键：⌥Space。
    public static let targetKeyCode = Int(kVK_Space)
    public static let targetCarbonModifiers = Int(optionKey)
    /// 只比较四个标准修饰键位，忽略 Fn（0x20000）等附加位。
    public static let standardModifierMask = Int(cmdKey | shiftKey | optionKey | controlKey)
    /// `CopySymbolicHotKeys` 返回的修饰位单位在 Apple 头文件里未写明：
    /// OSS 实践按 Carbon 位（cmd=0x100 / option=0x800）解读，而本机
    /// `com.apple.symbolichotkeys` plist 原始值是 NSEvent 位（cmd=1<<20 / option=1<<19）。
    /// 这里两种位宽都识别，避免单位不符时预检静默永不命中。
    public static let nsEventModifierMask = (1 << 20) | (1 << 19) | (1 << 18) | (1 << 17)

    public struct SymbolicHotKey: Equatable, Sendable {
        public let keyCode: Int
        public let carbonModifiers: Int

        public init(keyCode: Int, carbonModifiers: Int) {
            self.keyCode = keyCode
            self.carbonModifiers = carbonModifiers
        }
    }

    /// Carbon `RegisterEventHotKey` 的结果分类（与 UI 状态解耦，便于单测）。
    public enum RegistrationOutcome: Equatable, Sendable {
        case active
        /// `eventHotKeyExistsErr (-9878)`：同进程重复注册，或双方都使用 `kEventHotKeyExclusive`。
        /// 跨进程的非独占同键注册不会返回该错误（CarbonEventsCore.h）。
        case registrationConflict
        case failed(OSStatus)
    }

    /// 把 `RegisterEventHotKey` 的 `OSStatus` 归类；`failed` 兜底保留原始错误码。
    public static func classifyRegistration(_ status: OSStatus) -> RegistrationOutcome {
        if status == noErr { return .active }
        if status == OSStatus(eventHotKeyExistsErr) { return .registrationConflict }
        return .failed(status)
    }

    /// 读取当前已启用的系统符号热键（Spotlight、输入源切换等）。
    /// 返回 nil 表示系统未给出结果（不要把 nil 当成「无冲突」）。
    public static func enabledSymbolicHotKeys() -> [SymbolicHotKey]? {
        var shortcutsUnmanaged: Unmanaged<CFArray>?
        guard CopySymbolicHotKeys(&shortcutsUnmanaged) == noErr,
              let shortcuts = shortcutsUnmanaged?.takeRetainedValue() as? [[String: Any]] else {
            return nil
        }
        return shortcuts.compactMap { entry in
            guard (entry[kHISymbolicHotKeyEnabled] as? Bool) == true,
                  let keyCode = entry[kHISymbolicHotKeyCode] as? Int,
                  let carbonModifiers = entry[kHISymbolicHotKeyModifiers] as? Int else {
                return nil
            }
            return SymbolicHotKey(keyCode: keyCode, carbonModifiers: carbonModifiers)
        }
    }

    /// 已启用的系统符号热键里是否有与目标组合（keyCode + 4 个标准修饰键）相同的条目。
    /// 同时接受 Carbon 位与 NSEvent 位的原始值（见 `nsEventModifierMask` 注释）。
    public static func hasEnabledSymbolicConflict(
        keyCode: Int = targetKeyCode,
        carbonModifiers: Int = targetCarbonModifiers,
        in symbolicHotKeys: [SymbolicHotKey]
    ) -> Bool {
        let targetCarbon = carbonModifiers & standardModifierMask
        let targetNSEvent = nsEventModifiers(fromCarbon: targetCarbon)
        return symbolicHotKeys.contains { entry in
            guard entry.keyCode == keyCode else { return false }
            if entry.carbonModifiers & standardModifierMask == targetCarbon { return true }
            if entry.carbonModifiers & nsEventModifierMask == targetNSEvent { return true }
            return false
        }
    }

    /// Carbon 标准修饰位 → NSEvent.ModifierFlags 位（用于兼容 plist 原始单位）。
    static func nsEventModifiers(fromCarbon modifiers: Int) -> Int {
        var result = 0
        if modifiers & Int(cmdKey) != 0 { result |= 1 << 20 }
        if modifiers & Int(shiftKey) != 0 { result |= 1 << 17 }
        if modifiers & Int(optionKey) != 0 { result |= 1 << 19 }
        if modifiers & Int(controlKey) != 0 { result |= 1 << 18 }
        return result
    }

    public static var isSandboxed: Bool {
        ProcessInfo.processInfo.environment["APP_SANDBOX_CONTAINER_ID"] != nil
    }

    /// 沙盒 App 在 macOS 15.0/15.1 上，仅 Option 的组合键会被系统拒绝
    /// （依据 KeyboardShortcuts 源码注释；更高版本是否修复未在本机验证）。
    public static func isBlockedBySandboxOptionBug(
        carbonModifiers: Int = targetCarbonModifiers,
        isSandboxed: Bool = HotKeyConflictProbe.isSandboxed,
        osVersion: OperatingSystemVersion = ProcessInfo.processInfo.operatingSystemVersion
    ) -> Bool {
        guard isSandboxed,
              osVersion.majorVersion == 15,
              osVersion.minorVersion == 0 || osVersion.minorVersion == 1 else {
            return false
        }
        let modifiers = carbonModifiers & standardModifierMask
        guard modifiers & Int(optionKey) == Int(optionKey) else { return false }
        return modifiers & Int(cmdKey | controlKey) == 0
    }
}
#endif

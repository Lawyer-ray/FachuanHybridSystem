#if os(macOS)
import AppKit
import Carbon.HIToolbox
import Foundation
import Observation
import FachuanKit

/// macOS 全局热键管理器（默认 `⌥Space`，零第三方依赖，基于系统 Carbon `RegisterEventHotKey`）。
@MainActor
@Observable
final class GlobalHotKeyManager {
    /// 设置页权限行热键回显三态：未启用 / 已注册 / 注册失败（W27-06，`SettingsPermissionState` 依赖它）。
    enum RegistrationState: Equatable, Sendable {
        case disabled
        case registered
        case failed(OSStatus)

        var permissionState: SettingsPermissionState {
            switch self {
            case .disabled: return .disabled
            case .registered: return .enabled
            case .failed: return .failed
            }
        }
    }

    /// 注册结果（只描述 Carbon 注册与系统限制，不包含 Toggle 开关值）。
    enum Registration: Equatable, Sendable {
        case disabled
        case active
        /// Carbon `eventHotKeyExistsErr (-9878)`：同进程重复注册，或双方 `kEventHotKeyExclusive`。
        /// 不是「被其他应用占用」——跨进程非独占同键注册不会报错（CarbonEventsCore.h）。
        case registrationConflict
        case failed(OSStatus)
        case blockedBySystem
    }

    /// 供设置页「全局热键状态」行显示的完整状态。
    struct Status: Equatable, Sendable {
        var registration: Registration = .disabled
        /// 系统符号热键（含输入源切换等）是否也占用 ⌥Space。
        var symbolicConflict = false
        /// 本次预检是否成功读到系统符号热键表（false = 读取失败，不能断言无冲突）。
        var symbolicProbeAvailable = true
    }

    static let shared = GlobalHotKeyManager()

    /// 权限行状态：与 `status.registration` 由 `setRegistration` 同步维护，不单独赋值。
    private(set) var registrationState: RegistrationState = .disabled
    private(set) var status = Status()
    /// 最近一次检测/注册尝试时间（设置页状态行展示）。
    private(set) var lastCheckedAt: Date?

    @ObservationIgnored private var hotKeyRef: EventHotKeyRef?
    @ObservationIgnored private var eventHandlerRef: EventHandlerRef?
    @ObservationIgnored private var onTrigger: (@MainActor () -> Void)?
    private let signature: OSType = 0x4643_484B // 'FCHK'
    private let hotKeyIDValue: UInt32 = 1

    func configure(enabled: Bool, onTrigger: @escaping @MainActor () -> Void) {
        self.onTrigger = onTrigger
        if enabled {
            registerOptionSpace()
        } else {
            unregister()
            setDisabledStatus()
        }
    }

    /// 设置页「重新检测」与打开设置页时调用：重读系统符号热键；未注册时重试注册。
    /// 已注册（`.active`）时只刷新符号热键预检，不注销再注册，避免速问窗瞬断。
    func recheck(enabled: Bool) {
        guard enabled else {
            unregister()
            setDisabledStatus()
            return
        }
        if status.registration == .active {
            refreshSymbolicProbe()
            lastCheckedAt = Date()
            return
        }
        registerOptionSpace()
    }

    private func refreshSymbolicProbe() {
        if let systemShortcuts = HotKeyConflictProbe.enabledSymbolicHotKeys() {
            status.symbolicProbeAvailable = true
            status.symbolicConflict = HotKeyConflictProbe.hasEnabledSymbolicConflict(in: systemShortcuts)
        } else {
            status.symbolicProbeAvailable = false
            status.symbolicConflict = false
        }
    }

    /// 唯一状态写入口：同时刷新 `status.registration` 与 W27-06 权限行用的 `registrationState`。
    private func setRegistration(_ registration: Registration) {
        status.registration = registration
        registrationState = Self.registrationState(for: registration)
    }

    private func setDisabledStatus() {
        status = Status()
        setRegistration(.disabled)
        lastCheckedAt = Date()
    }

    private static func registrationState(for registration: Registration) -> RegistrationState {
        switch registration {
        case .disabled: return .disabled
        case .active: return .registered
        case .registrationConflict: return .failed(OSStatus(eventHotKeyExistsErr))
        case .failed(let code): return .failed(code)
        // 系统限制导致注册失败：权限行只需知道失败，具体原因由状态行（hotKeyDetail）给出。
        case .blockedBySystem: return .failed(OSStatus(paramErr))
        }
    }

    func registerOptionSpace() {
        unregister()
        lastCheckedAt = Date()
        refreshSymbolicProbe()

        let binding = ShortcutCustomizationStore.shared.binding(for: .quickAsk)
        let activeKeyCode = UInt32(binding.keyCode)
        let activeModifiers = UInt32(binding.carbonModifiers)

        if HotKeyConflictProbe.isBlockedBySandboxOptionBug(carbonModifiers: Int(activeModifiers)) {
            setRegistration(.blockedBySystem)
            FachuanLog.record(.global_hotkey_blocked_by_system, level: .warning, metadata: [
                "shortcut": binding.displayString
            ])
            return
        }

        var eventType = EventTypeSpec(
            eventClass: OSType(kEventClassKeyboard),
            eventKind: UInt32(kEventHotKeyPressed)
        )
        let selfPtr = Unmanaged.passUnretained(self).toOpaque()
        let handlerStatus = InstallEventHandler(
            GetApplicationEventTarget(),
            { _, event, userData in
                guard let userData, let event else { return OSStatus(eventNotHandledErr) }
                var hotKeyID = EventHotKeyID()
                let err = GetEventParameter(
                    event,
                    EventParamName(kEventParamDirectObject),
                    EventParamType(typeEventHotKeyID),
                    nil,
                    MemoryLayout<EventHotKeyID>.size,
                    nil,
                    &hotKeyID
                )
                guard err == noErr else { return err }
                let manager = Unmanaged<GlobalHotKeyManager>.fromOpaque(userData).takeUnretainedValue()
                Task { @MainActor in
                    manager.handleHotKey(id: hotKeyID.id)
                }
                return noErr
            },
            1,
            &eventType,
            selfPtr,
            &eventHandlerRef
        )
        guard handlerStatus == noErr else {
            setRegistration(.failed(handlerStatus))
            FachuanLog.record(.global_hotkey_handler_failed, level: .warning, metadata: [
                "status": "\(handlerStatus)"
            ])
            unregister()
            return
        }

        let hkID = EventHotKeyID(signature: signature, id: hotKeyIDValue)
        let regStatus = RegisterEventHotKey(
            activeKeyCode,
            activeModifiers,
            hkID,
            GetApplicationEventTarget(),
            0,
            &hotKeyRef
        )
        switch HotKeyConflictProbe.classifyRegistration(regStatus) {
        case .active:
            setRegistration(.active)
            FachuanLog.record(.global_hotkey_registered, level: .info, metadata: [
                "shortcut": binding.displayString,
                "symbolic_conflict": "\(status.symbolicConflict)",
                "symbolic_probe_available": "\(status.symbolicProbeAvailable)"
            ])
        case .registrationConflict:
            setRegistration(.registrationConflict)
            unregister()
            FachuanLog.record(.global_hotkey_conflict, level: .warning, metadata: [
                "shortcut": binding.displayString,
                "status": "\(regStatus)",
                "symbolic_conflict": "\(status.symbolicConflict)"
            ])
        case .failed(let code):
            setRegistration(.failed(code))
            unregister()
            FachuanLog.record(.global_hotkey_register_failed, level: .warning, metadata: [
                "shortcut": binding.displayString,
                "status": "\(regStatus)"
            ])
        }
    }

    /// 设置页「重试注册」：保留原触发回调，重新尝试登记 `⌥Space`。
    func retryRegistration() {
        guard onTrigger != nil else { return }
        registerOptionSpace()
    }

    /// 只释放 Carbon 句柄，不改状态；状态由调用方经 `setRegistration` / `setDisabledStatus` 维护。
    func unregister() {
        if let hotKeyRef {
            UnregisterEventHotKey(hotKeyRef)
            self.hotKeyRef = nil
        }
        if let eventHandlerRef {
            RemoveEventHandler(eventHandlerRef)
            self.eventHandlerRef = nil
        }
    }

    private func handleHotKey(id: UInt32) {
        guard id == hotKeyIDValue else { return }
        onTrigger?()
    }
}
#endif

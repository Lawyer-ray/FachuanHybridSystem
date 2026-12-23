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
    /// 设置页热键回显三态：未启用 / 已注册 / 注册失败（被占用或 handler 安装失败）。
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

    static let shared = GlobalHotKeyManager()

    private(set) var registrationState: RegistrationState = .disabled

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
        }
    }

    func registerOptionSpace() {
        unregister()
        var eventType = EventTypeSpec(
            eventClass: OSType(kEventClassKeyboard),
            eventKind: UInt32(kEventHotKeyPressed)
        )
        let selfPtr = Unmanaged.passUnretained(self).toOpaque()
        let status = InstallEventHandler(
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
        guard status == noErr else {
            registrationState = .failed(status)
            FachuanLog.record(.global_hotkey_handler_failed, level: .warning, metadata: [
                "status": "\(status)"
            ])
            return
        }

        let hkID = EventHotKeyID(signature: signature, id: hotKeyIDValue)
        let regStatus = RegisterEventHotKey(
            UInt32(kVK_Space),
            UInt32(optionKey),
            hkID,
            GetApplicationEventTarget(),
            0,
            &hotKeyRef
        )
        if regStatus == noErr {
            registrationState = .registered
            FachuanLog.record(.global_hotkey_registered, level: .info, metadata: [
                "shortcut": "option+space"
            ])
        } else {
            registrationState = .failed(regStatus)
            FachuanLog.record(.global_hotkey_register_failed, level: .warning, metadata: [
                "status": "\(regStatus)"
            ])
        }
    }

    /// 设置页「重试注册」：保留原触发回调，重新尝试登记 `⌥Space`。
    func retryRegistration() {
        guard onTrigger != nil else { return }
        registerOptionSpace()
    }

    func unregister() {
        if let hotKeyRef {
            UnregisterEventHotKey(hotKeyRef)
            self.hotKeyRef = nil
        }
        if let eventHandlerRef {
            RemoveEventHandler(eventHandlerRef)
            self.eventHandlerRef = nil
        }
        registrationState = .disabled
    }

    private func handleHotKey(id: UInt32) {
        guard id == hotKeyIDValue else { return }
        onTrigger?()
    }
}
#endif

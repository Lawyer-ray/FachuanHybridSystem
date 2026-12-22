#if os(macOS)
import AppKit
import Carbon.HIToolbox
import Foundation
import FachuanKit

/// macOS 全局热键管理器（默认 `⌥Space`，零第三方依赖，基于系统 Carbon `RegisterEventHotKey`）。
@MainActor
final class GlobalHotKeyManager {
    static let shared = GlobalHotKeyManager()

    private var hotKeyRef: EventHotKeyRef?
    private var eventHandlerRef: EventHandlerRef?
    private var onTrigger: (@MainActor () -> Void)?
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
            FachuanLog.record(.ecosystem, level: .warning, event: "global_hotkey_handler_failed", metadata: [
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
            FachuanLog.record(.ecosystem, level: .info, event: "global_hotkey_registered", metadata: [
                "shortcut": "option+space"
            ])
        } else {
            FachuanLog.record(.ecosystem, level: .warning, event: "global_hotkey_register_failed", metadata: [
                "status": "\(regStatus)"
            ])
        }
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
    }

    private func handleHotKey(id: UInt32) {
        guard id == hotKeyIDValue else { return }
        onTrigger?()
    }
}
#endif

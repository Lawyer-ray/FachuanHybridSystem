#if os(macOS)
import AppKit
import AVFoundation
import EventKit
import Foundation
import Observation
import SafariServices
import Speech
import UserNotifications

/// 设置页权限回显状态：三态（已允许 / 已拒绝 / 未询问）+ 系统限制、未启用、注册失败。
enum SettingsPermissionState: Equatable, Sendable {
    case allowed
    case enabled
    case notDetermined
    case denied
    case restricted
    case disabled
    case failed

    var label: String {
        switch self {
        case .allowed: return "已允许"
        case .enabled: return "已启用"
        case .notDetermined: return "未询问"
        case .denied: return "已拒绝"
        case .restricted: return "受系统限制"
        case .disabled: return "未启用"
        case .failed: return "注册失败"
        }
    }

    var isGranted: Bool {
        self == .allowed || self == .enabled
    }
}

extension SettingsPermissionState {
    static func notification(
        status: UNAuthorizationStatus,
        alertSetting: UNNotificationSetting
    ) -> SettingsPermissionState {
        switch status {
        case .notDetermined:
            return .notDetermined
        case .denied:
            return .denied
        case .authorized, .provisional:
            return alertSetting == .enabled ? .allowed : .disabled
        @unknown default:
            return .denied
        }
    }

    /// 在非隔离上下文内完成 `UNNotificationSettings` 的读取与映射，只把 Sendable 的
    /// `SettingsPermissionState` 送回 `@MainActor`，避免 Swift 6 严格并发下跨隔离传递
    /// 非 Sendable 的 `UNNotificationSettings`。
    nonisolated static func currentNotification() async -> SettingsPermissionState {
        let settings = await UNUserNotificationCenter.current().notificationSettings()
        return notification(
            status: settings.authorizationStatus,
            alertSetting: settings.alertSetting
        )
    }

    static func microphone(_ status: AVAuthorizationStatus) -> SettingsPermissionState {
        switch status {
        case .authorized: return .allowed
        case .denied: return .denied
        case .restricted: return .restricted
        case .notDetermined: return .notDetermined
        @unknown default: return .denied
        }
    }

    static func speech(_ status: SFSpeechRecognizerAuthorizationStatus) -> SettingsPermissionState {
        switch status {
        case .authorized: return .allowed
        case .denied: return .denied
        case .restricted: return .restricted
        case .notDetermined: return .notDetermined
        @unknown default: return .denied
        }
    }

    static func eventKit(_ status: EKAuthorizationStatus) -> SettingsPermissionState {
        switch status {
        case .fullAccess, .writeOnly, .authorized: return .allowed
        case .denied: return .denied
        case .restricted: return .restricted
        case .notDetermined: return .notDetermined
        @unknown default: return .denied
        }
    }

    nonisolated static func currentSafariExtension(identifier: String) async -> SettingsPermissionState {
        await withCheckedContinuation { continuation in
            SFSafariExtensionManager.getStateOfSafariExtension(withIdentifier: identifier) { state, error in
                if error != nil {
                    continuation.resume(returning: .disabled)
                } else {
                    continuation.resume(returning: state?.isEnabled == true ? .enabled : .disabled)
                }
            }
        }
    }
}

/// 权限状态探测 seam：默认走系统 API，测试可注入假值且不触发系统授权框。
struct SettingsPermissionProbes: Sendable {
    static let safariExtensionIdentifier = "top.xlaw.fachuan.mac.safari-extension"

    var notification: @MainActor @Sendable () async -> SettingsPermissionState
    var microphone: @MainActor @Sendable () -> SettingsPermissionState
    var speech: @MainActor @Sendable () -> SettingsPermissionState
    var calendars: @MainActor @Sendable () -> SettingsPermissionState
    var reminders: @MainActor @Sendable () -> SettingsPermissionState
    var safariExtension: @MainActor @Sendable () async -> SettingsPermissionState

    init(
        notification: @escaping @MainActor @Sendable () async -> SettingsPermissionState,
        microphone: @escaping @MainActor @Sendable () -> SettingsPermissionState,
        speech: @escaping @MainActor @Sendable () -> SettingsPermissionState,
        calendars: @escaping @MainActor @Sendable () -> SettingsPermissionState = {
            SettingsPermissionState.eventKit(EKEventStore.authorizationStatus(for: .event))
        },
        reminders: @escaping @MainActor @Sendable () -> SettingsPermissionState = {
            SettingsPermissionState.eventKit(EKEventStore.authorizationStatus(for: .reminder))
        },
        safariExtension: @escaping @MainActor @Sendable () async -> SettingsPermissionState = {
            await SettingsPermissionState.currentSafariExtension(identifier: SettingsPermissionProbes.safariExtensionIdentifier)
        }
    ) {
        self.notification = notification
        self.microphone = microphone
        self.speech = speech
        self.calendars = calendars
        self.reminders = reminders
        self.safariExtension = safariExtension
    }

    static let system = SettingsPermissionProbes(
        notification: {
            await SettingsPermissionState.currentNotification()
        },
        microphone: {
            SettingsPermissionState.microphone(AVCaptureDevice.authorizationStatus(for: .audio))
        },
        speech: {
            SettingsPermissionState.speech(SFSpeechRecognizer.authorizationStatus())
        }
    )
}

/// 系统设置深链（macOS 13+ 系统设置扩展 URL）。
enum SettingsSystemSettingsLink {
    static var notifications: URL? {
        let id = Bundle.main.bundleIdentifier ?? "top.xlaw.fachuan.mac"
        return URL(string: "x-apple.systempreferences:com.apple.Notifications-Settings.extension?id=\(id)")
    }
    static let microphone = URL(
        string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone"
    )
    static let speech = URL(
        string: "x-apple.systempreferences:com.apple.preference.security?Privacy_SpeechRecognition"
    )
    static let calendars = URL(
        string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Calendars"
    )
    static let reminders = URL(
        string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Reminders"
    )
    static let keyboard = URL(string: "x-apple.systempreferences:com.apple.Keyboard-Settings.extension")

    @MainActor
    static func open(_ url: URL?) {
        guard let url else { return }
        NSWorkspace.shared.open(url)
    }

    @MainActor
    static func openSafariExtensionPreferences() {
        SFSafariApplication.showPreferencesForExtension(
            withIdentifier: SettingsPermissionProbes.safariExtensionIdentifier
        ) { _ in }
    }
}

/// 设置页权限回显模型：打开设置页、回到前台、授权请求结束后刷新；
/// 通知状态为异步查询，麦克风 / 听写为同步查询。
@MainActor
@Observable
final class SettingsPermissionMonitor {
    private(set) var notification: SettingsPermissionState = .notDetermined
    private(set) var microphone: SettingsPermissionState = .notDetermined
    private(set) var speech: SettingsPermissionState = .notDetermined
    private(set) var calendars: SettingsPermissionState = .notDetermined
    private(set) var reminders: SettingsPermissionState = .notDetermined
    private(set) var safariExtension: SettingsPermissionState = .disabled
    private(set) var notificationNotice: String?

    @ObservationIgnored private let probes: SettingsPermissionProbes

    init(probes: SettingsPermissionProbes = .system) {
        self.probes = probes
    }

    func refresh() async {
        notification = await probes.notification()
        microphone = probes.microphone()
        speech = probes.speech()
        calendars = probes.calendars()
        reminders = probes.reminders()
        safariExtension = await probes.safariExtension()
        if notification.isGranted {
            notificationNotice = nil
        }
    }

    func requestCalendars() async {
        _ = try? await Self.requestEventKitAccess(for: .event)
        await refresh()
    }

    func requestReminders() async {
        _ = try? await Self.requestEventKitAccess(for: .reminder)
        await refresh()
    }

    func requestNotification() async {
        notificationNotice = nil
        do {
            let granted = try await Self.requestNotificationAccess()
            await refresh()
            if !granted && notification == .notDetermined {
                notificationNotice = "系统未弹出通知授权框（若为本地未签名构建会受 macOS 限制），可点右侧打开系统设置检查。"
            }
        } catch {
            await refresh()
            notificationNotice = "请求通知权限失败：\(error.localizedDescription)"
        }
    }

    func requestMicrophone() async {
        _ = await Self.requestAudioAccess()
        await refresh()
    }

    func requestSpeech() async {
        _ = await Self.requestSpeechAccess()
        await refresh()
    }

    nonisolated private static func requestNotificationAccess() async throws -> Bool {
        try await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge])
    }

    nonisolated private static func requestAudioAccess() async -> Bool {
        await AVCaptureDevice.requestAccess(for: .audio)
    }

    nonisolated private static func requestSpeechAccess() async -> SFSpeechRecognizerAuthorizationStatus {
        await withCheckedContinuation {
            (continuation: CheckedContinuation<SFSpeechRecognizerAuthorizationStatus, Never>) in
            SFSpeechRecognizer.requestAuthorization { status in
                continuation.resume(returning: status)
            }
        }
    }

    nonisolated private static func requestEventKitAccess(for entity: EKEntityType) async throws -> Bool {
        let store = EKEventStore()
        if entity == .event {
            return try await store.requestFullAccessToEvents()
        } else {
            return try await store.requestFullAccessToReminders()
        }
    }
}
#endif

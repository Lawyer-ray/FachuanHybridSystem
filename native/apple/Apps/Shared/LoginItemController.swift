#if os(macOS)
import Foundation
import Observation
import ServiceManagement

/// 登录项服务抽象：生产走 `SMAppService.mainApp`，单测注入替身，绝不触碰真实系统登录项。
@MainActor
protocol LoginItemService: AnyObject {
    var status: SMAppService.Status { get }
    func register() throws
    func unregister() throws
    func openSystemSettingsLoginItems()
}

/// 系统实现（macOS 13+；本仓 macOS 部署目标 14.0）。
@MainActor
final class SystemLoginItemService: LoginItemService {
    var status: SMAppService.Status { SMAppService.mainApp.status }

    func register() throws {
        try SMAppService.mainApp.register()
    }

    func unregister() throws {
        try SMAppService.mainApp.unregister()
    }

    func openSystemSettingsLoginItems() {
        SMAppService.openSystemSettingsLoginItems()
    }
}

/// 「登录时启动」控制器（Swift 6 Observation）。
///
/// 设计约束：
/// - 系统状态是唯一真值，**不**在 `SettingsStore` / `UserDefaults` 里另存布尔值，避免与系统登录项漂移。
/// - 只在用户显式切换 Toggle 时 `register()` / `unregister()`，默认关闭，不在启动时自动注册。
/// - `.requiresApproval` 表示已登记但用户需在「系统设置 › 通用 › 登录项」中允许，UI 需给出入口。
@MainActor
@Observable
final class LoginItemController {
    enum State: Equatable, Sendable {
        case disabled
        case enabled
        case requiresApproval
        case unavailable

        /// Toggle 展示状态：`.requiresApproval` 视为已登记（保持打开），由系统开关决定是否生效。
        var isOn: Bool { self == .enabled || self == .requiresApproval }
    }

    @ObservationIgnored private let service: any LoginItemService
    private(set) var state: State
    private(set) var lastError: String?

    init(service: (any LoginItemService)? = nil) {
        let resolved = service ?? SystemLoginItemService()
        self.service = resolved
        self.state = Self.map(resolved.status)
    }

    static func map(_ status: SMAppService.Status) -> State {
        switch status {
        case .enabled: return .enabled
        case .requiresApproval: return .requiresApproval
        case .notRegistered: return .disabled
        case .notFound: return .unavailable
        @unknown default: return .unavailable
        }
    }

    /// 用户可能在系统设置里改过状态：每次设置页出现 / App 重新激活时刷新。
    func refresh() {
        state = Self.map(service.status)
    }

    func setEnabled(_ enabled: Bool) {
        lastError = nil
        do {
            if enabled {
                if service.status != .enabled && service.status != .requiresApproval {
                    try service.register()
                }
            } else if service.status == .enabled || service.status == .requiresApproval {
                try service.unregister()
            }
        } catch {
            lastError = "登录项设置失败：\(error.localizedDescription)"
        }
        state = Self.map(service.status)
    }

    func openSystemSettings() {
        service.openSystemSettingsLoginItems()
    }
}
#endif

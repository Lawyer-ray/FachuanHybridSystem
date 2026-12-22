import Foundation
import LocalAuthentication
import Observation
import FachuanKit

/// Face ID / Touch ID / Apple Watch / 系统口令真生物识别锁控制器。
///
/// 直接驱动 `PlatformSecurityModel.PrivacyShieldState` 状态机，接入 `LocalAuthentication`：
/// - 后台停留超过 `biometricLockTimeoutMinutes`（或系统锁屏返回）触发 `.lockNow`；
/// - 账号变更自动发 `.accountChanged` 立即重锁；
/// - 认证结果经 `.unlockAttempt(.unlock / .denied / .sensorUnavailable)` 状态迁移，
///   传感器不可用时引导手动重新登录。
@MainActor
@Observable
final class BiometricLockController {
    typealias Authenticator = @Sendable (String) async -> BiometricUnlockResult

    enum BiometricUnlockResult: Equatable, Sendable {
        case success
        case cancelled
        case failed
        case unavailable
    }

    private(set) var state = PrivacyShieldState()
    private(set) var isAuthenticating = false
    private var backgroundedAt: Date?
    private var boundAccountID: String?
    @ObservationIgnored
    private let authenticator: Authenticator
    @ObservationIgnored
    private let now: () -> Date

    var isLocked: Bool { !state.isUnlocked || state.accountChanged }
    var lastPrompt: PrivacyUnlockPrompt? { state.unlockPrompt }

    init(
        authenticator: Authenticator? = nil,
        now: @escaping () -> Date = Date.init
    ) {
        self.authenticator = authenticator ?? Self.systemAuthenticate
        self.now = now
    }

    /// 绑定当前登录账号；账号变化时若启用了生物识别锁，立即经状态机重锁防跨号泄露。
    func bindAccount(_ accountID: String?, enabled: Bool) {
        defer { boundAccountID = accountID }
        guard let accountID else {
            state = PrivacyShieldState()
            backgroundedAt = nil
            return
        }
        if let previous = boundAccountID, previous != accountID, enabled {
            state.handle(.accountChanged(accountID))
            FachuanLog.record(.security, level: .notice, event: "biometric_relock_account_changed")
        } else {
            state = PrivacyShieldState(accountID: accountID, phase: .active, isDeviceLocked: false, isUnlocked: true)
        }
    }

    /// 记录应用进入后台或锁屏时间点。
    func noteBackgrounded(enabled: Bool, immediateLock: Bool = false) {
        guard enabled else { return }
        if backgroundedAt == nil {
            backgroundedAt = now()
        }
        if immediateLock {
            state.handle(.lockNow)
        }
    }

    /// 回到前台时判断是否超过生物识别锁定阈值。
    func noteBecameActive(enabled: Bool, timeoutMinutes: Int) {
        guard enabled else {
            if let acct = boundAccountID {
                state = PrivacyShieldState(accountID: acct, phase: .active, isDeviceLocked: false, isUnlocked: true)
            } else {
                state = PrivacyShieldState()
            }
            backgroundedAt = nil
            return
        }
        defer { backgroundedAt = nil }
        if isLocked { return }
        guard let since = backgroundedAt else { return }
        let elapsed = now().timeIntervalSince(since)
        if timeoutMinutes <= 0 || elapsed >= Double(timeoutMinutes) * 60 {
            state.handle(.lockNow)
            FachuanLog.record(.security, level: .info, event: "biometric_lock_engaged", metadata: [
                "timeout_min": "\(timeoutMinutes)"
            ])
        }
    }

    /// 触发系统 Face ID / Touch ID / 系统密码认证。
    func unlock() async {
        guard isLocked, !isAuthenticating else { return }
        isAuthenticating = true
        defer { isAuthenticating = false }
        let result = await authenticator("解锁法穿SI Copilot 以继续查看案件内容")
        switch result {
        case .success:
            state.handle(.phaseChanged(.active))
            state.handle(.deviceLockChanged(false))
            state.handle(.unlockAttempt(.unlock))
            FachuanLog.record(.security, level: .info, event: "biometric_unlock_succeeded")
        case .cancelled, .failed:
            state.handle(.unlockAttempt(.denied))
            FachuanLog.record(.security, level: .warning, event: "biometric_unlock_failed", metadata: [
                "result": result == .cancelled ? "cancelled" : "failed"
            ])
        case .unavailable:
            state.handle(.unlockAttempt(.sensorUnavailable))
            FachuanLog.record(.security, level: .warning, event: "biometric_unavailable")
        }
    }

    func reset() {
        state = PrivacyShieldState(accountID: boundAccountID, phase: .active, isDeviceLocked: false, isUnlocked: true)
        isAuthenticating = false
        backgroundedAt = nil
    }

    /// 合成供 `PrivacyShieldView` 消费的当前视图态（融合生物识别锁定 + 切后台遮罩 + 系统锁屏）。
    func shieldState(
        accountID: String,
        sceneShielded: Bool,
        deviceLocked: Bool
    ) -> PrivacyShieldState {
        var projected = state
        if projected.accountID != accountID, !projected.accountChanged {
            projected = PrivacyShieldState(
                accountID: accountID,
                phase: sceneShielded ? .background : .active,
                isDeviceLocked: deviceLocked,
                isUnlocked: state.isUnlocked && !sceneShielded && !deviceLocked
            )
            return projected
        }
        if sceneShielded {
            projected.handle(.phaseChanged(.background))
        }
        if deviceLocked {
            projected.handle(.deviceLockChanged(true))
        }
        return projected
    }

    private static func systemAuthenticate(reason: String) async -> BiometricUnlockResult {
        let context = LAContext()
        var error: NSError?
        guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: &error) else {
            return .unavailable
        }
        do {
            let ok = try await context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: reason)
            return ok ? .success : .failed
        } catch let laError as LAError {
            switch laError.code {
            case .userCancel, .systemCancel, .appCancel:
                return .cancelled
            case .biometryNotAvailable, .biometryNotEnrolled, .passcodeNotSet:
                return .unavailable
            default:
                return .failed
            }
        } catch {
            return .failed
        }
    }
}

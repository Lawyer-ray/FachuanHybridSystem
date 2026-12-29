#if os(macOS)
import FileProvider
import Foundation
import Observation
import FachuanKit

/// MAC-09：访达侧边栏「法穿案卷」云盘挂载开关的系统侧执行器。
///
/// 职责：
/// 1. 按 `FileProviderDomainLifecycle.apply(enabled:isSignedIn:isDomainRegistered:)` 注册/卸载 Domain，
///    并发请求排入 `pendingDesired` 消除退登竞态；
/// 2. 把主 App 登录态的纯 `accessURL` 写进 App Group 供扩展读取（**不写任何 token**，token 走共享钥匙串组）；
/// 3. 退登 / 关闭开关时 `remove(domain, mode: .removeAll)` 擦除全部物化缓存（fail-closed）；
/// 4. 监听 FileProvider 扩展发出的 Darwin 通知（401 刷新令牌 / 409 冲突副本提醒）。
@MainActor
@Observable
final class FileProviderMountCoordinator {
    static let shared = FileProviderMountCoordinator()

    private struct DesiredSync {
        let enabled: Bool
        let isSignedIn: Bool
        let apiBaseURL: URL?
    }

    private static let refreshTokenNotification = "top.xlaw.fachuan.fileprovider.refresh-token-requested"
    private static let conflictCopyNotification = "top.xlaw.fachuan.fileprovider.conflict-copy-created"

    /// 当前已确认的挂载状态（供设置页权限与状态卡片展示）。
    private(set) var isMounted: Bool = false
    /// 最近一次挂载/卸载失败原因（仅系统错误描述，不含用户隐私）。
    private(set) var lastErrorMessage: String?
    /// 最近一次收到 409 冲突副本提示的时间。
    private(set) var lastConflictNoticeAt: Date?

    @ObservationIgnored private var knownRegistered: Bool?
    @ObservationIgnored private var inFlight = false
    @ObservationIgnored private var pendingDesired: DesiredSync?
    @ObservationIgnored private var observersInstalled = false
    @ObservationIgnored private var onTokenRefreshRequested: (@MainActor () -> Void)?
    @ObservationIgnored private var onConflictCopyCreated: (@MainActor () -> Void)?

    private init() {}

    /// 注册扩展回调监听（主 App 启动时挂一次）：401 触发单飞续期，409 提醒用户查看冲突副本。
    func installDarwinObservers(
        onTokenRefreshRequested: @escaping @MainActor () -> Void,
        onConflictCopyCreated: @escaping @MainActor () -> Void
    ) {
        self.onTokenRefreshRequested = onTokenRefreshRequested
        self.onConflictCopyCreated = onConflictCopyCreated
        guard !observersInstalled else { return }
        observersInstalled = true
        let center = CFNotificationCenterGetDarwinNotifyCenter()
        let observer = Unmanaged.passUnretained(self).toOpaque()
        CFNotificationCenterAddObserver(
            center,
            observer,
            { _, _, name, _, _ in
                guard let rawName = name?.rawValue as String? else { return }
                Task { @MainActor in
                    FileProviderMountCoordinator.shared.handleDarwinNotification(rawName)
                }
            },
            Self.refreshTokenNotification as CFString,
            nil,
            .deliverImmediately
        )
        CFNotificationCenterAddObserver(
            center,
            observer,
            { _, _, name, _, _ in
                guard let rawName = name?.rawValue as String? else { return }
                Task { @MainActor in
                    FileProviderMountCoordinator.shared.handleDarwinNotification(rawName)
                }
            },
            Self.conflictCopyNotification as CFString,
            nil,
            .deliverImmediately
        )
    }

    private func handleDarwinNotification(_ name: String) {
        if name == Self.refreshTokenNotification {
            onTokenRefreshRequested?()
        } else if name == Self.conflictCopyNotification {
            lastConflictNoticeAt = Date()
            onConflictCopyCreated?()
        }
    }

    /// 按当前登录态与开关同步 Domain（幂等；若已有在途操作，排队最新目标态并在完成后补跑）。
    func sync(enabled: Bool, isSignedIn: Bool, apiBaseURL: URL?) {
        if inFlight {
            pendingDesired = DesiredSync(enabled: enabled, isSignedIn: isSignedIn, apiBaseURL: apiBaseURL)
            return
        }
        let desired = FileProviderDomainLifecycle.apply(
            enabled: enabled,
            isSignedIn: isSignedIn,
            isDomainRegistered: knownRegistered ?? false
        )
        if knownRegistered == nil, desired == .noChange {
            inFlight = true
            refreshRegisteredState { [weak self] registered in
                guard let self else { return }
                self.inFlight = false
                self.knownRegistered = registered
                self.isMounted = registered
                let next = self.pendingDesired ?? DesiredSync(
                    enabled: enabled, isSignedIn: isSignedIn, apiBaseURL: apiBaseURL
                )
                self.pendingDesired = nil
                self.sync(enabled: next.enabled, isSignedIn: next.isSignedIn, apiBaseURL: next.apiBaseURL)
            }
            return
        }
        writeSharedBaseURL(apiBaseURL)
        switch desired {
        case .noChange:
            isMounted = knownRegistered ?? false
            return
        case .registerDomain:
            inFlight = true
            lastErrorMessage = nil
            let domain = NSFileProviderDomain(
                identifier: NSFileProviderDomainIdentifier(FileProviderExtensionConfiguration.domainIdentifier),
                displayName: FileProviderExtensionConfiguration.domainDisplayName
            )
            NSFileProviderManager.add(domain) { [weak self] error in
                let errText = error?.localizedDescription
                Task { @MainActor in
                    guard let self else { return }
                    self.inFlight = false
                    self.knownRegistered = (errText == nil)
                    self.isMounted = (errText == nil)
                    self.lastErrorMessage = errText
                    self.drainPendingSync()
                }
            }
        case .removeDomain:
            inFlight = true
            lastErrorMessage = nil
            let domain = NSFileProviderDomain(
                identifier: NSFileProviderDomainIdentifier(FileProviderExtensionConfiguration.domainIdentifier),
                displayName: FileProviderExtensionConfiguration.domainDisplayName
            )
            NSFileProviderManager.remove(domain, mode: .removeAll) { [weak self] _, error in
                let errText = error?.localizedDescription
                Task { @MainActor in
                    guard let self else { return }
                    self.inFlight = false
                    if errText == nil {
                        self.knownRegistered = false
                        self.isMounted = false
                    } else {
                        self.lastErrorMessage = errText
                    }
                    self.drainPendingSync()
                }
            }
        }
    }

    private func drainPendingSync() {
        guard let next = pendingDesired else { return }
        pendingDesired = nil
        sync(enabled: next.enabled, isSignedIn: next.isSignedIn, apiBaseURL: next.apiBaseURL)
    }

    /// 查询系统里是否已经注册过本扩展 Domain（进程重启后恢复真实状态）。
    private func refreshRegisteredState(_ completion: @escaping @MainActor (Bool) -> Void) {
        NSFileProviderManager.getDomainsWithCompletionHandler { domains, error in
            let registered = (error == nil) && domains.contains {
                $0.identifier.rawValue == FileProviderExtensionConfiguration.domainIdentifier
            }
            Task { @MainActor in completion(registered) }
        }
    }

    /// 把 API 基地址写到 App Group UserDefaults（扩展 `FileProviderCredentials.resolvedBaseURL` 读取）。
    private func writeSharedBaseURL(_ apiBaseURL: URL?) {
        guard let apiBaseURL,
              let suiteName = AppGroupHandoff.effectiveSuiteName,
              let defaults = UserDefaults(suiteName: suiteName) else { return }
        defaults.set(apiBaseURL.absoluteString, forKey: FileProviderExtensionConfiguration.apiBaseURLDefaultsKey)
    }
}
#endif

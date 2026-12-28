#if os(macOS)
import FileProvider
import Foundation
import FachuanKit

/// MAC-09：访达侧边栏「法穿案卷」云盘挂载开关的系统侧执行器。
///
/// 只做三件事：
/// 1. 按 `FileProviderDomainLifecycle.apply(enabled:isSignedIn:isDomainRegistered:)` 决定注册 / 卸载 Domain；
/// 2. 把主 App 登录态的纯 `accessURL` 写进 App Group 供扩展读取（**不写任何 token**，token 走共享钥匙串组）；
/// 3. 退登 / 关闭开关时 `removeDomain` 并擦除物化缓存（fail-closed）。
@MainActor
final class FileProviderMountCoordinator {
    static let shared = FileProviderMountCoordinator()

    /// 上一次已观察到的 Domain 注册态（nil = 尚未查询过系统）。
    private var knownRegistered: Bool?
    /// 正在进行的 Domain 变更任务防重入。
    private var inFlight = false

    private init() {}

    /// 按当前登录态与开关同步 Domain（幂等；多次调用只产生一次实际注册/卸载）。
    func sync(enabled: Bool, isSignedIn: Bool, apiBaseURL: URL?) {
        guard !inFlight else { return }
        let desired = FileProviderDomainLifecycle.apply(
            enabled: enabled,
            isSignedIn: isSignedIn,
            isDomainRegistered: knownRegistered ?? false
        )
        if knownRegistered == nil, desired == .noChange {
            // 首次调用且未注册：仍要查一次真实状态（进程重启后 Domain 可能已存在）。
            refreshRegisteredState { [weak self] registered in
                self?.knownRegistered = registered
                self?.sync(enabled: enabled, isSignedIn: isSignedIn, apiBaseURL: apiBaseURL)
            }
            return
        }
        // App Group 里的部署地址是扩展读取后端地址的唯一来源（非敏感，仅 origin+path）。
        writeSharedBaseURL(apiBaseURL)
        switch desired {
        case .noChange:
            return
        case .registerDomain:
            inFlight = true
            let domain = NSFileProviderDomain(
                identifier: NSFileProviderDomainIdentifier(FileProviderExtensionConfiguration.domainIdentifier),
                displayName: FileProviderExtensionConfiguration.domainDisplayName
            )
            NSFileProviderManager.add(domain) { [weak self] error in
                Task { @MainActor in
                    self?.inFlight = false
                    self?.knownRegistered = (error == nil)
                }
            }
        case .removeDomain:
            inFlight = true
            let domain = NSFileProviderDomain(
                identifier: NSFileProviderDomainIdentifier(FileProviderExtensionConfiguration.domainIdentifier),
                displayName: FileProviderExtensionConfiguration.domainDisplayName
            )
            NSFileProviderManager.remove(domain) { [weak self] error in
                Task { @MainActor in
                    self?.inFlight = false
                    if error == nil { self?.knownRegistered = false }
                }
            }
        }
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

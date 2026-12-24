#if os(macOS)
import Foundation
import Observation
import Sparkle

/// Sparkle 2 更新桥（macOS 唯一更新真值源）。
///
/// - 沙盒模式只启用 Installer Launcher / Installer Status XPC（`SUEnableInstallerLauncherService=true`），
///   不启用 Downloader XPC：主 App 已有 `com.apple.security.network.client`。
/// - `automaticallyChecksForUpdates` 由 Sparkle 持久化在 host bundle 的 UserDefaults 中，
///   设置页不再另存一份 `SettingsStore.autoCheckUpdates`（避免双写者回弹）。
/// - 更新包校验依赖 `SUPublicEDKey` + appcast `sparkle:edSignature`（见 `scripts/release-macos.sh`）。
@MainActor
@Observable
final class AppUpdaterBridge {
    static let shared = AppUpdaterBridge()

    @ObservationIgnored private let controller: SPUStandardUpdaterController
    @ObservationIgnored private var started = false

    private(set) var automaticallyChecksForUpdates = false

    init() {
        // 延迟到 applicationDidFinishLaunching 后再 start()：Sparkle 要求启动后再开始检查周期。
        controller = SPUStandardUpdaterController(
            startingUpdater: false,
            updaterDelegate: nil,
            userDriverDelegate: nil
        )
    }

    var canCheckForUpdates: Bool {
        started && controller.updater.canCheckForUpdates
    }

    func start() {
        guard !started else { return }
        started = true
        controller.startUpdater()
        automaticallyChecksForUpdates = controller.updater.automaticallyChecksForUpdates
    }

    func setAutomaticallyChecksForUpdates(_ enabled: Bool) {
        automaticallyChecksForUpdates = enabled
        controller.updater.automaticallyChecksForUpdates = enabled
    }

    /// App 重新激活时同步（用户可能在 Sparkle 菜单或其他入口改过设置）。
    func refresh() {
        guard started else { return }
        automaticallyChecksForUpdates = controller.updater.automaticallyChecksForUpdates
    }

    func checkForUpdates() {
        guard canCheckForUpdates else { return }
        controller.checkForUpdates(nil)
    }
}
#endif

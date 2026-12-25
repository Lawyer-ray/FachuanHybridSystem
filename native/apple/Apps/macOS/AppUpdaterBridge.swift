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
    @ObservationIgnored private let isConfigured: Bool

    private(set) var automaticallyChecksForUpdates = false

    init(bundle: Bundle = .main) {
        self.isConfigured = Self.isUpdaterConfigured(bundle: bundle)
        // 延迟到 applicationDidFinishLaunching 后再 start()：Sparkle 要求启动后再开始检查周期。
        controller = SPUStandardUpdaterController(
            startingUpdater: false,
            updaterDelegate: nil,
            userDriverDelegate: nil
        )
    }

    /// 仅当打包已注入合法 32 字节 Ed25519 公钥（非占位符）时才启动 Sparkle；
    /// 本地 Debug / 未替换公钥构建下跳过 `startUpdater()`，避免每次启动弹出「无法检查更新」弹窗。
    static func isUpdaterConfigured(bundle: Bundle) -> Bool {
        #if DEBUG
        guard ProcessInfo.processInfo.environment["FACHUAN_ENABLE_SPARKLE_IN_DEBUG"] == "1" else {
            return false
        }
        #endif
        guard let rawKey = bundle.object(forInfoDictionaryKey: "SUPublicEDKey") as? String else {
            return false
        }
        let key = rawKey.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !key.isEmpty, !key.hasPrefix("REPLACE_WITH_"),
              let decoded = Data(base64Encoded: key), decoded.count == 32 else {
            return false
        }
        return true
    }

    var canCheckForUpdates: Bool {
        isConfigured && started && controller.updater.canCheckForUpdates
    }

    func start() {
        guard isConfigured, !started else { return }
        started = true
        controller.startUpdater()
        automaticallyChecksForUpdates = controller.updater.automaticallyChecksForUpdates
    }

    func setAutomaticallyChecksForUpdates(_ enabled: Bool) {
        automaticallyChecksForUpdates = enabled
        guard isConfigured else { return }
        controller.updater.automaticallyChecksForUpdates = enabled
    }

    /// App 重新激活时同步（用户可能在 Sparkle 菜单或其他入口改过设置）。
    func refresh() {
        guard isConfigured, started else { return }
        automaticallyChecksForUpdates = controller.updater.automaticallyChecksForUpdates
    }

    func checkForUpdates() {
        guard canCheckForUpdates else { return }
        controller.checkForUpdates(nil)
    }
}
#endif

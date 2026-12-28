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
/// - 双轨通道（MAC-36）：`updateChannel` 默认 `stable`；`beta` 通过 `SPUUpdaterDelegate.allowedChannels(for:)`
///   返回 `{"beta"}`（stable 返回空集 = Sparkle 默认通道），与 appcast 的 `<sparkle:channel>beta</sparkle:channel>` 对应。
@MainActor
@Observable
final class AppUpdaterBridge {
    static let shared = AppUpdaterBridge()

    static let defaultUpdateChannel = "stable"
    /// 主控 / 设置页持久化通道值使用的 UserDefaults key（与 `SettingsStore.updateChannel` 接线）。
    static let updateChannelDefaultsKey = "fachuan.updateChannel"

    @ObservationIgnored private let controller: SPUStandardUpdaterController
    @ObservationIgnored private let channelDelegate: SparkleChannelDelegate
    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private var started = false
    @ObservationIgnored private let isConfigured: Bool

    private(set) var automaticallyChecksForUpdates = false

    /// 当前发布通道：`stable`（默认）/ `beta`（先锋尝鲜）。主控可经 `applyChannel(_:)` 或直接赋值接线。
    var updateChannel: String {
        didSet {
            let normalized = Self.normalizedChannel(updateChannel)
            if normalized != updateChannel {
                updateChannel = normalized
            }
            let channels = Self.allowedChannels(forChannel: normalized)
            if channels != allowedChannels {
                allowedChannels = channels
            }
            channelDelegate.allowedChannelNames = channels
        }
    }

    /// 传给 Sparkle `allowedChannels(for:)` 的通道集合：stable = 空集（默认通道），beta = `{"beta"}`。
    private(set) var allowedChannels: Set<String>

    init(
        bundle: Bundle = .main,
        defaults: UserDefaults = .standard,
        initialChannel: String? = nil
    ) {
        self.isConfigured = Self.isUpdaterConfigured(bundle: bundle)
        self.defaults = defaults
        let delegate = SparkleChannelDelegate()
        let resolvedChannel = Self.normalizedChannel(
            initialChannel
                ?? defaults.string(forKey: Self.updateChannelDefaultsKey)
                ?? Self.defaultUpdateChannel
        )
        let channels = Self.allowedChannels(forChannel: resolvedChannel)
        delegate.allowedChannelNames = channels
        self.channelDelegate = delegate
        self.controller = SPUStandardUpdaterController(
            startingUpdater: false,
            updaterDelegate: delegate,
            userDriverDelegate: nil
        )
        self.updateChannel = resolvedChannel
        self.allowedChannels = channels
    }

    /// 纯函数归一化：只有显式 `beta` 进入先锋通道，其余（含非法值）fail-safe 回退 stable。
    static func normalizedChannel(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return trimmed == "beta" ? "beta" : "stable"
    }

    /// Sparkle 通道语义：未标记 channel 的条目属于默认通道（stable 永远可见）；
    /// beta 更新器允许默认通道 + `beta` 通道，因此返回 `{"beta"}`。
    static func allowedChannels(forChannel channel: String) -> Set<String> {
        normalizedChannel(channel) == "beta" ? ["beta"] : []
    }

    /// 主控接线入口（`SettingsStore.updateChannel` → `applyChannel(_:)`）。
    /// Sparkle 每次检查更新都会读取 `allowedChannels(for:)`，切换后无需重启更新器。
    func applyChannel(_ channel: String) {
        let normalized = Self.normalizedChannel(channel)
        if updateChannel != normalized {
            updateChannel = normalized
        } else {
            let channels = Self.allowedChannels(forChannel: normalized)
            if allowedChannels != channels {
                allowedChannels = channels
            }
            channelDelegate.allowedChannelNames = channels
        }
        if defaults.string(forKey: Self.updateChannelDefaultsKey) != normalized {
            defaults.set(normalized, forKey: Self.updateChannelDefaultsKey)
        }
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

/// Sparkle `SPUUpdaterDelegate` 的通道代理：`SPUStandardUpdaterController` 弱持有 delegate，
/// 由 `AppUpdaterBridge` 强持有并同步 `allowedChannelNames`。
@MainActor
private final class SparkleChannelDelegate: NSObject, SPUUpdaterDelegate {
    var allowedChannelNames: Set<String> = []

    func allowedChannels(for updater: SPUUpdater) -> Set<String> {
        allowedChannelNames
    }
}
#endif

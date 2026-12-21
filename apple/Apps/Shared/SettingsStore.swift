import Combine
import Foundation

/// 壳层设备设置。上次选择属于登录账号，随受保护的草稿档案保存。
///
/// 持久化在 `UserDefaults`；环境变量 `FACHUAN_API_BASE_URL` / `FACHUAN_WEB_URL`
/// 优先于 `UserDefaults`（便于本地联调与 CI 覆盖，环境变量值不写回 `UserDefaults`）。
final class SettingsStore: ObservableObject {
    // 只在 Mac 开发构建默认连接同机开发栈。绝不根据网络请求结果自动切换服务器。
    #if DEBUG && os(macOS)
    static let defaultAPIBaseURL = "http://127.0.0.1:8002/api/v1"
    static let defaultWebURL = "http://127.0.0.1:5090"
    #else
    static let defaultAPIBaseURL = "https://app.xlaw.top/api/v1"
    static let defaultWebURL = "https://app.xlaw.top"
    #endif
    /// 外观取值："system"（跟随系统）/ "light" / "dark"。
    static let defaultAppearance = "system"

    enum EnvironmentKey {
        static let apiBaseURL = "FACHUAN_API_BASE_URL"
        static let webURL = "FACHUAN_WEB_URL"
    }

    private enum DefaultsKey {
        static let apiBaseURL = "fachuan.apiBaseURL"
        static let webURL = "fachuan.webURL"
        static let appearance = "fachuan.appearance"
        static let notificationsEnabled = "fachuan.notificationsEnabled"
        static let defaultBackend = "fachuan.defaultBackend"
        static let lockOnInactive = "fachuan.lockOnInactive"
        static let docWriteBackEnabled = "fachuan.docWriteBackEnabled"
    }

    @Published var apiBaseURL: String {
        didSet { defaults.set(apiBaseURL, forKey: DefaultsKey.apiBaseURL) }
    }

    @Published var webURL: String {
        didSet { defaults.set(webURL, forKey: DefaultsKey.webURL) }
    }

    /// 外观："system" / "light" / "dark"（只读自 `UserDefaults`，不读环境变量）。
    @Published var appearance: String {
        didSet { defaults.set(appearance, forKey: DefaultsKey.appearance) }
    }

    /// 系统通知开关（任务完成提醒）；默认开。
    @Published var notificationsEnabled: Bool {
        didSet { defaults.set(notificationsEnabled, forKey: DefaultsKey.notificationsEnabled) }
    }

    /// 默认后端 id（空串 = 不指定，走后端默认）。
    @Published var defaultBackend: String {
        didSet { defaults.set(defaultBackend, forKey: DefaultsKey.defaultBackend) }
    }

    /// 窗口非活跃时是否自动遮挡内容（iOS 默认开防后台截图；macOS 默认关避免双屏对照被误遮）。
    @Published var lockOnInactive: Bool {
        didSet { defaults.set(lockOnInactive, forKey: DefaultsKey.lockOnInactive) }
    }

    /// 文档受控写回开关（C5 硬门禁：默认关闭，必须由律师显式开启）。
    @Published var docWriteBackEnabled: Bool {
        didSet { defaults.set(docWriteBackEnabled, forKey: DefaultsKey.docWriteBackEnabled) }
    }

    private let defaults: UserDefaults

    init(
        defaults: UserDefaults = .standard,
        environment: [String: String] = ProcessInfo.processInfo.environment
    ) {
        self.defaults = defaults
        let storedAPIBaseURL = defaults.string(forKey: DefaultsKey.apiBaseURL)
        let storedWebURL = defaults.string(forKey: DefaultsKey.webURL)
        let storedAppearance = defaults.string(forKey: DefaultsKey.appearance)
        let storedDefaultBackend = defaults.string(forKey: DefaultsKey.defaultBackend)

        // 初始化期间的赋值不会触发 didSet，所以环境变量/默认值不会污染 UserDefaults。
        self.apiBaseURL = SettingsStore.nonEmpty(environment[EnvironmentKey.apiBaseURL])
            ?? SettingsStore.nonEmpty(storedAPIBaseURL)
            ?? SettingsStore.defaultAPIBaseURL
        self.webURL = SettingsStore.nonEmpty(environment[EnvironmentKey.webURL])
            ?? SettingsStore.nonEmpty(storedWebURL)
            ?? SettingsStore.defaultWebURL
        self.appearance = SettingsStore.nonEmpty(storedAppearance) ?? SettingsStore.defaultAppearance
        // `bool(forKey:)` 在键不存在时返回 false，所以用 object(forKey:) 区分「未设置」与「关了」。
        self.notificationsEnabled = (defaults.object(forKey: DefaultsKey.notificationsEnabled) as? Bool) ?? true
        self.defaultBackend = storedDefaultBackend ?? ""
        #if os(macOS)
        let defaultLockOnInactive = false
        #else
        let defaultLockOnInactive = true
        #endif
        self.lockOnInactive = (defaults.object(forKey: DefaultsKey.lockOnInactive) as? Bool) ?? defaultLockOnInactive
        self.docWriteBackEnabled = (defaults.object(forKey: DefaultsKey.docWriteBackEnabled) as? Bool) ?? false
    }

    /// 供 WebView / 网络层直接使用的 URL（配置非法时回退到默认值）。
    var apiBaseURLValue: URL {
        URL(string: apiBaseURL.trimmingCharacters(in: .whitespacesAndNewlines))
            ?? URL(string: SettingsStore.defaultAPIBaseURL)!
    }

    var webURLValue: URL {
        URL(string: webURL.trimmingCharacters(in: .whitespacesAndNewlines))
            ?? URL(string: SettingsStore.defaultWebURL)!
    }

    private static func nonEmpty(_ value: String?) -> String? {
        guard let value = value?.trimmingCharacters(in: .whitespacesAndNewlines), !value.isEmpty else {
            return nil
        }
        return value
    }
}

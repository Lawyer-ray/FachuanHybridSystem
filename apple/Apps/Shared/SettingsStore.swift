import Combine
import Foundation

/// 壳层设置：API 基地址、Web 入口地址、上次会话 id。
///
/// 持久化在 `UserDefaults`；环境变量 `FACHUAN_API_BASE_URL` / `FACHUAN_WEB_URL`
/// 优先于 `UserDefaults`（便于本地联调与 CI 覆盖，环境变量值不写回 `UserDefaults`）。
final class SettingsStore: ObservableObject {
    static let defaultAPIBaseURL = "https://app.xlaw.top/api/v1"
    static let defaultWebURL = "https://app.xlaw.top"

    enum EnvironmentKey {
        static let apiBaseURL = "FACHUAN_API_BASE_URL"
        static let webURL = "FACHUAN_WEB_URL"
    }

    private enum DefaultsKey {
        static let apiBaseURL = "fachuan.apiBaseURL"
        static let webURL = "fachuan.webURL"
        static let lastSessionId = "fachuan.lastSessionId"
    }

    @Published var apiBaseURL: String {
        didSet { defaults.set(apiBaseURL, forKey: DefaultsKey.apiBaseURL) }
    }

    @Published var webURL: String {
        didSet { defaults.set(webURL, forKey: DefaultsKey.webURL) }
    }

    @Published var lastSessionId: String? {
        didSet {
            if let lastSessionId, !lastSessionId.isEmpty {
                defaults.set(lastSessionId, forKey: DefaultsKey.lastSessionId)
            } else {
                defaults.removeObject(forKey: DefaultsKey.lastSessionId)
            }
        }
    }

    private let defaults: UserDefaults

    init(
        defaults: UserDefaults = .standard,
        environment: [String: String] = ProcessInfo.processInfo.environment
    ) {
        self.defaults = defaults
        let storedAPIBaseURL = defaults.string(forKey: DefaultsKey.apiBaseURL)
        let storedWebURL = defaults.string(forKey: DefaultsKey.webURL)
        let storedSessionId = defaults.string(forKey: DefaultsKey.lastSessionId)

        // 初始化期间的赋值不会触发 didSet，所以环境变量/默认值不会污染 UserDefaults。
        self.apiBaseURL = SettingsStore.nonEmpty(environment[EnvironmentKey.apiBaseURL])
            ?? SettingsStore.nonEmpty(storedAPIBaseURL)
            ?? SettingsStore.defaultAPIBaseURL
        self.webURL = SettingsStore.nonEmpty(environment[EnvironmentKey.webURL])
            ?? SettingsStore.nonEmpty(storedWebURL)
            ?? SettingsStore.defaultWebURL
        self.lastSessionId = SettingsStore.nonEmpty(storedSessionId)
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

import Foundation
import CoreGraphics
import Observation
import FachuanKit
import FachuanKitUI

/// 壳层设备设置（Swift 6 Observation）。上次选择属于登录账号，随受保护的草稿档案保存。
///
/// 持久化在 `UserDefaults`；环境变量 `FACHUAN_API_BASE_URL` / `FACHUAN_WEB_URL`
/// 优先于 `UserDefaults`（便于本地联调与 CI 覆盖，环境变量值不写回 `UserDefaults`）。
@MainActor
@Observable
final class SettingsStore {
    // 只在 Mac 开发构建默认连接同机开发栈。绝不根据网络请求结果自动切换服务器。
    #if DEBUG && os(macOS)
    static let defaultAPIBaseURL = "http://127.0.0.1:8002/api/v1"
    static let defaultWebURL = "http://127.0.0.1:5090"
    #else
    static let defaultAPIBaseURL = DeploymentIdentity.productionAPIBaseURLString
    static let defaultWebURL = "https://app.xlaw.top"
    #endif
    /// 外观取值："system"（跟随系统）/ "light" / "dark"。
    static let defaultAppearance = "system"
    /// 退出时窗口恢复三态："system"（默认，跟随系统）/ "always" / "never"。
    static let defaultWindowRestorationPolicy = "system"
    /// Darwin 约定键（不在 AppKit 公开 SDK 常量里）：AppKit 在正常退出/启动时读取，必须写进 App 域 UserDefaults。
    private static let quitAlwaysKeepsWindowsKey = "NSQuitAlwaysKeepsWindows"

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
        static let biometricLockEnabled = "fachuan.biometricLockEnabled"
        static let biometricLockTimeoutMinutes = "fachuan.biometricLockTimeoutMinutes"
        static let globalHotKeyEnabled = "fachuan.globalHotKeyEnabled"
        static let offlineCacheEnabled = "fachuan.offlineCacheEnabled"
        static let spotlightIndexingEnabled = "fachuan.spotlightIndexingEnabled"
        static let autoCheckUpdates = "fachuan.autoCheckUpdates"
        static let lastUpdateCheckAt = "fachuan.lastUpdateCheckAt"
        static let windowRestorationPolicy = "fachuan.windowRestorationPolicy"
        static let textScale = "fachuan.textScale"
        static let showMenuBarExtra = "fachuan.showMenuBarExtra"
        static let menuBarFlavor = "fachuan.menuBarFlavor"
        static let menuBarLastTailDigits = "fachuan.menuBarLastTailDigits"
        static let menuBarIdleTheatreEnabled = "fachuan.menuBarIdleTheatreEnabled"
        static let menuBarIdleTimeoutSeconds = "fachuan.menuBarIdleTimeoutSeconds"
        static let menuBarTheatreVideoBookmark = "fachuan.menuBarTheatreVideoBookmark"
        static let screenShareStealthEnabled = "fachuan.screenShareStealthEnabled"
        static let pasteboardHistoryOptOutEnabled = "fachuan.pasteboardHistoryOptOutEnabled"
        static let updateChannel = "fachuan.updateChannel"
        static let fileProviderEnabled = "fachuan.fileProviderEnabled", dockBadgeEnabled = "fachuan.dockBadgeEnabled", scaleChromeWithText = "fachuan.scaleChromeWithText"
    }
    // MARK: - 导出 / 重置（B09）
    /// 可导出的非敏感设备偏好键（13/16）。
    enum PortableKey: String, CaseIterable, Sendable {
        case appearance
        case notificationsEnabled
        case lockOnInactive
        case docWriteBackEnabled
        case biometricLockEnabled
        case biometricLockTimeoutMinutes
        case globalHotKeyEnabled
        case offlineCacheEnabled
        case spotlightIndexingEnabled
        case autoCheckUpdates
        case windowRestorationPolicy
        case textScale
        case showMenuBarExtra
    }

    /// 隐私边界：这 3 个键可能暴露内网地址 / 部署标识，导出时只记数量、不写值（仅计数用）。
    static let excludedPortableKeys = [
        DefaultsKey.apiBaseURL,
        DefaultsKey.webURL,
        DefaultsKey.defaultBackend,
    ]

    /// 导出 JSON 的值类型：只允许字符串 / 布尔 / 整数 / 浮点（现有偏好只用到这几类）。
    enum PortableValue: Codable, Equatable, Sendable {
        case string(String)
        case bool(Bool)
        case int(Int)
        case double(Double)

        init(from decoder: Decoder) throws {
            let container = try decoder.singleValueContainer()
            if let value = try? container.decode(Bool.self) {
                self = .bool(value)
            } else if let value = try? container.decode(Int.self) {
                self = .int(value)
            } else if let value = try? container.decode(Double.self) {
                self = .double(value)
            } else {
                self = .string(try container.decode(String.self))
            }
        }

        func encode(to encoder: Encoder) throws {
            var container = encoder.singleValueContainer()
            switch self {
            case let .string(value): try container.encode(value)
            case let .bool(value): try container.encode(value)
            case let .int(value): try container.encode(value)
            case let .double(value): try container.encode(value)
            }
        }
    }

    struct PortableSettings: Codable, Equatable, Sendable {
        static let currentFormatVersion = 1
        var app: String = "Fachuan"
        var formatVersion: Int = PortableSettings.currentFormatVersion
        var exportedAt: Date
        var appVersion: String
        var platform: String
        var excludedKeyCount: Int
        var settings: [String: PortableValue]
    }

    /// 已校验并持久化的 API 地址。只允许经 `apiBaseURLDraft` 修改：非法输入永远写不到这里。
    private(set) var apiBaseURL: String {
        didSet { defaults.set(apiBaseURL, forKey: DefaultsKey.apiBaseURL) }
    }

    /// 设置页输入框直接绑定的草稿（不持久化）。非法输入原样保留在输入框里，由 `apiBaseURLIssue` 显式报错，
    /// 不会静默回退默认地址、也不会覆盖用户正在输入的内容。
    var apiBaseURLDraft: String {
        didSet { applyAPIBaseURLDraft() }
    }

    /// 草稿当前的校验问题（nil = 合法）。启动时若环境变量 / 历史配置非法也会在这里给出，供设置页显式展示。
    private(set) var apiBaseURLIssue: DeploymentURLIssue?

    /// Web 地址草稿（设置页输入框直接绑定）。每次编辑都经 `DeploymentURLValidator` 校验：
    /// 合法才更新 `effectiveWebURL` / `committedWebURL` 并持久化归一化值；非法只记录 `webURLIssue`，
    /// 保留输入与上一次有效地址（与 `apiBaseURL` 同一 fail-closed 契约，绝不静默回退生产默认地址）。
    var webURL: String {
        didSet { applyWebURLDraft() }
    }

    /// 已校验并持久化的 Web 地址（只经 `webURL` 校验成功后更新；非法输入永远写不到这里）。
    private(set) var committedWebURL: String {
        didSet { defaults.set(committedWebURL, forKey: DefaultsKey.webURL) }
    }

    /// 最近一次校验通过的生效 Web 地址（`webURLValue` 的唯一来源；启动配置非法时为 nil）。
    private(set) var effectiveWebURL: URL?

    /// Web 地址草稿当前的校验问题（nil = 合法）。启动时环境变量/历史配置非法也在这里显式给出。
    private(set) var webURLIssue: DeploymentURLIssue?

    /// 外观："system" / "light" / "dark"（只读自 `UserDefaults`，不读环境变量）。
    var appearance: String {
        didSet { defaults.set(appearance, forKey: DefaultsKey.appearance) }
    }

    /// 原生界面字号乘数（1.0 = 默认；只驱动 EnvironmentKey `\.fachuanTextScale`，Web 标签页不缩放）。
    /// `didSet` 先 clamp（含 NaN/越界）再写 `UserDefaults`，单一写入方。
    var textScale: CGFloat {
        didSet {
            let normalized = FachuanTextScale.clamped(textScale)
            if normalized != textScale { textScale = normalized }
            defaults.set(Double(normalized), forKey: DefaultsKey.textScale)
        }
    }
    /// 系统通知开关（任务完成提醒）；默认开。
    var notificationsEnabled: Bool {
        didSet { defaults.set(notificationsEnabled, forKey: DefaultsKey.notificationsEnabled) }
    }
    /// 默认后端 id（空串 = 不指定，走后端默认）。
    var defaultBackend: String {
        didSet { defaults.set(defaultBackend, forKey: DefaultsKey.defaultBackend) }
    }
    /// 窗口非活跃时是否自动遮挡内容（iOS 默认开防后台截图；macOS 默认关避免双屏对照被误遮）。
    var lockOnInactive: Bool {
        didSet { defaults.set(lockOnInactive, forKey: DefaultsKey.lockOnInactive) }
    }
    /// 文档受控写回开关（C5 硬门禁：默认关闭，必须由律师显式开启）。
    var docWriteBackEnabled: Bool {
        didSet { defaults.set(docWriteBackEnabled, forKey: DefaultsKey.docWriteBackEnabled) }
    }
    /// 生物识别解锁（Face ID / Touch ID / 系统口令）：切后台超过超时阈值或锁屏返回时要求验证。
    var biometricLockEnabled: Bool {
        didSet { defaults.set(biometricLockEnabled, forKey: DefaultsKey.biometricLockEnabled) }
    }
    /// 切后台后触发生物识别锁定的超时分钟数（0 = 立即锁定）。
    var biometricLockTimeoutMinutes: Int {
        didSet { defaults.set(biometricLockTimeoutMinutes, forKey: DefaultsKey.biometricLockTimeoutMinutes) }
    }
    /// macOS 全局热键 `⌥Space` 呼出悬浮速问窗。
    var globalHotKeyEnabled: Bool {
        didSet { defaults.set(globalHotKeyEnabled, forKey: DefaultsKey.globalHotKeyEnabled) }
    }
    var screenShareStealthEnabled: Bool { didSet { defaults.set(screenShareStealthEnabled, forKey: DefaultsKey.screenShareStealthEnabled) } }
    var pasteboardHistoryOptOutEnabled: Bool { didSet { defaults.set(pasteboardHistoryOptOutEnabled, forKey: DefaultsKey.pasteboardHistoryOptOutEnabled) } }
    var updateChannel: String { didSet { let n = updateChannel == "beta" ? "beta" : "stable"; if n != updateChannel { updateChannel = n }; defaults.set(n, forKey: DefaultsKey.updateChannel) } }
    /// 访达侧边栏「法穿案卷」云盘挂载开关（MAC-09；默认关闭，开启才向 FileProvider 注册 Domain）。
    var fileProviderEnabled: Bool { didSet { defaults.set(fileProviderEnabled, forKey: DefaultsKey.fileProviderEnabled) } }
    var dockBadgeEnabled: Bool { didSet { defaults.set(dockBadgeEnabled, forKey: DefaultsKey.dockBadgeEnabled) } }
    var scaleChromeWithText: Bool { didSet { defaults.set(scaleChromeWithText, forKey: DefaultsKey.scaleChromeWithText) } }
    /// 退出时窗口恢复："system"（默认）/ "always" / "never"。
    var windowRestorationPolicy: String {
        didSet { defaults.set(windowRestorationPolicy, forKey: DefaultsKey.windowRestorationPolicy); applyWindowRestorationPolicy() }
    }

    /// 本地加密 SQLite 只读离线缓存（冷启动秒开、弱网/法庭离线查阅）。
    var offlineCacheEnabled: Bool {
        didSet { defaults.set(offlineCacheEnabled, forKey: DefaultsKey.offlineCacheEnabled) }
    }

    /// CoreSpotlight 会话标题索引（默认关闭，保护案名隐私，退登自动清除）。
    var spotlightIndexingEnabled: Bool {
        didSet { defaults.set(spotlightIndexingEnabled, forKey: DefaultsKey.spotlightIndexingEnabled) }
    }

    /// 自动检查新版本更新（Appcast / Sparkle）。
    var autoCheckUpdates: Bool {
        didSet { defaults.set(autoCheckUpdates, forKey: DefaultsKey.autoCheckUpdates) }
    }

    /// 上次发起更新检查的时间（失败也记录）；nil = 从未检查（设置页显示「从未」）。
    var lastUpdateCheckAt: Date? {
        didSet {
            if let lastUpdateCheckAt { defaults.set(lastUpdateCheckAt, forKey: DefaultsKey.lastUpdateCheckAt) }
            else { defaults.removeObject(forKey: DefaultsKey.lastUpdateCheckAt) }
        }
    }

    /// 是否在系统菜单栏显示法穿图标（MenuBarExtra `isInserted`，默认开）。关闭后仍可通过 Dock / ⌥Space 速问主窗使用。
    var showMenuBarExtra: Bool {
        didSet { defaults.set(showMenuBarExtra, forKey: DefaultsKey.showMenuBarExtra) }
    }

    /// 菜单栏主按钮点缀色风味："hyrule"（默认）/ "jade" / "ruins"；非法值归一为 hyrule。
    var menuBarFlavor: String {
        didSet {
            let normalized = SettingsStore.normalizedMenuBarFlavor(menuBarFlavor)
            if normalized != menuBarFlavor { menuBarFlavor = normalized }
            defaults.set(normalized, forKey: DefaultsKey.menuBarFlavor)
        }
    }

    /// 法院短信代收记住的手机号后四位（空串 = 未记住）。
    var menuBarLastTailDigits: String {
        didSet { defaults.set(menuBarLastTailDigits, forKey: DefaultsKey.menuBarLastTailDigits) }
    }

    /// 菜单栏打开后空闲自动进入休憩剧场（默认开）。
    var menuBarIdleTheatreEnabled: Bool {
        didSet { defaults.set(menuBarIdleTheatreEnabled, forKey: DefaultsKey.menuBarIdleTheatreEnabled) }
    }

    /// 空闲进入休憩剧场的等待秒数（默认 15）；写入前经 `MenuBarIdlePolicy.clampedTimeout` 限幅。
    var menuBarIdleTimeoutSeconds: Int {
        didSet {
            let clamped = MenuBarIdlePolicy.clampedTimeout(menuBarIdleTimeoutSeconds)
            if clamped != menuBarIdleTimeoutSeconds { menuBarIdleTimeoutSeconds = clamped }
            defaults.set(clamped, forKey: DefaultsKey.menuBarIdleTimeoutSeconds)
        }
    }

    /// 用户自选的本地休憩剧场循环视频 Security-Scoped Bookmark；nil 时移除键。
    var menuBarTheatreVideoBookmark: Data? {
        didSet {
            if let menuBarTheatreVideoBookmark { defaults.set(menuBarTheatreVideoBookmark, forKey: DefaultsKey.menuBarTheatreVideoBookmark) }
            else { defaults.removeObject(forKey: DefaultsKey.menuBarTheatreVideoBookmark) }
        }
    }

    /// 菜单栏偏好整体桥接：读写五个持久化键，供 `FachuanKitUI` 动作闭包一次写回。
    var menuBarPreferences: MenuBarPreferences {
        get {
            MenuBarPreferences(
                flavor: MenuBarFlavor(rawValue: menuBarFlavor) ?? .hyrule,
                lastTailDigits: menuBarLastTailDigits,
                idleTheatreEnabled: menuBarIdleTheatreEnabled,
                idleTimeoutSeconds: menuBarIdleTimeoutSeconds,
                theatreVideoBookmark: menuBarTheatreVideoBookmark
            )
        }
        set {
            menuBarFlavor = newValue.flavor.rawValue
            menuBarLastTailDigits = newValue.lastTailDigits
            menuBarIdleTheatreEnabled = newValue.idleTheatreEnabled
            menuBarIdleTimeoutSeconds = newValue.idleTimeoutSeconds
            menuBarTheatreVideoBookmark = newValue.theatreVideoBookmark
        }
    }

    @ObservationIgnored
    private let defaults: UserDefaults

    /// 最近一次校验通过的生效地址（`apiBaseURLValue` 的唯一来源，绝不因输入非法而跳到默认值）。
    /// 启动配置非法时为 nil（fail-closed）：不回退生产默认地址，AppModel 也不构造网络/钥匙串依赖。
    @ObservationIgnored
    private var effectiveAPIBaseURL: URL?

    init(
        defaults: UserDefaults = .standard,
        environment: [String: String] = ProcessInfo.processInfo.environment
    ) {
        self.defaults = defaults
        let storedAPIBaseURL = defaults.string(forKey: DefaultsKey.apiBaseURL)
        let storedWebURL = defaults.string(forKey: DefaultsKey.webURL)
        let storedAppearance = defaults.string(forKey: DefaultsKey.appearance)
        let storedDefaultBackend = defaults.string(forKey: DefaultsKey.defaultBackend)
        let storedWindowRestorationPolicy = defaults.string(forKey: DefaultsKey.windowRestorationPolicy)
        let storedMenuBarFlavor = defaults.string(forKey: DefaultsKey.menuBarFlavor)
        let storedMenuBarIdleTimeout = (defaults.object(forKey: DefaultsKey.menuBarIdleTimeoutSeconds) as? Int)
            ?? MenuBarIdlePolicy.defaultTimeoutSeconds

        let rawAPIBaseURL = SettingsStore.nonEmpty(environment[EnvironmentKey.apiBaseURL])
            ?? SettingsStore.nonEmpty(storedAPIBaseURL)
            ?? SettingsStore.defaultAPIBaseURL
        var validatedAPIURL: URL?
        switch DeploymentURLValidator.validate(rawAPIBaseURL) {
        case let .success(url):
            validatedAPIURL = url
            let normalized = rawAPIBaseURL.trimmingCharacters(in: .whitespacesAndNewlines)
            self.apiBaseURL = normalized
            self.apiBaseURLDraft = normalized
            self.effectiveAPIBaseURL = url
            self.apiBaseURLIssue = nil
        case let .failure(issue):
            // fail-closed：非法配置不回退默认地址；生效地址留空，AppModel 不构造网络/钥匙串依赖。
            self.apiBaseURL = rawAPIBaseURL
            self.apiBaseURLDraft = rawAPIBaseURL
            self.effectiveAPIBaseURL = nil
            self.apiBaseURLIssue = issue
        }
        let rawWebURL = SettingsStore.nonEmpty(environment[EnvironmentKey.webURL])
            ?? SettingsStore.nonEmpty(storedWebURL)
            ?? SettingsStore.defaultWebURL
        switch DeploymentURLValidator.validateWebURL(rawWebURL, apiBaseURL: validatedAPIURL) {
        case let .success(url):
            let normalized = rawWebURL.trimmingCharacters(in: .whitespacesAndNewlines)
            self.webURL = normalized
            self.committedWebURL = normalized
            self.effectiveWebURL = url
            self.webURLIssue = nil
        case let .failure(issue):
            // fail-closed：非法 Web 地址（含与 API 不同源）不渲染 WebTabView / 不向任意 origin 注入 JWT。
            self.webURL = rawWebURL
            self.committedWebURL = rawWebURL
            self.effectiveWebURL = nil
            self.webURLIssue = issue
        }
        self.appearance = SettingsStore.nonEmpty(storedAppearance) ?? SettingsStore.defaultAppearance
        self.notificationsEnabled = (defaults.object(forKey: DefaultsKey.notificationsEnabled) as? Bool) ?? true
        self.defaultBackend = storedDefaultBackend ?? ""
        #if os(macOS)
        let defaultLockOnInactive = false
        #else
        let defaultLockOnInactive = true
        #endif
        self.lockOnInactive = (defaults.object(forKey: DefaultsKey.lockOnInactive) as? Bool) ?? defaultLockOnInactive
        self.docWriteBackEnabled = (defaults.object(forKey: DefaultsKey.docWriteBackEnabled) as? Bool) ?? false
        self.biometricLockEnabled = (defaults.object(forKey: DefaultsKey.biometricLockEnabled) as? Bool) ?? false
        self.biometricLockTimeoutMinutes = (defaults.object(forKey: DefaultsKey.biometricLockTimeoutMinutes) as? Int) ?? 5
        self.globalHotKeyEnabled = (defaults.object(forKey: DefaultsKey.globalHotKeyEnabled) as? Bool) ?? true
        self.screenShareStealthEnabled = (defaults.object(forKey: DefaultsKey.screenShareStealthEnabled) as? Bool) ?? false
        self.pasteboardHistoryOptOutEnabled = (defaults.object(forKey: DefaultsKey.pasteboardHistoryOptOutEnabled) as? Bool) ?? true
        self.updateChannel = defaults.string(forKey: DefaultsKey.updateChannel) == "beta" ? "beta" : "stable"
        self.fileProviderEnabled = (defaults.object(forKey: DefaultsKey.fileProviderEnabled) as? Bool) ?? false
        self.dockBadgeEnabled = (defaults.object(forKey: DefaultsKey.dockBadgeEnabled) as? Bool) ?? false
        self.scaleChromeWithText = (defaults.object(forKey: DefaultsKey.scaleChromeWithText) as? Bool) ?? false
        self.windowRestorationPolicy = SettingsStore.normalizedWindowRestorationPolicy(storedWindowRestorationPolicy)
        let storedTextScale = (defaults.object(forKey: DefaultsKey.textScale) as? NSNumber)?.doubleValue
        self.textScale = FachuanTextScale.clamped(
            CGFloat(storedTextScale ?? Double(FachuanTextScale.defaultValue))
        )
        self.offlineCacheEnabled = (defaults.object(forKey: DefaultsKey.offlineCacheEnabled) as? Bool) ?? true
        self.spotlightIndexingEnabled = (defaults.object(forKey: DefaultsKey.spotlightIndexingEnabled) as? Bool) ?? false
        self.autoCheckUpdates = (defaults.object(forKey: DefaultsKey.autoCheckUpdates) as? Bool) ?? true
        self.lastUpdateCheckAt = defaults.object(forKey: DefaultsKey.lastUpdateCheckAt) as? Date
        self.showMenuBarExtra = (defaults.object(forKey: DefaultsKey.showMenuBarExtra) as? Bool) ?? true
        self.menuBarFlavor = SettingsStore.normalizedMenuBarFlavor(storedMenuBarFlavor)
        self.menuBarLastTailDigits = defaults.string(forKey: DefaultsKey.menuBarLastTailDigits) ?? ""
        self.menuBarIdleTheatreEnabled = (defaults.object(forKey: DefaultsKey.menuBarIdleTheatreEnabled) as? Bool) ?? true
        self.menuBarIdleTimeoutSeconds = MenuBarIdlePolicy.clampedTimeout(storedMenuBarIdleTimeout)
        self.menuBarTheatreVideoBookmark = defaults.data(forKey: DefaultsKey.menuBarTheatreVideoBookmark)
        // didSet 不会在 init 赋值时触发；末尾回放一次，已存 "always"/"never" 但 Darwin 键被外部删除时自愈。
        self.applyWindowRestorationPolicy()
    }

    /// 供 WebView / 网络层直接使用的 URL = 最近一次校验通过的生效地址。
    /// 设置页输入非法时这里保持不变；启动配置非法时为 nil（fail-closed，不回退默认/生产地址）。
    var apiBaseURLValue: URL? { effectiveAPIBaseURL }

    /// 当前生效地址的展示串（没有生效地址时为 nil；不含 userinfo/query）。
    var effectiveAPIBaseURLString: String? { effectiveAPIBaseURL?.absoluteString }

    /// 设置页「改用当前生效地址」按钮：把草稿还原为生效地址（而不是默认地址）。
    /// 启动配置非法（无生效地址）时无操作，避免变相回退默认地址。
    func revertAPIBaseURLDraft() {
        guard let effective = effectiveAPIBaseURL else { return }
        apiBaseURLDraft = effective.absoluteString
    }

    /// 设置页「恢复默认地址」按钮：仅用户显式点击时执行，启动路径绝不自动调用。
    func useDefaultAPIBaseURLDraft() {
        apiBaseURLDraft = SettingsStore.defaultAPIBaseURL
    }

    /// 草稿校验 + 提交：合法才更新生效地址与持久化值；非法只记录 `apiBaseURLIssue`，保留输入与上一次有效值。
    private func applyAPIBaseURLDraft() {
        switch DeploymentURLValidator.validate(apiBaseURLDraft) {
        case let .success(url):
            apiBaseURLIssue = nil
            effectiveAPIBaseURL = url
            let normalized = apiBaseURLDraft.trimmingCharacters(in: .whitespacesAndNewlines)
            if normalized != apiBaseURL {
                apiBaseURL = normalized
            }
            applyWebURLDraft()
        case let .failure(issue):
            apiBaseURLIssue = issue
        }
    }

    /// 兼容入口：等价于 `DeploymentURLValidator.validatedURL(_:)`（校验规则在 FachuanKit 内可单测）。
    static func validatedDeploymentURL(_ raw: String) -> URL? {
        DeploymentURLValidator.validatedURL(raw)
    }

    /// 兼容旧调用：等同于 `effectiveWebURL`。启动配置非法时为 nil（fail-closed，绝不回退默认/生产地址）。
    var webURLValue: URL? { effectiveWebURL }

    /// 当前生效 Web 地址的展示串（没有生效地址时为 nil）。
    var effectiveWebURLString: String? { effectiveWebURL?.absoluteString }

    /// 设置页「改用当前生效地址」按钮：有生效地址时还原为该地址，没有时回到默认地址（仅用户显式点击时执行）。
    func revertWebURLDraft() {
        webURL = effectiveWebURL?.absoluteString ?? SettingsStore.defaultWebURL
    }

    /// 设置页「恢复默认地址」按钮：仅用户显式点击时执行，启动路径绝不自动调用。
    func useDefaultWebURLDraft() {
        webURL = SettingsStore.defaultWebURL
    }

    /// 草稿校验+提交（含与 API 同源绑定）：合法才更新生效地址并持久化；非法只记录 `webURLIssue`。
    private func applyWebURLDraft() {
        switch DeploymentURLValidator.validateWebURL(webURL, apiBaseURL: effectiveAPIBaseURL) {
        case let .success(url):
            webURLIssue = nil
            effectiveWebURL = url
            let normalized = webURL.trimmingCharacters(in: .whitespacesAndNewlines)
            if normalized != committedWebURL {
                committedWebURL = normalized
            }
        case let .failure(issue):
            webURLIssue = issue
        }
    }

    private static func normalizedWindowRestorationPolicy(_ value: String?) -> String {
        guard let value, ["system", "always", "never"].contains(value) else {
            return defaultWindowRestorationPolicy
        }
        return value
    }

    private static func normalizedMenuBarFlavor(_ value: String?) -> String {
        guard let value, MenuBarFlavor(rawValue: value) != nil else {
            return MenuBarFlavor.hyrule.rawValue
        }
        return value
    }

    /// always→true、never→false、system→removeObject（恢复跟随系统）。
    /// 生产 `SettingsStore()` 的 defaults 是 `.standard`，AppKit 才读得到；单测注入独立 suite 只断言该 suite。
    private func applyWindowRestorationPolicy() {
        #if os(macOS)
        switch windowRestorationPolicy {
        case "always":
            defaults.set(true, forKey: Self.quitAlwaysKeepsWindowsKey)
        case "never":
            defaults.set(false, forKey: Self.quitAlwaysKeepsWindowsKey)
        default:
            defaults.removeObject(forKey: Self.quitAlwaysKeepsWindowsKey)
        }
        #endif
    }

    // MARK: - 导出 / 重置（B09）

    /// 导出非敏感设备偏好（JSON）。只包含 `PortableKey` 的 13 个键；
    /// 连接地址 / 默认后端（`excludedPortableKeys`）只写数量、不写值；
    /// 不包含登录凭据、离线缓存、草稿，也不写设备名 / 用户名。
    func exportPortableSettings(
        appVersion: String,
        platform: String,
        exportedAt: Date = Date()
    ) throws -> Data {
        var settings: [String: PortableValue] = [:]
        for key in PortableKey.allCases {
            switch key {
            case .appearance: settings[key.rawValue] = .string(appearance)
            case .notificationsEnabled: settings[key.rawValue] = .bool(notificationsEnabled)
            case .lockOnInactive: settings[key.rawValue] = .bool(lockOnInactive)
            case .docWriteBackEnabled: settings[key.rawValue] = .bool(docWriteBackEnabled)
            case .biometricLockEnabled: settings[key.rawValue] = .bool(biometricLockEnabled)
            case .biometricLockTimeoutMinutes: settings[key.rawValue] = .int(biometricLockTimeoutMinutes)
            case .globalHotKeyEnabled: settings[key.rawValue] = .bool(globalHotKeyEnabled)
            case .offlineCacheEnabled: settings[key.rawValue] = .bool(offlineCacheEnabled)
            case .spotlightIndexingEnabled: settings[key.rawValue] = .bool(spotlightIndexingEnabled)
            case .autoCheckUpdates: settings[key.rawValue] = .bool(autoCheckUpdates)
            case .windowRestorationPolicy: settings[key.rawValue] = .string(windowRestorationPolicy)
            case .textScale: settings[key.rawValue] = .double(Double(textScale))
            case .showMenuBarExtra: settings[key.rawValue] = .bool(showMenuBarExtra)
            }
        }
        let payload = PortableSettings(
            exportedAt: exportedAt,
            appVersion: appVersion,
            platform: platform,
            excludedKeyCount: Self.excludedPortableKeys.count,
            settings: settings
        )
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        encoder.dateEncodingStrategy = .iso8601
        return try encoder.encode(payload)
    }

    /// 把 21 个设备偏好恢复为默认值。不清凭据、离线缓存、草稿；
    /// 连接地址走 `apiBaseURLDraft` 校验流（同步更新生效地址、清掉非法输入报错），恢复后需重启生效；
    /// Spotlight 索引由设置页现有 `.onChange` 重新同步。
    func resetToDefaults() {
        appearance = Self.defaultAppearance
        notificationsEnabled = true
        defaultBackend = ""
        #if os(macOS)
        lockOnInactive = false
        #else
        lockOnInactive = true
        #endif
        docWriteBackEnabled = false
        biometricLockEnabled = false
        biometricLockTimeoutMinutes = 5
        globalHotKeyEnabled = true
        screenShareStealthEnabled = false
        pasteboardHistoryOptOutEnabled = true
        updateChannel = "stable"
        fileProviderEnabled = false
        dockBadgeEnabled = false
        scaleChromeWithText = false
        windowRestorationPolicy = Self.defaultWindowRestorationPolicy
        textScale = FachuanTextScale.defaultValue
        offlineCacheEnabled = true
        spotlightIndexingEnabled = false
        autoCheckUpdates = true
        showMenuBarExtra = true
        menuBarFlavor = MenuBarFlavor.hyrule.rawValue
        menuBarLastTailDigits = ""
        menuBarIdleTheatreEnabled = true
        menuBarIdleTimeoutSeconds = MenuBarIdlePolicy.defaultTimeoutSeconds
        menuBarTheatreVideoBookmark = nil
        apiBaseURLDraft = Self.defaultAPIBaseURL
        // Web 地址同样走 `webURL` 校验流（同步更新 effectiveWebURL / 清掉非法输入报错）。
        webURL = Self.defaultWebURL
    }

    private static func nonEmpty(_ value: String?) -> String? {
        guard let value = value?.trimmingCharacters(in: .whitespacesAndNewlines), !value.isEmpty else {
            return nil
        }
        return value
    }
}

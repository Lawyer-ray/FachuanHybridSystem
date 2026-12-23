import Foundation

/// 窗口角色：主窗与「独立办案窗口」（`WindowGroup(id: "secondary-bot")`）共用同一进程，
/// 偏好键必须按角色分开，否则两个窗口会互相覆盖列宽与开合状态。
public enum ChatWindowRole: String, Codable, Sendable, CaseIterable {
    case main
    case secondaryBot = "secondary-bot"
}

/// 三栏几何与开合的持久化值（只存几何与布尔，不存案号、草稿、选中项或任何业务数据）。
public struct ChatLayoutPreferences: Codable, Equatable, Sendable {
    public var sidebarWidth: CGFloat
    public var sidebarVisible: Bool
    public var inspectorWidth: CGFloat
    public var inspectorOpen: Bool

    public init(sidebarWidth: CGFloat, sidebarVisible: Bool,
                inspectorWidth: CGFloat, inspectorOpen: Bool) {
        self.sidebarWidth = sidebarWidth
        self.sidebarVisible = sidebarVisible
        self.inspectorWidth = inspectorWidth
        self.inspectorOpen = inspectorOpen
    }

    public static let `default` = ChatLayoutPreferences(
        sidebarWidth: ChatLayoutPolicy.default.sidebarIdealWidth,
        sidebarVisible: true,
        inspectorWidth: ChatLayoutPolicy.default.inspectorIdealWidth,
        inspectorOpen: false
    )

    /// 把任何来源（旧版本、手改 defaults、损坏 JSON）的数值收进 policy 区间：
    /// 非有限值（NaN / ±inf）回落 ideal，越界值 clamp，绝不把坏宽度送进分栏。
    public func sanitized(policy: ChatLayoutPolicy = .default) -> ChatLayoutPreferences {
        func clamp(_ value: CGFloat, _ range: ClosedRange<CGFloat>, fallback: CGFloat) -> CGFloat {
            guard value.isFinite else { return fallback }
            return min(max(value, range.lowerBound), range.upperBound)
        }
        return ChatLayoutPreferences(
            sidebarWidth: clamp(sidebarWidth,
                                policy.sidebarMinimumWidth...policy.sidebarMaximumWidth,
                                fallback: policy.sidebarIdealWidth),
            sidebarVisible: sidebarVisible,
            inspectorWidth: clamp(inspectorWidth,
                                  policy.inspectorMinimumWidth...policy.inspectorMaximumWidth,
                                  fallback: policy.inspectorIdealWidth),
            inspectorOpen: inspectorOpen
        )
    }
}

/// 按「账号标识 × 窗口角色」分键的 `UserDefaults` 存储。
///
/// 不用 `@SceneStorage`：系统不保证写入时机，macOS 关窗即销毁，且 `.commands` 读不到 scene 值；
/// 也不用裸 `@AppStorage`：全局单键会让主窗与「独立办案窗口」互串。
/// 账号键沿用 `BotTabView` 的 `AccountNamespace.identifier`（改名/跨租户不会撞键）。
public struct ChatLayoutPreferencesStore {
    public static let schemaVersion = 1
    public static let keyPrefix = "chatLayout"

    private let defaults: UserDefaults

    public init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    public func storageKey(accountIdentifier: String, role: ChatWindowRole) -> String {
        "\(Self.keyPrefix).v\(Self.schemaVersion).\(accountIdentifier).\(role.rawValue)"
    }

    public func load(accountIdentifier: String, role: ChatWindowRole,
                     policy: ChatLayoutPolicy = .default) -> ChatLayoutPreferences {
        let key = storageKey(accountIdentifier: accountIdentifier, role: role)
        guard let data = defaults.data(forKey: key),
              let decoded = try? JSONDecoder().decode(ChatLayoutPreferences.self, from: data)
        else { return ChatLayoutPreferences.default.sanitized(policy: policy) }
        return decoded.sanitized(policy: policy)
    }

    public func save(_ preferences: ChatLayoutPreferences, accountIdentifier: String,
                     role: ChatWindowRole, policy: ChatLayoutPolicy = .default) {
        let clean = preferences.sanitized(policy: policy)
        guard let data = try? JSONEncoder().encode(clean) else { return }
        defaults.set(data, forKey: storageKey(accountIdentifier: accountIdentifier, role: role))
    }
}

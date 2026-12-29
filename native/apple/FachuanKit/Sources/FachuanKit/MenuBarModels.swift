import Foundation

// macOS 菜单栏工作台的数据模型与纯领域规则（Phase 1）。
// 契约来源：backend/openapi.json、frontend/src/features/{home,material-prep,inbox,invoice-intake,payment-intake}。
// 所有网络模型用 `FachuanJSON.decoder()` 解码（snake_case 自动映射）。

// MARK: - 顶栏 / 筛选

public enum MenuBarTab: String, CaseIterable, Codable, Identifiable, Sendable {
    case courtSms
    case inbox
    case finance

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .courtSms: return "法院短信"
        case .inbox: return "收件箱"
        case .finance: return "收款发票"
        }
    }
}

public enum MenuBarInboxSourceFilter: String, CaseIterable, Codable, Identifiable, Sendable {
    case all
    case court
    case imap

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .all: return "全部"
        case .court: return "一张网"
        case .imap: return "邮箱"
        }
    }

    /// 列表/计数共用的 `source_type` 查询值：全部必须显式列出两类，避免把材料包捞进来。
    public var sourceTypeParam: String {
        switch self {
        case .all: return "court,court_notice,imap"
        case .court: return "court,court_notice"
        case .imap: return "imap"
        }
    }
}

public enum MenuBarFinanceFilter: String, CaseIterable, Codable, Identifiable, Sendable {
    case all
    case payment
    case invoice

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .all: return "全部"
        case .payment: return "收款"
        case .invoice: return "发票"
        }
    }
}

/// 菜单栏主按钮点缀色风味（偏好设置可选，默认海拉鲁蓝）。
public enum MenuBarFlavor: String, CaseIterable, Codable, Identifiable, Sendable {
    case hyrule
    case jade
    case ruins

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .hyrule: return "海拉鲁蓝"
        case .jade: return "左纳乌翡翠"
        case .ruins: return "遗迹古金"
        }
    }
}

/// 菜单栏工作台的全部持久化偏好（由 App 壳 `SettingsStore` 读写，UI 只通过绑定改）。
public struct MenuBarPreferences: Equatable, Sendable {
    public var flavor: MenuBarFlavor
    public var lastTailDigits: String
    public var idleTheatreEnabled: Bool
    public var idleTimeoutSeconds: Int
    /// 用户自选本地循环视频的 Security-Scoped Bookmark；nil = 未选择。
    public var theatreVideoBookmark: Data?

    public init(
        flavor: MenuBarFlavor = .hyrule,
        lastTailDigits: String = "",
        idleTheatreEnabled: Bool = true,
        idleTimeoutSeconds: Int = 15,
        theatreVideoBookmark: Data? = nil
    ) {
        self.flavor = flavor
        self.lastTailDigits = lastTailDigits
        self.idleTheatreEnabled = idleTheatreEnabled
        self.idleTimeoutSeconds = idleTimeoutSeconds
        self.theatreVideoBookmark = theatreVideoBookmark
    }

    public static let `default` = MenuBarPreferences()
}

public enum CourtSmsEntrySource: String, Codable, Equatable, Sendable {
    case sms
    case material
}

public enum CourtSmsFlowPhase: String, Equatable, Sendable {
    case idle
    case submitting
    case processing
    case done
    case timeout
}

public enum CourtSmsCollectPhase: String, Equatable, Sendable {
    case idle
    case starting
    case running
    case done
    case failed
}

public struct MenuBarCountResponse: Codable, Equatable, Sendable {
    public var count: Int

    public init(count: Int = 0) {
        self.count = count
    }

    private enum CodingKeys: String, CodingKey {
        case count
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        count = try c.decodeIfPresent(Int.self, forKey: .count) ?? 0
    }
}

// MARK: - 周期刷新策略（AUDIT P2-7 纯规则，可单测）

/// 菜单栏工作台可见时的周期刷新策略：面板可见、已登录、未被隐私遮罩挡住且没有进行中的动作时才打接口；
/// 面板隐藏/关闭后由 `MenuBarWorkbenchStore.pauseForHidden()` 取消任务，重新展开再续跑。
public enum MenuBarRefreshPolicy {
    /// 默认 45 秒一次（审计建议 30–60s 区间内取中值，避免打接口过频）。
    public static let defaultInterval: Duration = .seconds(45)
    /// 允许配置的秒数范围（测试可注入更短间隔，不经此约束）。
    public static let intervalSecondsRange: ClosedRange<Int> = 15...300

    public static func clampedSeconds(_ raw: Int) -> Int {
        min(max(raw, intervalSecondsRange.lowerBound), intervalSecondsRange.upperBound)
    }

    public static func interval(seconds: Int) -> Duration {
        .seconds(clampedSeconds(seconds))
    }

    /// 一次周期 tick 是否允许执行：必须面板可见、未被隐私遮罩遮挡、且无进行中的代收/详情/动作请求。
    public static func shouldTick(
        isPanelVisible: Bool,
        isPrivacyShielded: Bool,
        isLoggedIn: Bool,
        isBusy: Bool
    ) -> Bool {
        isPanelVisible && !isPrivacyShielded && isLoggedIn && !isBusy
    }
}

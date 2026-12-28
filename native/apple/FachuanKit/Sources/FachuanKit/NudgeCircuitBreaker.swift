// MAC-21 客户端主动态势（Proactive Counsel Nudge）纯值模型与「三次静音熔断器」。
// 契约来源：后端 `GET /api/v1/insight/nudges`（`NudgeOut`，snake_case，纯规则零 LLM）。
// 本文件只依赖 Foundation：不引 SwiftUI / AppKit，可独立单测。
import Foundation

// MARK: - 类别 / 严重度

/// 规则类别（后端 `NudgeOut.category`）。
/// 未知类别按 rawValue 原样保留：新规则上线时仍可墓碑/静音，不会与已知类别误合并。
public struct NudgeCategory: RawRepresentable, Hashable, Sendable, Codable {
    public let rawValue: String

    public init(rawValue: String) {
        self.rawValue = rawValue.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    public static let filingCorrection = NudgeCategory(rawValue: "filing_correction")
    public static let reminderConflict = NudgeCategory(rawValue: "reminder_conflict")
    public static let reminderDue = NudgeCategory(rawValue: "reminder_due")
    public static let repeatedAction = NudgeCategory(rawValue: "repeated_action")

    /// 后端 `nudge_rules.py` 当前已启用的 4 个类别（设置页恢复静音按此顺序展示）。
    public static let known: [NudgeCategory] = [
        .filingCorrection, .reminderConflict, .reminderDue, .repeatedAction,
    ]

    public var isKnown: Bool { Self.known.contains(self) }

    /// 设置页 / 静音提示展示用中文名；未知类别退回原始 wire 值。
    public var title: String {
        switch rawValue {
        case "filing_correction": return "立案退回补正"
        case "reminder_conflict": return "开庭时间撞期"
        case "reminder_due": return "提醒临期或逾期"
        case "repeated_action": return "重复机械操作"
        default: return rawValue.isEmpty ? "其他提醒" : rawValue
        }
    }

    public init(from decoder: Decoder) throws {
        let raw = try decoder.singleValueContainer().decode(String.self)
        self.init(rawValue: raw)
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        try container.encode(rawValue)
    }
}

/// 严重度（后端 `NudgeOut.severity`：high / medium / low）。
/// 未知/空值收敛为 `.low`：克制表达，不把未知档位当成高优提醒。
public enum NudgeSeverity: String, CaseIterable, Sendable, Codable {
    case high
    case medium
    case low

    public init(wireValue: String) {
        switch wireValue.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "high": self = .high
        case "medium": self = .medium
        default: self = .low
        }
    }

    public init(from decoder: Decoder) throws {
        let raw = try decoder.singleValueContainer().decode(String.self)
        self.init(wireValue: raw)
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        try container.encode(rawValue)
    }

    public var rank: Int {
        switch self {
        case .high: return 3
        case .medium: return 2
        case .low: return 1
        }
    }

    public var title: String {
        switch self {
        case .high: return "高"
        case .medium: return "中"
        case .low: return "低"
        }
    }
}

// MARK: - 后端契约模型

/// `GET /api/v1/insight/nudges` 的单条 Nudge（字段与 `NudgeOut` 一一对应）。
/// 解码同时接受后端 snake_case 与 Swift camelCase 键名，兼容默认 `JSONDecoder`
/// 与 `FachuanJSON.decoder()`（`.convertFromSnakeCase`）两条路径。
public struct ProactiveNudge: Codable, Equatable, Identifiable, Sendable {
    public var nudgeDedupeKey: String
    public var category: NudgeCategory
    public var severity: NudgeSeverity
    public var title: String
    public var body: String
    public var actionLabel: String
    public var caseId: Int?
    public var createdAt: String

    public var id: String { nudgeDedupeKey }

    public init(
        nudgeDedupeKey: String,
        category: NudgeCategory,
        severity: NudgeSeverity,
        title: String,
        body: String,
        actionLabel: String,
        caseId: Int? = nil,
        createdAt: String = ""
    ) {
        self.nudgeDedupeKey = nudgeDedupeKey
        self.category = category
        self.severity = severity
        self.title = title
        self.body = body
        self.actionLabel = actionLabel
        self.caseId = caseId
        self.createdAt = createdAt
    }

    private enum CodingKeys: String, CodingKey {
        case nudgeDedupeKey
        case category
        case severity
        case title
        case body
        case actionLabel
        case caseId
        case createdAt
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: NudgeWireKey.self)
        nudgeDedupeKey = try container.requiredDecodable(
            String.self,
            names: ["nudge_dedupe_key", "nudgeDedupeKey"]
        )
        let rawCategory = try container.requiredDecodable(String.self, names: ["category"])
        category = NudgeCategory(rawValue: rawCategory)
        let rawSeverity = try container.firstDecodable(String.self, names: ["severity"]) ?? "low"
        severity = NudgeSeverity(wireValue: rawSeverity)
        title = try container.requiredDecodable(String.self, names: ["title"])
        body = try container.requiredDecodable(String.self, names: ["body"])
        actionLabel = try container.requiredDecodable(
            String.self,
            names: ["action_label", "actionLabel"]
        )
        caseId = try container.firstDecodable(Int.self, names: ["case_id", "caseId"])
        createdAt = try container.firstDecodable(
            String.self,
            names: ["created_at", "createdAt"]
        ) ?? ""
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(nudgeDedupeKey, forKey: .nudgeDedupeKey)
        try container.encode(category, forKey: .category)
        try container.encode(severity, forKey: .severity)
        try container.encode(title, forKey: .title)
        try container.encode(body, forKey: .body)
        try container.encode(actionLabel, forKey: .actionLabel)
        try container.encodeIfPresent(caseId, forKey: .caseId)
        try container.encode(createdAt, forKey: .createdAt)
    }
}

/// `NudgeListOut` 外壳：`{ "items": [NudgeOut...], "count": n }`。
public struct ProactiveNudgeList: Codable, Equatable, Sendable {
    public var items: [ProactiveNudge]
    public var count: Int

    public init(items: [ProactiveNudge], count: Int? = nil) {
        self.items = items
        self.count = count ?? items.count
    }

    private enum CodingKeys: String, CodingKey {
        case items
        case count
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: NudgeWireKey.self)
        let decodedItems = try container.firstDecodable([ProactiveNudge].self, names: ["items"]) ?? []
        items = decodedItems
        count = try container.firstDecodable(Int.self, names: ["count"]) ?? decodedItems.count
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(items, forKey: .items)
        try container.encode(count, forKey: .count)
    }
}

/// 动态键名解码：同一字段同时尝试 snake_case 与 camelCase。
private struct NudgeWireKey: CodingKey {
    let stringValue: String
    var intValue: Int? { nil }

    init(stringValue: String) {
        self.stringValue = stringValue
    }

    init?(intValue: Int) {
        nil
    }
}

private extension KeyedDecodingContainer where K == NudgeWireKey {
    func firstDecodable<T: Decodable>(_ type: T.Type, names: [String]) throws -> T? {
        for name in names {
            let key = NudgeWireKey(stringValue: name)
            guard contains(key) else { continue }
            if let value = try decodeIfPresent(type, forKey: key) { return value }
        }
        return nil
    }

    func requiredDecodable<T: Decodable>(_ type: T.Type, names: [String]) throws -> T {
        if let value = try firstDecodable(type, names: names) { return value }
        throw DecodingError.keyNotFound(
            NudgeWireKey(stringValue: names.first ?? ""),
            DecodingError.Context(
                codingPath: codingPath,
                debugDescription: "缺少必需的 Nudge 字段：\(names.joined(separator: " / "))"
            )
        )
    }
}

// MARK: - 忽略结果

/// 手动忽略一条 Nudge 的纯值结果。
public enum NudgeIgnoreOutcome: Equatable, Sendable {
    /// 新墓碑：本次忽略把 `nudge_dedupe_key` 写入永久墓碑；该类别连续忽略次数尚未触发静音。
    case tombstoned
    /// 本次忽略令该类别连续忽略达到 3 次，类别已自动降为静音归档。
    case mutedCategory
    /// 幂等记录：该 key 已在墓碑中，或该类别已经静音；不改计数、不再提示。
    case recorded

    /// 是否应在气泡底部展示自动静音轻提示（仅触发静音的那一次为 true）。
    public var shouldShowMuteHint: Bool { self == .mutedCategory }

    /// 自动静音轻提示文案；未触发静音时为 nil。
    public var muteHintText: String? {
        shouldShowMuteHint ? NudgeCircuitBreaker.muteHintText : nil
    }
}

// MARK: - 三次静音熔断器

/// MAC-21 防骚扰熔断器（纯值、可编码持久化）：
/// - 同一 `nudge_dedupe_key` 被忽略后永久墓碑，不再重弹；
/// - 同一 `category` 连续手动忽略达 3 次 → 自动静音该类别；
/// - `accept` 重置该类别连续计数；`restore(category:)` 解静音并清零计数（不复活已墓碑 key）；
/// - 隐私锁开启时 `shouldPresent` 恒为 false。
public struct NudgeCircuitBreaker: Codable, Equatable, Sendable {
    /// 连续忽略阈值（产品规格：3 次）。
    public static let muteThreshold = 3
    /// 触发静音时气泡底部展示的统一文案。
    public static let muteHintText = "已为您自动静音此类提醒（可在设置恢复）"

    /// 已忽略的 `nudge_dedupe_key` 永久墓碑。
    public private(set) var tombstonedKeys: Set<String>
    /// 已自动静音归档的规则类别（设置页可恢复）。
    public private(set) var mutedCategories: Set<NudgeCategory>
    /// 每类别连续手动忽略次数（key 为 `NudgeCategory.rawValue`，落盘为 JSON 对象）。
    private var consecutiveIgnoreCounts: [String: Int]
    /// 隐私锁运行时态：不持久化，启动时由 `AppModel.isPrivacyShielded` 注入。
    public var isPrivacyShielded: Bool

    private enum CodingKeys: String, CodingKey {
        case tombstonedKeys
        case mutedCategories
        case consecutiveIgnoreCounts
    }

    public init(
        tombstonedKeys: Set<String> = [],
        mutedCategories: Set<NudgeCategory> = [],
        consecutiveIgnoreCounts: [NudgeCategory: Int] = [:],
        isPrivacyShielded: Bool = false
    ) {
        self.tombstonedKeys = tombstonedKeys
        self.mutedCategories = mutedCategories
        self.consecutiveIgnoreCounts = Dictionary(
            uniqueKeysWithValues: consecutiveIgnoreCounts.map { ($0.key.rawValue, $0.value) }
        )
        self.isPrivacyShielded = isPrivacyShielded
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        tombstonedKeys = try container.decodeIfPresent(Set<String>.self, forKey: .tombstonedKeys) ?? []
        mutedCategories = try container.decodeIfPresent(
            Set<NudgeCategory>.self,
            forKey: .mutedCategories
        ) ?? []
        consecutiveIgnoreCounts = try container.decodeIfPresent(
            [String: Int].self,
            forKey: .consecutiveIgnoreCounts
        ) ?? [:]
        isPrivacyShielded = false
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(tombstonedKeys, forKey: .tombstonedKeys)
        try container.encode(mutedCategories, forKey: .mutedCategories)
        try container.encode(consecutiveIgnoreCounts, forKey: .consecutiveIgnoreCounts)
    }

    /// 该条 Nudge 是否应当展示：隐私锁 / 已墓碑 key / 已静音类别一律不展示。
    public func shouldPresent(_ nudge: ProactiveNudge) -> Bool {
        guard !isPrivacyShielded else { return false }
        guard !tombstonedKeys.contains(nudge.nudgeDedupeKey) else { return false }
        guard !mutedCategories.contains(nudge.category) else { return false }
        return true
    }

    /// 某类别当前连续手动忽略次数（纯值只读，供设置页 / 单测观察）。
    public func consecutiveIgnores(for category: NudgeCategory) -> Int {
        consecutiveIgnoreCounts[category.rawValue] ?? 0
    }

    /// 手动忽略：立永久墓碑并累计类别连续忽略；第 3 次连续忽略触发类别静音。
    @discardableResult
    public mutating func ignore(_ nudge: ProactiveNudge) -> NudgeIgnoreOutcome {
        if tombstonedKeys.contains(nudge.nudgeDedupeKey) {
            return .recorded
        }
        tombstonedKeys.insert(nudge.nudgeDedupeKey)
        if mutedCategories.contains(nudge.category) {
            return .recorded
        }
        let nextCount = consecutiveIgnores(for: nudge.category) + 1
        if nextCount >= Self.muteThreshold {
            mutedCategories.insert(nudge.category)
            consecutiveIgnoreCounts[nudge.category.rawValue] = 0
            return .mutedCategory
        }
        consecutiveIgnoreCounts[nudge.category.rawValue] = nextCount
        return .tombstoned
    }

    /// 律师接受了该类别的提醒（或执行了有法律效果的动作）：清零该类别连续忽略计数。
    public mutating func accept(_ nudge: ProactiveNudge) {
        consecutiveIgnoreCounts[nudge.category.rawValue] = 0
    }

    /// 设置页恢复入口：解除类别静音并清零连续忽略计数；已墓碑的 dedupeKey 仍永久静默。
    public mutating func restore(category: NudgeCategory) {
        mutedCategories.remove(category)
        consecutiveIgnoreCounts[category.rawValue] = 0
    }

    /// 隐私锁状态变化时由主控注入；隐私锁期间气泡收起、不展示任何 Nudge 正文。
    public mutating func setPrivacyShielded(_ shielded: Bool) {
        isPrivacyShielded = shielded
    }
}

// MARK: - 持久化

/// `NudgeCircuitBreaker` 的本机 `UserDefaults` 存取。
/// 按账号隔离，key 前缀固定 `fachuan.nudgeBreaker`；`defaultsFactory` 可注入便于测试与 App Group 迁移。
public struct NudgeCircuitBreakerStore {
    public static let keyPrefix = "fachuan.nudgeBreaker"
    public static let schemaVersion = 1

    public let accountKey: String
    private let defaultsFactory: () -> UserDefaults

    public init(
        accountKey: String = "default",
        defaultsFactory: @escaping () -> UserDefaults = { .standard }
    ) {
        let trimmed = accountKey.trimmingCharacters(in: .whitespacesAndNewlines)
        self.accountKey = trimmed.isEmpty ? "anonymous" : trimmed
        self.defaultsFactory = defaultsFactory
    }

    /// 例：`fachuan.nudgeBreaker.v1.<accountKey>`。
    public var storageKey: String {
        "\(Self.keyPrefix).v\(Self.schemaVersion).\(accountKey)"
    }

    public func load() -> NudgeCircuitBreaker {
        let defaults = defaultsFactory()
        guard let data = defaults.data(forKey: storageKey),
              let breaker = try? JSONDecoder().decode(NudgeCircuitBreaker.self, from: data) else {
            return NudgeCircuitBreaker()
        }
        return breaker
    }

    public func save(_ breaker: NudgeCircuitBreaker) {
        guard let data = try? JSONEncoder().encode(breaker) else { return }
        defaultsFactory().set(data, forKey: storageKey)
    }

    public func clear() {
        defaultsFactory().removeObject(forKey: storageKey)
    }
}

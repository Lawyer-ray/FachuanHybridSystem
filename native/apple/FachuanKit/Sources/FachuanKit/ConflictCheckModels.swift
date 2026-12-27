import Foundation

// MARK: - 三色利冲结论

/// `⌥Space` 速问舱 `/cc 某甲公司` 的 1 秒利冲红绿灯结论（纯值，不含网络与 UI）。
///
/// 后端 `/api/v1/contracts/conflicts/check` 是五档结论（`block / approve / review / none / unknown`），
/// 速问舱收口成三色；映射规则见 `fromBackendVerdict(_:degraded:)`：
/// - `block` → 红灯：直接利益冲突；
/// - `review` / `approve` / `unknown` / 降级 → 黄灯：潜在关联需核查（**没查成绝不能亮绿灯**）；
/// - `none` → 绿灯：现存及历史委托人、对方当事人、关联方均未命中。
public enum ConflictCheckVerdict: String, Codable, Equatable, Hashable, Sendable, CaseIterable {
    case green
    case yellow
    case red

    /// 卡片主标题（三色各自一句人话）。
    public var title: String {
        switch self {
        case .green: return "无记录"
        case .yellow: return "潜在关联需核查"
        case .red: return "直接利益冲突"
        }
    }

    /// 短档位文案（徽标/留痕摘要用）。
    public var shortLabel: String {
        switch self {
        case .green: return "绿灯"
        case .yellow: return "黄灯"
        case .red: return "红灯"
        }
    }

    /// 卡片补充说明（后端 `advice` 为空时的兜底；后端有原文时优先展示后端原文）。
    public var defaultAdvice: String {
        switch self {
        case .green:
            return "现存及历史委托人、对方当事人、关联方均未命中；正式结论仍以 OA 利冲审批为准。"
        case .yellow:
            return "命中历史已结案主体或存在同名 / 关联线索，请人工核对后再决定是否承接。"
        case .red:
            return "该公司正处本所代理案件的对方当事人席位或存在未结冲突面，未获利冲审批前不得签约。"
        }
    }

    public var symbolName: String {
        switch self {
        case .green: return "checkmark.circle.fill"
        case .yellow: return "exclamationmark.triangle.fill"
        case .red: return "xmark.octagon.fill"
        }
    }

    /// 多主体合并时取最严一档（red > yellow > green）。
    public var severityRank: Int {
        switch self {
        case .green: return 0
        case .yellow: return 1
        case .red: return 2
        }
    }

    /// 后端五档（或本地编码后的三色值）→ 速问舱三色；`degraded` / `unknown` 一律黄灯。
    public static func fromBackendVerdict(_ raw: String, degraded: Bool = false) -> ConflictCheckVerdict {
        if degraded { return .yellow }
        switch raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "block", "red":
            return .red
        case "none", "green":
            return .green
        case "review", "approve", "unknown", "yellow":
            return .yellow
        default:
            return .yellow
        }
    }

    /// 多个实体的结论合并：最严的一档决定红绿灯。
    public static func worst(_ verdicts: [ConflictCheckVerdict]) -> ConflictCheckVerdict {
        verdicts.max { $0.severityRank < $1.severityRank } ?? .green
    }
}

// MARK: - `/cc` 斜杠命令解析

/// `/cc 某甲公司` 解析出的待查主体清单（已去空、去重、保序）。
public struct ConflictCheckSlashCommand: Equatable, Sendable {
    public let entities: [String]

    public init(entities: [String]) {
        self.entities = entities
    }

    public var primaryEntity: String { entities.first ?? "" }
}

/// `/cc` 解析结果：调用方据此决定「不是命令 → 照常走 LLM」「缺实体/超长 → 原地提示不发起检索」。
public enum ConflictCheckCommandOutcome: Equatable, Sendable {
    case notCommand
    case missingEntity
    case entityTooLong
    case tooManyEntities
    case command(ConflictCheckSlashCommand)
}

/// `/cc 实体名` 解析器（纯函数；与 `SlashCommand` 同一触发口径：单行、以 `/` 开头）。
public enum ConflictCheckCommandParser {
    public static let prefix = "/cc"
    /// 单个主体名上限（超过视为误粘了整段案情）。
    public static let maxEntityLength = 60
    /// 单次速问最多查几个主体（后端上限 20；速问舱一次 1–5 个足够）。
    public static let maxEntityCount = 5

    /// 解析输入文本。只有 `/cc` 后接空白或结尾才算命令（`/compact`、`/ccc` 均不是）。
    public static func parse(_ text: String) -> ConflictCheckCommandOutcome {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.hasPrefix(prefix) else { return .notCommand }
        let remainder = String(trimmed.dropFirst(prefix.count))
        // `/cc某公司`（无空格）与 `/ccx …` 都不认，避免误吃 `/cc` 开头的其它命令。
        guard remainder.isEmpty || isSeparator(remainder.first) else { return .notCommand }
        guard !remainder.contains("\n"), !remainder.contains("\r") else { return .notCommand }

        let entities = entityCandidates(from: remainder)
        guard !entities.isEmpty else { return .missingEntity }
        guard entities.count <= maxEntityCount else { return .tooManyEntities }
        guard entities.allSatisfy({ $0.count <= maxEntityLength }) else { return .entityTooLong }
        return .command(ConflictCheckSlashCommand(entities: entities))
    }

    /// 把实体串按空白与并列标点（顿号 / 逗号 / 分号）拆成候选，去空、去重保序。
    public static func entityCandidates(from raw: String) -> [String] {
        let separators = CharacterSet.whitespacesAndNewlines
            .union(CharacterSet(charactersIn: "、,，;；"))
        var seen = Set<String>()
        var result: [String] = []
        for piece in raw.components(separatedBy: separators) {
            let entity = piece.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !entity.isEmpty, seen.insert(entity).inserted else { continue }
            result.append(entity)
        }
        return result
    }

    private static func isSeparator(_ character: Character?) -> Bool {
        guard let character else { return false }
        return character == " " || character == "\t" || character == "\u{3000}"
    }
}

// MARK: - 利冲命中与结果

/// 一条命中的 OA 案件（对应后端 `hits[]`；CodingKeys 对齐 snake_case 线缆字段）。
public struct ConflictCheckHit: Codable, Equatable, Identifiable, Sendable {
    public var projectName: String
    public var projectNo: String
    public var customerName: String
    public var status: String
    public var statusOpen: Bool
    public var managerName: String
    public var relation: String
    public var appType: String
    public var cardNo: String
    /// 判定结论：`本所客户` / `案中他方`。
    public var role: String
    /// 判决依据原文（OA 的身份类型标注，如 `对方当事人`）。
    public var partyType: String
    public var managerIsMe: Bool

    public var id: String { "\(projectNo)|\(projectName)|\(status)|\(role)" }

    public init(
        projectName: String = "",
        projectNo: String = "",
        customerName: String = "",
        status: String = "",
        statusOpen: Bool = false,
        managerName: String = "",
        relation: String = "",
        appType: String = "",
        cardNo: String = "",
        role: String = "",
        partyType: String = "",
        managerIsMe: Bool = false
    ) {
        self.projectName = projectName
        self.projectNo = projectNo
        self.customerName = customerName
        self.status = status
        self.statusOpen = statusOpen
        self.managerName = managerName
        self.relation = relation
        self.appType = appType
        self.cardNo = cardNo
        self.role = role
        self.partyType = partyType
        self.managerIsMe = managerIsMe
    }

    private enum CodingKeys: String, CodingKey {
        case projectName = "project_name"
        case projectNo = "project_no"
        case customerName = "customer_name"
        case status
        case statusOpen = "status_open"
        case managerName = "manager_name"
        case relation
        case appType = "apptype"
        case cardNo = "card_no"
        case role
        case partyType = "party_type"
        case managerIsMe = "manager_is_me"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        projectName = try c.decodeIfPresent(String.self, forKey: .projectName) ?? ""
        projectNo = try c.decodeIfPresent(String.self, forKey: .projectNo) ?? ""
        customerName = try c.decodeIfPresent(String.self, forKey: .customerName) ?? ""
        status = try c.decodeIfPresent(String.self, forKey: .status) ?? ""
        statusOpen = try c.decodeIfPresent(Bool.self, forKey: .statusOpen) ?? false
        managerName = try c.decodeIfPresent(String.self, forKey: .managerName) ?? ""
        relation = try c.decodeIfPresent(String.self, forKey: .relation) ?? ""
        appType = try c.decodeIfPresent(String.self, forKey: .appType) ?? ""
        cardNo = try c.decodeIfPresent(String.self, forKey: .cardNo) ?? ""
        role = try c.decodeIfPresent(String.self, forKey: .role) ?? ""
        partyType = try c.decodeIfPresent(String.self, forKey: .partyType) ?? ""
        managerIsMe = try c.decodeIfPresent(Bool.self, forKey: .managerIsMe) ?? false
    }
}

/// 一次 `/cc` 利冲初筛结论（可由后端 `/contracts/conflicts/check` 响应直接解码）。
public struct ConflictCheckResult: Codable, Equatable, Sendable {
    /// 被查主体（本地字段；纯线缆解码时缺省空串，由调用方回填）。
    public var entity: String
    /// 三色结论（由后端五档映射得到，见 `ConflictCheckVerdict.fromBackendVerdict`）。
    public var verdict: ConflictCheckVerdict
    /// 后端原始五档值（`block / approve / review / none / unknown`），留痕与排查用。
    public var backendVerdict: String
    public var advice: String
    public var hits: [ConflictCheckHit]
    public var total: Int
    public var degradedReason: String?
    public var checkedAt: Date

    /// 是否属于「没查成 / 降级」：此时绝不能当作「无冲突」。
    public var isDegraded: Bool {
        let raw = backendVerdict.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return raw.isEmpty || raw == "unknown" || (degradedReason?.isEmpty == false)
    }

    /// 展示用建议：后端原文优先，空时回退到三色兜底句。
    public var displayAdvice: String {
        let trimmed = advice.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? verdict.defaultAdvice : trimmed
    }

    public init(
        entity: String = "",
        verdict: ConflictCheckVerdict,
        backendVerdict: String = "",
        advice: String = "",
        hits: [ConflictCheckHit] = [],
        total: Int? = nil,
        degradedReason: String? = nil,
        checkedAt: Date = Date()
    ) {
        self.entity = entity
        self.verdict = verdict
        self.backendVerdict = backendVerdict
        self.advice = advice
        self.hits = hits
        self.total = total ?? hits.count
        self.degradedReason = degradedReason
        self.checkedAt = checkedAt
    }

    /// 从后端五档结论装配三色结果（`degradedReason` 非空或 `unknown` → 黄灯）。
    public static func fromBackend(
        entity: String,
        backendVerdict: String,
        advice: String = "",
        hits: [ConflictCheckHit] = [],
        total: Int? = nil,
        degradedReason: String? = nil,
        checkedAt: Date = Date()
    ) -> ConflictCheckResult {
        let raw = backendVerdict.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let degraded = (degradedReason?.isEmpty == false) || raw.isEmpty || raw == "unknown"
        return ConflictCheckResult(
            entity: entity,
            verdict: ConflictCheckVerdict.fromBackendVerdict(raw, degraded: degraded),
            backendVerdict: raw,
            advice: advice,
            hits: hits,
            total: total,
            degradedReason: degradedReason,
            checkedAt: checkedAt
        )
    }

    /// 生成《利冲初筛核查留痕记录》。
    public func makeRecord(operatorName: String = "", note: String = "", savedAt: Date = Date()) -> ConflictCheckRecord {
        ConflictCheckRecord(
            entity: entity,
            verdict: verdict,
            backendVerdict: backendVerdict,
            advice: displayAdvice,
            hitCount: hits.count,
            isDegraded: isDegraded,
            checkedAt: checkedAt,
            savedAt: savedAt,
            operatorName: operatorName,
            note: note
        )
    }

    private enum CodingKeys: String, CodingKey {
        case entity
        case verdict
        case backendVerdict = "backend_verdict"
        case advice
        case hits
        case total
        case degradedReason = "degraded_reason"
        case checkedAt = "checked_at"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        entity = try c.decodeIfPresent(String.self, forKey: .entity) ?? ""
        let rawVerdict = try c.decodeIfPresent(String.self, forKey: .verdict) ?? "unknown"
        let reason = try c.decodeIfPresent(String.self, forKey: .degradedReason)
        let degraded = (reason?.isEmpty == false) || rawVerdict.lowercased() == "unknown"
        verdict = ConflictCheckVerdict.fromBackendVerdict(rawVerdict, degraded: degraded)
        backendVerdict = try c.decodeIfPresent(String.self, forKey: .backendVerdict) ?? rawVerdict
        advice = try c.decodeIfPresent(String.self, forKey: .advice) ?? ""
        hits = try c.decodeIfPresent([ConflictCheckHit].self, forKey: .hits) ?? []
        total = try c.decodeIfPresent(Int.self, forKey: .total) ?? hits.count
        degradedReason = reason
        checkedAt = try c.decodeIfPresent(Date.self, forKey: .checkedAt) ?? Date()
    }
}

// MARK: - 留痕记录

/// 《利冲初筛核查留痕记录》载体：一键保存本次 `/cc` 结论，供台账、导出与合规留痕。
public struct ConflictCheckRecord: Codable, Equatable, Identifiable, Sendable {
    public let id: String
    public var entity: String
    public var verdict: ConflictCheckVerdict
    public var backendVerdict: String
    public var advice: String
    public var hitCount: Int
    public var isDegraded: Bool
    public var checkedAt: Date
    public var savedAt: Date
    public var operatorName: String
    public var note: String

    public init(
        id: String = UUID().uuidString,
        entity: String,
        verdict: ConflictCheckVerdict,
        backendVerdict: String = "",
        advice: String = "",
        hitCount: Int = 0,
        isDegraded: Bool = false,
        checkedAt: Date = Date(),
        savedAt: Date = Date(),
        operatorName: String = "",
        note: String = ""
    ) {
        self.id = id
        self.entity = entity
        self.verdict = verdict
        self.backendVerdict = backendVerdict
        self.advice = advice
        self.hitCount = hitCount
        self.isDegraded = isDegraded
        self.checkedAt = checkedAt
        self.savedAt = savedAt
        self.operatorName = operatorName
        self.note = note
    }

    /// 一行留痕摘要（列表 / 导出首行用）。
    public var summaryLine: String {
        let degrade = isDegraded ? "（含降级，请人工核查）" : ""
        return "\(entity) · \(verdict.shortLabel) \(verdict.title)\(degrade) · 命中 \(hitCount) 条"
    }
}

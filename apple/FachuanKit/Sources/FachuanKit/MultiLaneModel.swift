import Foundation

// 按需多答的纯值模型：选择 / 目录校验 / 发送计划 / 栏键映射 / 逐栏状态。
//
// 与后端 `apps/agent/services/chat/multi.py` 的契约对齐：
// - `MAX_ANSWERS = 5` 是硬上限，超过在发送前拦截（服务端同样 400，不静默截断）；
// - 同一 kind 只保留第一项（`normalize_agents`），不支持同 kind 多模型；
// - 原生按需多答选择器只显式开放 1–3 栏：0 栏 = 会话默认单答，1 栏 = 单答该后端，
//   2–3 栏 = 显式多答（`explicitMultiRange`）。
// - 切后端时保留旧 model / thinkingLevel 并重新校验；不自动替换成新后端的默认模型，
//   否则可能悄悄换成更贵的模型。校验失败只给出缺失 / 不可用原因，由用户显式改选。

private func laneTrim(_ value: String?) -> String? {
    let trimmed = value?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    return trimmed.isEmpty ? nil : trimmed
}

// MARK: - 目录

/// 本轮可用的后端清单 + 账号权限 + 单答默认后端。
public struct MultiLaneCatalog: Equatable, Sendable {
    public var backends: [BackendOption]
    /// 当前账号有权限使用的后端 kind；nil = 不额外限制（以 `available` 为准）。
    public var permittedKinds: Set<String>?
    /// 单答（未显式选栏）时使用的会话默认后端；nil = 取清单第一项可用者。
    public var defaultKind: String?

    public init(backends: [BackendOption] = [], permittedKinds: Set<String>? = nil, defaultKind: String? = nil) {
        self.backends = backends
        self.permittedKinds = permittedKinds
        self.defaultKind = laneTrim(defaultKind)
    }

    public func backend(_ kind: String) -> BackendOption? {
        guard let key = laneTrim(kind) else { return nil }
        return backends.first { $0.kind == key }
    }

    public func isPermitted(_ kind: String) -> Bool {
        guard let permittedKinds else { return true }
        guard let key = laneTrim(kind) else { return false }
        return permittedKinds.contains(key)
    }

    /// 单答时实际使用的后端：显式 defaultKind 优先（即便不可用也要在发前报出原因），
    /// 否则取第一项可用且有权限的后端。
    public var resolvedDefaultKind: String? {
        if let declared = laneTrim(defaultKind) { return declared }
        return backends.first(where: { $0.available && isPermitted($0.kind) })?.kind
    }
}

// MARK: - 校验问题

public enum MultiLaneIssue: Equatable, Sendable {
    case duplicateKind(String)
    case tooManyLanes(limit: Int)
    case unknownBackend(String)
    case backendUnavailable(kind: String, reason: String)
    case noPermission(String)
    case modelUnavailable(backend: String, model: String)
    case thinkingUnavailable(backend: String, level: String)
    case noDefaultBackend

    public var laneKind: String? {
        switch self {
        case .duplicateKind(let kind), .unknownBackend(let kind), .noPermission(let kind):
            return kind
        case .backendUnavailable(let kind, _):
            return kind
        case .modelUnavailable(let backend, _), .thinkingUnavailable(let backend, _):
            return backend
        case .tooManyLanes, .noDefaultBackend:
            return nil
        }
    }

    public var message: String {
        switch self {
        case .duplicateKind(let kind):
            return kind.isEmpty ? "同一后端只能保留一栏" : "同一后端只能保留一栏（\(kind) 已选过），不支持同 kind 多模型"
        case .tooManyLanes(let limit):
            return "最多同时选择 \(limit) 栏回答"
        case .unknownBackend(let kind):
            return kind.isEmpty ? "未选择后端" : "后端清单中没有 \(kind)"
        case .backendUnavailable(let kind, let reason):
            return reason.isEmpty ? "\(kind) 当前不可用" : "\(kind) 当前不可用：\(reason)"
        case .noPermission(let kind):
            return "当前账号无权限使用 \(kind)"
        case .modelUnavailable(let backend, let model):
            return "\(backend) 不提供模型 \(model)，请重新选择（不会自动替换）"
        case .thinkingUnavailable(let backend, let level):
            return "\(backend) 不支持思考档位 \(level)，请重新选择（不会自动替换）"
        case .noDefaultBackend:
            return "没有可用的默认后端"
        }
    }
}

// MARK: - 选择

/// 一栏的选择：后端 + 可选模型 + 可选思考档位（nil = 平台默认）。
public struct MultiLaneChoice: Identifiable, Equatable, Sendable {
    public var kind: String
    public var model: String?
    public var thinkingLevel: String?

    public var id: String { kind }

    public init(kind: String, model: String? = nil, thinkingLevel: String? = nil) {
        self.kind = laneTrim(kind) ?? ""
        self.model = laneTrim(model)
        self.thinkingLevel = laneTrim(thinkingLevel)
    }
}

public enum MultiLaneEditResult: Equatable, Sendable {
    case added(MultiLaneChoice)
    case removed(MultiLaneChoice)
    case rejected([MultiLaneIssue])
}

public enum MultiLaneSwitchOutcome: Equatable, Sendable {
    case switched(MultiLaneChoice, issues: [MultiLaneIssue])
    case unchanged(MultiLaneChoice)
    case rejected([MultiLaneIssue])
}

/// 本轮参与方的值驱动选择。空 `lanes` = 单答会话默认后端；显式选 1 栏 = 单答该后端；
/// 选 2–3 栏 = 按需多答。
public struct MultiLaneSelection: Equatable, Sendable {
    /// 与后端 `services/chat/multi.py` 的 `MAX_ANSWERS` 同值：硬上限，超过发前拦截。
    public static let maxLanes = 5
    /// 原生按需多答选择器显式开放的栏数（值驱动 UI 的范围）。
    public static let pickerLaneRange = 1...3
    /// 显式多答的栏数范围（1 栏是单答，不叫多答）。
    public static let explicitMultiRange = 2...3

    public var lanes: [MultiLaneChoice]
    public var defaultKind: String?

    /// UI 选择器是否已经处于有效多选状态（空 lanes 表示会话默认单答）。

    public init(lanes: [MultiLaneChoice] = [], defaultKind: String? = nil) {
        self.lanes = lanes
        self.defaultKind = laneTrim(defaultKind)
    }

    /// 去重（同 kind 只保留第一项，含其模型与思考档位）并截到硬上限 5。
    public func normalized() -> MultiLaneSelection {
        var seen = Set<String>()
        var kept: [MultiLaneChoice] = []
        for lane in lanes {
            guard let kind = laneTrim(lane.kind), !kind.isEmpty, seen.insert(kind).inserted else { continue }
            kept.append(MultiLaneChoice(kind: kind, model: lane.model, thinkingLevel: lane.thinkingLevel))
            if kept.count == Self.maxLanes { break }
        }
        return MultiLaneSelection(lanes: kept, defaultKind: defaultKind)
    }

    public var isMulti: Bool {
        normalized().lanes.count >= MultiLaneSelection.explicitMultiRange.lowerBound
    }

    /// 追加一栏：同 kind 拒绝并保留第一项；达到硬上限 5 拒绝。
    @discardableResult
    public mutating func add(_ choice: MultiLaneChoice) -> MultiLaneEditResult {
        guard let kind = laneTrim(choice.kind) else {
            return .rejected([.unknownBackend("")])
        }
        if lanes.contains(where: { laneTrim($0.kind) == kind }) {
            return .rejected([.duplicateKind(kind)])
        }
        if lanes.count >= Self.maxLanes {
            return .rejected([.tooManyLanes(limit: Self.maxLanes)])
        }
        let added = MultiLaneChoice(kind: kind, model: choice.model, thinkingLevel: choice.thinkingLevel)
        lanes.append(added)
        return .added(added)
    }

    @discardableResult
    public mutating func add(kind: String, model: String? = nil, thinkingLevel: String? = nil) -> MultiLaneEditResult {
        add(MultiLaneChoice(kind: kind, model: model, thinkingLevel: thinkingLevel))
    }

    /// 选择器勾选 / 取消：已选则移除，未选则追加（受同 kind 与上限约束）。
    @discardableResult
    public mutating func toggle(_ kind: String) -> MultiLaneEditResult {
        guard let key = laneTrim(kind) else { return .rejected([.unknownBackend("")]) }
        if let index = lanes.firstIndex(where: { laneTrim($0.kind) == key }) {
            return .removed(lanes.remove(at: index))
        }
        return add(MultiLaneChoice(kind: key))
    }

    @discardableResult
    public mutating func setModel(_ model: String?, forKind kind: String) -> Bool {
        guard let key = laneTrim(kind),
              let index = lanes.firstIndex(where: { laneTrim($0.kind) == key }) else { return false }
        lanes[index].model = laneTrim(model)
        return true
    }

    @discardableResult
    public mutating func setThinkingLevel(_ level: String?, forKind kind: String) -> Bool {
        guard let key = laneTrim(kind),
              let index = lanes.firstIndex(where: { laneTrim($0.kind) == key }) else { return false }
        lanes[index].thinkingLevel = laneTrim(level)
        return true
    }

    /// 切换某栏后端：旧 model / thinkingLevel 原样保留并立即按新后端重校验。
    /// 不自动替换成新后端的默认模型——新默认可能更贵，必须由用户显式确认。
    @discardableResult
    public mutating func switchBackend(
        fromKind kind: String,
        to newKind: String,
        catalog: MultiLaneCatalog
    ) -> MultiLaneSwitchOutcome {
        guard let old = laneTrim(kind),
              let index = lanes.firstIndex(where: { laneTrim($0.kind) == old }) else {
            return .rejected([.unknownBackend(laneTrim(kind) ?? "")])
        }
        guard let next = laneTrim(newKind) else {
            return .rejected([.unknownBackend("")])
        }
        if next == old { return .unchanged(lanes[index]) }
        if lanes.contains(where: { laneTrim($0.kind) == next }) {
            return .rejected([.duplicateKind(next)])
        }
        var choice = lanes[index]
        choice.kind = next
        lanes[index] = choice
        return .switched(choice, issues: Self.issues(for: choice, catalog: catalog))
    }

    /// 发送前校验：重复 kind / 超限 / 不可用 / 无权限 / 模型或档位缺失全部拦截。
    public func validation(in catalog: MultiLaneCatalog) -> [MultiLaneIssue] {
        if lanes.isEmpty {
            guard let kind = laneTrim(defaultKind) ?? catalog.resolvedDefaultKind else { return [.noDefaultBackend] }
            return Self.backendIssues(for: kind, catalog: catalog)
        }
        var issues: [MultiLaneIssue] = []
        if lanes.count > Self.maxLanes {
            issues.append(.tooManyLanes(limit: Self.maxLanes))
        }
        var seen = Set<String>()
        for lane in lanes {
            let kind = laneTrim(lane.kind) ?? ""
            guard seen.insert(kind).inserted else {
                issues.append(.duplicateKind(kind))
                continue
            }
            issues.append(contentsOf: Self.issues(for: lane, catalog: catalog))
        }
        return issues
    }

    public func resolve(in catalog: MultiLaneCatalog, hasMaterials: Bool = false) -> MultiLaneResolution {
        let issues = validation(in: catalog)
        guard issues.isEmpty else { return MultiLaneResolution(issues: issues, plan: nil) }
        let choices: [MultiLaneChoice]
        if lanes.isEmpty {
            guard let kind = laneTrim(defaultKind) ?? catalog.resolvedDefaultKind else {
                return MultiLaneResolution(issues: [.noDefaultBackend], plan: nil)
            }
            choices = [MultiLaneChoice(kind: kind)]
        } else {
            choices = lanes
        }
        let participants = choices.map { choice -> MultiLaneParticipant in
            let label = catalog.backend(choice.kind)?.label ?? choice.kind
            let spec = AgentSpec(
                kind: choice.kind,
                model: laneTrim(choice.model),
                thinkingLevel: laneTrim(choice.thinkingLevel)
            )
            return MultiLaneParticipant(spec: spec, label: label)
        }
        return MultiLaneResolution(issues: [], plan: MultiLanePlan(participants: participants, hasMaterials: hasMaterials))
    }

    /// 发前拦截入口：有任一问题就返回 nil（不发送）。
    public func sendSpecs(in catalog: MultiLaneCatalog) -> [AgentSpec]? {
        resolve(in: catalog).plan?.specs
    }

    private static func backendIssues(for kind: String, catalog: MultiLaneCatalog) -> [MultiLaneIssue] {
        guard let key = laneTrim(kind), !key.isEmpty else { return [.unknownBackend("")] }
        guard let backend = catalog.backend(key) else { return [.unknownBackend(key)] }
        guard catalog.isPermitted(key) else { return [.noPermission(key)] }
        guard backend.available else {
            let reason = laneTrim(backend.reason) ?? ""
            return [.backendUnavailable(kind: key, reason: reason.isEmpty ? "后端未就绪" : reason)]
        }
        return []
    }

    private static func issues(for choice: MultiLaneChoice, catalog: MultiLaneCatalog) -> [MultiLaneIssue] {
        var issues = backendIssues(for: choice.kind, catalog: catalog)
        guard issues.isEmpty, let backend = catalog.backend(choice.kind) else { return issues }
        if let model = laneTrim(choice.model), let models = backend.models,
           models.isEmpty || !models.contains(model) {
            issues.append(.modelUnavailable(backend: choice.kind, model: model))
        }
        if let level = laneTrim(choice.thinkingLevel), let levels = backend.thinkingLevels,
           levels.isEmpty || !levels.contains(level) {
            issues.append(.thinkingUnavailable(backend: choice.kind, level: level))
        }
        return issues
    }
}

// MARK: - 参与计划

public struct MultiLaneParticipant: Equatable, Sendable {
    public let spec: AgentSpec
    public let label: String

    public init(spec: AgentSpec, label: String) {
        self.spec = spec
        self.label = label
    }

    public var kind: String { spec.kind }
    public var model: String? { spec.model }
    public var thinkingLevel: String? { spec.thinkingLevel }

    public var summary: String {
        var parts = [label]
        if let model, !model.isEmpty { parts.append(model) }
        if let thinkingLevel, !thinkingLevel.isEmpty { parts.append("思考 \(thinkingLevel)") }
        return parts.joined(separator: " · ")
    }
}

/// 发前向律师展示的实际参与计划：实际参与者、真实请求数、材料外发提示与额外评审开销说明。
/// 额外评审开销只做定性提示，不编造金额 / 百分比 / token 数。
public struct MultiLanePlan: Equatable, Sendable {
    public let participants: [MultiLaneParticipant]
    public let isMulti: Bool
    public let hasMaterials: Bool
    public let materialsNotice: String?
    public let extraReviewNotice: String?

    public init(participants: [MultiLaneParticipant], hasMaterials: Bool = false) {
        self.participants = participants
        self.hasMaterials = hasMaterials
        let multi = participants.count > 1
        isMulti = multi
        if multi, hasMaterials {
            let names = participants.map(\.label).joined(separator: "、")
            materialsNotice = "本轮材料会同时发送给 \(participants.count) 个后端：\(names)。"
        } else {
            materialsNotice = nil
        }
        extraReviewNotice = multi
            ? "多答会增加额外评审开销：如需综合评审，评审批次会再调用模型，具体费用以实际用量为准。"
            : nil
    }

    public var specs: [AgentSpec] { participants.map(\.spec) }
    /// 本轮实际会发出的后端请求数（每个参与后端各一次）。
    public var requestCount: Int { participants.count }

    public var summary: String {
        let descriptions = participants.map(\.summary)
        guard !descriptions.isEmpty else { return "实际参与者：无" }
        if descriptions.count == 1 { return "实际参与者：\(descriptions[0])" }
        return "实际参与者（\(descriptions.count) 个）：\(descriptions.joined(separator: "、"))"
    }
}

public struct MultiLaneResolution: Equatable, Sendable {
    public let issues: [MultiLaneIssue]
    public let plan: MultiLanePlan?

    public var canSend: Bool { issues.isEmpty && plan != nil }
    public var blockingMessage: String? {
        issues.isEmpty ? nil : issues.map(\.message).joined(separator: "；")
    }
}

// MARK: - 栏键与逐栏状态

/// 一栏的全局唯一键：账号 / 会话 / 客户端轮次 / 后端 kind。
/// 不能只用 kind：不同账号、会话或轮次里同一个后端是不同栏；同轮内 kind 去重由选择层保证。
public struct LaneKey: Hashable, Codable, Sendable {
    public let account: String
    public let session: String
    public let clientTurn: String
    public let agentKind: String

    public init(account: String, session: String, clientTurn: String, agentKind: String) {
        self.account = laneTrim(account) ?? ""
        self.session = laneTrim(session) ?? ""
        self.clientTurn = laneTrim(clientTurn) ?? ""
        self.agentKind = laneTrim(agentKind) ?? ""
    }
}

public enum LanePhase: String, Equatable, Sendable {
    case pending, running, completed, failed, cancelled
}

/// 这一栏答案的来源：哪个后端、哪个模型、哪个思考档位、服务端 run_id。
public struct LaneSource: Equatable, Sendable {
    public let kind: String
    public let model: String?
    public let thinkingLevel: String?
    public var runID: String?

    public init(kind: String, model: String? = nil, thinkingLevel: String? = nil, runID: String? = nil) {
        self.kind = kind
        self.model = laneTrim(model)
        self.thinkingLevel = laneTrim(thinkingLevel)
        self.runID = laneTrim(runID)
    }

    public var label: String {
        var parts = [kind]
        if let model, !model.isEmpty { parts.append(model) }
        if let thinkingLevel, !thinkingLevel.isEmpty { parts.append("思考 \(thinkingLevel)") }
        return parts.joined(separator: " · ")
    }
}

/// 每栏独立的状态：耗时 / 来源 / 失败原因 / 完成回执，数组顺序按选择顺序。
public struct LaneStatus: Identifiable, Equatable, Sendable {
    public let key: LaneKey
    public let order: Int
    public var phase: LanePhase = .pending
    public var source: LaneSource
    public var startedAt: Date?
    public var finishedAt: Date?
    /// 本栏独立耗时（秒）：首次受理帧到 error / done 收尾；未收尾为 nil。
    public var duration: TimeInterval?
    public var failure: String?
    public var messageID: Int?
    public var finishReason: String?
    public var isDegraded: Bool = false
    /// 收到本栏 done 才关闭；error 只标失败原因，仍等本栏 done 收尾（与后端失败矩阵一致）。
    public var isClosed: Bool = false

    public var id: LaneKey { key }
    public var kind: String { key.agentKind }
}

public enum LaneEventDisposition: Equatable, Sendable {
    case accepted(LaneKey)
    case duplicate(LaneKey)
    case late(LaneKey)
    case turnLevelTodo(id: String)
    case duplicateTurnLevelTodo(id: String)
    case ignored
}

/// 一轮多答的运行投影：把 SSE 帧按 agent / run_id / tool_call_id 归到对应栏，
/// 并记录无 agent 的轮级待办（只处理一次）。所有方法都是纯值变换，时钟由调用方注入。
public struct MultiLaneRunTracker: Equatable, Sendable {
    public let account: String
    public let session: String
    public let clientTurn: String
    /// 始终按选择顺序排列；事件到达顺序不改变栏序。
    public private(set) var statuses: [LaneStatus]
    /// 服务端 run_id → 所属栏。
    public private(set) var runIDs: [String: LaneKey] = [:]
    /// 工具调用 tool_call_id → 所属栏（工具帧缺 agent 时仍能归栏）。
    public private(set) var toolCalls: [String: LaneKey] = [:]
    /// 无 agent 轮级待办的已受理键（"approval:<id>" / "question:<id>" / "error"），到达顺序。
    public private(set) var turnTodos: [String] = []
    private var laneRunIDs: [String: String] = [:]
    private var handledTurnKeys: Set<String> = []

    public init(account: String, session: String, clientTurn: String, specs: [AgentSpec]) {
        self.account = laneTrim(account) ?? ""
        self.session = laneTrim(session) ?? ""
        self.clientTurn = laneTrim(clientTurn) ?? ""
        var seen = Set<String>()
        var built: [LaneStatus] = []
        for spec in specs {
            guard let kind = laneTrim(spec.kind), !kind.isEmpty, seen.insert(kind).inserted else { continue }
            let key = LaneKey(account: self.account, session: self.session, clientTurn: self.clientTurn, agentKind: kind)
            let source = LaneSource(kind: kind, model: spec.model, thinkingLevel: spec.thinkingLevel)
            built.append(LaneStatus(key: key, order: built.count, source: source))
        }
        statuses = built
    }

    public init(account: String, session: String, clientTurn: String, plan: MultiLanePlan) {
        self.init(account: account, session: session, clientTurn: clientTurn, specs: plan.specs)
    }

    public var isSettled: Bool { !statuses.isEmpty && statuses.allSatisfy(\.isClosed) }
    public var failedKinds: [String] { statuses.filter { $0.phase == .failed }.map(\.kind) }
    public var completedKinds: [String] { statuses.filter { $0.phase == .completed }.map(\.kind) }

    public func status(forKind kind: String) -> LaneStatus? {
        guard let key = laneTrim(kind) else { return nil }
        return statuses.first { $0.kind == key }
    }

    public func laneKey(forRunID runID: String) -> LaneKey? {
        guard let key = laneTrim(runID) else { return nil }
        return runIDs[key]
    }

    public func laneKey(forToolCallID toolCallID: String) -> LaneKey? {
        guard let key = laneTrim(toolCallID) else { return nil }
        return toolCalls[key]
    }

    public func runID(forKind kind: String) -> String? {
        guard let key = laneTrim(kind) else { return nil }
        return laneRunIDs[key]
    }

    public func toolCallIDs(forKind kind: String) -> [String] {
        guard let key = laneTrim(kind) else { return [] }
        return toolCalls.filter { $0.value.agentKind == key }.map(\.key).sorted()
    }

    @discardableResult
    public mutating func consume(_ event: AgentStreamEvent, at date: Date = Date()) -> LaneEventDisposition {
        let kind = laneTrim(event.agent)
        let runID = laneTrim(event.runId)
        let toolCallID = laneTrim(event.toolCallId)

        guard let kind else {
            return consumeUnattributed(event, runID: runID, toolCallID: toolCallID, at: date)
        }
        guard let index = statuses.firstIndex(where: { $0.kind == kind }) else { return .ignored }
        let key = statuses[index].key

        // 已映射到别栏的 run_id / tool_call_id 不能串栏（重复帧、迟到帧、串轮帧）。
        if let toolCallID, let mapped = toolCalls[toolCallID], mapped != key { return .ignored }
        if let runID {
            if let mapped = runIDs[runID], mapped != key { return .ignored }
            if let existing = laneRunIDs[kind], existing != runID { return .ignored }
        }
        if statuses[index].isClosed {
            return event.type == "done" ? .duplicate(key) : .late(key)
        }
        return apply(event, to: index, runID: runID, toolCallID: toolCallID, at: date)
    }

    private mutating func consumeUnattributed(
        _ event: AgentStreamEvent,
        runID: String?,
        toolCallID: String?,
        at date: Date
    ) -> LaneEventDisposition {
        // 工具帧可以缺 agent：凭之前 tool_call 建立的 tool_call_id 映射归栏。
        if let toolCallID, let key = toolCalls[toolCallID],
           let index = statuses.firstIndex(where: { $0.key == key }) {
            if statuses[index].isClosed {
                return event.type == "done" ? .duplicate(key) : .late(key)
            }
            if let runID {
                if let mapped = runIDs[runID], mapped != key { return .ignored }
                if let existing = laneRunIDs[key.agentKind], existing != runID { return .ignored }
            }
            return apply(event, to: index, runID: runID, toolCallID: toolCallID, at: date)
        }
        switch event.type {
        case "approval_request":
            guard let raw = laneTrim(event.approvalId) else { return .ignored }
            return registerTurnLevel(id: "approval:\(raw)")
        case "question_request":
            guard let raw = laneTrim(event.questionId) else { return .ignored }
            return registerTurnLevel(id: "question:\(raw)")
        case "error":
            return registerTurnError(event, at: date)
        default:
            // 多栏缺 agent 的正文 / 终帧 / usage 不猜栏位，避免污染别的栏。
            return .ignored
        }
    }

    private mutating func apply(
        _ event: AgentStreamEvent,
        to index: Int,
        runID: String?,
        toolCallID: String?,
        at date: Date
    ) -> LaneEventDisposition {
        let key = statuses[index].key
        if let runID {
            runIDs[runID] = key
            laneRunIDs[key.agentKind] = runID
            statuses[index].source.runID = runID
        }
        if let toolCallID { toolCalls[toolCallID] = key }

        switch event.type {
        case "error":
            guard statuses[index].failure == nil else { return .duplicate(key) }
            ensureStarted(&statuses[index], at: date)
            statuses[index].failure = laneTrim(event.message) ?? laneTrim(event.code) ?? "请求失败"
            statuses[index].phase = .failed
            statuses[index].finishedAt = date
            statuses[index].duration = max(0, date.timeIntervalSince(statuses[index].startedAt ?? date))
            return .accepted(key)

        case "done":
            guard !statuses[index].isClosed else { return .duplicate(key) }
            ensureStarted(&statuses[index], at: date)
            statuses[index].finishedAt = date
            statuses[index].duration = max(0, date.timeIntervalSince(statuses[index].startedAt ?? date))
            statuses[index].isClosed = true
            let reason = laneTrim(event.finishReason) ?? (statuses[index].failure == nil ? "ok" : "error")
            statuses[index].finishReason = reason
            if statuses[index].failure != nil {
                statuses[index].phase = .failed
            } else if reason == "cancelled" {
                statuses[index].phase = .cancelled
            } else if reason == "ok" || reason == "degraded" {
                statuses[index].phase = .completed
                statuses[index].isDegraded = reason == "degraded"
                if let messageID = event.messageId, messageID > 0 {
                    statuses[index].messageID = messageID
                }
            } else {
                statuses[index].phase = .failed
                statuses[index].failure = laneTrim(event.reason) ?? "回答未完成（\(reason)）"
            }
            return .accepted(key)

        default:
            ensureStarted(&statuses[index], at: date)
            if statuses[index].phase == .pending { statuses[index].phase = .running }
            return .accepted(key)
        }
    }

    private func ensureStarted(_ status: inout LaneStatus, at date: Date) {
        if status.startedAt == nil { status.startedAt = date }
        if status.phase == .pending { status.phase = .running }
    }

    private mutating func registerTurnLevel(id: String) -> LaneEventDisposition {
        guard handledTurnKeys.insert(id).inserted else { return .duplicateTurnLevelTodo(id: id) }
        turnTodos.append(id)
        return .turnLevelTodo(id: id)
    }

    /// 无 agent 的 turn 级 error 只受理一次；只影响尚未收尾的栏，已完成/已失败的答案不被吞。
    private mutating func registerTurnError(_ event: AgentStreamEvent, at date: Date) -> LaneEventDisposition {
        let id = "error"
        guard handledTurnKeys.insert(id).inserted else { return .duplicateTurnLevelTodo(id: id) }
        turnTodos.append(id)
        let reason = laneTrim(event.message) ?? laneTrim(event.code) ?? "请求失败"
        for index in statuses.indices where !statuses[index].isClosed && statuses[index].failure == nil {
            ensureStarted(&statuses[index], at: date)
            statuses[index].failure = reason
            statuses[index].phase = .failed
            statuses[index].finishedAt = date
            statuses[index].duration = max(0, date.timeIntervalSince(statuses[index].startedAt ?? date))
        }
        return .turnLevelTodo(id: id)
    }
}

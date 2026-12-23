import Foundation
import Observation

// MARK: - 权威轮次（turn）

/// 服务端会话内的用户提问轮次（从 1 起）。
///
/// 只接受显式构造的正整数；模型与解析器都不从当前已加载数组下标、消息 ID
/// 或界面可见组号推算它。
public struct ReviewTurn: Equatable, Comparable, Sendable {
    public let value: Int

    public init?(_ raw: Int) {
        guard raw >= 1 else { return nil }
        value = raw
    }

    public static func < (lhs: ReviewTurn, rhs: ReviewTurn) -> Bool {
        lhs.value < rhs.value
    }
}

/// 服务端显式给出的「用户消息 → 轮次」映射。
///
/// `serverTurn` 只能取自服务端的显式标注字段；加载窗口里的第几个用户消息、
/// 消息主键数值、可见组号都不是轮次。映射缺失或不唯一时解析必须阻断。
public struct ReviewTurnMapping: Equatable, Sendable {
    public struct Entry: Equatable, Sendable {
        public let sessionId: String
        public let userMessageId: Int
        public let turn: Int

        public init(sessionId: String, userMessageId: Int, turn: Int) {
            self.sessionId = sessionId
            self.userMessageId = userMessageId
            self.turn = turn
        }
    }

    /// 一条服务端消息标注：`serverTurn == nil` 表示服务端没有给出权威轮次。
    public struct ServerAnnotation: Equatable, Sendable {
        public let sessionId: String
        public let messageId: Int
        public let role: String
        public let serverTurn: Int?

        public init(sessionId: String, messageId: Int, role: String, serverTurn: Int?) {
            self.sessionId = sessionId
            self.messageId = messageId
            self.role = role
            self.serverTurn = serverTurn
        }
    }

    private let turnsByKey: [String: ReviewTurn]
    private let ambiguousKeys: Set<String>

    public init(entries: [Entry]) {
        var map: [String: ReviewTurn] = [:]
        var ambiguous: Set<String> = []
        for entry in entries {
            let sessionId = entry.sessionId.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !sessionId.isEmpty, entry.userMessageId > 0, let turn = ReviewTurn(entry.turn) else { continue }
            let key = Self.key(sessionId: sessionId, messageId: entry.userMessageId)
            if ambiguous.contains(key) { continue }
            if let existing = map[key] {
                if existing != turn {
                    map.removeValue(forKey: key)
                    ambiguous.insert(key)
                }
            } else {
                map[key] = turn
            }
        }
        turnsByKey = map
        ambiguousKeys = ambiguous
    }

    /// 只读取服务端标注的 `serverTurn`，绝不按数组顺序计数。
    public static func fromServerAnnotations(_ rows: [ServerAnnotation]) -> ReviewTurnMapping {
        let entries = rows.compactMap { row -> Entry? in
            guard row.role.lowercased() == "user", let serverTurn = row.serverTurn else { return nil }
            return Entry(sessionId: row.sessionId, userMessageId: row.messageId, turn: serverTurn)
        }
        return ReviewTurnMapping(entries: entries)
    }

    /// 与 Web `fusion.ts` `reviewTurnOf` 及后端 `ReviewIn.turn` 同口径：
    /// - 只有 `windowComplete == true`（历史已翻到顶或总条数不足一页）才建立权威轮次映射；
    ///   截断的 200 条窗口必须返回 `nil`，绝不把后半页消息错挂到错误轮次；
    /// - 跳过无服务端编号的本地提问副本（`isLocalCopy`），遇到尚未落库的用户消息即停止。
    public static func fromCompleteTranscript(
        sessionId: String,
        messages: [CopilotMessage],
        windowComplete: Bool
    ) -> ReviewTurnMapping? {
        let trimmed = sessionId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard windowComplete, !trimmed.isEmpty else { return nil }
        var turn = 0
        var entries: [Entry] = []
        for message in messages where !message.isLocalCopy {
            guard message.role == .user else { continue }
            guard let serverId = message.serverId, serverId > 0 else { break }
            turn += 1
            entries.append(Entry(sessionId: trimmed, userMessageId: serverId, turn: turn))
        }
        return entries.isEmpty ? nil : ReviewTurnMapping(entries: entries)
    }

    /// 完整历史窗口里的当前轮次（= 第几条 user 消息，1 起，与后端 `ReviewIn.turn` /
    /// Web `fusion.ts` `reviewTurnOf` 同口径）。
    ///
    /// 与 `fromCompleteTranscript` 的区别：刚发完一轮时本地 user 气泡还没有 serverId
    /// （`done` 帧只回填助手消息主键），旧实现会在这里返 nil 把每轮新会话都误阻断；
    /// 窗口完整时用户消息条数就是服务端轮次，不需要先等一次历史刷新。
    public static func completeTranscriptTurn(
        messages: [CopilotMessage],
        windowComplete: Bool
    ) -> ReviewTurn? {
        guard windowComplete else { return nil }
        let count = messages.filter { $0.role == .user && !$0.isLocalCopy }.count
        return ReviewTurn(count)
    }

    /// 提取指定用户提问轮次下实际作答的参与栏（按消息到达保序去重，排除 `synthesis` 合成结果栏）；
    /// 若本轮尚无已落库助手回复则回退到当前选中的参与栏。
    public static func lanesForTurn(
        userMessageId: Int,
        in messages: [CopilotMessage],
        defaultKind: String?,
        fallbackKinds: [String]
    ) -> [String] {
        guard userMessageId > 0,
              let startIndex = messages.firstIndex(where: {
                  $0.role == .user && !$0.isLocalCopy && $0.serverId == userMessageId
              }) else {
            return lanesForLastTurn(in: messages, defaultKind: defaultKind, fallbackKinds: fallbackKinds)
        }
        return lanesAfter(startIndex: startIndex, in: messages, defaultKind: defaultKind, fallbackKinds: fallbackKinds)
    }

    /// 刚发完一轮时本地 user 气泡还没有 serverId；直接按「最后一条非副本用户消息」
    /// 后面的助手栏取实际参与者，而不是回退到当前选择器状态。
    public static func lanesForLastTurn(
        in messages: [CopilotMessage],
        defaultKind: String?,
        fallbackKinds: [String]
    ) -> [String] {
        guard let startIndex = messages.lastIndex(where: { $0.role == .user && !$0.isLocalCopy }) else {
            return ReviewScopeResolver.normalizedAgents(fallbackKinds)
        }
        return lanesAfter(startIndex: startIndex, in: messages, defaultKind: defaultKind, fallbackKinds: fallbackKinds)
    }

    private static func lanesAfter(
        startIndex: Int,
        in messages: [CopilotMessage],
        defaultKind: String?,
        fallbackKinds: [String]
    ) -> [String] {
        let fallbackLane = (defaultKind ?? "pi").trimmingCharacters(in: .whitespacesAndNewlines)
        let resolvedDefault = fallbackLane.isEmpty ? "pi" : fallbackLane
        var seen = Set<String>()
        var lanes: [String] = []
        for message in messages.dropFirst(startIndex + 1) {
            if message.role == .user && !message.isLocalCopy { break }
            guard message.role == .assistant else { continue }
            let raw = (message.agentKind ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let kind = raw.isEmpty ? resolvedDefault : raw
            guard kind != "synthesis", seen.insert(kind).inserted else { continue }
            lanes.append(kind)
        }
        return lanes.isEmpty ? ReviewScopeResolver.normalizedAgents(fallbackKinds) : lanes
    }

    public func turn(sessionId: String, userMessageId: Int) -> ReviewTurn? {
        let trimmed = sessionId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, userMessageId > 0 else { return nil }
        let key = Self.key(sessionId: trimmed, messageId: userMessageId)
        guard !ambiguousKeys.contains(key) else { return nil }
        return turnsByKey[key]
    }

    private static func key(sessionId: String, messageId: Int) -> String {
        "\(sessionId)|\(messageId)"
    }
}

public enum ReviewScopeBlockReason: Equatable, Sendable {
    case emptySession
    case missingAuthoritativeTurnMapping
    case noAgents
    case exceedsServerLaneLimit(Int)

    public var displayText: String {
        switch self {
        case .emptySession:
            return "尚未选择会话"
        case .missingAuthoritativeTurnMapping:
            return "无法确认权威轮次：服务端没有给出这一轮的用户提问映射，已阻断评审与综合"
        case .noAgents:
            return "本轮没有可评审的栏"
        case .exceedsServerLaneLimit(let limit):
            return "参与栏数超过服务端上限（最多 \(limit) 栏）"
        }
    }
}

public struct ReviewScope: Equatable, Sendable {
    public let sessionId: String
    public let turn: ReviewTurn
    public let userMessageId: Int?
    public let agents: [String]

    public init(sessionId: String, turn: ReviewTurn, userMessageId: Int? = nil, agents: [String]) {
        self.sessionId = sessionId
        self.turn = turn
        self.userMessageId = userMessageId
        self.agents = agents
    }

    public var turnValue: Int { turn.value }
}

public enum ReviewScopeResolution: Equatable, Sendable {
    case ready(ReviewScope)
    case blocked(ReviewScopeBlockReason)

    public var scope: ReviewScope? {
        if case .ready(let scope) = self { return scope }
        return nil
    }

    public var blockedReason: ReviewScopeBlockReason? {
        if case .blocked(let reason) = self { return reason }
        return nil
    }
}

/// 把服务端权威映射解析成一次评审/综合的目标。
///
/// 入参里没有「加载窗口下标」「可见组号」这类位置量；没有映射就不产出目标。
public enum ReviewScopeResolver {
    public static func resolve(
        sessionId: String,
        userMessageId: Int,
        mapping: ReviewTurnMapping?,
        agents: [String],
        maxLanes: Int? = nil
    ) -> ReviewScopeResolution {
        let trimmedSession = sessionId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedSession.isEmpty else { return .blocked(.emptySession) }
        let turn = mapping?.turn(sessionId: trimmedSession, userMessageId: userMessageId)
        return resolve(
            sessionId: trimmedSession,
            turn: turn,
            userMessageId: userMessageId,
            agents: agents,
            maxLanes: maxLanes
        )
    }

    /// 直接以解析出的轮次构造目标（调用方已校验 `windowComplete`）；没有轮次则显式阻断。
    public static func resolve(
        sessionId: String,
        turn: ReviewTurn?,
        userMessageId: Int?,
        agents: [String],
        maxLanes: Int? = nil
    ) -> ReviewScopeResolution {
        let trimmedSession = sessionId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedSession.isEmpty else { return .blocked(.emptySession) }

        let lanes = normalizedAgents(agents)
        guard !lanes.isEmpty else { return .blocked(.noAgents) }
        if let maxLanes, maxLanes > 0, lanes.count > maxLanes {
            return .blocked(.exceedsServerLaneLimit(maxLanes))
        }
        guard let turn else { return .blocked(.missingAuthoritativeTurnMapping) }
        return .ready(ReviewScope(
            sessionId: trimmedSession,
            turn: turn,
            userMessageId: userMessageId,
            agents: lanes
        ))
    }

    public static func normalizedAgents(_ agents: [String]) -> [String] {
        var seen = Set<String>()
        var out: [String] = []
        for agent in agents {
            let trimmed = agent.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty, seen.insert(trimmed).inserted else { continue }
            out.append(trimmed)
        }
        return out
    }
}

// MARK: - 栏显示名

public enum ReviewSynthesisAgentLabel {
    /// 与 Web `agentLabel` 同口径；未知 kind 原样显示，不猜。
    public static func label(for kind: String) -> String {
        let trimmed = kind.trimmingCharacters(in: .whitespacesAndNewlines)
        switch trimmed {
        case "pi": return "Pi"
        case "dsh": return "DeepSeek Harness"
        case "openai-agents": return "OpenAI Agents"
        case "antigravity": return "Antigravity"
        case "claude-agent": return "Claude Agent"
        case "qoder": return "Qoder"
        case "pydantic-ai": return "Pydantic AI"
        case "synthesis": return "综合结论"
        default: return trimmed
        }
    }
}

// MARK: - 线上契约（snake_case，统一走 FachuanJSON）

public struct ReviewOptions: Codable, Equatable, Sendable {
    public var rubricIds: [String]
    public var judgeModels: [String]
    public var maxLanes: Int

    public init(rubricIds: [String], judgeModels: [String], maxLanes: Int) {
        self.rubricIds = rubricIds
        self.judgeModels = judgeModels
        self.maxLanes = maxLanes
    }
}

public struct ReviewRunRequest: Codable, Equatable, Sendable {
    public var turn: Int
    public var agents: [String]
    public var rubricId: String
    public var judgeModels: [String]

    public init(turn: Int, agents: [String], rubricId: String, judgeModels: [String]) {
        self.turn = turn
        self.agents = agents
        self.rubricId = rubricId
        self.judgeModels = judgeModels
    }
}

public struct ReviewLane: Codable, Equatable, Sendable, Identifiable {
    public var lane: String
    public var valid: Int
    public var yes: Int
    public var score: Double?
    public var oneLine: String

    public var id: String { lane }

    public init(lane: String, valid: Int, yes: Int, score: Double?, oneLine: String) {
        self.lane = lane
        self.valid = valid
        self.yes = yes
        self.score = score
        self.oneLine = oneLine
    }
}

public struct ReviewVerdict: Codable, Equatable, Sendable {
    public var rubricId: String
    public var lane: String
    public var criteriaMet: Bool?
    public var explanation: String
    public var evidenceQuote: String
    public var judgeModel: String
    public var attempts: Int
    public var unscoredReason: String

    public init(
        rubricId: String,
        lane: String,
        criteriaMet: Bool?,
        explanation: String = "",
        evidenceQuote: String = "",
        judgeModel: String = "",
        attempts: Int = 0,
        unscoredReason: String = ""
    ) {
        self.rubricId = rubricId
        self.lane = lane
        self.criteriaMet = criteriaMet
        self.explanation = explanation
        self.evidenceQuote = evidenceQuote
        self.judgeModel = judgeModel
        self.attempts = attempts
        self.unscoredReason = unscoredReason
    }
}

public struct ReviewCluster: Codable, Equatable, Sendable {
    public var memberIds: [String]
    public var representativeId: String
    public var tie: Bool

    public init(memberIds: [String], representativeId: String, tie: Bool) {
        self.memberIds = memberIds
        self.representativeId = representativeId
        self.tie = tie
    }
}

public struct ReviewResult: Codable, Equatable, Sendable {
    public var reviewId: String
    public var sessionId: String
    public var turn: Int
    public var rubricId: String
    public var rubricVersion: String
    public var stage: String
    public var lanes: [ReviewLane]
    public var verdicts: [ReviewVerdict]
    public var headline: String
    public var unverified: [String]
    public var tokens: [String: Int]
    public var clusters: [ReviewCluster]
    public var clustersError: String

    public init(
        reviewId: String,
        sessionId: String,
        turn: Int,
        rubricId: String,
        rubricVersion: String = "",
        stage: String = "shadow",
        lanes: [ReviewLane] = [],
        verdicts: [ReviewVerdict] = [],
        headline: String = "",
        unverified: [String] = [],
        tokens: [String: Int] = [:],
        clusters: [ReviewCluster] = [],
        clustersError: String = ""
    ) {
        self.reviewId = reviewId
        self.sessionId = sessionId
        self.turn = turn
        self.rubricId = rubricId
        self.rubricVersion = rubricVersion
        self.stage = stage
        self.lanes = lanes
        self.verdicts = verdicts
        self.headline = headline
        self.unverified = unverified
        self.tokens = tokens
        self.clusters = clusters
        self.clustersError = clustersError
    }
}

public struct SynthesisDropped: Codable, Equatable, Sendable {
    public var lane: String
    public var reason: String

    public init(lane: String, reason: String) {
        self.lane = lane
        self.reason = reason
    }
}

public struct SynthesisCitation: Codable, Equatable, Sendable {
    public var lane: String
    public var quote: String

    public init(lane: String, quote: String) {
        self.lane = lane
        self.quote = quote
    }
}

public struct SynthesisResult: Codable, Equatable, Sendable {
    public var synthesisId: String
    public var sessionId: String
    public var turn: Int
    public var text: String
    public var model: String
    public var lanesUsed: [String]
    public var dropped: [SynthesisDropped]
    public var citations: [SynthesisCitation]
    public var unverified: [String]
    public var tokens: [String: Int]

    public init(
        synthesisId: String,
        sessionId: String,
        turn: Int,
        text: String = "",
        model: String = "",
        lanesUsed: [String] = [],
        dropped: [SynthesisDropped] = [],
        citations: [SynthesisCitation] = [],
        unverified: [String] = [],
        tokens: [String: Int] = [:]
    ) {
        self.synthesisId = synthesisId
        self.sessionId = sessionId
        self.turn = turn
        self.text = text
        self.model = model
        self.lanesUsed = lanesUsed
        self.dropped = dropped
        self.citations = citations
        self.unverified = unverified
        self.tokens = tokens
    }
}

public enum SynthesisJobStatus: String, Codable, Equatable, Sendable {
    case queued
    case running
    case succeeded
    case failed
    case cancelled

    public var isActive: Bool { self == .queued || self == .running }
    public var isTerminal: Bool { !isActive }
}

public struct SynthesisJob: Codable, Equatable, Sendable, Identifiable {
    public var jobId: String
    public var sessionId: String
    public var turn: Int
    public var status: SynthesisJobStatus
    public var stage: String
    public var error: String
    public var cancelRequested: Bool
    public var review: Bool
    public var created: Bool
    public var createdAt: String
    public var updatedAt: String
    public var synthesis: SynthesisResult?

    public var id: String { jobId }

    public init(
        jobId: String,
        sessionId: String,
        turn: Int,
        status: SynthesisJobStatus,
        stage: String = "",
        error: String = "",
        cancelRequested: Bool = false,
        review: Bool = true,
        created: Bool = false,
        createdAt: String = "",
        updatedAt: String = "",
        synthesis: SynthesisResult? = nil
    ) {
        self.jobId = jobId
        self.sessionId = sessionId
        self.turn = turn
        self.status = status
        self.stage = stage
        self.error = error
        self.cancelRequested = cancelRequested
        self.review = review
        self.created = created
        self.createdAt = createdAt
        self.updatedAt = updatedAt
        self.synthesis = synthesis
    }
}

public struct SynthesisStartRequest: Codable, Equatable, Sendable {
    public var turn: Int
    public var agents: [String]
    public var model: String
    public var kind: String
    public var review: Bool
    public var credentialId: Int?

    public init(
        turn: Int,
        agents: [String],
        model: String,
        kind: String,
        review: Bool,
        credentialId: Int? = nil
    ) {
        self.turn = turn
        self.agents = agents
        self.model = model
        self.kind = kind
        self.review = review
        self.credentialId = credentialId
    }
}

// MARK: - 采纳线上契约

public struct AdoptionRequest: Codable, Equatable, Sendable {
    public var lane: String?
    public var merged: Bool
    public var note: String

    public init(lane: String?, merged: Bool, note: String) {
        self.lane = lane
        self.merged = merged
        self.note = note
    }
}

public struct AdoptionRecord: Codable, Equatable, Sendable {
    public var reviewId: String
    public var lane: String?
    public var merged: Bool
    public var note: String
    public var adoptedAt: String

    public init(reviewId: String, lane: String?, merged: Bool, note: String = "", adoptedAt: String = "") {
        self.reviewId = reviewId
        self.lane = lane
        self.merged = merged
        self.note = note
        self.adoptedAt = adoptedAt
    }
}

public struct AdoptionEnvelope: Codable, Equatable, Sendable {
    public var adoption: AdoptionRecord?

    public init(adoption: AdoptionRecord?) {
        self.adoption = adoption
    }
}

// MARK: - API 协议与真实实现

public protocol ReviewSynthesisAPI: Sendable {
    func fetchReviewOptions() async throws -> ReviewOptions
    func fetchReview(sessionId: String, turn: Int) async throws -> ReviewResult
    func runReview(sessionId: String, request: ReviewRunRequest) async throws -> ReviewResult

    func fetchSynthesis(sessionId: String, turn: Int) async throws -> SynthesisResult
    func startSynthesisJob(sessionId: String, request: SynthesisStartRequest) async throws -> SynthesisJob
    func fetchLatestSynthesisJob(sessionId: String, turn: Int) async throws -> SynthesisJob
    func fetchSynthesisJob(sessionId: String, jobId: String) async throws -> SynthesisJob
    func cancelSynthesisJob(sessionId: String, jobId: String) async throws -> SynthesisJob

    func adoptReview(reviewId: String, request: AdoptionRequest) async throws -> AdoptionRecord
    func fetchReviewAdoption(reviewId: String) async throws -> AdoptionEnvelope
}

public struct LiveReviewSynthesisAPI: ReviewSynthesisAPI {
    private let client: APIClient

    public init(client: APIClient) {
        self.client = client
    }

    public init(baseURL: URL, tokenStore: any RequestCredentials, session: URLSession = .shared) {
        self.client = APIClient(baseURL: baseURL, tokenStore: tokenStore, session: session)
    }

    public func fetchReviewOptions() async throws -> ReviewOptions {
        try await client.get("agent/review/options")
    }

    public func fetchReview(sessionId: String, turn: Int) async throws -> ReviewResult {
        try await client.get("agent/sessions/\(sessionId)/review", query: ["turn": String(turn)])
    }

    public func runReview(sessionId: String, request: ReviewRunRequest) async throws -> ReviewResult {
        let data = try encode(request)
        var urlRequest = client.makeRequest(method: "POST", path: "agent/sessions/\(sessionId)/review", body: data)
        // 一轮评审是 N×M 次 judge 调用，默认 60s 不够；与 Web 的 180s 对齐。
        urlRequest.timeoutInterval = 180
        return try await client.execute(urlRequest)
    }

    public func fetchSynthesis(sessionId: String, turn: Int) async throws -> SynthesisResult {
        try await client.get("agent/sessions/\(sessionId)/synthesis", query: ["turn": String(turn)])
    }

    public func startSynthesisJob(sessionId: String, request: SynthesisStartRequest) async throws -> SynthesisJob {
        let data = try encode(request)
        var urlRequest = client.makeRequest(
            method: "POST",
            path: "agent/sessions/\(sessionId)/synthesize",
            body: data
        )
        urlRequest.timeoutInterval = 30
        return try await client.execute(urlRequest)
    }

    public func fetchLatestSynthesisJob(sessionId: String, turn: Int) async throws -> SynthesisJob {
        try await client.get(
            "agent/sessions/\(sessionId)/synthesis/jobs",
            query: ["turn": String(turn)]
        )
    }

    public func fetchSynthesisJob(sessionId: String, jobId: String) async throws -> SynthesisJob {
        try await client.get("agent/sessions/\(sessionId)/synthesis/jobs/\(jobId)")
    }

    public func cancelSynthesisJob(sessionId: String, jobId: String) async throws -> SynthesisJob {
        try await client.post("agent/sessions/\(sessionId)/synthesis/jobs/\(jobId)/cancel")
    }

    public func adoptReview(reviewId: String, request: AdoptionRequest) async throws -> AdoptionRecord {
        try await client.post("agent/reviews/\(reviewId)/adopt", body: request)
    }

    public func fetchReviewAdoption(reviewId: String) async throws -> AdoptionEnvelope {
        try await client.get("agent/reviews/\(reviewId)/adoption")
    }

    private func encode<B: Encodable>(_ body: B) throws -> Data {
        do {
            return try FachuanJSON.encoder().encode(body)
        } catch {
            throw FachuanAPIError.decoding("请求体编码失败：\(error.localizedDescription)")
        }
    }
}

// MARK: - 错误辅助

enum ReviewSynthesisFailure {
    static func isNotFound(_ error: Error) -> Bool {
        if let apiError = error as? FachuanAPIError,
           case .http(let status, _) = apiError {
            return status == 404
        }
        return false
    }

    static func message(_ error: Error) -> String {
        if let apiError = error as? FachuanAPIError {
            if case .http(let status, let body) = apiError {
                if let detail = detail(from: body), !detail.isEmpty { return detail }
                return apiError.errorDescription ?? "请求失败（HTTP \(status)）"
            }
            return apiError.errorDescription ?? error.localizedDescription
        }
        return error.localizedDescription
    }

    private static func detail(from body: String) -> String? {
        guard let data = body.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        if let detail = object["detail"] as? String { return detail }
        if let message = object["message"] as? String { return message }
        return nil
    }
}

// MARK: - 评审视图值

public struct ReviewVerdictPresentation: Equatable, Sendable, Identifiable {
    public let rubricId: String
    public let lane: String
    public let met: Bool?
    public let statusText: String
    public let explanation: String
    public let evidenceQuote: String
    public let judgeModel: String
    public let attempts: Int
    public let unscoredReasonText: String

    public var id: String { "\(lane)|\(rubricId)" }
}

public struct ReviewLanePresentation: Equatable, Sendable, Identifiable {
    public let lane: String
    public let label: String
    public let valid: Int
    public let yes: Int
    public let score: Double?
    public let scorePercent: Int?
    public let scoreText: String
    public let scoreDetail: String
    public let oneLine: String
    public let verdicts: [ReviewVerdictPresentation]

    public var id: String { lane }
}

public struct ReviewDisagreementSide: Equatable, Sendable, Identifiable {
    public let lane: String
    public let label: String
    public let met: Bool
    public let evidenceQuote: String
    public let metText: String

    public var id: String { lane }
}

public struct ReviewDisagreement: Equatable, Sendable, Identifiable {
    public let rubricId: String
    public let sides: [ReviewDisagreementSide]

    public var id: String { rubricId }
}

public struct ReviewClusterPresentation: Equatable, Sendable, Identifiable {
    public let index: Int
    public let memberIds: [String]
    public let memberLabels: [String]
    public let representativeId: String
    public let representativeLabel: String?
    public let tie: Bool
    public let emphasized: Bool
    public let isConsensus: Bool
    public let titleText: String
    public let membersText: String

    public var id: Int { index }
}

/// 评审卡的全部展示值。评分只表示评分标准通过比例，不折算成败诉/胜诉概率。
public struct ReviewPresentation: Equatable, Sendable {
    public let reviewId: String
    public let sessionId: String
    public let turn: Int
    public let rubricId: String
    public let rubricVersion: String
    public let stage: String
    public let headline: String
    public let lanes: [ReviewLanePresentation]
    public let verdicts: [ReviewVerdictPresentation]
    public let disagreements: [ReviewDisagreement]
    public let clusters: [ReviewClusterPresentation]
    public let clustersError: String
    public let unverified: [String]
    public let tokens: [String: Int]
    public let limitations: [String]
    public let scoreDisclaimer: String
    public let stageNotice: String

    public static let scoreDisclaimerText = "评分是评分标准条目的通过比例，不是胜诉概率，也不预测裁判结果"
    public static let shadowNoticeText = "影子模式：评审只展示与留痕，不触发任何自动动作"

    public var clustersErrorText: String {
        clustersError.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            ? ""
            : "未成团：\(clustersError)（不是三份全异）"
    }

    public var clustersTieNotice: String? {
        clusters.contains(where: \.tie) ? "没有可判定的代表（各簇并列，未做推荐）" : nil
    }

    public var unverifiedNotice: String {
        "未核验（本轮检索没兜住，不等于引用有误）"
    }

    public func verdicts(forLane lane: String) -> [ReviewVerdictPresentation] {
        verdicts.filter { $0.lane == lane }
    }

    public static func make(from review: ReviewResult) -> ReviewPresentation {
        let verdictPresentations = review.verdicts.map(verdictPresentation)
        let disagreements = disagreementPresentations(from: review.verdicts)

        let tied = review.clusters.contains(where: \.tie)
        let clusterPresentations = review.clusters.enumerated().map { index, cluster -> ReviewClusterPresentation in
            let labels = cluster.memberIds.map(ReviewSynthesisAgentLabel.label(for:))
            let isConsensus = cluster.memberIds.count > 1
            let emphasized = !tied && !cluster.tie
            let representative = emphasized ? cluster.representativeId : ""
            return ReviewClusterPresentation(
                index: index,
                memberIds: cluster.memberIds,
                memberLabels: labels,
                representativeId: representative,
                representativeLabel: representative.isEmpty ? nil : ReviewSynthesisAgentLabel.label(for: representative),
                tie: cluster.tie,
                emphasized: emphasized,
                isConsensus: isConsensus,
                titleText: isConsensus ? "共识" : "单独立场",
                membersText: labels.joined(separator: "、")
            )
        }

        let lanes = review.lanes.map { lane -> ReviewLanePresentation in
            let percent: Int? = lane.score.map { Int(($0 * 100).rounded()) }
            let scoreText: String
            let scoreDetail: String
            if let percent {
                scoreText = "\(percent)%"
                scoreDetail = "评分标准通过 \(lane.yes)/\(lane.valid)（不是胜诉概率）"
            } else {
                scoreText = "无有效判定"
                scoreDetail = "有效票 \(lane.valid)（通过 \(lane.yes)）；无有效判定不是 0 分"
            }
            return ReviewLanePresentation(
                lane: lane.lane,
                label: ReviewSynthesisAgentLabel.label(for: lane.lane),
                valid: lane.valid,
                yes: lane.yes,
                score: lane.score,
                scorePercent: percent,
                scoreText: scoreText,
                scoreDetail: scoreDetail,
                oneLine: lane.oneLine,
                verdicts: verdictPresentations.filter { $0.lane == lane.lane }
            )
        }

        var limitations: [String] = []
        if review.stage == "shadow" {
            limitations.append(shadowNoticeText)
        }
        limitations.append(scoreDisclaimerText)
        let unscoredLanes = lanes.filter { $0.score == nil }.map(\.label)
        if !unscoredLanes.isEmpty {
            limitations.append("\(unscoredLanes.joined(separator: "、")) 无有效判定（不是 0 分）")
        }
        if verdictPresentations.contains(where: { $0.met == nil }) {
            limitations.append("判不了（超时/解析失败等）不计入有效票，也不算答错")
        }
        if !review.clustersError.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            limitations.append("未成团：\(review.clustersError)（不是三份全异）")
        }
        if !review.unverified.isEmpty {
            limitations.append("未核验项只表示本轮检索没兜住，不等于引用有误")
        }

        return ReviewPresentation(
            reviewId: review.reviewId,
            sessionId: review.sessionId,
            turn: review.turn,
            rubricId: review.rubricId,
            rubricVersion: review.rubricVersion,
            stage: review.stage,
            headline: review.headline,
            lanes: lanes,
            verdicts: verdictPresentations,
            disagreements: disagreements,
            clusters: clusterPresentations,
            clustersError: review.clustersError,
            unverified: review.unverified,
            tokens: review.tokens,
            limitations: limitations,
            scoreDisclaimer: scoreDisclaimerText,
            stageNotice: review.stage == "shadow" ? shadowNoticeText : ""
        )
    }

    private static func verdictPresentation(_ verdict: ReviewVerdict) -> ReviewVerdictPresentation {
        let reason: String
        if verdict.criteriaMet == nil {
            reason = unscoredReasonLabel(verdict.unscoredReason)
        } else {
            reason = ""
        }
        let statusText: String
        switch verdict.criteriaMet {
        case .some(true):
            statusText = "通过"
        case .some(false):
            statusText = "不通过"
        case .none:
            statusText = reason.isEmpty ? "判不了" : "判不了 · \(reason)"
        }
        return ReviewVerdictPresentation(
            rubricId: verdict.rubricId,
            lane: verdict.lane,
            met: verdict.criteriaMet,
            statusText: statusText,
            explanation: verdict.explanation,
            evidenceQuote: verdict.evidenceQuote,
            judgeModel: verdict.judgeModel,
            attempts: verdict.attempts,
            unscoredReasonText: reason
        )
    }

    private static func unscoredReasonLabel(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        switch trimmed {
        case "parse_failed": return "判定解析失败"
        case "protocol_deviation": return "未按评分协议作答"
        case "timeout": return "judge 超时"
        case "judge_error": return "judge 调用失败"
        case "empty_response": return "judge 返回空正文"
        default: return trimmed
        }
    }

    private static func disagreementPresentations(from verdicts: [ReviewVerdict]) -> [ReviewDisagreement] {
        var order: [String] = []
        var grouped: [String: [ReviewVerdict]] = [:]
        for verdict in verdicts where verdict.criteriaMet != nil {
            if grouped[verdict.rubricId] == nil { order.append(verdict.rubricId) }
            grouped[verdict.rubricId, default: []].append(verdict)
        }
        return order.compactMap { rubricId in
            let items = grouped[rubricId] ?? []
            let hasMet = items.contains { $0.criteriaMet == true }
            let hasUnmet = items.contains { $0.criteriaMet == false }
            guard hasMet, hasUnmet else { return nil }
            return ReviewDisagreement(
                rubricId: rubricId,
                sides: items.compactMap { item in
                    guard let met = item.criteriaMet else { return nil }
                    return ReviewDisagreementSide(
                        lane: item.lane,
                        label: ReviewSynthesisAgentLabel.label(for: item.lane),
                        met: met,
                        evidenceQuote: item.evidenceQuote,
                        metText: met ? "认为成立" : "认为不成立"
                    )
                }
            )
        }
    }
}

// MARK: - ReviewModel

@MainActor
@Observable
public final class ReviewModel {
    public private(set) var scope: ReviewScope?
    public private(set) var scopeBlockedReason: ReviewScopeBlockReason?
    public private(set) var options: ReviewOptions?
    public private(set) var isLoadingOptions = false
    public private(set) var optionsError: String?
    public private(set) var selectedRubricId: String?
    public private(set) var selectedJudgeModels: [String] = []
    public private(set) var result: ReviewResult?
    public private(set) var presentation: ReviewPresentation?
    public private(set) var isLoadingResult = false
    public private(set) var isRunning = false
    public private(set) var errorMessage: String?

    private let api: any ReviewSynthesisAPI
    private var generation = UUID()

    public init(api: any ReviewSynthesisAPI) {
        self.api = api
    }

    public var availableRubricIds: [String] { options?.rubricIds ?? [] }
    public var availableJudgeModels: [String] { options?.judgeModels ?? [] }

    /// 当前实际会提交的 rubric：只能来自服务端选项，不做硬编码兜底。
    public var effectiveRubricId: String? {
        guard let options else { return nil }
        if let selectedRubricId, options.rubricIds.contains(selectedRubricId) { return selectedRubricId }
        return options.rubricIds.first
    }

    /// 不能触发评审的原因；空值才可运行。选项未从服务端拿到时阻断。
    public var reviewBlockedReason: String? {
        if let scopeBlockedReason { return scopeBlockedReason.displayText }
        guard scope != nil else { return "尚未确认评审范围与权威轮次" }
        if isLoadingOptions { return "正在读取服务端评审选项" }
        if let optionsError { return "读取评审选项失败：\(optionsError)" }
        guard let options else { return "尚未获取服务端评审选项" }
        if options.rubricIds.isEmpty { return "平台无可用评分标准" }
        if options.judgeModels.isEmpty { return "平台无可用评审模型" }
        return nil
    }

    public var canRunReview: Bool {
        reviewBlockedReason == nil && !isRunning && !isLoadingResult
    }

    /// 接收权威解析结果；范围变化会清掉旧结果，避免把别轮评审挂到当前轮。
    public func updateScope(_ resolution: ReviewScopeResolution) {
        let nextScope = resolution.scope
        let nextBlocked = resolution.blockedReason
        if nextScope != scope || nextBlocked != scopeBlockedReason {
            generation = UUID()
            result = nil
            presentation = nil
            errorMessage = nil
            isLoadingResult = false
            isRunning = false
        }
        scope = nextScope
        scopeBlockedReason = nextBlocked
    }

    public func loadOptions() async {
        isLoadingOptions = true
        optionsError = nil
        do {
            let fetched = try await api.fetchReviewOptions()
            options = fetched
            isLoadingOptions = false
            if let current = selectedRubricId, fetched.rubricIds.contains(current) {
                selectedRubricId = current
            } else {
                selectedRubricId = fetched.rubricIds.first
            }
            selectedJudgeModels = selectedJudgeModels.filter { fetched.judgeModels.contains($0) }
        } catch {
            isLoadingOptions = false
            options = nil
            selectedRubricId = nil
            selectedJudgeModels = []
            optionsError = ReviewSynthesisFailure.message(error)
        }
    }

    public func selectRubric(_ id: String) {
        guard let options, options.rubricIds.contains(id) else { return }
        selectedRubricId = id
    }

    /// 只允许选择服务端清单里的 judge 模型；去重保序。
    public func setJudgeModels(_ models: [String]) {
        guard let options else {
            selectedJudgeModels = []
            return
        }
        var seen = Set<String>()
        selectedJudgeModels = models.filter { options.judgeModels.contains($0) && seen.insert($0).inserted }
    }

    public func runReview() async {
        guard let scope,
              scopeBlockedReason == nil,
              reviewBlockedReason == nil,
              let rubricId = effectiveRubricId,
              !isRunning else { return }
        let runGeneration = generation
        isRunning = true
        errorMessage = nil
        let request = ReviewRunRequest(
            turn: scope.turnValue,
            agents: scope.agents,
            rubricId: rubricId,
            judgeModels: selectedJudgeModels
        )
        do {
            let response = try await api.runReview(sessionId: scope.sessionId, request: request)
            isRunning = false
            guard runGeneration == generation else { return }
            accept(response, expected: scope)
        } catch {
            isRunning = false
            guard runGeneration == generation else { return }
            errorMessage = ReviewSynthesisFailure.message(error)
        }
    }

    /// 回放已落库评审；404 是正常态（该轮没有评审卡），不弹错。
    public func loadReview() async {
        guard let scope, scopeBlockedReason == nil else { return }
        let loadGeneration = generation
        isLoadingResult = true
        errorMessage = nil
        do {
            let response = try await api.fetchReview(sessionId: scope.sessionId, turn: scope.turnValue)
            isLoadingResult = false
            guard loadGeneration == generation else { return }
            accept(response, expected: scope)
        } catch {
            isLoadingResult = false
            guard loadGeneration == generation else { return }
            if ReviewSynthesisFailure.isNotFound(error) {
                result = nil
                presentation = nil
                return
            }
            errorMessage = ReviewSynthesisFailure.message(error)
        }
    }

    public func reset() {
        generation = UUID()
        scope = nil
        scopeBlockedReason = nil
        result = nil
        presentation = nil
        errorMessage = nil
        isLoadingResult = false
        isRunning = false
    }

    private func accept(_ review: ReviewResult, expected: ReviewScope) {
        guard review.sessionId == expected.sessionId, review.turn == expected.turnValue else {
            errorMessage = "评审结果与当前会话轮次不一致，未展示"
            return
        }
        result = review
        presentation = ReviewPresentation.make(from: review)
    }
}

// MARK: - 综合视图值

public enum SynthesisJobPhase: Hashable, Sendable {
    case queued
    case review
    case synthesis
    case verify
    case saving
    case finished
    case unknown

    public var label: String {
        switch self {
        case .queued: return "排队中"
        case .review: return "评审中"
        case .synthesis: return "综合中"
        case .verify: return "核验引用中"
        case .saving: return "保存中"
        case .finished: return "最终"
        case .unknown: return "生成中"
        }
    }

    public static func make(status: SynthesisJobStatus, stage: String) -> SynthesisJobPhase {
        switch status {
        case .queued:
            return .queued
        case .running:
            switch stage.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
            case "review": return .review
            case "synthesis": return .synthesis
            case "verify": return .verify
            case "saving": return .saving
            default: return .unknown
            }
        case .succeeded, .failed, .cancelled:
            return .finished
        }
    }
}

public struct SynthesisJobPresentation: Equatable, Sendable, Identifiable {
    public let jobId: String
    public let sessionId: String
    public let turn: Int
    public let status: SynthesisJobStatus
    public let stage: String
    public let phase: SynthesisJobPhase
    public let phaseText: String
    public let statusText: String
    public let progressText: String
    public let error: String
    public let cancelRequested: Bool
    public let isActive: Bool
    public let isCancelled: Bool
    public let isTerminal: Bool
    public let canCancel: Bool
    public let reviewEnabled: Bool
    public let isReusedExisting: Bool
    public let updatedAt: String

    public var id: String { jobId }

    public static func make(job: SynthesisJob, reusedExisting: Bool = false) -> SynthesisJobPresentation {
        let phase = SynthesisJobPhase.make(status: job.status, stage: job.stage)
        let active = job.status.isActive
        let cancelled = job.status == .cancelled

        let progressText: String
        if active && job.cancelRequested {
            progressText = "正在取消…"
        } else if job.status == .queued {
            progressText = "排队中…"
        } else if job.status == .running {
            switch phase {
            case .review: progressText = "评审中…"
            case .synthesis: progressText = "综合中…"
            case .verify: progressText = "核验引用中…"
            case .saving: progressText = "保存中…"
            default: progressText = "生成中…"
            }
        } else {
            switch job.status {
            case .succeeded: progressText = "已完成"
            case .failed: progressText = "失败"
            case .cancelled: progressText = "已取消"
            default: progressText = "状态未知"
            }
        }

        let statusText: String
        if active {
            statusText = job.cancelRequested ? "正在取消…" : "进行中"
        } else {
            switch job.status {
            case .succeeded: statusText = "已完成"
            case .failed: statusText = "失败"
            case .cancelled: statusText = "已取消"
            default: statusText = "状态未知"
            }
        }

        return SynthesisJobPresentation(
            jobId: job.jobId,
            sessionId: job.sessionId,
            turn: job.turn,
            status: job.status,
            stage: job.stage,
            phase: phase,
            phaseText: phase == .finished ? statusText : progressText,
            statusText: statusText,
            progressText: progressText,
            error: job.error,
            cancelRequested: job.cancelRequested,
            isActive: active,
            isCancelled: cancelled,
            isTerminal: !active,
            canCancel: active && !job.cancelRequested,
            reviewEnabled: job.review,
            isReusedExisting: reusedExisting,
            updatedAt: job.updatedAt
        )
    }
}

public struct SynthesisLaneReference: Equatable, Sendable, Identifiable {
    public let lane: String
    public let label: String

    public var id: String { lane }
}

public struct SynthesisDroppedLane: Equatable, Sendable, Identifiable {
    public let lane: String
    public let label: String
    public let reason: String
    public let reasonText: String

    public var id: String { lane }
}

public struct SynthesisPresentationCitation: Equatable, Sendable, Identifiable {
    public let lane: String
    public let label: String
    public let quote: String

    public var id: String { "\(lane)|\(quote)" }
}

/// 综合结论卡的值：保留参与栏 / 未纳入栏 / 来源锚点 / 未核验，不丢少一栏的线索。
public struct SynthesisPresentation: Equatable, Sendable {
    public let synthesisId: String
    public let sessionId: String
    public let turn: Int
    public let text: String
    public let model: String
    public let lanesUsed: [SynthesisLaneReference]
    public let dropped: [SynthesisDroppedLane]
    public let citations: [SynthesisPresentationCitation]
    public let unverified: [String]
    public let tokens: [String: Int]

    public static let citationsTitle = "来源锚点（哪一栏引的，不是核验结果）"
    public static let unverifiedTitle = "未核验（本轮检索没兜住，不等于引用有误）"
    public static let lanesUsedTitle = "参与栏"
    public static let droppedTitle = "未参与合成"

    public var isRenderable: Bool {
        !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    public var tokenSummaryText: String? {
        let prompt = tokens["prompt"] ?? tokens["input"] ?? 0
        let completion = tokens["completion"] ?? tokens["output"] ?? 0
        let total = tokens["total"] ?? (prompt + completion)
        guard total > 0 else { return nil }
        return "tokens \(total)（提示 \(prompt) / 完成 \(completion)）"
    }

    public static func droppedReasonLabel(_ raw: String) -> String {
        switch raw.trimmingCharacters(in: .whitespacesAndNewlines) {
        case "empty": return "本轮无正文"
        case "failed": return "本轮失败"
        case "too_long": return "超长被截"
        default: return raw
        }
    }

    public static func make(from result: SynthesisResult) -> SynthesisPresentation {
        SynthesisPresentation(
            synthesisId: result.synthesisId,
            sessionId: result.sessionId,
            turn: result.turn,
            text: result.text,
            model: result.model,
            lanesUsed: result.lanesUsed.map {
                SynthesisLaneReference(lane: $0, label: ReviewSynthesisAgentLabel.label(for: $0))
            },
            dropped: result.dropped.map {
                SynthesisDroppedLane(
                    lane: $0.lane,
                    label: ReviewSynthesisAgentLabel.label(for: $0.lane),
                    reason: $0.reason,
                    reasonText: droppedReasonLabel($0.reason)
                )
            },
            citations: result.citations.map {
                SynthesisPresentationCitation(
                    lane: $0.lane,
                    label: ReviewSynthesisAgentLabel.label(for: $0.lane),
                    quote: $0.quote
                )
            },
            unverified: result.unverified,
            tokens: result.tokens
        )
    }
}

/// 登记到全局任务中心的综合任务值：必须带齐 session_id + turn + job_id。
public struct SynthesisTaskCenterRegistration: Equatable, Sendable, Identifiable {
    public let sessionId: String
    public let turn: Int
    public let jobId: String
    public let status: SynthesisJobStatus
    public let stage: String
    public let phase: SynthesisJobPhase
    public let progressText: String
    public let error: String
    public let cancelRequested: Bool
    public let review: Bool
    public let isActive: Bool
    public let isCancelled: Bool
    public let isReusedExisting: Bool
    public let updatedAt: String

    public var id: String { "synthesis|\(sessionId)|\(turn)|\(jobId)" }
    public var title: String { "综合结论 · 第 \(turn) 轮" }

    public init(job: SynthesisJobPresentation) {
        sessionId = job.sessionId
        turn = job.turn
        jobId = job.jobId
        status = job.status
        stage = job.stage
        phase = job.phase
        progressText = job.progressText
        error = job.error
        cancelRequested = job.cancelRequested
        review = job.reviewEnabled
        isActive = job.isActive
        isCancelled = job.isCancelled
        isReusedExisting = job.isReusedExisting
        updatedAt = job.updatedAt
    }
}

public protocol ReviewSynthesisClock: Sendable {
    func sleep(for duration: Duration) async throws
}

public struct SystemReviewSynthesisClock: ReviewSynthesisClock {
    public init() {}
    public func sleep(for duration: Duration) async throws {
        try await Task.sleep(for: duration)
    }
}

// MARK: - SynthesisJobModel

@MainActor
@Observable
public final class SynthesisJobModel {
    public private(set) var scope: ReviewScope?
    public private(set) var scopeBlockedReason: ReviewScopeBlockReason?
    /// 显式「先评审」开关：提交时永远作为 `review` 字段随请求下发。
    public var withReview: Bool
    public var kind: String
    public var model: String
    public var credentialId: Int?
    public private(set) var job: SynthesisJob?
    public private(set) var jobPresentation: SynthesisJobPresentation?
    public private(set) var synthesis: SynthesisPresentation?
    public private(set) var isSubmitting = false
    public private(set) var isCancelling = false
    public private(set) var isLoadingLatest = false
    public private(set) var errorMessage: String?
    public private(set) var submissionNotice: String?
    public private(set) var reusedExistingJobId: String?

    /// 回执（session_id + turn + job_id）登记任务中心的出口；每次任务状态更新都会回调。
    public var onTaskCenterRegister: ((SynthesisTaskCenterRegistration) -> Void)?
    /// 综合成功且本次先评审时，请外层回读评审卡。
    public var onReviewReloadRequested: ((ReviewScope) -> Void)?

    private let api: any ReviewSynthesisAPI
    private let clock: any ReviewSynthesisClock
    private let pollInterval: Duration
    private var pollTask: Task<Void, Never>?
    private var generation = UUID()
    private var reviewReloadDispatchedForJobId: String?

    public init(
        api: any ReviewSynthesisAPI,
        clock: any ReviewSynthesisClock = SystemReviewSynthesisClock(),
        pollInterval: Duration = .seconds(2),
        withReview: Bool = true,
        kind: String = "pi",
        model: String = "",
        credentialId: Int? = nil
    ) {
        self.api = api
        self.clock = clock
        self.pollInterval = pollInterval
        self.withReview = withReview
        self.kind = kind
        self.model = model
        self.credentialId = credentialId
    }

    public var taskCenterRegistration: SynthesisTaskCenterRegistration? {
        jobPresentation.map(SynthesisTaskCenterRegistration.init(job:))
    }

    public var blockedReason: String? {
        if let scopeBlockedReason { return scopeBlockedReason.displayText }
        guard scope != nil else { return "尚未确认综合范围与权威轮次" }
        return nil
    }

    public var canSubmit: Bool {
        blockedReason == nil && !isSubmitting && !(job?.status.isActive ?? false)
    }

    /// 接收权威解析结果；范围变化时只停本地轮询并清旧状态，绝不向后端发取消。
    public func updateScope(_ resolution: ReviewScopeResolution) {
        let nextScope = resolution.scope
        let nextBlocked = resolution.blockedReason
        guard nextScope != scope || nextBlocked != scopeBlockedReason else { return }
        stopLocalTracking()
        generation = UUID()
        scope = nextScope
        scopeBlockedReason = nextBlocked
        job = nil
        jobPresentation = nil
        synthesis = nil
        isSubmitting = false
        isCancelling = false
        isLoadingLatest = false
        errorMessage = nil
        submissionNotice = nil
        reusedExistingJobId = nil
        reviewReloadDispatchedForJobId = nil
    }

    /// 离开界面：只停止本地轮询与清空当前投影，不取消后台任务。
    public func leave() {
        stopLocalTracking()
        generation = UUID()
        job = nil
        jobPresentation = nil
        synthesis = nil
        isSubmitting = false
        isCancelling = false
        isLoadingLatest = false
        errorMessage = nil
        submissionNotice = nil
        reusedExistingJobId = nil
        reviewReloadDispatchedForJobId = nil
    }

    /// 提交综合任务（`POST .../synthesize`）。同一轮已有任务时服务端返回 `created=false`，直接复用。
    public func submit(track: Bool = true) async {
        guard let scope, scopeBlockedReason == nil, !isSubmitting else { return }
        if let job, job.status.isActive { return }
        let submitGeneration = generation
        isSubmitting = true
        errorMessage = nil
        submissionNotice = nil
        reusedExistingJobId = nil

        let normalizedKind = kind.trimmingCharacters(in: .whitespacesAndNewlines)
        let request = SynthesisStartRequest(
            turn: scope.turnValue,
            agents: scope.agents,
            model: model.trimmingCharacters(in: .whitespacesAndNewlines),
            kind: normalizedKind.isEmpty ? "pi" : normalizedKind,
            review: withReview,
            credentialId: credentialId
        )
        do {
            let receipt = try await api.startSynthesisJob(sessionId: scope.sessionId, request: request)
            isSubmitting = false
            guard submitGeneration == generation else { return }
            guard accept(receipt, for: scope, fromSubmit: true) else { return }
            if !receipt.created {
                submissionNotice = "这一轮已有进行中的综合任务，已复用现有任务，不重复提交"
            }
            if track, receipt.status.isActive {
                startTracking(jobId: receipt.jobId, generation: submitGeneration)
            }
        } catch {
            isSubmitting = false
            guard submitGeneration == generation else { return }
            errorMessage = ReviewSynthesisFailure.message(error)
        }
    }

    /// 回到某一轮：通过会话 job 接口恢复进度/结论，绝不重新提交。
    public func restore(track: Bool = true) async {
        guard let scope, scopeBlockedReason == nil else { return }
        stopLocalTracking()
        let restoreGeneration = generation
        isLoadingLatest = true
        errorMessage = nil
        submissionNotice = nil
        reusedExistingJobId = nil
        job = nil
        jobPresentation = nil
        synthesis = nil
        reviewReloadDispatchedForJobId = nil

        var latest: SynthesisJob?
        do {
            latest = try await api.fetchLatestSynthesisJob(sessionId: scope.sessionId, turn: scope.turnValue)
        } catch {
            if !ReviewSynthesisFailure.isNotFound(error) {
                errorMessage = ReviewSynthesisFailure.message(error)
            }
        }
        guard restoreGeneration == generation else { return }

        var saved: SynthesisResult?
        do {
            saved = try await api.fetchSynthesis(sessionId: scope.sessionId, turn: scope.turnValue)
        } catch {
            if !ReviewSynthesisFailure.isNotFound(error), errorMessage == nil {
                errorMessage = ReviewSynthesisFailure.message(error)
            }
        }
        guard restoreGeneration == generation else { return }
        isLoadingLatest = false

        if let saved {
            synthesis = SynthesisPresentation.make(from: saved)
        }
        if let latest {
            guard accept(latest, for: scope, fromSubmit: false) else { return }
            if latest.synthesis == nil, let saved {
                synthesis = SynthesisPresentation.make(from: saved)
            }
            if track, latest.status.isActive {
                startTracking(jobId: latest.jobId, generation: restoreGeneration)
            }
        }
    }

    /// 拉一次当前任务状态（供轮询使用）。返回任务是否仍在进行。
    @discardableResult
    public func refreshJob() async -> Bool {
        guard let scope, let current = job else { return false }
        let refreshGeneration = generation
        do {
            let receipt = try await api.fetchSynthesisJob(sessionId: scope.sessionId, jobId: current.jobId)
            guard refreshGeneration == generation else { return false }
            guard accept(receipt, for: scope, fromSubmit: false) else { return false }
            return receipt.status.isActive
        } catch {
            guard refreshGeneration == generation else { return false }
            errorMessage = ReviewSynthesisFailure.message(error)
            return false
        }
    }

    /// 请求取消：`cancel_requested` 只是等待后台停下，不等于 `cancelled`。
    public func cancel() async {
        guard let scope, let current = job, current.status.isActive, !isCancelling else { return }
        let cancelGeneration = generation
        isCancelling = true
        errorMessage = nil
        do {
            let receipt = try await api.cancelSynthesisJob(sessionId: scope.sessionId, jobId: current.jobId)
            isCancelling = false
            guard cancelGeneration == generation else { return }
            guard accept(receipt, for: scope, fromSubmit: false) else { return }
        } catch {
            isCancelling = false
            guard cancelGeneration == generation else { return }
            errorMessage = ReviewSynthesisFailure.message(error)
        }
    }

    public func reset() {
        stopLocalTracking()
        generation = UUID()
        scope = nil
        scopeBlockedReason = nil
        job = nil
        jobPresentation = nil
        synthesis = nil
        isSubmitting = false
        isCancelling = false
        isLoadingLatest = false
        errorMessage = nil
        submissionNotice = nil
        reusedExistingJobId = nil
        reviewReloadDispatchedForJobId = nil
    }

    // MARK: Private

    /// 校验回执与当前轮一致，更新投影并登记任务中心。任何缺字段/错轮次都不登记。
    @discardableResult
    private func accept(_ receipt: SynthesisJob, for scope: ReviewScope, fromSubmit: Bool) -> Bool {
        let jobId = receipt.jobId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !jobId.isEmpty, receipt.sessionId == scope.sessionId, receipt.turn == scope.turnValue else {
            errorMessage = "综合任务回执与当前会话轮次不一致，未登记任务中心"
            return false
        }
        if fromSubmit, !receipt.created {
            reusedExistingJobId = jobId
        }
        job = receipt
        let reused = reusedExistingJobId == jobId
        let presentation = SynthesisJobPresentation.make(job: receipt, reusedExisting: reused)
        jobPresentation = presentation
        if let result = receipt.synthesis {
            synthesis = SynthesisPresentation.make(from: result)
        }
        onTaskCenterRegister?(SynthesisTaskCenterRegistration(job: presentation))

        if receipt.status.isTerminal {
            stopLocalTracking()
            if receipt.status == .succeeded,
               receipt.review,
               reviewReloadDispatchedForJobId != jobId {
                reviewReloadDispatchedForJobId = jobId
                onReviewReloadRequested?(scope)
            }
        }
        return true
    }

    private func startTracking(jobId: String, generation trackingGeneration: UUID) {
        pollTask?.cancel()
        let interval = pollInterval
        let clock = self.clock
        pollTask = Task { [weak self] in
            while !Task.isCancelled {
                do {
                    try await clock.sleep(for: interval)
                } catch {
                    return
                }
                guard let self, self.generation == trackingGeneration else { return }
                let stillActive = await self.refreshJob()
                if !stillActive || self.job?.jobId != jobId { return }
            }
        }
    }

    private func stopLocalTracking() {
        pollTask?.cancel()
        pollTask = nil
    }
}

// MARK: - 采纳视图值 / AdoptionModel

public struct AdoptionPresentation: Equatable, Sendable {
    public let reviewId: String
    public let lane: String?
    public let merged: Bool
    public let note: String
    public let adoptedAt: String
    public let summaryText: String
    public let effectText: String
    public let displayText: String

    public static let effectText = "仅记录取舍，不改原答、不写文件、不升格团队事实"

    public static func make(record: AdoptionRecord?) -> AdoptionPresentation? {
        guard let record else { return nil }
        let reviewId = record.reviewId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !reviewId.isEmpty else { return nil }
        let rawLane = record.lane?.trimmingCharacters(in: .whitespacesAndNewlines)
        let lane = (rawLane?.isEmpty == false) ? rawLane : nil
        let merged = record.merged
        // `lane == nil && merged == false` 不是有效取舍，按没有记录处理。
        guard lane != nil || merged else { return nil }
        let note = record.note.trimmingCharacters(in: .whitespacesAndNewlines)
        let summary: String
        if let lane {
            summary = "已记录取舍：采纳 \(ReviewSynthesisAgentLabel.label(for: lane))"
        } else {
            summary = "已记录取舍：标为合并采纳"
        }
        var display = summary
        if !note.isEmpty { display += " · 理由：\(note)" }
        display += "（\(effectText)）"
        return AdoptionPresentation(
            reviewId: reviewId,
            lane: lane,
            merged: merged,
            note: note,
            adoptedAt: record.adoptedAt,
            summaryText: summary,
            effectText: effectText,
            displayText: display
        )
    }
}

@MainActor
@Observable
public final class AdoptionModel {
    public private(set) var reviewId: String?
    public private(set) var record: AdoptionRecord?
    public private(set) var presentation: AdoptionPresentation?
    public private(set) var isLoading = false
    public private(set) var isSubmitting = false
    public private(set) var errorMessage: String?

    private let api: any ReviewSynthesisAPI
    private var generation = UUID()

    public init(api: any ReviewSynthesisAPI) {
        self.api = api
    }

    /// 按 review_id 回读采纳记录；`adoption: null` / 404 都表示还没记录，是正常态。
    public func load(reviewId: String) async {
        let trimmed = reviewId.trimmingCharacters(in: .whitespacesAndNewlines)
        generation = UUID()
        let loadGeneration = generation
        self.reviewId = trimmed.isEmpty ? nil : trimmed
        record = nil
        presentation = nil
        errorMessage = nil
        isSubmitting = false
        guard !trimmed.isEmpty else {
            isLoading = false
            return
        }
        isLoading = true
        do {
            let envelope = try await api.fetchReviewAdoption(reviewId: trimmed)
            guard loadGeneration == generation else { return }
            isLoading = false
            guard let receipt = envelope.adoption else {
                record = nil
                presentation = nil
                return
            }
            guard receipt.reviewId == trimmed else {
                errorMessage = "采纳回执与当前评审不一致，未展示"
                return
            }
            let normalized = AdoptionPresentation.make(record: receipt)
            record = normalized.map {
                AdoptionRecord(
                    reviewId: $0.reviewId,
                    lane: $0.lane,
                    merged: $0.merged,
                    note: $0.note,
                    adoptedAt: $0.adoptedAt
                )
            }
            presentation = normalized
        } catch {
            guard loadGeneration == generation else { return }
            isLoading = false
            if ReviewSynthesisFailure.isNotFound(error) {
                record = nil
                presentation = nil
                return
            }
            errorMessage = ReviewSynthesisFailure.message(error)
        }
    }

    /// 记录取舍：只写采纳留痕，不改原答、不写文件、不升格团队事实。
    public func adopt(lane: String?, merged: Bool, note: String) async {
        guard let reviewId, !reviewId.isEmpty else {
            errorMessage = "尚无评审，不能记录取舍"
            return
        }
        let rawLane = lane?.trimmingCharacters(in: .whitespacesAndNewlines)
        let normalizedLane = (rawLane?.isEmpty == false) ? rawLane : nil
        guard normalizedLane != nil || merged else {
            errorMessage = "请选择采纳栏或标为合并采纳"
            return
        }
        let trimmedNote = note.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmedNote.count <= 500 else {
            errorMessage = "理由过长（最多 500 字）"
            return
        }
        guard !isSubmitting else { return }
        let adoptGeneration = generation
        isSubmitting = true
        errorMessage = nil
        let request = AdoptionRequest(lane: normalizedLane, merged: merged, note: trimmedNote)
        do {
            let receipt = try await api.adoptReview(reviewId: reviewId, request: request)
            isSubmitting = false
            guard adoptGeneration == generation else { return }
            guard receipt.reviewId == reviewId else {
                errorMessage = "采纳回执与当前评审不一致，未展示"
                return
            }
            guard let next = AdoptionPresentation.make(record: receipt) else {
                errorMessage = "服务端回执没有有效的取舍对象"
                return
            }
            record = AdoptionRecord(
                reviewId: next.reviewId,
                lane: next.lane,
                merged: next.merged,
                note: next.note,
                adoptedAt: next.adoptedAt
            )
            presentation = next
        } catch {
            isSubmitting = false
            guard adoptGeneration == generation else { return }
            errorMessage = ReviewSynthesisFailure.message(error)
        }
    }

    public func reset() {
        generation = UUID()
        reviewId = nil
        record = nil
        presentation = nil
        isLoading = false
        isSubmitting = false
        errorMessage = nil
    }
}


// MARK: - 文档工作区 / 团队案件记忆窄接口（C2–C6 / D3，和 05 接口边界对齐）

public struct DocApplySpanRequest: Codable, Equatable, Sendable {
    public var kind: String
    public var ownerId: Int
    public var subpath: String
    public var selection: String
    public var suggested: String
    public var baseMtime: Double?
    public init(kind: String, ownerId: Int, subpath: String, selection: String, suggested: String, baseMtime: Double?) {
        self.kind = kind; self.ownerId = ownerId; self.subpath = subpath
        self.selection = selection; self.suggested = suggested; self.baseMtime = baseMtime
    }
}

public struct DocApplyBatchRequest: Codable, Equatable, Sendable {
    public struct Patch: Codable, Equatable, Sendable {
        public var selection: String
        public var suggested: String
        public init(selection: String, suggested: String) { self.selection = selection; self.suggested = suggested }
    }
    public var kind: String
    public var ownerId: Int
    public var subpath: String
    public var patches: [Patch]
    public var baseMtime: Double?
    public init(kind: String, ownerId: Int, subpath: String, patches: [Patch], baseMtime: Double?) {
        self.kind = kind; self.ownerId = ownerId; self.subpath = subpath
        self.patches = patches; self.baseMtime = baseMtime
    }
}

public struct DocSnapshotQuery: Equatable, Sendable {
    public var kind: String
    public var ownerId: Int
    public var subpath: String
    public var limit: Int?
    public init(kind: String, ownerId: Int, subpath: String, limit: Int? = 50) {
        self.kind = kind; self.ownerId = ownerId; self.subpath = subpath; self.limit = limit
    }
    public var query: [String: String] {
        var q = ["kind": kind, "owner_id": String(ownerId), "subpath": subpath]
        if let limit { q["limit"] = String(limit) }
        return q
    }
}

public struct DocRestoreRequest: Codable, Equatable, Sendable {
    public var kind: String
    public var ownerId: Int
    public var subpath: String
    public var seq: Int
    public init(kind: String, ownerId: Int, subpath: String, seq: Int) {
        self.kind = kind; self.ownerId = ownerId; self.subpath = subpath; self.seq = seq
    }
}

public struct DocApplyResponse: Codable, Equatable, Sendable {
    public var applied: Bool
    public var mode: String?
    public var reason: String?
    public var candidates: Int?
    public var how: String?
    public var author: String?
    /// 后端 `DocWriteResultOut.rev_ids` 是 `list[int]`；旧版误写 `[String]` 会让真实
    /// 成功回执在客户端解码失败（被当成失败/待核对）。
    public var revIds: [Int]?
    public var commentIds: [Int]?
    public var fileUrl: String?
    public var mirrorToCanvas: Bool?
    public var failedIndex: Int?
    public var count: Int?
    /// 后端为 `list[dict[str, Any]]`（含 index/reason），不是字符串数组。
    public var failures: [JSONValue]?
    public var wroteDisk: Bool?
    /// 后端为 `list[dict[str, str]]`（orig/sug），不是字符串数组。
    public var patches: [JSONValue]?
    private enum CodingKeys: String, CodingKey {
        case applied, mode, reason, candidates, how, author, revIds, commentIds, fileUrl,
             mirrorToCanvas, failedIndex, count, failures, wroteDisk, patches
    }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        applied = try c.decode(Bool.self, forKey: .applied)
        mode = try c.decodeIfPresent(String.self, forKey: .mode)
        reason = try c.decodeIfPresent(String.self, forKey: .reason)
        candidates = try c.decodeIfPresent(Int.self, forKey: .candidates)
        how = try c.decodeIfPresent(String.self, forKey: .how)
        author = try c.decodeIfPresent(String.self, forKey: .author)
        revIds = try c.decodeIfPresent([Int].self, forKey: .revIds)
        commentIds = try c.decodeIfPresent([Int].self, forKey: .commentIds)
        fileUrl = try c.decodeIfPresent(String.self, forKey: .fileUrl)
        mirrorToCanvas = try c.decodeIfPresent(Bool.self, forKey: .mirrorToCanvas)
        failedIndex = try c.decodeIfPresent(Int.self, forKey: .failedIndex)
        count = try c.decodeIfPresent(Int.self, forKey: .count)
        failures = try c.decodeIfPresent([JSONValue].self, forKey: .failures)
        wroteDisk = try c.decodeIfPresent(Bool.self, forKey: .wroteDisk)
        patches = try c.decodeIfPresent([JSONValue].self, forKey: .patches)
    }
}

public struct DocSnapshotListResponse: Decodable, Equatable, Sendable {
    public var items: [SnapshotMetadata]
}

public struct DocCompareResponse: Decodable, Equatable, Sendable {
    public var found: Bool
    public var reason: String
    public var seq: Int
    public var totalParagraphs: Int
    public var changedParagraphs: Int
    public var unchanged: Bool
    public var changedIndices: [Int]
    public var oldSha256: String
}

public struct DocRestoreResponse: Decodable, Equatable, Sendable {
    public var restored: Bool
    public var reason: String
    public var seq: Int
    public var sha256: String
    public var previousSeq: Int
}

public struct ProjectNoteRequest: Codable, Equatable, Sendable {
    public var content: String
    public var contractId: Int?
    public var caseId: Int?
    public var sessionId: String?
    public var kind: String
    public var supersedeId: String?
    public init(content: String, contractId: Int?, caseId: Int?, sessionId: String?, kind: String, supersedeId: String?) {
        self.content = content; self.contractId = contractId; self.caseId = caseId
        self.sessionId = sessionId; self.kind = kind; self.supersedeId = supersedeId
    }
}

public struct MemoryNoteWire: Codable, Equatable, Sendable {
    public var id: String
    public var scope: String
    public var kind: String
    public var content: String
    public var status: String
    public var confidence: Double
    public var hitCount: Int
    public var createdAt: String
    public var sourceSessionId: String
    public var contractId: Int?
    public var caseId: Int?
    public var confirmedAt: String
    public var confirmedBy: String
    public var supersedesId: String
    public var isSuperseded: Bool

    /// 单一映射口径：复用 `MemoryNoteModel.makeMemoryNote()`，避免两套分类/kind 规则漂移。
    public func toMemoryNote() -> MemoryNote {
        makeMemoryNote()
    }
}

public enum MemoryNoteHTTPFailure {
    /// 将服务端 HTTP 错误映射为可保留草稿的明确原因，绝不硬编码伪造 `.anchorConflict`。
    public static func retainReason(for error: Error) -> MemoryNoteRetainReason {
        guard let apiError = error as? FachuanAPIError else { return .permissionDenied }
        switch apiError {
        case .unauthorized, .accessVerificationRequired:
            return .permissionDenied
        case let .http(status, body):
            let lowered = body.lowercased()
            if status == 404 { return .noteNotFound }
            if status == 403 || status == 401 { return .permissionDenied }
            if lowered.contains("supersed") || body.contains("推翻") { return .noteAlreadySuperseded }
            if lowered.contains("already") && lowered.contains("confirm") || body.contains("已确认") {
                return .alreadyConfirmed
            }
            if body.contains("其他案件") || body.contains("其他合同") || body.contains("其他项目")
                || lowered.contains("cross") {
                return .crossCaseDuplicate
            }
            if status == 409 || body.contains("重复") || lowered.contains("duplicate") {
                if body.contains("锚点") || lowered.contains("anchor") { return .anchorConflict }
                return .duplicateOnSameTarget
            }
            if body.contains("字") && (body.contains("超") || body.contains("300")) { return .contentTooLong }
            if body.contains("目标") || lowered.contains("target") { return .missingTarget }
            return .permissionDenied
        default:
            return .permissionDenied
        }
    }
}

public struct NoteConfirmRequest: Codable, Equatable, Sendable {
    public var content: String?
    public init(content: String?) { self.content = content }
}

public struct DocPresenceMember: Decodable, Equatable, Sendable {
    public var userId: Int
    public var name: String
}

public struct DocPresenceList: Decodable, Equatable, Sendable {
    public var items: [DocPresenceMember]
    public var ttlSeconds: Int

    public init(items: [DocPresenceMember] = [], ttlSeconds: Int = 0) {
        self.items = items
        self.ttlSeconds = ttlSeconds
    }

    /// 是否有真实画布在注视这份文件（Web/OnlyOffice 登记的在场名单）。
    public var hasCanvasHolder: Bool { !items.isEmpty }
}

public struct CanvasStatePayload: Decodable, Equatable, Sendable {
    public var stale: Bool
    public var reason: String
    public var droppedAt: String?

    public init(stale: Bool = false, reason: String = "", droppedAt: String? = nil) {
        self.stale = stale
        self.reason = reason
        self.droppedAt = droppedAt
    }
}

public struct CanvasAckResponse: Decodable, Equatable, Sendable {
    public var ok: Bool
    public var reason: String?

    public init(ok: Bool, reason: String? = nil) {
        self.ok = ok
        self.reason = reason
    }
}

/// OnlyOffice 站内路径构造：与后端 `write_service.editor_source_path` 逐字同口径
/// （`/api/v1/{cases|contracts}/{id}/folder-file?subpath=<percent-encoded, safe=''>`），
/// 否则 `EditorSession.source_path` 对不上，画布状态/ack 会找不到会话。
public enum CanvasSourcePath {
    private static let unreserved: CharacterSet = {
        var set = CharacterSet()
        set.insert(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-~")
        return set
    }()

    public static func editorSourcePath(kind: String, ownerID: Int, subpath: String) -> String? {
        let normalized = kind.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let base: String
        switch normalized {
        case "case": base = "/api/v1/cases"
        case "contract": base = "/api/v1/contracts"
        default: return nil
        }
        guard ownerID > 0, let trusted = DocumentKey.trustedSubpath(subpath), trusted == subpath else { return nil }
        let encoded = trusted.addingPercentEncoding(withAllowedCharacters: unreserved) ?? ""
        return "\(base)/\(ownerID)/folder-file?subpath=\(encoded)"
    }
}

public struct SnapshotTimelineState: Equatable, Sendable {
    public var timeline: SnapshotTimelineModel
    public var isLoading: Bool
    public var isLoadingCompare: Bool
    public var restoringSeq: Int?
    public var errorMessage: String?
    public var notice: String?
    /// 恢复已被服务端验证并发保护（restore 内部 read mtime → capture → 带 expect_mtime 写）。
    public var concurrencyProtected: Bool

    public init(
        timeline: SnapshotTimelineModel = SnapshotTimelineModel(),
        isLoading: Bool = false,
        isLoadingCompare: Bool = false,
        restoringSeq: Int? = nil,
        errorMessage: String? = nil,
        notice: String? = nil,
        concurrencyProtected: Bool = true
    ) {
        self.timeline = timeline
        self.isLoading = isLoading
        self.isLoadingCompare = isLoadingCompare
        self.restoringSeq = restoringSeq
        self.errorMessage = errorMessage
        self.notice = notice
        self.concurrencyProtected = concurrencyProtected
    }
}

/// C6 快照时间线控制器：只通过 `DocWorkspaceAPI` 拉取元数据/段落级对照/显式确认后的恢复，
/// 恢复成功后再拉一次时间线校验新快照存在，不把“HTTP 200”当唯一成功证据。
@MainActor
@Observable
public final class SnapshotTimelineController {
    public private(set) var state = SnapshotTimelineState()
    private let api: any DocWorkspaceAPI
    private var target: (kind: String, ownerId: Int, subpath: String)?
    private var generation = UUID()

    public init(api: any DocWorkspaceAPI) {
        self.api = api
    }

    public func bind(kind: String, ownerId: Int, subpath: String) async {
        guard ownerId > 0, DocumentKey.trustedSubpath(subpath) == subpath else {
            target = nil
            generation = UUID()
            state = SnapshotTimelineState()
            return
        }
        let changed = target?.kind != kind || target?.ownerId != ownerId || target?.subpath != subpath
        target = (kind, ownerId, subpath)
        guard changed || state.timeline.snapshots.isEmpty else { return }
        await reload()
    }

    public func reload() async {
        guard let target else { return }
        let gen = generation
        state.isLoading = true
        state.errorMessage = nil
        do {
            let list = try await api.fetchSnapshots(DocSnapshotQuery(kind: target.kind, ownerId: target.ownerId, subpath: target.subpath))
            guard gen == generation else { return }
            var timeline = SnapshotTimelineModel(snapshots: list.items)
            if let current = state.timeline.currentSeq, list.items.contains(where: { $0.seq == current }) {
                timeline = SnapshotTimelineModel(
                    snapshots: list.items,
                    currentSeq: current,
                    recoverySeq: state.timeline.recoverySeq,
                    selectedSeq: state.timeline.selectedSeq,
                    compare: state.timeline.compare,
                    lastRestore: state.timeline.lastRestore
                )
            }
            state.timeline = timeline
            state.isLoading = false
        } catch {
            guard gen == generation else { return }
            state.isLoading = false
            state.errorMessage = "读取版本时间线失败：\(Self.describe(error))"
        }
    }

    public func select(_ seq: Int?) {
        state.timeline = state.timeline.selecting(seq)
        state.isLoadingCompare = false
        state.errorMessage = nil
    }

    public func compare(seq: Int) async {
        guard let target, seq > 0 else { return }
        let gen = generation
        state.isLoadingCompare = true
        state.errorMessage = nil
        do {
            let res = try await api.compare(kind: target.kind, ownerId: target.ownerId, subpath: target.subpath, seq: seq)
            guard gen == generation else { return }
            state.timeline = state.timeline.selecting(seq).applying(compare: SnapshotCompare(
                found: res.found,
                reason: res.reason,
                seq: res.seq,
                totalParagraphs: res.totalParagraphs,
                changedParagraphs: res.changedParagraphs,
                unchanged: res.unchanged,
                changedIndices: res.changedIndices,
                oldSHA256: res.oldSha256
            ))
            state.isLoadingCompare = false
        } catch {
            guard gen == generation else { return }
            state.isLoadingCompare = false
            state.errorMessage = "对照历史版本失败：\(Self.describe(error))"
        }
    }

    /// 显式确认后的恢复：失败/结果不明绝不宣称成功；成功后重拉时间线核对新快照。
    public func restore(seq: Int, confirmed: Bool) async {
        guard let target, seq > 0, confirmed else { return }
        let plan = state.timeline.restorePlan(for: seq, concurrencyProtected: state.concurrencyProtected)
        guard plan.canRestore else {
            state.errorMessage = plan.message
            return
        }
        let gen = generation
        state.restoringSeq = seq
        state.errorMessage = nil
        state.notice = nil
        do {
            let res = try await api.restoreSnapshot(DocRestoreRequest(kind: target.kind, ownerId: target.ownerId, subpath: target.subpath, seq: seq))
            guard gen == generation else { return }
            let receipt = SnapshotRestoreReceipt(
                restored: res.restored,
                reason: res.reason,
                seq: res.seq,
                sha256: res.sha256,
                previousSeq: res.previousSeq
            )
            state.restoringSeq = nil
            if !receipt.restored {
                state.timeline = state.timeline.applyingRestoreReceipt(receipt)
                state.errorMessage = "恢复失败：\(receipt.reason.isEmpty ? "服务端未确认恢复" : receipt.reason)"
                return
            }
            // 回读确认：恢复前内容被自动存为 previous_seq；时间线里必须能看到这一版。
            let verified: Bool
            do {
                let list = try await api.fetchSnapshots(DocSnapshotQuery(kind: target.kind, ownerId: target.ownerId, subpath: target.subpath))
                guard gen == generation else { return }
                verified = receipt.previousSeq > 0 && list.items.contains(where: { $0.seq == receipt.previousSeq })
                var timeline = state.timeline
                timeline = SnapshotTimelineModel(
                    snapshots: list.items,
                    currentSeq: timeline.currentSeq,
                    recoverySeq: timeline.recoverySeq,
                    selectedSeq: timeline.selectedSeq,
                    compare: timeline.compare,
                    lastRestore: timeline.lastRestore
                )
                state.timeline = timeline.applyingRestoreReceipt(receipt)
            } catch {
                guard gen == generation else { return }
                state.timeline = state.timeline.applyingRestoreReceipt(receipt)
                state.notice = "已请求恢复，但回读时间线失败：请稍后点「刷新」核对（回退版 \(receipt.previousSeq)）。"
                return
            }
            if verified {
                state.notice = "已恢复到 v\(receipt.seq)；原稿留底为 v\(receipt.previousSeq)，可再次恢复撤销。"
            } else {
                state.notice = "服务端报告已恢复（v\(receipt.seq)），但未在时间线中看到留底版本 \(receipt.previousSeq)；请刷新核对。"
            }
        } catch {
            guard gen == generation else { return }
            state.restoringSeq = nil
            state.errorMessage = "恢复失败：\(Self.describe(error))（原文件未确认更改，请刷新核对）"
        }
    }

    public func reset() {
        generation = UUID()
        target = nil
        state = SnapshotTimelineState()
    }

    private static func describe(_ error: Error) -> String {
        if let apiError = error as? FachuanAPIError {
            if case .http(let status, let body) = apiError {
                if let data = body.data(using: .utf8),
                   let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                    if let detail = obj["detail"] as? String, !detail.isEmpty { return detail }
                }
                return apiError.errorDescription ?? "请求失败（HTTP \(status)）"
            }
            return apiError.errorDescription ?? error.localizedDescription
        }
        return error.localizedDescription
    }
}

/// 写回响应 + 成功响应的 HTTP 状态。`httpStatus` 只作辅助信息（如回执详情），
/// 绝不作为成功依据；非 2xx 在 `APIClient` 内已抛 `FachuanAPIError.http`。
public struct DocApplyHTTPResponse: Equatable, Sendable {
    public var response: DocApplyResponse
    public var httpStatus: Int?

    public init(response: DocApplyResponse, httpStatus: Int? = nil) {
        self.response = response
        self.httpStatus = httpStatus
    }
}

public protocol DocWorkspaceAPI: Sendable {
    func applySpan(_ request: DocApplySpanRequest) async throws -> DocApplyResponse
    func applyBatch(_ request: DocApplyBatchRequest) async throws -> DocApplyResponse
    /// 成功响应同时带回 HTTP 状态；默认实现回退为 nil（不破坏旧替身/调用方）。
    func applySpanWithStatus(_ request: DocApplySpanRequest) async throws -> DocApplyHTTPResponse
    func applyBatchWithStatus(_ request: DocApplyBatchRequest) async throws -> DocApplyHTTPResponse
    func fetchSnapshots(_ query: DocSnapshotQuery) async throws -> DocSnapshotListResponse
    func compare(kind: String, ownerId: Int, subpath: String, seq: Int) async throws -> DocCompareResponse
    func restoreSnapshot(_ request: DocRestoreRequest) async throws -> DocRestoreResponse
    /// 这份文件上当前用户画布是否落后于磁盘；写回前/后各查一次。
    func fetchCanvasState(fileURL: String) async throws -> CanvasStatePayload
    /// 画布在场名单（Web/OnlyOffice 登记心跳）；非空说明服务端会把写回标记为 `mirror_to_canvas=true`。
    func fetchPresence(kind: String, ownerId: Int, subpath: String) async throws -> DocPresenceList
    /// 仅真实持有画布且重放成功后由持有方调用；原生只读预览绝不能代发。
    func ackCanvas(fileURL: String) async throws -> CanvasAckResponse
}

public extension DocWorkspaceAPI {
    func applySpanWithStatus(_ request: DocApplySpanRequest) async throws -> DocApplyHTTPResponse {
        DocApplyHTTPResponse(response: try await applySpan(request), httpStatus: nil)
    }

    func applyBatchWithStatus(_ request: DocApplyBatchRequest) async throws -> DocApplyHTTPResponse {
        DocApplyHTTPResponse(response: try await applyBatch(request), httpStatus: nil)
    }
}

public struct MemorySnapshotResponse: Decodable, Equatable, Sendable {
    public var content: String
}

public protocol MemoryNoteAPI: Sendable {
    func listNotes(contractId: Int?, caseId: Int?, limit: Int, offset: Int) async throws -> [MemoryNoteWire]
    func fetchSnapshot(sessionId: String?) async throws -> String
    func writeProjectNote(_ request: ProjectNoteRequest) async throws -> MemoryNoteWire
    func confirmProjectNote(memoryId: String, request: NoteConfirmRequest) async throws -> MemoryNoteWire
}

public extension MemoryNoteAPI {
    func listNotes(contractId: Int? = nil, caseId: Int? = nil, limit: Int = 50, offset: Int = 0) async throws -> [MemoryNoteWire] { [] }
    func fetchSnapshot(sessionId: String? = nil) async throws -> String { "" }
}

public struct LiveDocWorkspaceAPI: DocWorkspaceAPI {
    private let client: APIClient
    public init(client: APIClient) { self.client = client }
    public init(baseURL: URL, tokenStore: any RequestCredentials, session: URLSession = .shared) {
        self.client = APIClient(baseURL: baseURL, tokenStore: tokenStore, session: session)
    }
    public func applySpan(_ request: DocApplySpanRequest) async throws -> DocApplyResponse {
        try await applySpanWithStatus(request).response
    }
    public func applySpanWithStatus(_ request: DocApplySpanRequest) async throws -> DocApplyHTTPResponse {
        let result: (value: DocApplyResponse, httpStatus: Int) = try await client.postWithStatus(
            "doc-workspace/apply", body: request
        )
        return DocApplyHTTPResponse(response: result.value, httpStatus: result.httpStatus)
    }
    public func applyBatch(_ request: DocApplyBatchRequest) async throws -> DocApplyResponse {
        try await applyBatchWithStatus(request).response
    }
    public func applyBatchWithStatus(_ request: DocApplyBatchRequest) async throws -> DocApplyHTTPResponse {
        let result: (value: DocApplyResponse, httpStatus: Int) = try await client.postWithStatus(
            "doc-workspace/apply-batch", body: request
        )
        return DocApplyHTTPResponse(response: result.value, httpStatus: result.httpStatus)
    }
    public func fetchSnapshots(_ query: DocSnapshotQuery) async throws -> DocSnapshotListResponse {
        try await client.get("doc-workspace/snapshots", query: query.query)
    }
    public func compare(kind: String, ownerId: Int, subpath: String, seq: Int) async throws -> DocCompareResponse {
        try await client.get("doc-workspace/compare", query: ["kind": kind, "owner_id": String(ownerId), "subpath": subpath, "seq": String(seq)])
    }
    public func restoreSnapshot(_ request: DocRestoreRequest) async throws -> DocRestoreResponse {
        try await client.post("doc-workspace/snapshots/restore", body: request)
    }
    public func fetchCanvasState(fileURL: String) async throws -> CanvasStatePayload {
        try await client.get("onlyoffice/canvas-state", query: ["file_url": fileURL])
    }
    public func fetchPresence(kind: String, ownerId: Int, subpath: String) async throws -> DocPresenceList {
        try await client.get("doc-workspace/presence", query: [
            "kind": kind, "owner_id": String(ownerId), "subpath": subpath,
        ])
    }
    public func ackCanvas(fileURL: String) async throws -> CanvasAckResponse {
        struct Body: Encodable { let fileUrl: String }
        return try await client.post("onlyoffice/canvas-ack", body: Body(fileUrl: fileURL))
    }
}

public struct LiveMemoryNoteAPI: MemoryNoteAPI {
    private let client: APIClient
    public init(client: APIClient) { self.client = client }
    public init(baseURL: URL, tokenStore: any RequestCredentials, session: URLSession = .shared) {
        self.client = APIClient(baseURL: baseURL, tokenStore: tokenStore, session: session)
    }
    public func listNotes(contractId: Int? = nil, caseId: Int? = nil, limit: Int = 50, offset: Int = 0) async throws -> [MemoryNoteWire] {
        var query = ["limit": String(max(1, min(limit, 100))), "offset": String(max(0, offset))]
        if let contractId, contractId > 0 { query["contract_id"] = String(contractId) }
        if let caseId, caseId > 0 { query["case_id"] = String(caseId) }
        return try await client.get("agent/memory", query: query)
    }
    public func fetchSnapshot(sessionId: String? = nil) async throws -> String {
        var query: [String: String] = [:]
        if let sessionId, !sessionId.isEmpty { query["session_id"] = sessionId }
        let res: MemorySnapshotResponse = try await client.get("agent/memory/snapshot", query: query)
        return res.content
    }
    public func writeProjectNote(_ request: ProjectNoteRequest) async throws -> MemoryNoteWire {
        try await client.post("agent/memory/notes", body: request)
    }
    public func confirmProjectNote(memoryId: String, request: NoteConfirmRequest) async throws -> MemoryNoteWire {
        try await client.post("agent/memory/\(memoryId)/confirm", body: request)
    }
}

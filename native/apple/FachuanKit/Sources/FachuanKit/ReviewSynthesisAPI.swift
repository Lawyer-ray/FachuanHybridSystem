import Foundation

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

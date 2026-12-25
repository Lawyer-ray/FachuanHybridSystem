import Foundation

// MARK: - 团队案件记忆窄接口（D3）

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

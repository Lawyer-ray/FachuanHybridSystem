import Foundation

// MARK: - Errors

public enum FachuanAPIError: Error, Equatable, Sendable, LocalizedError {
    case unauthorized
    case http(status: Int, body: String)
    case invalidResponse
    case decoding(String)
    case network(String)
    case cancelled

    public var errorDescription: String? {
        switch self {
        case .unauthorized:
            return "登录已过期，请重新登录"
        case .http(let status, _):
            // 不把服务端响应体回显到界面/截图（可能含业务参数）；body 仅供调试。
            return "请求失败（HTTP \(status)）"
        case .invalidResponse:
            return "服务器返回了无法识别的响应"
        case .decoding(let message):
            return "解析响应失败：\(message)"
        case .network(let message):
            return "网络错误：\(message)"
        case .cancelled:
            return "已取消"
        }
    }
}

// MARK: - Token storage contract

/// Token 读写与单飞刷新（由 `AuthManager` 实现；WebView 桥与 API 客户端共用同一实例）。
public protocol TokenStore: Sendable {
    func accessToken() async -> String?
    func refreshToken() async -> String?
    func save(tokens: TokenPair) async
    func clear() async
    /// 单飞刷新：并发调用只发一次 `/token/refresh`。
    /// 后端 refresh 轮换 + 黑名单（见 frontend/src/lib/api.ts:67），所以**只能有一个刷新方**。
    func refreshTokens() async throws -> TokenPair
}

// MARK: - Copilot API contract

/// `/api/v1/agent/**` 全部端点。由 `LiveCopilotAPI`（kit-net lane 实现）提供，
/// `CopilotStore`（kit-state lane 消费）只依赖本协议。
public protocol CopilotAPI: Sendable {
    // 会话
    func listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?) async throws -> [AgentSession]
    func createSession(title: String, agentKind: String?, scope: SessionScope) async throws -> AgentSession
    /// 兼容便捷：建通用会话
    func renameSession(sessionId: String, title: String) async throws -> AgentSession
    func deleteSession(sessionId: String) async throws -> Int
    func fetchHistory(sessionId: String, limit: Int, beforeId: Int?) async throws -> [AgentHistoryMessage]
    func fetchBackends() async throws -> [BackendOption]
    func sessionStats(sessionId: String) async throws -> SessionStats
    func compact(sessionId: String) async throws -> CompactReceipt
    /// 新建会话归属候选：项目（合同）与子项目（案件）。
    func fetchScopeOptions() async throws -> [ScopeOption]

    // 对话流
    /// `POST /agent/sessions/{id}/messages`，返回逐帧 SSE 流。
    /// 非 2xx 抛 `FachuanAPIError`；用户点「停止」时取消调用方的 Task 即可。
    func sendMessage(
        sessionId: String,
        message: String,
        agents: [AgentSpec],
        idempotencyKey: String
    ) async throws -> AsyncThrowingStream<SSEFrame, Error>

    func abort(sessionId: String) async throws -> AbortReceipt

    // 审批 / 提问
    func decideApproval(approvalId: String, approved: Bool, reason: String) async throws -> ApprovalDecideResult
    func pendingApprovals() async throws -> [PendingApproval]
    func answerQuestion(questionId: String, answers: [QuestionAnswerItem], skipped: Bool) async throws -> QuestionAnswerReceipt
    func pendingQuestions() async throws -> [PendingQuestion]

    // 其它
    func rateMessage(messageId: Int, rating: String) async throws -> RatingReceipt
    func uploadAttachment(sessionId: String, filename: String, mime: String, data: Data) async throws -> AttachmentReceipt
}


// MARK: - Convenience defaults

public extension CopilotAPI {
    func listSessions(limit: Int = 50) async throws -> [AgentSession] {
        try await listSessions(limit: limit, origin: nil, caseId: nil, contractId: nil)
    }

    func createSession(title: String = "", agentKind: String? = nil) async throws -> AgentSession {
        try await createSession(title: title, agentKind: agentKind, scope: .chat)
    }
}

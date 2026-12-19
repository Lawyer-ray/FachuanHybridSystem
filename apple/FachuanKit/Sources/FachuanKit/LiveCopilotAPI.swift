import Foundation

/// `CopilotAPI` 的真实实现：JSON 走 `APIClient`，发消息走 `SSEClient`。
public struct LiveCopilotAPI: CopilotAPI {
    private let client: APIClient
    private let sse: SSEClient

    public init(baseURL: URL, tokenStore: any TokenStore, session: URLSession = .shared) {
        self.client = APIClient(baseURL: baseURL, tokenStore: tokenStore, session: session)
        self.sse = SSEClient(session: session)
    }

    // MARK: - 会话

    public func listSessions(limit: Int) async throws -> [AgentSession] {
        try await client.get("agent/sessions", query: ["limit": String(limit)])
    }

    public func createSession(title: String, agentKind: String?) async throws -> AgentSession {
        let kind = agentKind.flatMap { $0.isEmpty ? nil : $0 }
        return try await client.post(
            "agent/sessions",
            body: CreateSessionRequest(title: title, agentKind: kind)
        )
    }

    public func renameSession(sessionId: String, title: String) async throws -> AgentSession {
        try await client.patch("agent/sessions/\(sessionId)", body: RenameSessionRequest(title: title))
    }

    public func deleteSession(sessionId: String) async throws -> Int {
        let receipt: DeleteSessionReceipt = try await client.delete("agent/sessions/\(sessionId)")
        return receipt.deleted
    }

    public func fetchHistory(sessionId: String, limit: Int, beforeId: Int?) async throws -> [AgentHistoryMessage] {
        var query = ["limit": String(limit)]
        if let beforeId {
            query["before_id"] = String(beforeId)
        }
        return try await client.get("agent/sessions/\(sessionId)/messages", query: query)
    }

    public func fetchBackends() async throws -> [BackendOption] {
        try await client.get("agent/backends")
    }

    public func sessionStats(sessionId: String) async throws -> SessionStats {
        try await client.get("agent/sessions/\(sessionId)/stats")
    }

    // MARK: - 对话流

    public func sendMessage(
        sessionId: String,
        message: String,
        agents: [AgentSpec],
        idempotencyKey: String
    ) async throws -> AsyncThrowingStream<SSEFrame, Error> {
        let body = SendMessageRequest(
            message: message,
            agents: agents.isEmpty ? nil : agents,
            idempotencyKey: idempotencyKey.isEmpty ? nil : idempotencyKey
        )
        let data: Data
        do {
            data = try FachuanJSON.encoder().encode(body)
        } catch {
            throw FachuanAPIError.decoding("请求体编码失败：\(error.localizedDescription)")
        }
        let baseRequest = client.makeRequest(
            method: "POST",
            path: "agent/sessions/\(sessionId)/messages",
            body: data,
            contentType: "application/json",
            accept: "text/event-stream"
        )
        let request = await client.authorizedRequest(baseRequest)
        return sse.stream(request: request)
    }

    public func abort(sessionId: String) async throws -> AbortReceipt {
        try await client.post("agent/sessions/\(sessionId)/abort")
    }

    // MARK: - 审批 / 提问

    public func decideApproval(approvalId: String, approved: Bool, reason: String) async throws -> ApprovalDecideResult {
        try await client.post(
            "agent/approval/\(approvalId)/decide",
            body: ApprovalDecideRequest(approved: approved, reason: reason)
        )
    }

    public func pendingApprovals() async throws -> [PendingApproval] {
        let rows: [PendingApprovalDTO] = try await client.get("agent/approvals/pending")
        return rows.map { row in
            PendingApproval(
                approvalId: row.approvalId,
                sessionId: row.sessionId.flatMap { $0.isEmpty ? nil : $0 },
                toolName: row.toolName,
                toolArgs: row.toolArgs ?? [:],
                message: "",
                riskLevel: row.riskLevel,
                needsSecondConfirmation: false,
                agent: nil
            )
        }
    }

    public func answerQuestion(
        questionId: String,
        answers: [QuestionAnswerItem],
        skipped: Bool
    ) async throws -> QuestionAnswerReceipt {
        try await client.post(
            "agent/question/\(questionId)/answer",
            body: QuestionAnswerRequest(answers: answers, skipped: skipped)
        )
    }

    public func pendingQuestions() async throws -> [PendingQuestion] {
        let rows: [PendingQuestionDTO] = try await client.get("agent/questions/pending")
        return rows.map { row in
            PendingQuestion(
                questionId: row.questionId,
                sessionId: row.sessionId ?? "",
                questions: row.questions ?? [],
                timeoutSeconds: row.timeoutSeconds,
                agentKind: row.agentKind,
                submitted: row.submitted
            )
        }
    }

    // MARK: - 其它

    public func rateMessage(messageId: Int, rating: String) async throws -> RatingReceipt {
        try await client.post(
            "agent/messages/\(messageId)/rating",
            body: MessageRatingRequest(rating: rating)
        )
    }

    public func uploadAttachment(
        sessionId: String,
        filename: String,
        mime: String,
        data: Data
    ) async throws -> AttachmentReceipt {
        try await client.upload(
            "agent/sessions/\(sessionId)/attachments",
            filename: filename,
            mime: mime,
            data: data
        )
    }
}

// MARK: - Request DTOs

private struct CreateSessionRequest: Encodable {
    let title: String
    let agentKind: String?
}

private struct RenameSessionRequest: Encodable {
    let title: String
}

private struct SendMessageRequest: Encodable {
    let message: String
    let agents: [AgentSpec]?
    let idempotencyKey: String?
}

private struct ApprovalDecideRequest: Encodable {
    let approved: Bool
    let reason: String
}

private struct QuestionAnswerRequest: Encodable {
    let answers: [QuestionAnswerItem]
    let skipped: Bool
}

private struct MessageRatingRequest: Encodable {
    let rating: String
}

// MARK: - Response DTOs

private struct DeleteSessionReceipt: Decodable {
    let deleted: Int
}

private struct PendingApprovalDTO: Decodable {
    let approvalId: String
    let sessionId: String?
    let toolName: String
    let toolArgs: [String: JSONValue]?
    let riskLevel: String?
    let createdAt: String?
    let waiterDead: Bool?
}

private struct PendingQuestionDTO: Decodable {
    let questionId: String
    let sessionId: String?
    let questions: [QuestionSpec]?
    let timeoutSeconds: Double?
    let agentKind: String?
    let submitted: String?
}

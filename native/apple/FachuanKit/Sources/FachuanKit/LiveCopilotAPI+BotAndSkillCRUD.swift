import Foundation

/// Bot 维护（`POST/PATCH/DELETE /api/v1/agent/bots`）与技能详情/编辑/复制
/// （`GET/PUT /api/v1/agent/skills/{key}`、`POST /api/v1/agent/skills/{key}/duplicate`）。
extension LiveCopilotAPI {
    public func createBot(_ payload: BotCreateRequest) async throws -> AgentBotSummary {
        try await client.post("agent/bots", body: payload)
    }

    public func updateBot(id: String, _ payload: BotPatchRequest) async throws -> AgentBotSummary {
        try await client.patch("agent/bots/\(id)", body: payload)
    }

    public func deleteBot(id: String) async throws {
        try await client.deleteVoid("agent/bots/\(id)")
    }

    public func fetchSkillDetail(key: String) async throws -> SkillDetailOut {
        try await client.get("agent/skills/\(key)")
    }

    public func updateSkill(key: String, _ payload: SkillUpdateRequest) async throws -> SkillDetailOut {
        try await client.put("agent/skills/\(key)", body: payload)
    }

    public func duplicateSkill(key: String) async throws -> SkillDetailOut {
        try await client.post("agent/skills/\(key)/duplicate")
    }
}

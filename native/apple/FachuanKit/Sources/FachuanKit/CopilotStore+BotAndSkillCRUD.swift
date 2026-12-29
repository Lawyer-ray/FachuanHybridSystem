import Foundation

/// CopilotStore 的 Bot 持久化与已有技能编辑/复制能力。
extension CopilotStore {
    @discardableResult
    public func saveBot(
        botId: String?,
        name: String,
        agentKind: String,
        model: String,
        scopeOrigin: String,
        scopeRefId: Int?,
        approvalTier: String,
        skills: [String],
        instructions: String
    ) async throws -> AgentBotSummary {
        let saved: AgentBotSummary
        if let id = botId?.trimmingCharacters(in: .whitespacesAndNewlines), !id.isEmpty {
            let patch = BotPatchRequest(
                name: name,
                agentKind: agentKind,
                model: model,
                scopeOrigin: scopeOrigin,
                scopeRefId: scopeOrigin == "global" ? nil : scopeRefId,
                approvalTier: approvalTier,
                skills: skills,
                instructions: instructions
            )
            saved = try await api.updateBot(id: id, patch)
        } else {
            let create = BotCreateRequest(
                name: name,
                agentKind: agentKind,
                model: model,
                scopeOrigin: scopeOrigin,
                scopeRefId: scopeOrigin == "global" ? nil : scopeRefId,
                approvalTier: approvalTier,
                skills: skills,
                instructions: instructions
            )
            saved = try await api.createBot(create)
        }
        await loadBots()
        return saved
    }

    public func deleteBot(id: String) async throws {
        try await api.deleteBot(id: id)
        await loadBots()
    }

    public func fetchSkillDetail(key: String) async throws -> SkillDetailOut {
        try await api.fetchSkillDetail(key: key)
    }

    @discardableResult
    public func updateSkill(key: String, _ payload: SkillUpdateRequest) async throws -> SkillDetailOut {
        let updated = try await api.updateSkill(key: key, payload)
        await loadSkills()
        return updated
    }

    @discardableResult
    public func duplicateSkill(key: String) async throws -> SkillDetailOut {
        let duplicated = try await api.duplicateSkill(key: key)
        await loadSkills()
        return duplicated
    }
}

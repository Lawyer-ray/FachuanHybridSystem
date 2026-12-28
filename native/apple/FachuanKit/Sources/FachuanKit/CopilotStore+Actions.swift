import Foundation

extension CopilotStore {
    // MARK: - 统一发送入口

    public func intent(_ mode: SendMode? = nil) -> SendIntent {
        SendIntent(owner: draftOwner, revision: draft.revision, mode: mode ?? draft.sendMode, targetRun: activeRunToken)
    }

    public func preview(_ intent: SendIntent) -> SendSnapshot? {
        guard validate(intent) else { return nil }
        if let run = runtime.turn, canResumeUpload(run, intent: intent), let id = run.sendID {
            return SendSnapshot(intent: intent, draft: draft, scope: run.scope, agents: run.agents,
                                id: id, idempotencyKey: run.idempotencyKey)
        }
        return SendSnapshot(intent: intent, draft: draft, scope: sendScope, agents: agentSpecs)
    }

    func checkDestination() throws {
        guard !isLoadingHistory, isScopeConfirmed else { throw SendIssue("正在确认归属，草稿已保留。") }
        guard selectedSession?.status != "archived" else { throw SendIssue("会话已归档，不能发送。草稿已保留。") }
    }

    private func validate(_ intent: SendIntent) -> Bool {
        guard drafts.matches(intent.owner) else { return false }
        do {
            guard intent.revision == draft.revision else { throw SendIssue("草稿已更改，请重新确认。") }
            try checkDestination()
            guard !isCreatingSession, !isSubmitting, !deleting.contains(currentSessionId ?? "") else {
                throw SendIssue("正在处理上一次操作，请稍候。")
            }
            try OutgoingBuilder.validate(draft, mode: intent.mode, scope: sendScope)
            switch intent.mode {
            case .message:
                try checkRunSlot()
                let specs = agentSpecs
                guard specs.count <= Self.maxAnswerAgents else {
                    throw SendIssue("最多同时选择 \(Self.maxAnswerAgents) 栏回答（当前 \(specs.count) 栏），请先减少参与者。")
                }
                let kinds = specs.map(\.kind)
                guard Set(kinds).count == kinds.count, !kinds.contains("") else {
                    throw SendIssue("请选择不同的可用后端，避免多栏回答无法区分。")
                }
            case .background:
                let standard = backends.first(where: { $0.available })
                let customModel = !(selectedModel ?? "").isEmpty && selectedModel != standard?.defaultModel
                let defaultThinking = Self.defaultThinkingLevel(for: standard)
                let customThinking = !selectedThinkingLevel.isEmpty && selectedThinkingLevel != defaultThinking
                guard !isStreaming, selectedAgents.isEmpty, !customThinking, !customModel,
                      selectedBackend == nil || selectedBackend == standard?.kind else {
                    throw SendIssue("后台任务不支持当前运行或指定模型配置，请改为普通发送。")
                }
            case .steer, .followUp:
                guard let target = intent.targetRun, target == activeRunToken, canSteer, !isSteering else {
                    throw SendIssue("本轮已结束或不支持排队，草稿已保留。")
                }
            }
            return true
        } catch {
            errorMessage = error.localizedDescription
            return false
        }
    }

    @discardableResult
    public func submit(_ intent: SendIntent) -> Task<Void, Never>? {
        guard let snapshot = preview(intent) else { return nil }
        return start(snapshot)
    }

    @discardableResult
    public func confirm(_ snapshot: SendSnapshot) -> Task<Void, Never>? {
        guard validate(snapshot.intent) else { return nil }
        guard snapshot.draft == draft, snapshot.agents == agentSpecs, snapshot.scope == sendScope else {
            errorMessage = "内容、归属或模型已更改，请重新预览。"
            return nil
        }
        return start(snapshot)
    }

    private func start(_ snapshot: SendSnapshot) -> Task<Void, Never>? {
        dismissError()
        drafts.stage(snapshot)
        if snapshot.intent.mode == .message {
            return startStream(snapshot)
        }
        if snapshot.intent.mode != .background { isSteering = true }
        let task = Task { [weak self] in
            guard let self else { return }
            defer { self.pendingSubmissions[snapshot.id] = nil }
            if snapshot.intent.mode == .background { await self.sendTask(snapshot) }
            else { await self.enqueue(snapshot) }
        }
        pendingSubmissions[snapshot.id] = task
        return task
    }

    public func send(text: String, attachments: [OutgoingAttachment] = []) {
        guard prepareInput(text: text, attachments: attachments) else { return }
        submit(intent(.message))
    }

    func supportsSteering(_ specs: [AgentSpec]) -> Bool {
        guard specs.count == 1, let kind = specs.first?.kind else { return false }
        return backends.first(where: { $0.kind == kind && $0.available })?.capabilities?.steer == true
    }

    // MARK: - Live controls (steer / follow-up / queue / tool cancel)

    public func steer(text: String) async {
        guard prepareInput(text: text) else { return }
        await submit(intent(.steer))?.value
    }

    public func followUp(text: String) async {
        guard prepareInput(text: text) else { return }
        await submit(intent(.followUp))?.value
    }

    private func enqueue(_ snapshot: SendSnapshot) async {
        let epoch = snapshot.intent.owner.selection
        let turn = snapshot.intent.targetRun
        let followUp = snapshot.intent.mode == .followUp
        let label = followUp ? "追问" : "插话"
        var confirmed = false
        defer {
            drafts.finish(snapshot, confirmed: confirmed)
            if drafts.matches(epoch) { isSteering = false }
        }
        guard drafts.matches(epoch), let id = snapshot.draft.key.sessionID, turn == activeRunToken,
              canSteer, !Task.isCancelled else { return }
        do {
            try checkDestination()
            let receipt = try await (followUp ? api.followUp(sessionId: id, message: snapshot.text)
                                              : api.steer(sessionId: id, message: snapshot.text))
            let queued = receipt.disposition == "queued" || receipt.disposition == "follow_up"
            confirmed = receipt.success && (queued || receipt.disposition == "handled")
            guard drafts.matches(epoch), activeRunToken == turn else { return }
            if !confirmed { errorMessage = "\(label)未被接受，草稿已保留。" }
            else if queued { queuedSteers.append(snapshot.text) }
        } catch {
            guard drafts.matches(epoch), latestTurn == turn else { return }
            if case FachuanAPIError.http(409, _) = error {
                errorMessage = "本轮对话已结束，\(label)未送达"
            } else { errorMessage = Self.errorMessage(for: error) }
        }
    }

    /// 撤回已排队的插话 / 追问。
    public func revokeQueuedSteers() async {
        guard let sessionId = currentSessionId, !queuedSteers.isEmpty else { return }
        let epoch = selection, turn = latestTurn
        do {
            let receipt = try await api.clearQueue(sessionId: sessionId)
            guard drafts.matches(epoch), latestTurn == turn, receipt.success else { return }
            queuedSteers = []
        } catch {
            if drafts.matches(epoch), latestTurn == turn { errorMessage = Self.errorMessage(for: error) }
        }
    }

    /// 单点取消一个运行中的工具调用（不影响整轮）。
    public func cancelTool(_ toolCallId: String) async {
        guard let sessionId = currentSessionId, !toolCallId.isEmpty else { return }
        let epoch = selection, turn = latestTurn
        do {
            let receipt = try await api.cancelTool(sessionId: sessionId, toolCallId: toolCallId)
            guard drafts.matches(epoch), latestTurn == turn else { return }
            if receipt.ok {
                // 定向写底层转录，不能走 `messages` setter：后者会清空 liveBuffers，冻结正在流式的气泡。
                mutateMessage(where: {
                    $0.role == .tool && $0.toolCallId == toolCallId && $0.localTurn == turn && $0.toolEndedAt == nil
                }) {
                    $0.toolState = .stopped
                    $0.toolEndedAt = Date()
                }
            } else if !receipt.reason.isEmpty {
                errorMessage = receipt.reason
            }
        } catch {
            if drafts.matches(epoch), latestTurn == turn { errorMessage = Self.errorMessage(for: error) }
        }
    }

    // MARK: - Approvals / questions / ratings

    public func loadPending() async {
        guard isScopeConfirmed, currentSessionId != nil else { return }
        await refreshPending(in: runtime)
    }

    /// 应用级监控器处理完待办后，把当前会话 runtime 的已处理标记同步回来，防止 SSE 回放复活。
    public func markPendingHandled(kind: PendingKind, itemID: String, sessionID: String?) {
        guard let sessionID, sessionID == currentSessionId else { return }
        switch kind {
        case .approval:
            runtime.decided.insert(itemID)
            approvals.removeAll { $0.approvalId == itemID }
        case .question:
            runtime.answered.insert(itemID)
            questions.removeAll { $0.questionId == itemID }
        }
    }

    /// 给一条已落库消息点赞/点踩（`rating`: `up` / `down` / `none`）。
    public func rate(messageId: Int, rating: String) async {
        guard drafts.isActive else { return }
        let epoch = selection
        do {
            let receipt = try await api.rateMessage(messageId: messageId, rating: rating)
            guard drafts.matches(epoch) else { return }
            // 定向写底层转录，避免 `messages` setter 清空 liveBuffers 误伤流式气泡。
            let rating = receipt.rating.isEmpty ? nil : receipt.rating
            mutateMessage(where: { $0.serverId == receipt.messageId }) { $0.rating = rating }
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
        }
    }

    public func approve(_ approval: PendingApproval, approved: Bool, reason: String = "") async {
        guard isScopeConfirmed, let id = currentSessionId, id == approval.sessionId, approvals.contains(approval) else { return }
        let epoch = selection
        do {
            let result = try await api.decideApproval(
                approvalId: approval.approvalId,
                approved: approved,
                reason: reason
            )
            guard drafts.matches(epoch) else { return }
            if result.success {
                runtime.decided.insert(approval.approvalId)
                approvals.removeAll { $0.approvalId == approval.approvalId }
                onPendingHandled?(.approval, approval.approvalId, approval.sessionId)
            } else {
                errorMessage = result.error ?? "审批提交失败"
            }
            onTaskMutation?()
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
            onTaskMutation?()
        }
    }

    public func answer(question: PendingQuestion, answers: [QuestionAnswerItem], skipped: Bool = false) async {
        guard isScopeConfirmed, let id = currentSessionId, id == question.sessionId, questions.contains(question) else { return }
        let epoch = selection
        do {
            let receipt = try await api.answerQuestion(
                questionId: question.questionId,
                answers: answers,
                skipped: skipped
            )
            guard drafts.matches(epoch) else { return }
            if receipt.success || receipt.accepted == true {
                // 超时后补交：后端 success=false 但 accepted=true（答案已记录，本轮已继续）
                runtime.answered.insert(question.questionId)
                questions.removeAll { $0.questionId == question.questionId }
                onPendingHandled?(.question, question.questionId, question.sessionId)
                if let note = receipt.note, !note.isEmpty {
                    errorMessage = note
                }
            } else {
                errorMessage = receipt.error ?? receipt.note ?? "提交答案失败"
            }
            onTaskMutation?()
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
            onTaskMutation?()
        }
    }

    // MARK: - Background tasks

    public func submitTask(text: String) async {
        guard prepareInput(text: text) else { return }
        await submit(intent(.background))?.value
    }

    private func sendTask(_ snapshot: SendSnapshot) async {
        let epoch = snapshot.intent.owner.selection
        guard drafts.matches(epoch), !Task.isCancelled else {
            drafts.finish(snapshot, confirmed: false)
            return
        }
        do {
            try checkDestination()
            let receipt = try await api.submitTask(message: snapshot.text, title: "", scope: snapshot.scope)
            guard !receipt.sessionId.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  !receipt.taskId.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  ["queued", "running", "succeeded"].contains(receipt.taskState) else {
                throw FachuanAPIError.invalidResponse
            }
            drafts.finish(snapshot, confirmed: true)
            await refreshSessions()
            onTaskReceipt?(receipt)
            guard drafts.matches(epoch), draft.revision == snapshot.draft.revision &+ 1, !isStreaming,
                  let task = sessions.first(where: { $0.sessionId == receipt.sessionId && $0.origin == "task" }),
                  let scope = task.businessScope, snapshot.draft.key.matches(scope) else { return }
            await selectSession(receipt.sessionId)
        } catch {
            drafts.finish(snapshot, confirmed: false)
            onTaskMutation?()
            if drafts.matches(epoch) { errorMessage = "未确认后台任务是否提交，草稿已保留。请先核对任务列表。" }
        }
    }

    /// 取消指定会话的后台任务：目标必须显式传入，绝不偷用当前选择。
    @discardableResult
    public func cancelTask(sessionId: String) async -> TaskCancelReceipt? {
        guard let session = sessions.first(where: { $0.sessionId == sessionId }),
              session.origin == "task",
              session.taskState == "queued" || session.taskState == "running" else {
            if currentSessionId == sessionId { errorMessage = "任务已结束或不是后台任务。" }
            return nil
        }
        guard drafts.isActive else { return nil }
        do {
            let receipt = try await api.cancelTask(sessionId: sessionId)
            guard drafts.isActive else { return receipt }
            if !receipt.success, !receipt.message.isEmpty, selection.key.sessionID == sessionId {
                errorMessage = receipt.message
            }
            onTaskMutation?()
            await refreshSessions()
            return receipt
        } catch {
            if drafts.isActive, selection.key.sessionID == sessionId { errorMessage = Self.errorMessage(for: error) }
            onTaskMutation?()
            return nil
        }
    }

    /// 兼容旧调用：只取消当前会话的后台任务；新代码请显式传目标 sessionId。
    public func cancelTask() async {
        guard let sessionId = currentSessionId else { return }
        _ = await cancelTask(sessionId: sessionId)
    }

    // MARK: - Skills / usage

    public func loadSkills() async {
        if drafts.isActive, let list = try? await api.fetchSkills(), drafts.isActive {
            skills = list
        }
    }

    public func toggleSkill(key: String, enabled: Bool) async {
        guard drafts.isActive else { return }
        let epoch = selection
        do {
            let receipt = try await api.toggleSkill(key: key, enabled: enabled)
            guard drafts.matches(epoch) else { return }
            if let index = skills.firstIndex(where: { $0.key == key }) {
                skills[index].enabled = receipt.enabled
            }
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
        }
    }

    public func createSkill(_ payload: SkillCreateRequest) async throws -> SkillOut {
        guard drafts.isActive else { throw FachuanAPIError.cancelled }
        let created = try await api.createSkill(payload)
        await loadSkills()
        return created
    }

    public func deleteSkill(key: String) async throws {
        guard drafts.isActive else { throw FachuanAPIError.cancelled }
        try await api.deleteSkill(key: key)
        skills.removeAll { $0.key == key }
        await loadSkills()
    }

    // MARK: - MCP Servers

    public func loadMcpServers() async {
        if drafts.isActive, let result = try? await api.fetchMcpServers(), drafts.isActive {
            mcpOverview = result
        }
    }

    public func createMcpServer(_ payload: McpServerCreateRequest) async throws -> ExternalMcpServerOut {
        guard drafts.isActive else { throw FachuanAPIError.cancelled }
        let created = try await api.createMcpServer(payload)
        await loadMcpServers()
        return created
    }

    public func updateMcpServer(id: String, _ payload: McpServerUpdateRequest) async throws -> ExternalMcpServerOut {
        guard drafts.isActive else { throw FachuanAPIError.cancelled }
        let updated = try await api.updateMcpServer(id: id, payload)
        if let idx = mcpOverview.externalServers.firstIndex(where: { $0.id == id }) {
            mcpOverview.externalServers[idx] = updated
        } else {
            await loadMcpServers()
        }
        return updated
    }

    public func toggleMcpServer(id: String, enabled: Bool) async throws -> ExternalMcpServerOut {
        guard drafts.isActive else { throw FachuanAPIError.cancelled }
        let updated = try await api.toggleMcpServer(id: id, enabled: enabled)
        if let idx = mcpOverview.externalServers.firstIndex(where: { $0.id == id }) {
            mcpOverview.externalServers[idx] = updated
        }
        return updated
    }

    public func probeMcpServer(id: String) async throws -> McpServerProbeOut {
        guard drafts.isActive else { throw FachuanAPIError.cancelled }
        let outcome = try await api.probeMcpServer(id: id)
        if let idx = mcpOverview.externalServers.firstIndex(where: { $0.id == id }) {
            mcpOverview.externalServers[idx] = outcome.server
        }
        return outcome
    }

    public func deleteMcpServer(id: String) async throws {
        guard drafts.isActive else { throw FachuanAPIError.cancelled }
        try await api.deleteMcpServer(id: id)
        mcpOverview.externalServers.removeAll { $0.id == id }
    }

    public func loadGlobalApprovalMode() async {
        if drafts.isActive, let result = try? await api.fetchGlobalApprovalMode(), drafts.isActive {
            globalApprovalMode = result.resolvedMode
        }
    }

    public func setGlobalApprovalMode(_ mode: GlobalApprovalMode) async throws {
        guard drafts.isActive else { throw FachuanAPIError.cancelled }
        let saved = try await api.setGlobalApprovalMode(mode)
        globalApprovalMode = saved.resolvedMode
    }

    public func loadUsage(days: Int = 30) async {
        if drafts.isActive, let result = try? await api.fetchUsage(days: days), drafts.isActive {
            usage = result
        }
    }

    // MARK: - Scope folders / global search

    private static func folderCacheKey(scope: SessionScope, subpath: String) -> String {
        "\(scope.origin):\(scope.refId ?? 0):\(subpath)"
    }

    public func loadFolderEntries(scope: SessionScope, subpath: String) async -> FolderEntries? {
        guard isScopeConfirmed, selection.key.matches(scope), scope.kind != .chat else { return nil }
        let owner = draftOwner, request = UUID()
        let key = Self.folderCacheKey(scope: scope, subpath: subpath)
        folderRequests[key] = request
        let result = try? await api.fetchFolderEntries(scope: scope, subpath: subpath)
        guard drafts.matches(owner), folderRequests[key] == request, !Task.isCancelled else { return nil }
        return result
    }

    /// 缓存只在本次登录、当前选择内有效。拒绝晚到的同目录旧响应和不可浏览子项。
    public func loadScopeFolderRows(scope: SessionScope) async -> [FolderFileEntry] {
        guard isScopeConfirmed, selection.key.matches(scope), scope.kind != .chat else { return [] }
        let owner = draftOwner, request = UUID()
        let key = "row:\(scope.origin):\(scope.refId ?? 0)"
        if let cached = folderCache[key] { return cached }
        folderRequests[key] = request
        guard let root = try? await api.fetchFolderEntries(scope: scope, subpath: ""), root.browsable,
              drafts.matches(owner), folderRequests[key] == request, !Task.isCancelled else { return [] }
        var rows = root.files
        for folder in root.folders.prefix(6) {
            let child = try? await api.fetchFolderEntries(scope: scope, subpath: folder.subpath)
            guard drafts.matches(owner), folderRequests[key] == request, !Task.isCancelled else { return [] }
            if let child, child.browsable { rows.append(contentsOf: child.files) }
        }
        folderCache[key] = rows
        return rows
    }

    private func search(_ query: String) async -> GlobalSearchResult? {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        let owner = draftOwner, request = UUID()
        searchRequest = request
        guard !trimmed.isEmpty, drafts.isActive, !Task.isCancelled else { return nil }
        let result = try? await api.globalSearch(query: trimmed, limit: 5)
        guard drafts.matches(owner), searchRequest == request, !Task.isCancelled else { return nil }
        return result
    }

    public func globalSearch(query: String) async -> [SearchResultItem] {
        guard let result = await search(query) else { return [] }
        return result.cases + result.contracts
    }

    public func globalSearchCandidates(query: String) async -> [MentionCandidate] {
        guard let result = await search(query) else { return [] }
        var out: [MentionCandidate] = []
        for item in result.cases {
            out.append(MentionCandidate(
                kind: "case", refId: item.id, label: item.title, sublabel: item.subtitle,
                subpath: ".", ownerKind: "case", ownerId: item.id
            ))
        }
        for item in result.contracts {
            out.append(MentionCandidate(
                kind: "contract", refId: item.id, label: item.title, sublabel: item.subtitle,
                subpath: ".", ownerKind: "contract", ownerId: item.id
            ))
        }
        return out
    }
}

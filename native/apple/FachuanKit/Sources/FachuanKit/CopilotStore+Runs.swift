import Foundation

extension CopilotStore {
    public var runStatus: RunStatus? {
        // 只有并发槽满且当前会话自己没在跑时才阻断；未满时别的会话在跑不阻碍本会话发送。
        if !isStreaming, runs.activeCount >= RunRegistry.maxConcurrent {
            let others = runs.activeOtherSessionIDs(excluding: runtime)
            if let first = others.first {
                return RunStatus(id: RunRegistry.fullSlotStatusID,
                                 title: "同时回答的会话已达上限（\(RunRegistry.maxConcurrent) 个），完成一个后可发送",
                                 files: [], canSync: false, canRetry: false, retryAfter: nil, needsCreationDecision: false,
                                 blocksSend: true, otherSessionID: first, otherSessionIDs: others)
            }
        }
        guard let run = runtime.turn else { return nil }
        let title: String
        switch run.phase {
        case .creating: title = "正在创建会话…"
        case .uploading: title = "正在上传材料"
        case .submitting: title = "正在连接…"
        case .stopping: title = RunStatus.stoppingTitle
        case .reconciling: title = run.missingBodies.isEmpty ? "正在核对状态…" : "结果同步中…"
        case .creationUnknown: title = "请先核对是否已创建会话"
        case .stopUnknown: title = "停止结果未确认，暂不能在本会话再次发送"
        case .retryable:
            if run.restored != nil && !canResumeUpload(run, intent: intent()) { return nil }
            title = run.submitted ? "未收到发送确认" : "上传未完成，已保留原稿"
        case .needsSync: title = run.missingBodies.isEmpty ? "连接已断开，已保留本地内容" : "结果同步中，尚未取到完整回答"
        case .failed: title = run.multi ? "部分或全部回答未完成" : "回答未完成"
        case .degraded: title = "回答已降级"
        case .cancelled:
            guard run.submitted else { return nil }
            title = "已请求停止，可核对会话记录"
        case .completed, .streaming: return nil
        }
        let retry = run.phase == .retryable && (run.matchesRestored(draft) || recoverableSends.contains { $0.id == run.sendID })
        let check = [.needsSync, .stopUnknown, .creationUnknown, .cancelled, .failed].contains(run.phase) ||
                    (run.phase == .retryable && run.submitted)
        return RunStatus(id: run.id, title: title, files: run.submitted ? [] : run.files,
                         canSync: check, canRetry: retry, retryAfter: run.retryAfter,
                         needsCreationDecision: run.phase == .creationUnknown,
                         blocksSend: [.stopping, .stopUnknown, .creationUnknown, .reconciling].contains(run.phase),
                         otherSessionID: nil)
    }

    func checkRunSlot() throws {
        // 正在进行中的同会话轮次（包括 stopping 尚未拿到 abort 回执、仍在占槽的阶段）一律阻断。
        if let run = runtime.turn, runs.isActive(runtime, run) {
            if run.phase == .stopping { throw SendIssue("正在停止上一轮，请稍候。") }
            throw SendIssue("请等待当前回答完成。")
        }
        if runs.activeCount >= RunRegistry.maxConcurrent {
            throw SendIssue("最多同时 \(RunRegistry.maxConcurrent) 个会话并行回答，请先等其中一个完成。")
        }
        if runtime.turn?.phase == .creationUnknown { throw SendIssue("请先核对会话列表，避免重复创建。") }
        if runtime.turn?.phase == .stopUnknown { throw SendIssue("停止结果尚未确认，请先核对状态。") }
        if runtime.turn?.phase == .reconciling { throw SendIssue("正在核对上一轮，请稍候。") }
    }

    /// 上传失败后，原封不动的编辑器可继续同一次操作。一旦编辑过，失效的是全部旧回执，
    /// 不能用相同文件名或重新选中的本地 ID 冒充同一版本。
    func canResumeUpload(_ run: SessionRun, intent: SendIntent) -> Bool {
        run.phase == .retryable && !run.submitted && intent.mode == .message && run.matchesRestored(draft) &&
            run.agents == agentSpecs && run.scope == sendScope
    }

    /// 用户明确重试。只重放同一份已冻结的普通消息，不会从当前编辑器重新拼接已发送的请求。
    @discardableResult
    public func retrySend(_ turnID: UUID, for owner: DraftOwner) -> Task<Void, Never>? {
        guard drafts.matches(owner), let run = runtime.turn, run.id == turnID, run.phase == .retryable,
              let id = run.sendID, !isSubmitting, !isCreatingSession else { return nil }
        do {
            try checkDestination()
            try checkRunSlot()
            guard run.retryAfter.map({ $0 <= Date() }) ?? true else { throw SendIssue("请在限流等待结束后再试。") }
            if canResumeUpload(run, intent: intent()) { return submit(intent()) }
            guard let saved = drafts.pending(id, for: selection.key), saved.intent.mode == .message,
                  saved.idempotencyKey == run.idempotencyKey, saved.draft.key.matches(saved.scope),
                  !run.submitted || run.wire != nil, drafts.resume(saved) else { return nil }
            dismissError()
            return startStream(saved)
        } catch {
            errorMessage = error.localizedDescription
            return nil
        }
    }

    /// 创建 POST 无幂等保证。用户在列表里核对后才能解锁本地稿，并且仍需另点发送。
    public func acknowledgeCreation(_ turnID: UUID, for owner: DraftOwner) {
        guard drafts.matches(owner), let run = runtime.turn, run.id == turnID,
              run.phase == .creationUnknown, !runs.isActive(runtime, run) else { return }
        run.phase = .cancelled
        dismissError()
    }

    func startStream(_ snapshot: SendSnapshot) -> Task<Void, Never> {
        let session = runtime
        let previous = session.turn
        let run = SessionRun(snapshot: snapshot, previous: previous, supportsSteering: supportsSteering(snapshot.agents))
        // P2-6：新会话首发在用户点发送这一刻冻结收件人（专业 Bot）——建会话在后台 Task 里
        // 才发生，期间切新对话/换 Bot 不能让在途这一轮换个人建会话（对齐 `sendSnapshot` 冻结语义）。
        if session.key.sessionID == nil {
            freezeCreationBot(for: run.id, botId: selectedBotId)
        }
        if let previous, previous.sendID == snapshot.id {
            // 可重试的旧占位不含正文或工具，重投不能再多出一份提问。
            session.messages.removeAll { previous.bubbleIDs.contains($0.id) && $0.serverId == nil }
        }
        runs.begin(run, in: session)
        publishActiveRunCount()
        if let userID = run.userID {
            // R2-007：实时 user 气泡显式带创建时刻，轮次大纲 popover 行才能显示 HH:mm。
            var message = Transcript.userBubble(id: userID, content: run.wire ?? OutgoingBuilder.base(snapshot),
                                                createdAt: Date())
            message.localTurn = run.id
            session.messages.append(message)
        }
        if run.multi {
            for spec in run.agents { appendPlaceholder(run, lane: spec.kind, agent: spec) }
        } else { appendPlaceholder(run, lane: "", agent: nil) }
        return launch(run, in: session)
    }

    public func regenerate(fromMessageId: Int, mode: RegenerateMode) {
        guard currentSessionId != nil, !isStreaming, !isSubmitting else { return }
        guard fromMessageId > 0, let target = messages.first(where: {
            $0.serverId == fromMessageId && $0.role == .assistant && !$0.streaming
        }) else {
            errorMessage = "这条回答还没落库，暂时不能重生成"
            return
        }
        do {
            try checkDestination()
            try checkRunSlot()
        } catch { errorMessage = error.localizedDescription; return }
        let agent = target.agentKind.map { AgentSpec(kind: $0, model: target.model) }
        let agents = agent.map { [$0] } ?? []
        let run = SessionRun(source: fromMessageId, mode: mode, scope: sendScope, agents: agents,
                             supportsSteering: supportsSteering(agents))
        dismissError()
        runs.begin(run, in: runtime)
        publishActiveRunCount()
        appendPlaceholder(run, lane: "", agent: agent)
        _ = launch(run, in: runtime)
    }

    private func appendPlaceholder(_ run: SessionRun, lane: String, agent: AgentSpec?) {
        guard let id = run.bubbles[lane] else { return }
        var bubble = CopilotMessage(id: id, role: .assistant, streaming: true, agentKind: agent?.kind, model: agent?.model)
        bubble.localTurn = run.id
        runtime.ensureLiveBuffer(for: id, seedingFrom: bubble)
        runtime.messages.append(bubble)
    }

    private func launch(_ run: SessionRun, in session: SessionRuntime) -> Task<Void, Never> {
        let task = Task { [weak self] in
            guard let self else { return }
            // 一次性取出并移除：无论本轮是否真的走到建会话（被取消/失效），都不在盒里留下 UUID 条目。
            let creationBotId = self.takeFrozenCreationBot(for: run.id)
            guard self.live(session, run) else { return }
            do {
                if session.key.sessionID == nil {
                    let created = try await self.ensureSession(
                        session.key, scope: run.scope, agentKind: run.agents.first?.kind, botId: creationBotId
                    )
                    guard self.live(session, run) else { return }
                    guard let real = self.drafts.bindLocal(session.key, to: created.sessionId, scope: run.scope, sendID: run.sendID) else {
                        throw SendIssue("不能安全绑定新会话。")
                    }
                    self.runs.bind(session, to: real)
                    // MAC-R1-005：新会话首次绑定即知没有任何更早历史；首轮 done 后助手气泡带
                    // serverId 时 `hasOlderHistory` 才不会误真（旧逻辑 noMoreHistory 默认 false）。
                    session.noMoreHistory = true
                    self.setServerHasOlderHistory(false, for: session.key)
                }
                let stream = try await self.openStream(run, in: session)
                for try await frame in stream {
                    guard self.live(session, run) else { return }
                    self.consume(frame, in: session, run: run)
                    if run.closedAll { break }
                }
                guard self.live(session, run) else { return }
                await self.endSubscription(session, run: run)
            } catch {
                guard self.live(session, run) else { return }
                if run.submitted {
                    if session.errorMessage == nil { session.errorMessage = Self.errorMessage(for: error) }
                    run.recordHTTPFailure(error)
                    await self.endSubscription(session, run: run)
                } else {
                    self.failBeforeSubmission(session, run, error: error)
                    if run.phase == .creationUnknown { await self.refreshSessions() }
                }
            }
        }
        run.task = task
        return task
    }

    private func live(_ session: SessionRuntime, _ run: SessionRun) -> Bool {
        drafts.isActive && !Task.isCancelled && !run.stopRequested && runs.isActive(session, run)
    }

    /// 不借用当前选中会话的 scope/agent。每次 await 回来重新验证冻结的目的地。
    private func verify(_ session: SessionRuntime, _ run: SessionRun) throws -> String {
        guard live(session, run), let id = session.key.sessionID,
              let record = sessions.first(where: { $0.sessionId == id }), record.status != "archived",
              let actual = record.businessScope, session.key.matches(actual), session.key.matches(run.scope) else {
            throw SendIssue("会话归属或状态已变化，未发送。")
        }
        return id
    }

    private func openStream(_ run: SessionRun, in session: SessionRuntime) async throws -> AsyncThrowingStream<SSEFrame, Error> {
        let sessionID = try verify(session, run)
        if let source = run.replacement {
            run.submitted = true
            return try await api.regenerate(sessionId: sessionID, fromMessageId: source.id,
                                            mode: source.mode, agent: run.agents.first?.kind)
        }
        guard let id = run.sendID, let key = run.idempotencyKey, let snapshot = drafts.pending(id, for: session.key) else {
            throw SendIssue("发送原稿已失效。")
        }
        if run.wire == nil {
            for (index, file) in snapshot.draft.attachments.enumerated() where run.receipts[file.id] == nil {
                run.phase = .uploading
                run.files[index].state = .uploading
                guard let data = file.data else { throw SendIssue("附件需重新选择。") }
                let receipt = try await api.uploadAttachment(sessionId: sessionID, filename: file.filename,
                                                             mime: file.mime, data: data)
                _ = try verify(session, run)
                _ = try OutgoingBuilder.attachmentBlock(receipt, scope: snapshot.scope)
                run.receipts[file.id] = receipt
                run.files[index].state = .uploaded
            }
            run.wire = try OutgoingBuilder.message(snapshot, receipts: run.receipts)
        }
        guard let wire = run.wire, let userID = run.userID,
              let index = session.messages.firstIndex(where: { $0.id == userID }) else {
            throw SendIssue("本轮提问未就绪。")
        }
        // 保留首次入列时盖的 createdAt（附件上传/wire 重编码不改变提问时刻）；
        // 旧 run 没盖过时间（如升级前恢复的未确认稿）则以提交时刻补齐。
        let createdAt = session.messages[index].createdAt ?? Date()
        var user = Transcript.userBubble(id: userID, content: wire, createdAt: createdAt)
        user.localTurn = run.id
        session.messages[index] = user
        run.phase = .submitting
        run.submitted = true
        // MAC-31：出站按开关端侧假名化（默认关闭为直通），本地 user 气泡仍保留原文。
        let outgoingWire = pseudonymizedOutgoing(wire, sessionID: sessionID)
        return try await api.sendMessage(sessionId: sessionID, message: outgoingWire, agents: run.agents, idempotencyKey: key)
    }

    private func failBeforeSubmission(_ session: SessionRuntime, _ run: SessionRun, error: Error?) {
        for id in run.bubbleIDs { session.liveBuffers.removeValue(forKey: id) }
        session.messages.removeAll { run.bubbleIDs.contains($0.id) }
        if let id = run.sendID, let snapshot = drafts.pending(id, for: session.key),
           let restored = drafts.finish(snapshot, confirmed: false) {
            run.restored = (restored.editorID, restored.revision)
        }
        if run.phase == .creating {
            run.phase = .creationUnknown
            session.errorMessage = "未确认会话是否已创建。已保留草稿，请先核对会话列表。"
        } else if let error {
            var prefix = ""
            if let i = run.files.firstIndex(where: { $0.state == .uploading }) {
                run.files[i].state = .failed
                prefix = "\(run.files[i].filename) 上传失败："
            }
            run.phase = .retryable
            session.errorMessage = prefix + Self.errorMessage(for: error)
        } else { run.phase = .cancelled }
        run.task = nil
        runs.release(session, run)
        publishActiveRunCount()
    }

    func cancelBeforeSubmission(_ session: SessionRuntime, _ run: SessionRun) {
        run.stopRequested = true
        run.task?.cancel()
        failBeforeSubmission(session, run, error: nil)
        if run.phase == .creationUnknown { Task { [weak self] in await self?.refreshSessions() } }
    }
}

extension RunStatus {
    /// 「正在停止…」状态条标题：与 `runStatus` 的 `.stopping` 分支同源。
    public static let stoppingTitle = "正在停止…"
    /// 本轮是否处于 store 的 `.stopping`（已请求 abort、尚未收到回执）。
    /// 底栏据此在 `isStreaming` 已变 false 后仍保持「停止中」态与误触守卫。
    public var isStopping: Bool { blocksSend && title == Self.stoppingTitle }
}

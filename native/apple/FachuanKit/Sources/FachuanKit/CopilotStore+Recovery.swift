import Foundation

extension CopilotStore {
    /// 唯一会请求 abort 的入口。保留单活槽直到这次会话级请求返回，避免误杀下一轮。
    public func stop() {
        let session = runtime
        guard let run = session.turn, run.isStreaming, !run.stopRequested, runs.isActive(session, run) else { return }
        guard run.submitted, let id = session.key.sessionID else {
            cancelBeforeSubmission(session, run)
            return
        }
        run.stopRequested = true
        run.phase = .stopping
        settleBubbles(session, run: run)
        if let send = run.sendID { drafts.hold(send) }
        let subscription = run.task
        run.task = Task { [weak self] in
            defer { subscription?.cancel() }
            guard let self, self.runs.contains(session, run) else { return }
            let acknowledged: Bool
            do {
                let receipt = try await self.api.abort(sessionId: id)
                acknowledged = (receipt.success && receipt.disposition == "aborted") || receipt.disposition == "not_running"
            } catch FachuanAPIError.http(409, _) {
                acknowledged = true // 刚结束也要核对历史，不再发第二次停止。
            } catch { acknowledged = false }
            subscription?.cancel()
            guard self.runs.contains(session, run) else { return }
            await self.reconcile(session, run: run, stopUnknown: !acknowledged)
            self.runs.release(session, run)
            self.publishActiveRunCount()
        }
    }

    /// 只有确切终帧是成功。遍历结束（包括正常 EOF）、首帧前失败、重复键都先核对。
    func endSubscription(_ session: SessionRuntime, run: SessionRun) async {
        settleBubbles(session, run: run)
        runs.release(session, run)
        publishActiveRunCount()
        if run.confirmedAll {
            confirmSnapshot(session, run)
            if run.missingBodies.isEmpty { completeAnswer(session, run) }
        } else {
            if let id = run.sendID { drafts.hold(id) }
            if session.errorMessage == nil {
                session.errorMessage = run.replacement == nil ? "未收到完成确认，原稿已保留。请先核对会话。" : "新回答未确认，已保留原答。"
            }
        }
        if !run.confirmedAll || !run.missingBodies.isEmpty || run.replacement != nil {
            await reconcile(session, run: run)
        } else {
            run.task = nil
            Task { [weak self] in await self?.refreshSessions() }
        }
    }

    private func settleBubbles(_ session: SessionRuntime, run: SessionRun) {
        flushPendingStreamText(in: session, run: run)
        session.commitAllLiveBuffers(removing: true)
        session.queuedSteers = []
        for i in session.messages.indices where session.messages[i].localTurn == run.id {
            switch session.messages[i].role {
            case .assistant:
                let lane = run.multi ? (session.messages[i].agentKind ?? "") : ""
                session.messages[i].streaming = false
                if run.confirmed[lane] == nil {
                    let cancelled = run.stopRequested || session.messages[i].finishReason == "cancelled"
                    session.messages[i].failed = !cancelled
                    session.messages[i].truncated = cancelled || !session.messages[i].content.isEmpty
                    if session.messages[i].serverId == nil { session.messages[i].finishReason = nil }
                }
            case .tool:
                if session.messages[i].streaming {
                    session.messages[i].streaming = false
                    session.messages[i].toolState = run.stopRequested || run.confirmedAll ? .stopped : .error
                    session.messages[i].toolEndedAt = Date()
                }
            case .user: break
            }
        }
        if run.replacement != nil && !run.confirmedAll {
            session.messages.removeAll { $0.localTurn == run.id && $0.role == .assistant && $0.content.isEmpty && $0.serverId == nil }
        }
    }

    private func confirmSnapshot(_ session: SessionRuntime, _ run: SessionRun) {
        if let id = run.sendID, let original = drafts.pending(id, for: session.key) {
            drafts.finish(original, confirmed: true)
        }
        run.wire = nil
        run.receipts.removeAll()
    }

    private func completeAnswer(_ session: SessionRuntime, _ run: SessionRun) {
        guard run.confirmedAll, run.missingBodies.isEmpty else { return }
        if let target = run.replacement?.id, let newID = run.confirmed[""],
           let oldIndex = session.messages.firstIndex(where: { $0.serverId == target && $0.role == .assistant }),
           let newIndex = session.messages.firstIndex(where: { $0.serverId == newID && $0.localTurn == run.id }),
           newIndex != oldIndex, !session.messages[newIndex].content.isEmpty {
            // 不整页重拉替换：保留其它栏、后续轮和原来的阅读锚点。
            var replacement = session.messages[newIndex]
            replacement.id = session.messages[oldIndex].id
            session.messages[oldIndex] = replacement
            session.messages.remove(at: newIndex)
            session.superseded.insert(target)
        }
        run.phase = run.degraded ? .degraded : .completed
        finalizeRunNotice(session, run, outcome: .completed)
    }

    func mergeHistory(_ rows: [AgentHistoryMessage], into session: SessionRuntime) {
        // 仍在订阅的本轮交给 SSE；取回焦点时不能先插入同一回答的第二个气泡。
        let run = session.turn
        if run?.isStreaming == true { return }
        // 先把服务端真实的用户消息主键绑回本地提问气泡，避免刚发完一轮的会话在
        // 刷新历史后仍把提问当成「未落库」，让评审/综合一直卡在缺权威轮次映射。
        session.messages = TranscriptReconciler.adoptUserServerIDs(session.messages, rows: rows)
        session.messages = TranscriptReconciler.merge(session.messages, rows: rows, superseded: session.superseded)
        guard let run, !run.missingBodies.isEmpty else { return }
        for row in rows where run.missingBodies.contains(row.messageId) && row.role == "assistant" {
            guard !row.content.isEmpty, row.metadata?["superseded"] != .bool(true),
                  let message = session.messages.first(where: { $0.serverId == row.messageId && $0.localTurn == run.id }),
                  message.content == row.content, !message.truncated, !message.failed,
                  ["ok", "degraded"].contains(message.finishReason ?? "ok") else { continue }
            run.missingBodies.remove(row.messageId)
        }
        if run.confirmedAll, run.missingBodies.isEmpty {
            confirmSnapshot(session, run)
            completeAnswer(session, run)
        }
    }

    /// 用户主动核对只发读请求；超时或空历史都不自动重提。回放没有帧号，也不推进游标。
    @discardableResult
    public func synchronize(_ turnID: UUID, for owner: DraftOwner) -> Task<Void, Never>? {
        guard drafts.matches(owner), isScopeConfirmed, let run = runtime.turn, run.id == turnID,
              runStatus?.canSync == true else { return nil }
        let session = runtime
        let stopUnknown = run.phase == .stopUnknown
        let creation = run.phase == .creationUnknown
        run.phase = .reconciling
        let task = Task { [weak self] in
            guard let self, self.runs.contains(session, run) else { return }
            if creation {
                await self.refreshSessions()
                if self.runs.contains(session, run) { run.phase = .creationUnknown; run.task = nil }
            } else { await self.reconcile(session, run: run, stopUnknown: stopUnknown) }
        }
        run.task = task
        return task
    }

    private func reconcile(_ session: SessionRuntime, run: SessionRun, stopUnknown: Bool = false) async {
        guard let id = session.key.sessionID else { return }
        run.phase = .reconciling
        let current = { !Task.isCancelled && self.runs.contains(session, run) }
        if run.lastEventID > 0, !run.closedAll, !run.duplicate,
           let events = try? await api.replayEvents(sessionId: id, lastEventId: run.lastEventID) {
            guard current() else { return }
            for event in events where !run.closedAll {
                consume(SSEFrame(id: nil, event: event), in: session, run: run, replay: true)
            }
        }
        guard current() else { return }
        // 只有已知服务器回答编号但正文尚未到齐时短退避，最多补查两次。
        for delay in [0, 250, 750] {
            if delay > 0 {
                guard !run.missingBodies.isEmpty else { break }
                try? await Task.sleep(for: .milliseconds(delay))
                guard current() else { return }
            }
            let request = UUID()
            session.historyRequest = request
            let rows = try? await api.fetchHistory(sessionId: id, limit: 200, beforeId: nil)
            guard current() else { return }
            if let rows, session.historyRequest == request { mergeHistory(rows, into: session) }
            if delay == 0 {
                await refreshPending(in: session)
                guard current() else { return }
                if let stats = try? await api.sessionStats(sessionId: id), current() {
                    session.contextUsage = ContextUsage(used: stats.contextUsedTokens, total: stats.contextTotalTokens)
                }
                guard current() else { return }
            }
        }
        if run.confirmedAll && run.missingBodies.isEmpty {
            confirmSnapshot(session, run)
            completeAnswer(session, run)
            if session.lastErrorCode == nil { session.errorMessage = nil }
        } else if run.stopRequested {
            run.phase = stopUnknown && !run.closedAll ? .stopUnknown : .cancelled
        } else if run.sendID != nil, !run.duplicate, !run.mayHaveRun, !run.receivedFrame || run.rateLimited {
            run.phase = .retryable
        } else {
            run.phase = run.failed.isEmpty ? .needsSync : .failed
            if run.duplicate { session.errorMessage = "该提问已提交。请核对已有结果，不要重复发送。" }
        }
        run.task = nil
        switch run.phase {
        case .cancelled, .stopUnknown:
            finalizeRunNotice(session, run, outcome: .stopped)
        case .retryable, .needsSync, .failed:
            if run.submitted { finalizeRunNotice(session, run, outcome: .failed) }
        default:
            break
        }
        await refreshSessions()
    }

    /// 订阅和恢复期间也只向原会话投递。已处理的 ID 不能被落后的待办或回放复活。
    func refreshPending(in session: SessionRuntime) async {
        guard let id = session.key.sessionID else { return }
        let turn = session.turn
        let valid = { self.drafts.isActive && !Task.isCancelled && session.turn === turn && session.key.sessionID == id }
        let approvals = try? await api.pendingApprovals()
        guard valid() else { return }
        for item in approvals ?? [] where item.sessionId == id && !session.decided.contains(item.approvalId) {
            if !session.approvals.contains(where: { $0.approvalId == item.approvalId }) { session.approvals.append(item) }
        }
        let questions = try? await api.pendingQuestions()
        guard valid() else { return }
        for item in questions ?? [] where item.sessionId == id && !session.answered.contains(item.questionId) {
            if !session.questions.contains(where: { $0.questionId == item.questionId }) { session.questions.append(item) }
        }
        // 这两个端点是当前用户的全量待办（审批 [:100]、提问 [:20]）：只有两次拉取都成功才交给
        // 全局索引 `observePending` 按完整快照收敛（移除已处理/过期的缺席条目）；任一失败就跳过，
        // 避免把失败当空结果误删（留待下一轮 TaskMonitor 轮询纠正）。
        if let approvals, let questions {
            onPendingSnapshot?(approvals, questions)
        }
    }
}

import Foundation

extension TaskMonitor {
    // MARK: Refresh loop

    public func requestRefresh() {
        guard isRunning else { return }
        queuedRefresh = true
        timerTask?.cancel()
        timerTask = nil
        if refreshTask == nil {
            queuedRefresh = false
            triggerPass()
        }
    }

    /// 测试或显式“立即刷新”入口：等待当前在途轮结束后再返回。
    public func refreshNow() async {
        requestRefresh()
        await waitUntilIdle()
    }

    public func waitUntilIdle() async {
        while refreshTask != nil || queuedRefresh {
            try? await Task.sleep(for: .milliseconds(2))
        }
    }

    var isForeground: Bool {
        if presences.isEmpty { return true }
        return presences.values.contains { $0.windowVisible && $0.appActive }
    }

    func triggerPass() {
        guard isRunning, refreshTask == nil else { return }
        timerTask?.cancel()
        timerTask = nil
        let gen = generation
        refreshTask = Task { [weak self] in
            guard let self else { return }
            await self.performPass(gen: gen)
            self.refreshTask = nil
            guard self.isRunning, gen == self.generation else { return }
            if self.queuedRefresh {
                self.queuedRefresh = false
                self.triggerPass()
            } else {
                self.scheduleNext(gen: gen)
            }
        }
    }

    private func scheduleNext(gen: UInt64) {
        timerTask?.cancel()
        timerTask = nil
        guard isRunning, gen == generation, isForeground else { return }
        let delay = nextDelay()
        let clock = self.clock
        timerTask = Task { [weak self] in
            do { try await clock.sleep(for: delay) } catch { return }
            guard !Task.isCancelled else { return }
            self?.triggerPass()
        }
    }

    private func nextDelay() -> Duration {
        let hasActiveWork = tasks.contains { $0.state.isActive }
            || pending.entries.values.contains { $0.isActionable && $0.ownership == .verifiedSession }
            || background.values.contains { $0.running > 0 }
            || selectedStreaming
        let base = Self.seconds(hasActiveWork ? policy.activeInterval : policy.idleInterval)
        let exponent = min(consecutiveFailures, 3)
        let scaled = base * Double(1 << exponent)
        return .seconds(min(Self.seconds(policy.maxBackoff), scaled))
    }

    private static func seconds(_ duration: Duration) -> Double {
        let components = duration.components
        return Double(components.seconds) + Double(components.attoseconds) / 1e18
    }

    private func performPass(gen: UInt64) async {
        guard isRunning, gen == generation else { return }
        var failed = false

        // 1) 会话列表 → 任务状态
        do {
            let rows = try await api.listSessions(limit: policy.sessionsLimit, origin: nil, caseId: nil, contractId: nil)
            guard isRunning, gen == generation, !Task.isCancelled else { return }
            sessionsState = .fresh
            lastSyncFailureKind = nil
            await applySessionRows(rows)
        } catch {
            guard isRunning, gen == generation else { return }
            sessionsState = Self.isUnauthorized(error) ? .unauthorized : .stale
            lastSyncFailureKind = Self.connectivityFailureKind(error)
            failed = true
        }

        // 2) 活跃但不在列表窗口内的已知任务：按 session_id 定向补查
        if await refreshMissingActiveTasks(gen: gen) { failed = true }

        // 3) 待办快照
        if await refreshPendingSnapshots(gen: gen) { failed = true }

        // 4) 只为需要的会话拉 /background
        if await refreshBackground(gen: gen) { failed = true }

        guard isRunning, gen == generation else { return }
        consecutiveFailures = failed ? consecutiveFailures + 1 : 0
        if sessionsState == .fresh { onTasksUpdated?(tasks) }
    }

    private func applySessionRows(_ rows: [AgentSession]) async {
        var listed = Set<String>()
        var newlyVerified: [String] = []
        for row in rows {
            let sid = row.sessionId.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !sid.isEmpty else { continue }
            listed.insert(sid)
            if row.businessScope != nil { newlyVerified.append(sid) }
            guard row.origin == "task" else { continue }
            let parsed = TaskItem.State.parse(row.taskState)
            let taskId = row.taskId?.trimmingCharacters(in: .whitespacesAndNewlines)
            let normalizedTaskID = (taskId?.isEmpty == false) ? taskId : nil
            let baseKey = activeKey(sessionId: sid, taskId: normalizedTaskID)
            // 终态粘滞：同一任务已观察到的终态不被后到的旧列表降回运行中。
            let resolved: TaskItem.State
            if let prior = terminalObserved[baseKey], prior.isTerminal, parsed.isActive || parsed == .unknown {
                resolved = prior
            } else {
                resolved = parsed
                if parsed.isTerminal { terminalObserved[baseKey] = parsed }
            }
            let item = TaskItem(
                sessionId: sid,
                taskId: normalizedTaskID,
                title: row.title,
                state: resolved,
                taskError: row.taskError,
                taskFinishedAt: row.taskFinishedAt,
                updatedAt: row.updatedAt,
                scope: row.businessScope,
                verification: .verifiedTask
            )
            if let normalizedTaskID { knownTaskIDs[sid] = normalizedTaskID }
            upsertTask(item)
            handleTransition(for: item)
        }
        lastListedSessionIDs = listed
        // 统一走 registerSessionIDs：归属刚被列表确认的会话，其已到的未确认待办要当场转为可行动。
        registerSessionIDs(newlyVerified)
    }

    private func refreshMissingActiveTasks(gen: UInt64) async -> Bool {
        let missing = tasks.filter { item in
            item.verification == .verifiedTask && item.state.isActive && !lastListedSessionIDs.contains(item.sessionId)
        }.prefix(policy.maxTaskDetailPerPass)
        var failed = false
        for item in missing {
            do {
                let receipt = try await api.taskStatus(sessionId: item.sessionId)
                guard isRunning, gen == generation else { return failed }
                guard receipt.sessionId == item.sessionId else {
                    failed = true
                    continue
                }
                let receiptTaskId = receipt.taskId.trimmingCharacters(in: .whitespacesAndNewlines)
                guard !receiptTaskId.isEmpty else {
                    failed = true
                    markUnavailable(item.sessionId)
                    continue
                }
                if let old = item.taskId, !old.isEmpty, old != receiptTaskId {
                    // 同一 session 的关键任务编号变了：不把旧状态套到新任务上，等下一轮列表核实。
                    failed = true
                    markUnavailable(item.sessionId)
                    continue
                }
                let state = TaskItem.State.parse(receipt.taskState)
                var updated = item
                updated.taskId = receiptTaskId
                if !receipt.title.isEmpty { updated.title = receipt.title }
                let baseKey = activeKey(sessionId: item.sessionId, taskId: receiptTaskId)
                if let prior = terminalObserved[baseKey], prior.isTerminal, state.isActive || state == .unknown {
                    updated.state = prior
                } else {
                    updated.state = state
                    if state.isTerminal { terminalObserved[baseKey] = state }
                }
                updated.verification = .verifiedTask
                knownTaskIDs[item.sessionId] = receiptTaskId
                upsertTask(updated)
                handleTransition(for: updated)
            } catch {
                guard isRunning, gen == generation else { return failed }
                failed = true
                if Self.isUnauthorized(error) { sessionsState = .unauthorized }
                if case FachuanAPIError.http(404, _) = error { markUnavailable(item.sessionId) }
            }
        }
        return failed
    }

    private func markUnavailable(_ sessionID: String) {
        guard let index = tasks.firstIndex(where: { $0.sessionId == sessionID }) else { return }
        tasks[index].verification = .unavailable
    }

    private func refreshPendingSnapshots(gen: UInt64) async -> Bool {
        var failed = false
        let startedApprovals = pending.beginSnapshot()
        do {
            let approvals = try await api.pendingApprovals()
            guard isRunning, gen == generation, !Task.isCancelled else { return failed }
            let removedApprovals = pending.mergeApprovalsSnapshot(approvals, verifiedSessionIDs: verifiedSessions,
                                           startedAt: startedApprovals,
                                           complete: approvals.count < Self.approvalSnapshotLimit, now: clock.now())
            if removedApprovals > 0 { peerHandledNoticeCount += removedApprovals }
            if pendingState != .unauthorized { pendingState = .fresh }
        } catch {
            guard isRunning, gen == generation else { return failed }
            failed = true
            pendingState = Self.isUnauthorized(error) ? .unauthorized : .stale
            lastSyncFailureKind = Self.connectivityFailureKind(error)
        }
        let startedQuestions = pending.beginSnapshot()
        do {
            let questions = try await api.pendingQuestions()
            guard isRunning, gen == generation, !Task.isCancelled else { return failed }
            // 后端 /questions/pending 固定 limit=20：满 20 条不能当作完整快照删缺席项。
            let removedQuestions = pending.mergeQuestionsSnapshot(questions, verifiedSessionIDs: verifiedSessions,
                                           startedAt: startedQuestions, complete: questions.count < Self.questionSnapshotLimit)
            if removedQuestions > 0 { peerHandledNoticeCount += removedQuestions }
            if pendingState != .unauthorized { pendingState = .fresh }
        } catch {
            guard isRunning, gen == generation else { return failed }
            failed = true
            pendingState = Self.isUnauthorized(error) ? .unauthorized : .stale
            lastSyncFailureKind = Self.connectivityFailureKind(error)
        }
        return failed
    }

    private func refreshBackground(gen: UInt64) async -> Bool {
        var targets: [String] = []
        let botVisible = presences.isEmpty || presences.values.contains { $0.windowVisible && $0.appActive && $0.botVisible }
        if botVisible, let selected = selectedSessionID, !selected.isEmpty,
           verifiedSessions.contains(selected) || lastListedSessionIDs.contains(selected) {
            targets.append(selected)
        }
        for (sid, out) in background where out.running > 0 && !targets.contains(sid) {
            if verifiedSessions.contains(sid) || lastListedSessionIDs.contains(sid) {
                targets.append(sid)
            }
        }
        targets = Array(targets.prefix(policy.maxBackgroundPerPass))
        var failed = false
        for sid in targets {
            do {
                let out = try await api.fetchBackground(sessionId: sid)
                guard isRunning, gen == generation else { return failed }
                guard out.sessionId == sid else { failed = true; continue }
                background[sid] = out
            } catch {
                guard isRunning, gen == generation else { return failed }
                failed = true
                if Self.isUnauthorized(error) { backgroundState = .unauthorized }
                else { backgroundState = .stale }
                continue
            }
        }
        if !failed && (pendingState == .fresh || targets.isEmpty) { backgroundState = .fresh }
        return failed
    }

    func upsertTask(_ item: TaskItem) {
        if let index = tasks.firstIndex(where: { $0.sessionId == item.sessionId }) {
            tasks[index] = item
        } else {
            tasks.append(item)
        }
        tasks.sort { ($0.updatedAt ?? "") > ($1.updatedAt ?? "") }
    }

    func verifiedScope(for sessionID: String) -> SessionScope? {
        tasks.first { $0.sessionId == sessionID }?.scope
    }

    private func activeKey(sessionId: String, taskId: String?) -> String {
        "\(sessionIDKey(sessionId))|\(taskId ?? "")"
    }

    private func sessionIDKey(_ sessionId: String) -> String {
        "\(accountID)|\(sessionId)"
    }

    func handleTransition(for item: TaskItem) {
        let baseKey = activeKey(sessionId: item.sessionId, taskId: item.taskId)
        if item.state.isActive {
            activeObserved.insert(baseKey)
            return
        }
        guard item.state.isTerminal else { return }
        terminalObserved[baseKey] = item.state
        guard activeObserved.remove(baseKey) != nil else { return }
        let notice = TaskNotice(accountID: accountID, sessionId: item.sessionId, taskId: item.taskId,
                                state: item.state, version: item.terminalVersion)
        guard notified.insert(notice.dedupeKey).inserted else { return }
        onNotice?(notice)
    }

    /// `APIClient` 会把 `URLError` 包装成 `FachuanAPIError.network(_, urlErrorCode:)`，
    /// 因此必须先解出保留的错误码再分类；直接抛裸 `URLError` 的调用方仍然兼容。
    /// 设备路径不在 TaskMonitor 手里，按 `.satisfied` 分类：`.notConnectedToInternet`
    /// 等纯离线码仍映射 `.offline`，超时/连接失败映射服务器不可达。
    private static func connectivityFailureKind(_ error: Error) -> TransportFailureKind? {
        if let apiError = error as? FachuanAPIError,
           case .network(_, let urlErrorCode) = apiError,
           let code = urlErrorCode {
            return TransportFailureClassifier.classify(URLError(code), path: .satisfied)
        }
        if let urlError = error as? URLError {
            return TransportFailureClassifier.classify(urlError, path: .satisfied)
        }
        return nil
    }

    private static func isUnauthorized(_ error: Error) -> Bool {
        if let apiError = error as? FachuanAPIError {
            switch apiError {
            case .unauthorized: return true
            case .http(let status, _): return status == 401 || status == 403
            default: return false
            }
        }
        return false
    }

    static func describe(_ error: Error) -> String {
        if let apiError = error as? FachuanAPIError {
            return apiError.errorDescription ?? "请求失败"
        }
        return error.localizedDescription
    }

    static func serverMessage(from body: String) -> String? {
        guard let data = body.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        if let detail = object["detail"] as? String { return detail }
        if let message = object["message"] as? String { return message }
        return nil
    }
}

import Foundation

/// 站内 Web 路由的唯一出口：与 `frontend/src/app/paths.ts` 的 `ROUTES` 对齐。
///
/// 合同（项目）详情在前端只有 `/projects/:id`（`paths.ts` 的 `projectDetail`）；旧路径
/// `/contracts/:id` 没有对应路由，会落 `router.tsx` 的通配重定向回首页。Bot → Web 的
/// 跳转（成果区 `scopeWebPath`、`ui_copilot_open`、微信来件「在 Web 打开」）都走这里。
public enum FachuanRoutes {
    /// 项目（合同）详情页：`frontend/src/app/paths.ts` `projectDetail: '/projects/:id'`。
    public static func contractWebPath(_ id: Int) -> String {
        "/projects/\(id)"
    }

    /// 案件（子项目）详情页：孤案 / 无合同案件仍走 `/cases/:id`。
    public static func caseWebPath(_ id: Int) -> String {
        "/cases/\(id)"
    }

    /// 会话归属范围 → Web 路径；无有效 `refId` 或通用聊天返回 nil。
    public static func scopeWebPath(for scope: SessionScope?) -> String? {
        guard let scope, let refId = scope.refId, refId > 0 else { return nil }
        switch scope.kind {
        case .caseGroup: return caseWebPath(refId)
        case .contract: return contractWebPath(refId)
        case .chat: return nil
        }
    }
}

/// 后端 `error` 帧 `detail` → 界面可读摘要（与 Android `ErrorCopy` 同口径的最小版）。
///
/// 后端限流键是 `retry_after_seconds`（`backend/apps/agent/errors.py` 的 `ERROR_DETAIL_KEYS`），
/// 旧线 / 旧缓存可能用 `retry_after` 或 camelCase `retryAfterSeconds`；三种拼写都认。
/// 只产出界面文案；code 仍是可复制诊断的最后兜底。
public enum FachuanErrorCopy {
    private static let retryAfterKeys = ["retry_after_seconds", "retry_after", "retryAfterSeconds"]

    public static func errorDetailText(detail: [String: JSONValue]?, code: String?) -> String? {
        guard let detail, !detail.isEmpty else { return nil }
        for key in retryAfterKeys {
            guard let value = detail[key],
                  let seconds = value.intValue ?? value.stringValue.flatMap(Int.init),
                  seconds > 0 else { continue }
            return "请等待 \(seconds) 秒后重试"
        }
        if let code, !code.isEmpty { return code }
        return nil
    }
}

extension SessionRun {
    /// 回放只补控制帧。没有可重放的正文序列，不能把 delta、计费或 UI 操作再执行一遍。
    func accept(_ event: AgentStreamEvent, cursor: Int?, replay: Bool) -> Bool {
        if replay && !["approval_request", "question_request", "citations", "error", "done"].contains(event.type) {
            return false
        }
        let agent = event.agent ?? ""
        let lane = multi ? agent : ""
        if multi && agent.isEmpty {
            guard ["meta", "activity", "compaction", "usage", "approval_request", "question_request", "error"].contains(event.type) else {
                return false
            }
        } else {
            guard bubbles[lane] != nil, !closed.contains(lane) else { return false }
            if !multi, !agent.isEmpty, let expected = agents.first?.kind, expected != agent { return false }
        }
        if let cursor, cursor <= lastEventID { return false }
        if let server = event.runId, !server.isEmpty {
            // 回放是会话级窗口，可能含后来另起的一轮。只能用现场帧学习本栏的运行 ID。
            if replay && serverRuns[lane] != server { return false }
            if let expected = serverRuns[lane], server != expected { return false }
            if serverRuns.contains(where: { $0.key != lane && $0.value == server }) { return false }
            if serverRuns[lane] != server { serverRuns[lane] = server }
        } else if replay && event.type == "done" && serverRuns[lane] != nil { return false }
        if let cursor { lastEventID = cursor }
        if multi, !lane.isEmpty, !startedLanes.contains(lane) { startedLanes.insert(lane) }
        if event.type == "activity", event.status == "degraded", !degraded { degraded = true }
        if !receivedFrame { receivedFrame = true }
        if !replay, phase != .streaming { phase = .streaming }
        if !mayHaveRun, !["meta", "activity", "error"].contains(event.type) { mayHaveRun = true }
        return true
    }

    func recordError(code: String?, detail: [String: JSONValue]?) {
        switch code?.lowercased() {
        case "duplicate_message": duplicate = true
        case "rate_limited": rateLimited = true
        default: break
        }
        if let delay = detail?["retry_after_seconds"] ?? detail?["retry_after"] ?? detail?["retryAfterSeconds"],
           let seconds = delay.intValue ?? delay.stringValue.flatMap(Int.init), seconds > 0 {
            retryAfter = Date().addingTimeInterval(TimeInterval(seconds))
        }
    }

    func recordHTTPFailure(_ error: Error) {
        guard case FachuanAPIError.http(let status, let body) = error else { return }
        let fields = try? JSONDecoder().decode([String: JSONValue].self, from: Data(body.utf8))
        let detail = fields?["detail"]?.objectValue ?? fields
        recordError(code: detail?["code"]?.stringValue ?? fields?["code"]?.stringValue, detail: detail)
        if status == 429 { rateLimited = true }
    }
}

extension CopilotStore {
    func consume(_ frame: SSEFrame, in session: SessionRuntime, run: SessionRun, replay: Bool = false) {
        var event = frame.event
        guard let sessionID = session.key.sessionID, event.sessionId == nil || event.sessionId == sessionID else { return }
        // 不让上一轮或其它栏的编号占掉本轮的占位，甚至不能让它推进游标。
        if event.type == "done", let id = event.messageId,
           session.superseded.contains(id) || session.messages.contains(where: { $0.serverId == id }) { return }
        guard run.accept(event, cursor: frame.id, replay: replay) else { return }
        event.sessionId = sessionID
        let lane = run.multi ? event.agent ?? "" : ""
        let bubbleID = run.bubbles[lane]
        if let id = event.approvalId, session.decided.contains(id) { return }
        if let id = event.questionId, session.answered.contains(id) { return }
        let isTextStreamEvent = event.type == "delta" || event.type == "thinking"
        if isTextStreamEvent, let bubbleID, let chunk = event.content, !chunk.isEmpty {
            if session.activityNotice?.hasPrefix("正在排队") == true {
                session.activityNotice = nil
            }
            let restored = dePseudonymizedInbound(chunk, sessionID: sessionID, type: event.type, lane: lane)
            if !restored.isEmpty {
                if !replay {
                    enqueueStreamText(type: event.type, chunk: restored, bubbleID: bubbleID, in: session, run: run)
                } else {
                    event.content = restored
                }
            }
            if !replay { return }
        }
        if event.type == "done" || event.type == "error" {
            flushDePseudonymTail(sessionID: sessionID, lane: lane, bubbleID: bubbleID, in: session, run: run)
        }
        let mutatesTranscript = ["done", "error", "citations", "tool_call", "tool_result", "tool_cancelled"].contains(event.type)
        if mutatesTranscript && (!run.pendingDeltas.isEmpty || !run.pendingThinking.isEmpty) {
            flushPendingStreamText(in: session, run: run)
        }
        if event.type == "compaction" {
            if event.phase == "start" {
                if session === runtime { isCompacting = true }
                session.activityNotice = "正在压缩上下文，请稍候…"
            } else if event.phase == "end" {
                if session === runtime { isCompacting = false }
                session.activityNotice = "已完成上下文压缩"
                Task { [weak self] in
                    try? await Task.sleep(for: .seconds(3))
                    if let self, self.runs.contains(session, run), session.activityNotice == "已完成上下文压缩" {
                        session.activityNotice = nil
                    }
                }
            }
        }
        if event.type == "activity" {
            if let work = event.work {
                session.activeWorkReport = work
            }
            switch event.status {
            case "queued":
                session.activityNotice = event.position.map { "正在排队处理（第 \($0) 位）…" } ?? "正在排队处理…"
            case "degraded":
                let reason = event.reason?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                session.activityNotice = reason.isEmpty ? "部分辅助栏未启用，已降级为主栏继续" : "已降级运行：\(reason)"
            case "thinking":
                if session.activityNotice?.hasPrefix("正在排队") == true {
                    session.activityNotice = nil
                }
            default:
                break
            }
        }
        if event.type == "done" {
            if session === runtime { isCompacting = false }
            if session.activityNotice?.hasPrefix("正在排队") == true || session.activityNotice?.hasPrefix("正在压缩") == true {
                session.activityNotice = nil
            }
            guard let bubbleID else { return }
            session.commitLiveBuffer(for: bubbleID, removing: true)
            if let id = event.messageId, id <= 0 { event.messageId = nil }
            // 服务端比较位不足时先发 degraded 活动，再以仅含主栏的 agents 收尾；
            // 只有两项证据齐全、其它栏确未启动时，才能撤掉其空占位。
            if run.multi, run.degraded, run.agents.first?.kind == lane, event.agents == [lane], run.startedLanes == [lane] {
                run.skippedLanes = Set(run.bubbles.keys).subtracting([lane])
                run.closed.formUnion(run.skippedLanes)
                let unused = Set(run.skippedLanes.compactMap { run.bubbles[$0] })
                for id in unused { session.liveBuffers.removeValue(forKey: id) }
                session.messages.removeAll { unused.contains($0.id) }
            }
            run.closed.insert(lane)
            let reason = event.finishReason ?? "ok"
            if let id = event.messageId, ["ok", "degraded"].contains(reason), !run.failed.contains(lane) {
                // 重生成在首字前断线会收起空占位。补到所属轮的 done 时仍以原占位接受正文。
                if replay, run.replacement != nil, !session.messages.contains(where: { $0.id == bubbleID }) {
                    var placeholder = CopilotMessage(id: bubbleID, role: .assistant, agentKind: run.agents.first?.kind)
                    placeholder.localTurn = run.id
                    session.messages.append(placeholder)
                }
                run.confirmed[lane] = id
                if reason == "degraded" { run.degraded = true }
                if replay || session.messages.first(where: { $0.id == bubbleID })?.content.isEmpty != false {
                    run.missingBodies.insert(id)
                }
            } else {
                run.failed.insert(lane)
            }
            if let used = event.contextUsedTokens {
                session.contextUsage = ContextUsage(used: used, total: event.contextTotalTokens ?? session.contextUsage.total)
            }
        } else if mutatesTranscript {
            session.commitAllLiveBuffers(removing: false)
        }
        if event.type == "error" {
            if bubbleID != nil { run.failed.insert(lane) }
            else { run.failed.formUnion(run.bubbles.keys.filter { !run.closed.contains($0) }) }
            run.recordError(code: event.code, detail: event.detail)
            session.errorMessage = run.duplicate ? "该提问已提交，正在核对已有结果。" : event.message ?? "请求失败"
            session.lastErrorCode = event.code
            session.lastErrorScope = event.scope
            session.lastErrorDetail = event.detail
        }
        StreamAccumulator.apply(event, turnID: run.id, bubbleID: bubbleID, to: &session.messages,
                                approvals: &session.approvals, questions: &session.questions)
        if let usage = StreamAccumulator.usageFrom(event) {
            run.outputTokens += usage.output
            run.inputTokens += usage.input
            run.cacheReadTokens += usage.cacheRead
            run.cacheWriteTokens += usage.cacheWrite
            // 分栏账与整轮账同源（Web `turnStatsByLane[kind]` 对标）：event.agent 标明产这帧的后端，
            // 多答时互斥；单栏统一记到空串栏（与 `run.bubbles` 的键口径一致，单栏不渲染栏头徽标）。
            let usageLane = run.multi ? (event.agent ?? "") : ""
            TurnStatsLedger.shared.recordUsage(
                turnID: run.id,
                lane: usageLane,
                output: usage.output,
                input: usage.input,
                cacheRead: usage.cacheRead,
                cacheWrite: usage.cacheWrite
            )
        }
        // 多答：每栏自己的 done 落该栏的 doneAt（先跑完的栏先落，用于栏头用量徽标展示该栏速度）。
        if event.type == "done" {
            TurnStatsLedger.shared.recordDone(turnID: run.id, lane: run.multi ? lane : "")
        }
        // 最后一栏 done 收口即本轮生成结束（多栏时等全部栏关闭）。
        if event.type == "done", run.closedAll {
            TurnStatsLedger.shared.recordDone(turnID: run.id)
        }
        if !replay { handleUIFrame(event, session: session, run: run) }
        if !replay, event.type == "approval_request", let approval = session.approvals.last(where: { $0.approvalId == event.approvalId }) {
            onPendingEvent?(PendingEvent(sessionId: sessionID, approval: approval))
        }
        if !replay, event.type == "question_request", let question = session.questions.last(where: { $0.questionId == event.questionId }) {
            onPendingEvent?(PendingEvent(sessionId: sessionID, question: question))
        }
    }

    /// 从 `ui_action` 参数里取站内目标路径：`ui_navigate` 的 `path`，或
    /// `ui_copilot_open` 的完整业务上下文（`origin` + `refId` + `title`）。
    /// 只接受单斜杠开头的相对路径；其他值一律丢弃，横幅回退到当前业务页面。
    nonisolated static func uiActionTargetPath(action: String, arguments: JSONValue?) -> String? {
        let fields = arguments?.objectValue ?? [:]
        switch action {
        case "ui_navigate":
            guard let raw = fields["path"]?.stringValue else { return nil }
            let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            return trustedRelativePath(trimmed)
        case "ui_copilot_open":
            guard let origin = fields["origin"]?.stringValue,
                  let refId = fields["refId"]?.intValue ?? fields["ref_id"]?.intValue,
                  let title = fields["title"]?.stringValue,
                  refId > 0, !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                return nil
            }
            switch origin {
            case "case": return FachuanRoutes.caseWebPath(refId)
            case "contract": return FachuanRoutes.contractWebPath(refId)
            default: return nil
            }
        default:
            return nil
        }
    }

    nonisolated static func trustedRelativePath(_ raw: String) -> String? {
        guard raw.hasPrefix("/"), !raw.hasPrefix("//"), !raw.contains("\\"),
              !raw.unicodeScalars.contains(where: { $0.value < 0x20 || $0.value == 0x7F }) else { return nil }
        return raw
    }

    private func handleUIFrame(_ event: AgentStreamEvent, session: SessionRuntime, run: SessionRun) {
        switch event.type {
        case "ui_action":
            guard let id = event.callId, !id.isEmpty, run.handled.insert("action:\(id)").inserted else { return }
            let action = event.action ?? ""
            let arguments = event.arguments?.objectValue ?? [:]
            let supported = action == "ui_copilot_open" && session === runtime
            let targetPath = Self.uiActionTargetPath(action: action, arguments: event.arguments)
            session.uiActionBanner = (action, "running")
            session.uiActionPath = targetPath
            Task { [weak self] in
                guard let self, self.runs.contains(session, run), !run.stopRequested else { return }
                let outcome: String
                let code: String
                let detail: String
                let location: String
                if !supported, let bridge = self.webBridgeRelay, bridge.isWebMounted(),
                   let ack = await bridge.dispatchUiAction(callId: id, action: action, payload: arguments) {
                    outcome = ack.outcome
                    code = ack.code
                    detail = ack.detail
                    location = ack.observedLocation
                } else {
                    let opened = supported && self.runtime === session
                    outcome = opened ? "ok" : "aborted"
                    code = opened ? "" : "unsupported"
                    detail = opened ? "" : "原生端暂不直接执行该页面动作，可切到 Web 标签或并排模式打开"
                    location = "native"
                }
                guard self.runs.contains(session, run), !run.stopRequested else { return }
                try? await self.api.submitUiActionResult(
                    callId: id, outcome: outcome, code: code,
                    detail: detail, observedLocation: location
                )
                guard self.runs.contains(session, run) else { return }
                let isOK = outcome == "ok"
                session.uiActionBanner = (action, isOK ? "ok" : "error")
                let delay: Int = isOK ? 1200 : 8000
                try? await Task.sleep(for: .milliseconds(delay))
                if self.runs.contains(session, run), session.uiActionBanner?.action == action {
                    session.uiActionBanner = nil
                    session.uiActionPath = nil
                }
            }
        case "device_tool_call":
            // MAC-15：白名单解析（未知工具 fail-closed 丢弃）→ 入确认队列 → 授权执行并回执后端。
            guard let sessionID = session.key.sessionID,
                  enqueueDeviceToolCall(event, sessionID: sessionID, run: run),
                  let request = LocalDeviceToolRequest(event: event) else { return }
            session.uiActionBanner = ("本地工具待确认：\(request.tool.displayName)", "pending")
        case "ui_snapshot_request":
            guard let id = event.requestId, !id.isEmpty, run.handled.insert("snapshot:\(id)").inserted else { return }
            let requestedPage = event.page
            Task { [weak self] in
                guard let self, self.runs.contains(session, run), !run.stopRequested else { return }
                if let bridge = self.webBridgeRelay, bridge.isWebMounted(),
                   let snap = await bridge.requestUiSnapshot(requestId: id, page: requestedPage) {
                    guard self.runs.contains(session, run), !run.stopRequested else { return }
                    try? await self.api.submitUiSnapshot(
                        requestId: id, state: snap.state, route: snap.route, note: snap.note,
                        availableActions: snap.availableActions, blockedActions: snap.blockedActions,
                        privateState: snap.privateState
                    )
                } else {
                    try? await self.api.submitUiSnapshot(
                        requestId: id, state: [:], route: "native", note: "原生端无已挂载 Web 页面状态",
                        availableActions: [], blockedActions: [], privateState: [:]
                    )
                }
            }
        default: break
        }
    }

    // MARK: - B4 流式微批合并（首帧立刷，后续按 StreamPacing 节奏合并，控制帧/终帧前同步冲刷）
    // 默认 33ms；键入 1.2s 窗内或主线程忙时让路到 250ms（StreamPacingPolicy），不丢字。

    private func enqueueStreamText(type: String, chunk: String, bubbleID: String, in session: SessionRuntime, run: SessionRun) {
        if type == "delta" {
            run.pendingDeltas[bubbleID, default: ""] += chunk
        } else {
            run.pendingThinking[bubbleID, default: ""] += chunk
        }
        let now = ContinuousClock.now
        let interval = StreamPacing.interval(now: now)
        if let last = run.lastTextFlush, now - last < interval {
            guard run.deltaFlushTask == nil else { return }
            run.deltaFlushTask = Task { [weak self] in
                // 分段睡（每拍 ≤ 正常档 33ms）：让路结束或键入窗口过期后下一拍立即补齐，
                // 让路期间则保持 250ms 合并节流，PendingDeltas/Thinking 全量累积不丢字。
                while true {
                    guard let self, !Task.isCancelled, self.runs.contains(session, run) else { return }
                    let wake = ContinuousClock.now
                    let current = StreamPacing.interval(now: wake)
                    let sinceLast = run.lastTextFlush.map { wake - $0 } ?? current
                    let remaining = current - sinceLast
                    if remaining <= .zero {
                        self.flushPendingStreamText(in: session, run: run)
                        return
                    }
                    try? await Task.sleep(for: min(remaining, StreamPacingPolicy.normalInterval))
                }
            }
            return
        }
        flushPendingStreamText(in: session, run: run)
    }

    func flushPendingStreamText(in session: SessionRuntime, run: SessionRun) {
        run.deltaFlushTask?.cancel()
        run.deltaFlushTask = nil
        guard !run.pendingDeltas.isEmpty || !run.pendingThinking.isEmpty else { return }
        let thinking = run.pendingThinking
        let deltas = run.pendingDeltas
        run.pendingThinking.removeAll(keepingCapacity: true)
        run.pendingDeltas.removeAll(keepingCapacity: true)
        run.lastTextFlush = ContinuousClock.now
        if !deltas.isEmpty {
            TurnStatsLedger.shared.recordDelta(turnID: run.id, chunks: Array(deltas.values))
            // 分栏账：按 `run.bubbles`（lane → bubbleID）反查每个正文增量属于哪一栏。
            // 整轮采样窗口仍只由上面的 `recordDelta` 写一次（与引入分栏前频次一致）。
            for (lane, bubbleID) in run.bubbles {
                if let chunk = deltas[bubbleID], !chunk.isEmpty {
                    TurnStatsLedger.shared.recordLaneDelta(turnID: run.id, lane: lane, chunks: [chunk])
                }
            }
        }
        let publishToUI = !(session === runtime && isScrollInteracting)
        let bubbleIDs = Set(thinking.keys).union(deltas.keys)
        for bubbleID in bubbleIDs {
            let existing = session.messages.last(where: { $0.role == .assistant && $0.id == bubbleID })
            guard existing != nil || session.liveBuffers[bubbleID] != nil else { continue }
            let buffer = session.ensureLiveBuffer(for: bubbleID, seedingFrom: existing)
            buffer.append(
                thinking: thinking[bubbleID],
                delta: deltas[bubbleID],
                publishToUI: publishToUI
            )
        }
    }
}

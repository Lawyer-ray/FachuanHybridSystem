import Foundation

@MainActor
extension MacUIStubBackend {
    /// 顶层分流：`/api/v1/**` 走 App API，其余走本地假 Web 页与桥接探针。
    func route(_ request: MacUIStubRequest, connection: MacUIStubConnectionBox) {
        if request.path == "/api/v1" || request.path.hasPrefix("/api/v1/") {
            routeAPI(request, connection: connection)
        } else {
            routeWeb(request, connection: connection)
        }
    }

    // MARK: - 本地假 Web 页 / 探针

    private func routeWeb(_ request: MacUIStubRequest, connection: MacUIStubConnectionBox) {
        if request.method == "GET" && (request.path == "/" || request.path.isEmpty) {
            send(connection, status: 200, contentType: "text/html; charset=utf-8", body: Data(MacUIStubFixtures.webPage.utf8))
            return
        }
        if request.method == "POST" && request.path == "/__stub/web-token" {
            let body = Self.jsonObject(request.body)
            webTokenReports.append(MacUIStubWebTokenReport(
                phase: body["phase"] as? String ?? "",
                access: body["access"] as? String ?? "",
                refresh: body["refresh"] as? String ?? "",
                apiBaseURL: body["api_base_url"] as? String ?? ""
            ))
            respondJSON(connection, ["ok": true])
            return
        }
        if request.method == "POST" && request.path == "/__stub/refresh-result" {
            let body = Self.jsonObject(request.body)
            let rows = body["results"] as? [Any] ?? []
            var statuses: [Int] = []
            var bodies: [String] = []
            for row in rows {
                guard let dict = row as? [String: Any] else { continue }
                let status = (dict["status"] as? NSNumber)?.intValue ?? (dict["status"] as? Int) ?? 0
                statuses.append(status)
                bodies.append(dict["body"] as? String ?? "")
            }
            refreshReports.append(MacUIStubRefreshReport(statuses: statuses, bodies: bodies))
            respondJSON(connection, ["ok": true])
            return
        }
        if request.method == "GET" && request.path == "/favicon.ico" {
            sendNoContent(connection)
            return
        }
        respondJSON(connection, ["detail": "stub-unhandled-web: \(request.method) \(request.path)"], status: 404)
    }

    // MARK: - App API 路由

    private func routeAPI(_ request: MacUIStubRequest, connection: MacUIStubConnectionBox) {
        let relative = String(request.path.dropFirst("/api/v1".count))
        let api = relative.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        let parts = api.split(separator: "/").map(String.init)
        let method = request.method

        // 认证 / 身份
        if method == "POST" && api == "token/pair" {
            let body = Self.jsonObject(request.body)
            let username = body["username"] as? String ?? MacUIStubTokens.username
            lastLoginUsername = username
            respondJSON(connection, [
                "access": MacUIStubTokens.access,
                "refresh": MacUIStubTokens.refresh,
                "username": username,
            ])
            return
        }
        if method == "GET" && api == "organization/me" {
            respondJSON(connection, MacUIStubFixtures.userJSON())
            return
        }
        if method == "POST" && api == "token/refresh" {
            tokenRefreshCount += 1
            let box = connection
            // 延迟 120ms：让并发到达的两次原生刷新请求在 AuthManager 单飞窗口内合并。
            Task { @MainActor [weak self] in
                try? await Task.sleep(for: .milliseconds(120))
                self?.respondJSON(box, [
                    "access": MacUIStubTokens.refreshedAccess,
                    "refresh": MacUIStubTokens.refreshedRefresh,
                ])
            }
            return
        }

        // 启动装载
        if method == "GET" && api == "agent/backends" {
            respondJSON(connection, MacUIStubFixtures.backendOptionsJSON())
            return
        }
        if method == "GET" && api == "agent/bots" {
            respondJSON(connection, [[String: Any]]())
            return
        }
        if method == "GET" && api == "agent/skills" {
            respondJSON(connection, ["skills": [Any]()])
            return
        }
        if method == "GET" && api == "agent/usage" {
            respondJSON(connection, MacUIStubFixtures.usageSummaryJSON())
            return
        }
        if method == "GET" && api == "wechat-intake/records" {
            respondJSON(connection, ["total": 0, "items": [Any]()])
            return
        }
        if method == "GET" && api == "contracts/contracts" {
            respondJSON(connection, ["items": [Any]()])
            return
        }
        if method == "GET" && api == "cases/cases" {
            respondJSON(connection, [Any]())
            return
        }
        if method == "GET" && api == "search" {
            respondJSON(connection, [
                "clients": [Any](), "cases": [Any](), "contracts": [Any](),
                "inbox": [Any](), "court_sms": [Any](), "contacts": [Any](),
            ])
            return
        }
        if method == "GET" && api == "agent/review/options" {
            respondJSON(connection, [
                "rubric_ids": ["rubric-stub"],
                "judge_models": ["stub-model"],
                "max_lanes": 3,
            ])
            return
        }
        if method == "GET" && api == "agent/approvals/pending" {
            respondJSON(connection, [Any]())
            return
        }
        if method == "GET" && api == "agent/questions/pending" {
            respondJSON(connection, [Any]())
            return
        }

        // 会话列表 / 新建
        if method == "GET" && api == "agent/sessions" {
            let origin = request.query["origin"] ?? ""
            let rows = origin.isEmpty ? sessions : sessions.filter { $0.origin == origin }
            respondJSON(connection, rows.map(MacUIStubFixtures.sessionJSON))
            return
        }
        if method == "POST" && api == "agent/sessions" {
            let body = Self.jsonObject(request.body)
            createdSessionCount += 1
            let id = "s-stub-new-\(createdSessionCount)"
            let rawTitle = body["title"] as? String ?? ""
            let session = MacUIStubSession(
                sessionId: id,
                title: rawTitle.isEmpty ? "新会话" : rawTitle,
                origin: body["origin"] as? String ?? "chat",
                status: "active",
                llmModel: "stub-model",
                agentKind: body["agent_kind"] as? String ?? "pi",
                createdAt: "2026-12-21T09:00:00Z",
                updatedAt: "2026-12-21T10:00:00Z"
            )
            sessions.append(session)
            histories[id] = []
            nextMessageID[id] = 3000 + createdSessionCount * 10
            respondJSON(connection, MacUIStubFixtures.sessionJSON(session))
            return
        }

        // 后台任务（TaskMonitor / 任务中心）
        if method == "POST" && api == "agent/tasks" {
            respondJSON(connection, [
                "session_id": "s-task-stub-1",
                "task_id": "task-stub-1",
                "task_state": "queued",
                "title": "示例后台任务",
            ])
            return
        }
        if parts.count == 3 && parts[0] == "agent" && parts[1] == "tasks" {
            let sid = parts[2]
            if method == "GET" {
                respondJSON(connection, [
                    "session_id": sid,
                    "task_id": "task-stub-1",
                    "task_state": "succeeded",
                    "title": "示例后台任务",
                ])
                return
            }
            if method == "DELETE" {
                respondJSON(connection, ["success": true, "task_state": "cancelled", "message": ""])
                return
            }
        }

        // 审批 / 提问回执
        if parts.count == 4 && parts[0] == "agent" && parts[1] == "approval" && parts[3] == "decide" && method == "POST" {
            let body = Self.jsonObject(request.body)
            respondJSON(connection, [
                "success": true,
                "approved": body["approved"] as? Bool ?? false,
            ])
            return
        }
        if parts.count == 4 && parts[0] == "agent" && parts[1] == "question" && parts[3] == "answer" && method == "POST" {
            respondJSON(connection, ["success": true, "accepted": true])
            return
        }

        // 消息评分
        if parts.count == 4 && parts[0] == "agent" && parts[1] == "messages" && parts[3] == "rating" && method == "POST" {
            let messageId = Int(parts[2]) ?? 0
            let body = Self.jsonObject(request.body)
            respondJSON(connection, ["message_id": messageId, "rating": body["rating"] as? String ?? "none"])
            return
        }

        // 会话级端点
        if parts.count >= 3 && parts[0] == "agent" && parts[1] == "sessions" {
            routeSession(
                sessionId: parts[2],
                tail: Array(parts.dropFirst(3)),
                request: request,
                connection: connection
            )
            return
        }

        respondJSON(connection, ["detail": "stub-unhandled: \(method) \(api)"], status: 404)
    }

    private func routeSession(
        sessionId: String,
        tail: [String],
        request: MacUIStubRequest,
        connection: MacUIStubConnectionBox
    ) {
        let method = request.method

        if tail.isEmpty && method == "PATCH" {
            let body = Self.jsonObject(request.body)
            guard let index = sessions.firstIndex(where: { $0.sessionId == sessionId }) else {
                respondJSON(connection, ["detail": "session not found"], status: 404)
                return
            }
            if let title = body["title"] as? String { sessions[index].title = title }
            respondJSON(connection, MacUIStubFixtures.sessionJSON(sessions[index]))
            return
        }
        if tail.isEmpty && method == "DELETE" {
            sessions.removeAll { $0.sessionId == sessionId }
            histories[sessionId] = nil
            respondJSON(connection, ["deleted": 1])
            return
        }
        if tail == ["messages"] && method == "GET" {
            respondJSON(connection, histories[sessionId] ?? [[String: Any]]())
            return
        }
        if tail == ["messages"] && method == "POST" {
            handleSendMessage(sessionId: sessionId, request: request, connection: connection)
            return
        }
        if tail == ["abort"] && method == "POST" {
            respondJSON(connection, ["success": true, "disposition": "aborted"])
            return
        }
        if tail == ["compact"] && method == "POST" {
            respondJSON(connection, [
                "compacted": true,
                "context_used_tokens": 64,
                "context_total_tokens": 8000,
            ])
            return
        }
        if (tail == ["steer"] || tail == ["follow-up"]) && method == "POST" {
            respondJSON(connection, ["success": true, "disposition": "queued"])
            return
        }
        if tail == ["queue"] && method == "DELETE" {
            respondJSON(connection, ["success": true, "messages": [String]()])
            return
        }
        if tail == ["attachments"] && method == "POST" {
            respondJSON(connection, [
                "attachment_id": "att-stub-1",
                "filename": "示例材料.txt",
                "size": 12,
                "mime": "text/plain",
            ])
            return
        }
        if tail == ["folder-refs"] && method == "POST" {
            respondJSON(connection, [
                "attachment_id": "ref-stub-1",
                "filename": "示例材料.txt",
                "size": 12,
                "mime": "text/plain",
                "ref_owner_kind": "case",
                "ref_contract_id": 0,
                "ref_subpath": "示例材料.txt",
            ])
            return
        }
        if tail == ["stats"] && method == "GET" {
            respondJSON(connection, MacUIStubFixtures.statsJSON())
            return
        }
        if tail == ["background"] && method == "GET" {
            respondJSON(connection, ["session_id": sessionId, "items": [Any](), "running": 0])
            return
        }
        if tail == ["events", "replay"] && method == "GET" {
            respondJSON(connection, [Any]())
            return
        }
        if tail.count == 3 && tail[0] == "tools" && tail[2] == "cancel" && method == "POST" {
            respondJSON(connection, ["ok": true, "reason": "", "tool_call_id": tail[1]])
            return
        }
        if tail == ["attachments", "upload"] && method == "POST" {
            respondJSON(connection, [
                "attachment_id": "att-stub-1",
                "filename": "示例材料.txt",
                "size": 12,
                "mime": "text/plain",
            ])
            return
        }
        respondJSON(connection, ["detail": "stub-unhandled-session: \(method) \(tail.joined(separator: "/"))"], status: 404)
    }

    private func handleSendMessage(
        sessionId: String,
        request: MacUIStubRequest,
        connection: MacUIStubConnectionBox
    ) {
        let body = Self.jsonObject(request.body)
        let message = body["message"] as? String ?? ""
        let key = body["idempotency_key"] as? String ?? ""
        sentMessages.append(MacUIStubSentMessage(sessionId: sessionId, message: message, idempotencyKey: key))

        var agent = "pi"
        if let agents = body["agents"] as? [Any],
           let first = agents.first as? [String: Any],
           let kind = first["kind"] as? String, !kind.isEmpty {
            agent = kind
        }

        let baseID = nextMessageID[sessionId] ?? 1001
        let userID = baseID
        let assistantID = baseID + 1
        nextMessageID[sessionId] = assistantID + 1
        var rows = histories[sessionId] ?? []
        rows.append(MacUIStubFixtures.historyUserJSON(messageId: userID, content: message))
        rows.append(MacUIStubFixtures.historyAssistantJSON(
            messageId: assistantID,
            content: MacUIStubFixtures.streamReplyText,
            agentKind: agent
        ))
        histories[sessionId] = rows
        if let index = sessions.firstIndex(where: { $0.sessionId == sessionId }) {
            sessions[index].updatedAt = "2026-12-21T12:00:00Z"
        }
        sendSSE(
            connection,
            frames: MacUIStubFixtures.sseFrames(sessionId: sessionId, agent: agent, messageId: assistantID)
        )
    }
}

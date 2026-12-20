import XCTest
@testable import FachuanKit

final class NetLiveCopilotAPITests: XCTestCase {
    override func tearDown() {
        NetMockURLProtocol.reset()
        super.tearDown()
    }

    private func makeAPI(store: NetMockTokenStore = NetMockTokenStore(access: "token-1")) -> LiveCopilotAPI {
        LiveCopilotAPI(
            baseURL: URL(string: "https://example.test/api/v1")!,
            tokenStore: store,
            session: NetMockURLProtocol.makeSession()
        )
    }

    private func jsonBody(_ request: NetRecordedRequest) throws -> [String: Any] {
        let body = try XCTUnwrap(request.body)
        return try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
    }

    private func queryItems(of request: NetRecordedRequest) -> [String: String] {
        guard let url = request.url,
              let components = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return [:] }
        var result: [String: String] = [:]
        for item in components.queryItems ?? [] {
            result[item.name] = item.value ?? ""
        }
        return result
    }

    func testCreateSessionSendsSnakeCaseAgentKind() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"""
            {"session_id":"s-1","title":"新会话","status":"idle","llm_model":"kimi-2.6","agent_kind":"dsh","created_at":"2026-01-01T00:00:00Z","updated_at":"2026-01-01T00:00:00Z"}
            """#)
        }

        let api = makeAPI()
        let session = try await api.createSession(title: "新会话", agentKind: "dsh")
        XCTAssertEqual(session.sessionId, "s-1")
        XCTAssertEqual(session.agentKind, "dsh")
        XCTAssertEqual(session.llmModel, "kimi-2.6")

        let request = try XCTUnwrap(recorder.requests.first)
        XCTAssertEqual(request.method, "POST")
        XCTAssertEqual(request.url?.path, "/api/v1/agent/sessions")
        XCTAssertEqual(request.headers["Authorization"], "Bearer token-1")
        let body = try jsonBody(request)
        XCTAssertEqual(body["title"] as? String, "新会话")
        XCTAssertEqual(body["agent_kind"] as? String, "dsh")
        XCTAssertNil(body["agentKind"])

        _ = try await api.createSession(title: "无后端", agentKind: nil)
        let second = try jsonBody(try XCTUnwrap(recorder.requests.last))
        XCTAssertNil(second["agent_kind"])
        XCTAssertEqual(second["title"] as? String, "无后端")
    }

    func testPendingApprovalsMapsSnakeCaseDTO() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"""
            [{"approval_id":"ap-1","session_id":"s-1","tool_name":"write_file","tool_args":{"path":"合同.docx","count":3,"flags":{"dry_run":true}},"risk_level":"high","created_at":"2026-01-01T00:00:00Z","waiter_dead":false}]
            """#)
        }

        let approvals = try await makeAPI().pendingApprovals()
        XCTAssertEqual(approvals.count, 1)
        let approval = approvals[0]
        XCTAssertEqual(approval.approvalId, "ap-1")
        XCTAssertEqual(approval.sessionId, "s-1")
        XCTAssertEqual(approval.toolName, "write_file")
        XCTAssertEqual(approval.riskLevel, "high")
        XCTAssertEqual(approval.toolArgs["path"]?.stringValue, "合同.docx")
        XCTAssertEqual(approval.toolArgs["count"]?.intValue, 3)
        XCTAssertEqual(approval.toolArgs["flags"]?.objectValue?["dry_run"], .bool(true))

        let request = try XCTUnwrap(recorder.requests.first)
        XCTAssertEqual(request.method, "GET")
        XCTAssertEqual(request.url?.path, "/api/v1/agent/approvals/pending")
    }

    func testPendingQuestionsDecodesQuestionSpec() async throws {
        NetMockURLProtocol.install { _ in
            .json(#"""
            [{"question_id":"q-1","session_id":"s-1","questions":[{"id":"q1","question":"选哪个","context":"背景","options":[{"label":"A","description":"方案甲"},{"label":"B","description":""}],"allow_freeform":true,"allow_multiple":false,"allow_comment":true}],"created_at":"2026-01-01T00:00:00Z"}]
            """#)
        }

        let pending = try await makeAPI().pendingQuestions()
        XCTAssertEqual(pending.count, 1)
        XCTAssertEqual(pending[0].questionId, "q-1")
        XCTAssertEqual(pending[0].sessionId, "s-1")
        XCTAssertEqual(pending[0].questions.count, 1)
        let spec = pending[0].questions[0]
        XCTAssertEqual(spec.id, "q1")
        XCTAssertEqual(spec.question, "选哪个")
        XCTAssertEqual(spec.options?.map(\.label), ["A", "B"])
        XCTAssertEqual(spec.allowFreeform, true)
        XCTAssertEqual(spec.allowMultiple, false)
        XCTAssertEqual(spec.allowComment, true)
    }

    func testSendMessageSendsSnakeCaseBodyAndStreamsSSE() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .sse([Data("data: {\"type\":\"done\",\"session_id\":\"s-1\",\"message_id\":9,\"finish_reason\":\"ok\"}\n\n".utf8)])
        }

        let stream = try await makeAPI().sendMessage(
            sessionId: "s-1",
            message: "你好",
            agents: [AgentSpec(kind: "pi", model: "kimi-2.6")],
            idempotencyKey: "idem-1"
        )
        var frames: [SSEFrame] = []
        for try await frame in stream { frames.append(frame) }
        XCTAssertEqual(frames.count, 1)
        XCTAssertEqual(frames[0].event.type, "done")
        XCTAssertEqual(frames[0].event.messageId, 9)

        let request = try XCTUnwrap(recorder.requests.first)
        XCTAssertEqual(request.method, "POST")
        XCTAssertEqual(request.url?.path, "/api/v1/agent/sessions/s-1/messages")
        XCTAssertEqual(request.headers["Accept"], "text/event-stream")
        XCTAssertEqual(request.headers["Authorization"], "Bearer token-1")
        let body = try jsonBody(request)
        XCTAssertEqual(body["message"] as? String, "你好")
        XCTAssertEqual(body["idempotency_key"] as? String, "idem-1")
        XCTAssertNil(body["idempotencyKey"])
        let agents = try XCTUnwrap(body["agents"] as? [[String: Any]])
        XCTAssertEqual(agents.count, 1)
        XCTAssertEqual(agents[0]["kind"] as? String, "pi")
        XCTAssertEqual(agents[0]["model"] as? String, "kimi-2.6")
    }

    func testSendMessageOmitsEmptyAgentsAndIdempotencyKey() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .sse([Data("data: {\"type\":\"done\"}\n\n".utf8)])
        }

        let stream = try await makeAPI().sendMessage(
            sessionId: "s-1",
            message: "hi",
            agents: [],
            idempotencyKey: ""
        )
        for try await _ in stream {}
        let body = try jsonBody(try XCTUnwrap(recorder.requests.first))
        XCTAssertEqual(body["message"] as? String, "hi")
        XCTAssertNil(body["agents"])
        XCTAssertNil(body["idempotency_key"])
    }

    func testApprovalQuestionRatingAbortAndDeleteShapes() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            switch (request.httpMethod ?? "", request.url?.path ?? "") {
            case ("POST", "/api/v1/agent/approval/ap-1/decide"):
                return .json(#"{"success":true,"approved":false}"#)
            case ("POST", "/api/v1/agent/question/q-1/answer"):
                return .json(#"{"success":true,"accepted":true,"note":""}"#)
            case ("POST", "/api/v1/agent/messages/9/rating"):
                return .json(#"{"message_id":9,"rating":"up"}"#)
            case ("POST", "/api/v1/agent/sessions/s-1/abort"):
                return .json(#"{"success":true,"disposition":"aborted"}"#)
            case ("DELETE", "/api/v1/agent/sessions/s-1"):
                return .json(#"{"deleted":1}"#)
            default:
                return .json("{}", status: 404)
            }
        }

        let api = makeAPI()
        let decision = try await api.decideApproval(approvalId: "ap-1", approved: false, reason: "不需要")
        XCTAssertEqual(decision, ApprovalDecideResult(success: true, approved: false, error: nil))

        let receipt = try await api.answerQuestion(
            questionId: "q-1",
            answers: [QuestionAnswerItem(id: "q1", selections: ["A"], text: "补充", comment: "备注")],
            skipped: false
        )
        XCTAssertTrue(receipt.success)
        XCTAssertEqual(receipt.accepted, true)

        let rating = try await api.rateMessage(messageId: 9, rating: "up")
        XCTAssertEqual(rating, RatingReceipt(messageId: 9, rating: "up"))

        let abort = try await api.abort(sessionId: "s-1")
        XCTAssertEqual(abort, AbortReceipt(success: true, disposition: "aborted"))

        let deleted = try await api.deleteSession(sessionId: "s-1")
        XCTAssertEqual(deleted, 1)

        let requests = recorder.requests
        let decideBody = try jsonBody(requests[0])
        XCTAssertEqual(decideBody["approved"] as? Bool, false)
        XCTAssertEqual(decideBody["reason"] as? String, "不需要")

        let answerBody = try jsonBody(requests[1])
        XCTAssertEqual(answerBody["skipped"] as? Bool, false)
        let answers = try XCTUnwrap(answerBody["answers"] as? [[String: Any]])
        XCTAssertEqual(answers.first?["id"] as? String, "q1")
        XCTAssertEqual(answers.first?["selections"] as? [String], ["A"])
        XCTAssertEqual(answers.first?["text"] as? String, "补充")
        XCTAssertEqual(answers.first?["comment"] as? String, "备注")

        let ratingBody = try jsonBody(requests[2])
        XCTAssertEqual(ratingBody["rating"] as? String, "up")

        XCTAssertEqual(requests[4].method, "DELETE")
        XCTAssertEqual(requests[4].url?.path, "/api/v1/agent/sessions/s-1")
    }

    // MARK: - 域补充端点（后台 / 任务 / 技能 / 用量 / 文件夹 / 搜索 / UI 回传）

    func testFetchBackgroundDecodesItems() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"""
            {"session_id":"s-1","running":2,"items":[
              {"kind":"subtask","id":"st-1","label":"整理示例材料","status":"running","agent":"","started_at":"2026-12-20T09:00:00"},
              {"kind":"task","id":"t-2","label":"示例后台任务","status":"queued","agent":"pi","started_at":"2026-12-20T09:01:00"}
            ]}
            """#)
        }

        let background = try await makeAPI().fetchBackground(sessionId: "s-1")
        XCTAssertEqual(background.sessionId, "s-1")
        XCTAssertEqual(background.running, 2)
        XCTAssertEqual(background.items.count, 2)
        XCTAssertEqual(background.items[0].kind, "subtask")
        XCTAssertEqual(background.items[0].label, "整理示例材料")
        XCTAssertEqual(background.items[0].agent, "")
        XCTAssertEqual(background.items[1].id, "t-2")
        XCTAssertEqual(background.items[1].status, "queued")
        XCTAssertEqual(background.items[1].startedAt, "2026-12-20T09:01:00")

        let request = try XCTUnwrap(recorder.requests.first)
        XCTAssertEqual(request.method, "GET")
        XCTAssertEqual(request.url?.path, "/api/v1/agent/sessions/s-1/background")
        XCTAssertEqual(request.headers["Authorization"], "Bearer token-1")
    }

    func testSubmitTaskSendsScopeOwnerIds() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"{"session_id":"s-2","task_id":"t-1","task_state":"queued","title":"示例任务"}"#)
        }

        let api = makeAPI()
        let receipt = try await api.submitTask(
            message: "帮我梳理示例案卷",
            title: "示例任务",
            scope: SessionScope(kind: .caseGroup, refId: 7, title: "示例案件")
        )
        XCTAssertEqual(
            receipt,
            AgentTaskReceipt(sessionId: "s-2", taskId: "t-1", taskState: "queued", title: "示例任务")
        )

        _ = try await api.submitTask(message: "示例正文", title: "", scope: SessionScope(kind: .contract, refId: 42))
        _ = try await api.submitTask(message: "通用任务", title: "", scope: .chat)

        let requests = recorder.requests
        XCTAssertEqual(requests.count, 3)
        for request in requests {
            XCTAssertEqual(request.method, "POST")
            XCTAssertEqual(request.url?.path, "/api/v1/agent/tasks")
        }
        let caseBody = try jsonBody(requests[0])
        XCTAssertEqual(caseBody["message"] as? String, "帮我梳理示例案卷")
        XCTAssertEqual(caseBody["title"] as? String, "示例任务")
        XCTAssertEqual(caseBody["case_id"] as? Int, 7)
        XCTAssertNil(caseBody["contract_id"])

        let contractBody = try jsonBody(requests[1])
        XCTAssertNil(contractBody["case_id"])
        XCTAssertEqual(contractBody["contract_id"] as? Int, 42)

        let chatBody = try jsonBody(requests[2])
        XCTAssertNil(chatBody["case_id"])
        XCTAssertNil(chatBody["contract_id"])
        XCTAssertNil(chatBody["origin"])
    }

    func testCancelTaskUsesDelete() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"{"success":false,"task_state":"succeeded","message":"任务已结束，无需取消"}"#)
        }

        let receipt = try await makeAPI().cancelTask(sessionId: "s-2")
        XCTAssertEqual(
            receipt,
            TaskCancelReceipt(success: false, taskState: "succeeded", message: "任务已结束，无需取消")
        )

        let request = try XCTUnwrap(recorder.requests.first)
        XCTAssertEqual(request.method, "DELETE")
        XCTAssertEqual(request.url?.path, "/api/v1/agent/tasks/s-2")
        XCTAssertNil(request.body)
    }

    func testFetchSkillsUnwrapsListAndMapsFields() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"""
            {"skills":[
              {"key":"builtin:web-research","name":"web-research","title":"联网检索","description":"示例说明","scope":"builtin","scope_weight":-1,"source":"builtin","enabled":true,"editable":false,"version":1,"status":"active","review_status":"none","review_note":"","published_version":1,"has_unpublished_changes":false,"effective":true,"can_edit":false,"can_submit":false,"can_review":false,"can_archive":false,"can_restore":false,"can_promote":false},
              {"key":"skill:0f1e-example","name":"draft-skill","title":"草稿技能","description":"示例说明","scope":"lawyer","scope_weight":0,"source":"user","enabled":false,"editable":true,"version":2,"status":"active","review_status":"pending","review_note":"待审","published_version":1,"has_unpublished_changes":true,"effective":false,"can_edit":true,"can_submit":true,"can_review":false,"can_archive":false,"can_restore":false,"can_promote":false}
            ]}
            """#)
        }

        let skills = try await makeAPI().fetchSkills()
        XCTAssertEqual(skills.count, 2)
        XCTAssertEqual(skills[0].key, "builtin:web-research")
        XCTAssertEqual(skills[0].title, "联网检索")
        XCTAssertEqual(skills[0].scopeWeight, -1)
        XCTAssertTrue(skills[0].enabled)
        XCTAssertFalse(skills[0].editable)
        XCTAssertEqual(skills[1].key, "skill:0f1e-example")
        XCTAssertEqual(skills[1].reviewNote, "待审")
        XCTAssertTrue(skills[1].hasUnpublishedChanges)
        XCTAssertFalse(skills[1].effective)

        let request = try XCTUnwrap(recorder.requests.first)
        XCTAssertEqual(request.method, "GET")
        XCTAssertEqual(request.url?.path, "/api/v1/agent/skills")
    }

    func testToggleSkillPatchesKeyAndBody() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"{"key":"builtin:web-research","enabled":false}"#)
        }

        let api = makeAPI()
        let receipt = try await api.toggleSkill(key: "builtin:web-research", enabled: false)
        XCTAssertEqual(receipt, SkillToggleReceipt(key: "builtin:web-research", enabled: false))
        _ = try await api.toggleSkill(key: "skill:自定义 技能", enabled: true)

        let requests = recorder.requests
        let first = requests[0]
        XCTAssertEqual(first.method, "PATCH")
        XCTAssertEqual(first.url?.path, "/api/v1/agent/skills/builtin:web-research")
        let body = try jsonBody(first)
        XCTAssertEqual(body.keys.sorted(), ["enabled"])
        XCTAssertEqual(body["enabled"] as? Bool, false)

        // 需要编码的字符由 URLComponents 编一次（手工预编码会被二次编码成 %253A）
        let second = requests[1]
        XCTAssertEqual(second.method, "PATCH")
        XCTAssertEqual(
            second.url?.absoluteString,
            "https://example.test/api/v1/agent/skills/skill:%E8%87%AA%E5%AE%9A%E4%B9%89%20%E6%8A%80%E8%83%BD"
        )
        XCTAssertEqual(second.url?.path, "/api/v1/agent/skills/skill:自定义 技能")
    }

    func testFetchUsageSendsDaysQuery() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"""
            {"runs":3,"ok_runs":2,"error_runs":1,"cancelled_runs":0,"input_tokens":1200,"output_tokens":300,
             "total_tokens":1500,"cache_read_tokens":100,"cache_write_tokens":20,"cache_hit_rate":0.2,
             "tool_calls":5,"avg_duration_ms":900.5,"error_rate":0.33,"month_tokens":4200,
             "budget_tokens":50000,"budget_warn":false}
            """#)
        }

        let usage = try await makeAPI().fetchUsage(days: 7)
        XCTAssertEqual(usage.runs, 3)
        XCTAssertEqual(usage.okRuns, 2)
        XCTAssertEqual(usage.errorRuns, 1)
        XCTAssertEqual(usage.totalTokens, 1500)
        XCTAssertEqual(usage.cacheHitRate, 0.2)
        XCTAssertEqual(usage.avgDurationMs, 900.5)
        XCTAssertEqual(usage.errorRate, 0.33)
        XCTAssertEqual(usage.monthTokens, 4200)
        XCTAssertEqual(usage.budgetTokens, 50000)
        XCTAssertFalse(usage.budgetWarn)

        let request = try XCTUnwrap(recorder.requests.first)
        XCTAssertEqual(request.method, "GET")
        XCTAssertEqual(request.url?.path, "/api/v1/agent/usage")
        XCTAssertEqual(queryItems(of: request), ["days": "7"])
    }

    func testFetchFolderEntriesUsesContractAndCasePaths() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"""
            {"browsable":true,"message":null,"path_display":"/示例案件/1-一审","subpath":"1-一审","parent_subpath":"",
             "folders":[{"name":"证据","subpath":"1-一审/证据"}],
             "files":[{"name":"示例起诉状.docx","subpath":"1-一审/示例起诉状.docx","size":1024,"modified_at":"2026-12-20T09:00:00"}]}
            """#)
        }

        let api = makeAPI()
        let contractEntries = try await api.fetchFolderEntries(
            scope: SessionScope(kind: .contract, refId: 448),
            subpath: "1-一审"
        )
        XCTAssertTrue(contractEntries.browsable)
        XCTAssertEqual(contractEntries.pathDisplay, "/示例案件/1-一审")
        XCTAssertEqual(contractEntries.subpath, "1-一审")
        XCTAssertEqual(contractEntries.folders.map(\.name), ["证据"])
        XCTAssertEqual(contractEntries.files.map(\.name), ["示例起诉状.docx"])
        XCTAssertEqual(contractEntries.files.first?.size, 1024)

        _ = try await api.fetchFolderEntries(scope: SessionScope(kind: .caseGroup, refId: 488), subpath: "")

        let requests = recorder.requests
        XCTAssertEqual(requests.count, 2)
        XCTAssertEqual(requests[0].method, "GET")
        XCTAssertEqual(requests[0].url?.path, "/api/v1/contracts/448/folder-entries")
        XCTAssertEqual(queryItems(of: requests[0]), ["subpath": "1-一审"])
        XCTAssertEqual(requests[1].url?.path, "/api/v1/cases/488/folder-entries")
        XCTAssertEqual(queryItems(of: requests[1]), [:])
    }

    func testFetchFolderEntriesChatScopeNeedsNoRequest() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json("{}")
        }

        let api = makeAPI()
        let chat = try await api.fetchFolderEntries(scope: .chat, subpath: "")
        XCTAssertFalse(chat.browsable)
        XCTAssertEqual(chat.message, "该会话没有绑定文件夹")

        let missingOwner = try await api.fetchFolderEntries(scope: SessionScope(kind: .contract), subpath: "1-一审")
        XCTAssertFalse(missingOwner.browsable)
        XCTAssertEqual(missingOwner.message, "未指定合同")
        XCTAssertTrue(recorder.requests.isEmpty)
    }

    func testCreateFolderRefSendsSnakeCaseBodyAndDecodesRefReceipt() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"""
            {"attachment_id":"att-9","filename":"示例起诉状.docx","size":2048,"mime":"application/msword",
             "ref_owner_kind":"contract","ref_contract_id":448,"ref_subpath":"1-一审/示例起诉状.docx"}
            """#)
        }

        let receipt = try await makeAPI().createFolderRef(
            sessionId: "s-1",
            kind: "contract",
            ownerId: 448,
            subpath: "1-一审/示例起诉状.docx"
        )
        XCTAssertEqual(receipt.attachmentId, "att-9")
        XCTAssertEqual(receipt.filename, "示例起诉状.docx")
        XCTAssertEqual(receipt.size, 2048)
        XCTAssertEqual(receipt.mime, "application/msword")
        XCTAssertEqual(receipt.refOwnerKind, "contract")
        XCTAssertEqual(receipt.refContractId, 448)
        XCTAssertEqual(receipt.refSubpath, "1-一审/示例起诉状.docx")

        let request = try XCTUnwrap(recorder.requests.first)
        XCTAssertEqual(request.method, "POST")
        XCTAssertEqual(request.url?.path, "/api/v1/agent/sessions/s-1/folder-refs")
        let body = try jsonBody(request)
        XCTAssertEqual(body["kind"] as? String, "contract")
        XCTAssertEqual(body["owner_id"] as? Int, 448)
        XCTAssertEqual(body["subpath"] as? String, "1-一审/示例起诉状.docx")
        XCTAssertNil(body["ownerId"])
    }

    func testGlobalSearchSendsQueryAndDecodesGroups() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"""
            {"clients":[],"cases":[{"id":2,"title":"示例案件","subtitle":"","side":"ours","case_type":"民事","contract_id":8,"contract_name":"示例合同"}],
             "contracts":[{"id":8,"title":"示例合同","subtitle":"示例客户","side":"","case_type":"special","contract_name":""}],
             "inbox":[],"court_sms":[],"contacts":[]}
            """#)
        }

        let result = try await makeAPI().globalSearch(query: "示例", limit: 8)
        XCTAssertEqual(result.cases.count, 1)
        XCTAssertEqual(result.cases.first?.title, "示例案件")
        XCTAssertEqual(result.cases.first?.side, "ours")
        XCTAssertEqual(result.cases.first?.caseType, "民事")
        XCTAssertEqual(result.cases.first?.contractId, 8)
        XCTAssertEqual(result.cases.first?.contractName, "示例合同")
        XCTAssertEqual(result.contracts.first?.title, "示例合同")
        XCTAssertTrue(result.clients.isEmpty)
        XCTAssertTrue(result.courtSms.isEmpty)

        let request = try XCTUnwrap(recorder.requests.first)
        XCTAssertEqual(request.method, "GET")
        XCTAssertEqual(request.url?.path, "/api/v1/search")
        XCTAssertEqual(queryItems(of: request), ["q": "示例", "limit": "8"])
    }

    func testSubmitUiActionResultSendsSnakeCaseBody() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"{"accepted":true,"success":true,"note":""}"#)
        }

        try await makeAPI().submitUiActionResult(
            callId: "call-1",
            outcome: "error",
            code: "unsupported",
            detail: "示例：原生端不支持该页面动作",
            observedLocation: "native"
        )

        let request = try XCTUnwrap(recorder.requests.first)
        XCTAssertEqual(request.method, "POST")
        XCTAssertEqual(request.url?.path, "/api/v1/agent/ui-action-results")
        let body = try jsonBody(request)
        XCTAssertEqual(body["call_id"] as? String, "call-1")
        XCTAssertEqual(body["outcome"] as? String, "error")
        XCTAssertEqual(body["code"] as? String, "unsupported")
        XCTAssertEqual(body["detail"] as? String, "示例：原生端不支持该页面动作")
        XCTAssertEqual(body["observed_location"] as? String, "native")
        XCTAssertNil(body["callId"])
        XCTAssertNil(body["observedLocation"])
    }

    func testSubmitUiSnapshotSendsBodyAndKeepsStateKeys() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"{"accepted":true,"success":true}"#)
        }

        let api = makeAPI()
        try await api.submitUiSnapshot(
            requestId: "req-1",
            state: ["camelKey": .string("示例值"), "nested": .object(["innerKey": .int(2)])],
            route: "native",
            note: "原生端无页面状态",
            availableActions: ["open_case"],
            blockedActions: [],
            privateState: ["draftText": .string("草稿")]
        )
        try await api.submitUiSnapshot(
            requestId: "req-2",
            state: [:],
            route: "native",
            note: nil,
            availableActions: [],
            blockedActions: [],
            privateState: [:]
        )

        let requests = recorder.requests
        let first = requests[0]
        XCTAssertEqual(first.method, "POST")
        XCTAssertEqual(first.url?.path, "/api/v1/agent/ui-snapshots/req-1")
        let body = try jsonBody(first)
        XCTAssertEqual(body["route"] as? String, "native")
        XCTAssertEqual(body["note"] as? String, "原生端无页面状态")
        XCTAssertEqual(body["available_actions"] as? [String], ["open_case"])
        XCTAssertEqual(body["blocked_actions"] as? [String], [])
        XCTAssertNil(body["availableActions"])
        // 页面状态的键原样上行：不能被 .convertToSnakeCase 改写
        let state = try XCTUnwrap(body["state"] as? [String: Any])
        XCTAssertEqual(state["camelKey"] as? String, "示例值")
        XCTAssertEqual((state["nested"] as? [String: Any])?["innerKey"] as? Int, 2)
        let privateState = try XCTUnwrap(body["private_state"] as? [String: Any])
        XCTAssertEqual(privateState["draftText"] as? String, "草稿")

        // note 为 nil 时不带该键（后端 note 缺省即空串）
        let secondBody = try jsonBody(requests[1])
        XCTAssertNil(secondBody["note"])
        XCTAssertEqual(requests[1].url?.path, "/api/v1/agent/ui-snapshots/req-2")
    }
}

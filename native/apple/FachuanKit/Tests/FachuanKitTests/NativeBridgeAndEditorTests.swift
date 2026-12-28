import Foundation
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// MAC-06：WebBridge v2 双向协议解析 / 命令编码 / onlyOfficeDirty / 编辑器草稿校验 + 源码守卫。
@MainActor
final class NativeBridgeAndEditorTests: XCTestCase {
    private static let appleRoot: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    private static let repoRoot: URL = appleRoot.deletingLastPathComponent().deletingLastPathComponent()

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: Self.appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    private func frontendSource(_ relativePath: String) throws -> String {
        try String(contentsOf: Self.repoRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    // MARK: - 1. 信封与 contextSync

    func testContextSyncV2EnvelopeParsesNestedPayload() throws {
        let json = """
        {"v":2,"type":"contextSync","payload":{"route":"/cases/42","scopeKind":"case","refId":42,
         "title":"示例买卖纠纷","subpath":"1-合同/主合同.docx","selectionQuote":"示例甲公司应于月底前付款"}}
        """
        let message = try XCTUnwrap(NativeBridgeMessage.parse(json: json))
        guard case .contextSync(let context) = message else {
            return XCTFail("应解析为 contextSync，实际：\(message)")
        }
        XCTAssertEqual(context.route, "/cases/42")
        XCTAssertEqual(context.scopeKind, "case")
        XCTAssertEqual(context.refId, 42)
        XCTAssertEqual(context.title, "示例买卖纠纷")
        XCTAssertEqual(context.subpath, "1-合同/主合同.docx")
        XCTAssertEqual(context.selectionQuote, "示例甲公司应于月底前付款")
    }

    func testContextSyncAcceptsFlatPayloadAndWebKitBody() throws {
        let body: [String: Any] = [
            "v": 2, "type": "contextSync",
            "route": "/projects/7", "scopeKind": "contract", "refId": 7, "title": "示例委托合同",
        ]
        let message = try XCTUnwrap(NativeBridgeMessage.parse(messageBody: body))
        guard case .contextSync(let context) = message else {
            return XCTFail("应解析为 contextSync")
        }
        XCTAssertEqual(context.scopeKind, "contract")
        XCTAssertEqual(context.refId, 7)
        XCTAssertNil(context.subpath)
    }

    func testContextSyncSanitizesAndRejectsUnsafePayloads() throws {
        let quote = String(repeating: "甲", count: 600)
        let context = try XCTUnwrap(WebBridgeActiveContext(
            route: "/cases/42", scopeKind: "CASE", refId: 42, title: "  示例案件  ",
            subpath: "1-合同/主合同.docx", selectionQuote: quote
        ))
        XCTAssertEqual(context.scopeKind, "case")
        XCTAssertEqual(context.title, "示例案件")
        XCTAssertEqual(context.selectionQuote?.count, 500)

        XCTAssertNil(WebBridgeActiveContext(route: "//evil.example/cases/1", scopeKind: "global"))
        XCTAssertNil(WebBridgeActiveContext(route: "/cases/1\n", scopeKind: "case", refId: 1))
        XCTAssertNil(WebBridgeActiveContext(route: "/cases/1", scopeKind: "case", refId: 1, subpath: "../secret.docx"))
        XCTAssertNil(WebBridgeActiveContext(route: "/cases/1", scopeKind: "case", refId: 1, subpath: "/abs.docx"))
        XCTAssertNil(WebBridgeActiveContext(route: "/cases/1", scopeKind: "case", refId: 0))
        XCTAssertNil(WebBridgeActiveContext(route: "/", scopeKind: "global", refId: 9))
        XCTAssertNil(WebBridgeActiveContext(route: "/", scopeKind: "other"))

        let invalid = try XCTUnwrap(NativeBridgeMessage.parse(json: #"{"v":2,"type":"contextSync","payload":{"route":"/cases/1","scopeKind":"case","refId":1,"subpath":"../x"}}"#))
        XCTAssertEqual(invalid, .invalid(type: "contextSync"))
    }

    // MARK: - 2. 兼容旧 nativeAuth 与未知类型

    func testNonV2MessagesAreNilSoLegacyNativeAuthPathCanHandleThem() {
        XCTAssertNil(NativeBridgeEnvelope.decode(json: #"{"type":"tokenUpdate","access":"a","refresh":"b"}"#))
        XCTAssertNil(NativeBridgeEnvelope.decode(json: #"{"v":1,"type":"contextSync","payload":{}}"#))
        XCTAssertNil(NativeBridgeEnvelope.decode(json: "not json"))
        XCTAssertNil(NativeBridgeMessage.parse(json: #"{"type":"logout"}"#))
        XCTAssertNil(NativeBridgeEnvelope.decode(messageBody: "plain string"))
        // 非 v2 消息解不成 v2 信封，但旧 nativeAuth 语义不变（仍由原有 switch 处理）。
        XCTAssertNil(NativeBridgeEnvelope.decode(json: #"{"type":"refresh","id":3}"#))
    }

    func testUnknownAndMalformedV2TypesDegradeWithoutCrash() throws {
        XCTAssertEqual(
            try XCTUnwrap(NativeBridgeMessage.parse(json: #"{"v":2,"type":"futureFeature","payload":{"x":1}}"#)),
            .unknown(type: "futureFeature")
        )
        XCTAssertEqual(
            try XCTUnwrap(NativeBridgeMessage.parse(json: #"{"v":2,"type":"contextSync","payload":{"route":"/cases/1"}}"#)),
            .invalid(type: "contextSync")
        )
        XCTAssertEqual(
            try XCTUnwrap(NativeBridgeMessage.parse(json: #"{"v":2,"type":"","payload":{}}"#)),
            .invalid(type: "")
        )
        XCTAssertEqual(
            try XCTUnwrap(NativeBridgeMessage.parse(json: #"{"v":2,"type":"uiActionAck","payload":{"callId":"c1","status":"weird"}}"#)),
            .invalid(type: "uiActionAck")
        )
    }

    // MARK: - 3. onlyOfficeDirty

    func testOnlyOfficeDirtyParsesAndExposesDedupeKey() throws {
        let message = try XCTUnwrap(NativeBridgeMessage.parse(json: """
        {"v":2,"type":"onlyOfficeDirty","payload":{"ownerKind":"case","ownerId":42,
         "subpath":"1-合同/主合同.docx","dirty":true}}
        """))
        guard case .onlyOfficeDirty(let event) = message else {
            return XCTFail("应解析为 onlyOfficeDirty")
        }
        XCTAssertEqual(event.ownerKind, "case")
        XCTAssertEqual(event.ownerId, 42)
        XCTAssertEqual(event.dirty, true)
        XCTAssertEqual(event.dedupeKey, "case:42:1-合同/主合同.docx")
        XCTAssertNil(OnlyOfficeDirtyEvent(ownerKind: "inbox", ownerId: 1, subpath: "a.docx", dirty: true))
        XCTAssertNil(OnlyOfficeDirtyEvent(ownerKind: "case", ownerId: 0, subpath: "a.docx", dirty: true))
        XCTAssertNil(OnlyOfficeDirtyEvent(ownerKind: "case", ownerId: 1, subpath: "a/../b.docx", dirty: true))
        let bad = try XCTUnwrap(NativeBridgeMessage.parse(json: #"{"v":2,"type":"onlyOfficeDirty","payload":{"ownerKind":"case","ownerId":1,"subpath":"../a.docx","dirty":true}}"#))
        XCTAssertEqual(bad, .invalid(type: "onlyOfficeDirty"))
    }

    // MARK: - 4. uiActionAck / uiSnapshotReply

    func testUiActionAckParsesAndNormalizesOutcomeCode() throws {
        let ok = try XCTUnwrap(NativeBridgeMessage.parse(json: """
        {"v":2,"type":"uiActionAck","payload":{"callId":"call-1","status":"OK","detail":"已跳转",
         "code":"err-x","observedLocation":"/cases/42"}}
        """))
        guard case .uiActionAck(let okAck) = ok else { return XCTFail("应解析为 uiActionAck") }
        XCTAssertEqual(okAck.callId, "call-1")
        XCTAssertEqual(okAck.outcome, "ok")
        XCTAssertEqual(okAck.detail, "已跳转")
        XCTAssertEqual(okAck.normalizedCode, "", "非 error 状态不得携带 code")
        XCTAssertEqual(okAck.observedLocation, "/cases/42")

        let err = try XCTUnwrap(NativeUiActionAck(callId: " call-2 ", status: "error", detail: " 失败 ", code: "invalid_args", observedLocation: "//evil"))
        XCTAssertEqual(err.callId, "call-2")
        XCTAssertEqual(err.normalizedCode, "invalid_args")
        XCTAssertNil(err.observedLocation, "非站内相对路径的 observedLocation 必须丢弃")
        XCTAssertNil(NativeUiActionAck(callId: "", status: "ok"))
    }

    func testUiSnapshotReplyCapsActionsAndPreservesPrivateState() throws {
        let actions = (1...14).map { "action_\($0)" } + ["action_1", " "]
        let blocked = [
            NativeBlockedAction(name: "ui_navigate", reason: "尚未选择材料包"),
            NativeBlockedAction(name: "ui_copilot_open", reason: "请先选中材料"),
        ].compactMap { $0 }
        let reply = try XCTUnwrap(NativeUiSnapshotReply(
            requestId: " req-1 ",
            state: ["page": .string("case-detail"), "count": .int(2)],
            route: "/cases/42",
            note: "页面已声明",
            availableActions: actions,
            blockedActions: blocked,
            privateState: ["draft": .string("未提交草稿")]
        ))
        XCTAssertEqual(reply.requestId, "req-1")
        XCTAssertEqual(reply.availableActions.count, 10)
        XCTAssertEqual(reply.availableActions.first, "action_1")
        XCTAssertEqual(reply.blockedActionNames, ["ui_navigate", "ui_copilot_open"])
        XCTAssertEqual(reply.privateState["draft"], JSONValue.string("未提交草稿"))
        XCTAssertEqual(reply.state["count"], JSONValue.int(2))

        XCTAssertNil(NativeUiSnapshotReply(requestId: "", route: "/cases/42"))
        XCTAssertNil(NativeUiSnapshotReply(requestId: "r", route: "//evil"))
        XCTAssertEqual(
            try XCTUnwrap(NativeBridgeMessage.parse(json: #"{"v":2,"type":"uiSnapshotReply","payload":{"state":{},"route":"/","availableActions":[]}}"#)),
            .invalid(type: "uiSnapshotReply")
        )
    }

    // MARK: - 5. 下行命令编码与内存状态

    func testOutboundCommandsEncodeV2EnvelopeWithEscapedJSON() throws {
        let payload: [String: JSONValue] = [
            "path": .string("/cases/42"),
            "title": .string("含\"引号\"与\\反斜杠"),
        ]
        let command = try XCTUnwrap(NativeBridgeCommand.makeDispatchUiAction(callId: " call-3 ", action: "ui_navigate", payload: payload))
        let encoded = try XCTUnwrap(command.encodedJSONString())
        let envelope = try XCTUnwrap(NativeBridgeEnvelope.decode(json: encoded))
        XCTAssertEqual(envelope.v, 2)
        XCTAssertEqual(envelope.type, "dispatchUiAction")
        guard case .object(let fields) = envelope.payload else { return XCTFail("payload 应为对象") }
        XCTAssertEqual(fields["callId"]?.stringValue, "call-3")
        XCTAssertEqual(fields["action"]?.stringValue, "ui_navigate")
        guard case .object(let args) = fields["payload"] else { return XCTFail("嵌套 payload 应为对象") }
        XCTAssertEqual(args["path"]?.stringValue, "/cases/42")
        XCTAssertEqual(args["title"]?.stringValue, "含\"引号\"与\\反斜杠")

        XCTAssertNil(NativeBridgeCommand.makeDispatchUiAction(callId: " ", action: "ui_navigate"))
        XCTAssertNil(NativeBridgeCommand.makeDispatchUiAction(callId: "c", action: " "))
    }

    func testRequestSnapshotAndOnlyOfficeDirtyCommandsEncode() throws {
        let snapshot = try XCTUnwrap(NativeBridgeCommand.makeRequestUiSnapshot(requestId: " req-9 "))
        let snapshotEnvelope = try XCTUnwrap(NativeBridgeEnvelope.decode(json: try XCTUnwrap(snapshot.encodedJSONString())))
        XCTAssertEqual(snapshotEnvelope.type, "requestUiSnapshot")
        guard case .object(let snapshotFields) = snapshotEnvelope.payload else { return XCTFail("payload 应为对象") }
        XCTAssertEqual(snapshotFields["requestId"]?.stringValue, "req-9")
        XCTAssertNil(NativeBridgeCommand.makeRequestUiSnapshot(requestId: ""))

        let event = try XCTUnwrap(OnlyOfficeDirtyEvent(ownerKind: "contract", ownerId: 7, subpath: "1-合同/主合同.docx", dirty: true))
        let dirtyEnvelope = NativeBridgeCommand.onlyOfficeDirty(event).envelope
        XCTAssertEqual(dirtyEnvelope.type, "onlyOfficeDirty")
        guard case .object(let dirtyFields) = dirtyEnvelope.payload else { return XCTFail("payload 应为对象") }
        XCTAssertEqual(dirtyFields["ownerKind"]?.stringValue, "contract")
        XCTAssertEqual(dirtyFields["ownerId"]?.intValue, 7)
        XCTAssertEqual(dirtyFields["subpath"]?.stringValue, "1-合同/主合同.docx")
        XCTAssertEqual(dirtyFields["dirty"], JSONValue.bool(true))
    }

    func testWebBridgeStateAppliesContextDirtyAckAndSnapshot() throws {
        let state = WebBridgeState()
        var seenContext: WebBridgeActiveContext?
        var seenDirty: OnlyOfficeDirtyEvent?
        var seenAck: NativeUiActionAck?
        var seenSnapshot: NativeUiSnapshotReply?
        state.onContextSync = { seenContext = $0 }
        state.onOnlyOfficeDirty = { seenDirty = $0 }
        state.onUiActionAck = { seenAck = $0 }
        state.onUiSnapshotReply = { seenSnapshot = $0 }

        let context = try XCTUnwrap(WebBridgeActiveContext(route: "/cases/42", scopeKind: "case", refId: 42, title: "示例买卖纠纷"))
        XCTAssertTrue(state.apply(.contextSync(context)))
        XCTAssertEqual(state.activeContext, context)
        XCTAssertEqual(seenContext, context)

        let event = try XCTUnwrap(OnlyOfficeDirtyEvent(ownerKind: "case", ownerId: 42, subpath: "1-合同/主合同.docx", dirty: true))
        XCTAssertTrue(state.apply(.onlyOfficeDirty(event)))
        XCTAssertTrue(state.isOnlyOfficeDirty(ownerKind: "case", ownerId: 42, subpath: "1-合同/主合同.docx"))
        XCTAssertFalse(state.isOnlyOfficeDirty(ownerKind: "case", ownerId: 43, subpath: "1-合同/主合同.docx"))
        XCTAssertEqual(seenDirty, event)

        let ack = try XCTUnwrap(NativeUiActionAck(callId: "c-1", status: "ok"))
        XCTAssertTrue(state.apply(.uiActionAck(ack)))
        XCTAssertEqual(state.latestUiActionAck, ack)
        XCTAssertEqual(seenAck, ack)

        let reply = try XCTUnwrap(NativeUiSnapshotReply(requestId: "r-1", state: ["page": .string("case")], route: "/cases/42"))
        XCTAssertTrue(state.apply(.uiSnapshotReply(reply)))
        XCTAssertEqual(state.latestSnapshotReply, reply)
        XCTAssertEqual(seenSnapshot, reply)

        XCTAssertFalse(state.apply(.unknown(type: "futureFeature")))
        XCTAssertFalse(state.apply(.invalid(type: "contextSync")))
    }

    // MARK: - 6. BotDraft

    func testBotDraftValidationMirrorsBackendContracts() {
        XCTAssertTrue(BotDraft().validationIssues.contains { $0.field == "name" })
        XCTAssertTrue(BotDraft(name: "示例 Bot", scopeOrigin: "global", scopeRefId: 9).validationIssues.contains { $0.field == "scope_ref_id" })
        XCTAssertTrue(BotDraft(name: "示例 Bot", scopeOrigin: "case", scopeRefId: nil).validationIssues.contains { $0.field == "scope_ref_id" })
        XCTAssertTrue(BotDraft(name: "示例 Bot", scopeOrigin: "case", scopeRefId: 0).validationIssues.contains { $0.field == "scope_ref_id" })
        XCTAssertTrue(BotDraft(name: "示例 Bot", approvalTier: "never").validationIssues.contains { $0.field == "approval_tier" })
        XCTAssertTrue(BotDraft(name: String(repeating: "甲", count: 61)).validationIssues.contains { $0.field == "name" })
        XCTAssertTrue(BotDraft(name: "示例 Bot", instructions: String(repeating: "甲", count: 4001)).validationIssues.contains { $0.field == "instructions" })

        let valid = BotDraft(
            botId: "bot-1", name: "示例案件助手", model: "kimi",
            agentKind: "pi", scopeOrigin: "case", scopeRefId: 42, scopeTitle: "示例买卖纠纷",
            instructions: "示例甲公司案件按合同条款逐条核对。", approvalTier: "ask_risky",
            skills: ["skill:demo"]
        )
        XCTAssertTrue(valid.validationIssues.isEmpty)
        XCTAssertTrue(valid.canSave)
    }

    func testBotDraftNormalizationAndSummaryInitializer() {
        var draft = BotDraft(
            botId: " bot-1 ", name: "  示例 Bot  ", model: " kimi ",
            agentKind: "  ", scopeOrigin: " CASE ", scopeRefId: 42, scopeTitle: " 示例买卖纠纷 ",
            instructions: "\u{FEFF}第一行\r\n第二行\r\n", approvalTier: " ASK_ALL ",
            skills: [" skill:a ", "skill:a", "", "skill:b"]
        )
        let clean = draft.normalized
        XCTAssertEqual(clean.botId, "bot-1")
        XCTAssertEqual(clean.name, "示例 Bot")
        XCTAssertEqual(clean.model, "kimi")
        XCTAssertEqual(clean.agentKind, "pi", "空后端回落 pi")
        XCTAssertEqual(clean.scopeOrigin, "case")
        XCTAssertEqual(clean.scopeTitle, "示例买卖纠纷")
        XCTAssertEqual(clean.approvalTier, "ask_all")
        XCTAssertEqual(clean.instructions, "第一行\n第二行")
        XCTAssertEqual(clean.skills, ["skill:a", "skill:b"])
        XCTAssertTrue(clean.canSave)

        draft.skills = (0..<14).map { "skill:\($0)" }
        XCTAssertEqual(draft.normalized.skills.count, BotDraft.maxSkills)

        let summary = AgentBotSummary(
            botId: "bot-2", name: "示例 Bot", agentKind: "", model: "",
            scopeOrigin: "", scopeRefId: nil, scopeTitle: "", approvalTier: "",
            skills: ["skill:x"], instructions: "", isBuiltin: true
        )
        let fromSummary = BotDraft(from: summary)
        XCTAssertEqual(fromSummary.botId, "bot-2")
        XCTAssertEqual(fromSummary.agentKind, "pi")
        XCTAssertEqual(fromSummary.scopeOrigin, "global")
        XCTAssertEqual(fromSummary.approvalTier, "ask_risky")
        XCTAssertTrue(fromSummary.isBuiltin)
        XCTAssertEqual(fromSummary.skills, ["skill:x"])
        XCTAssertEqual(BotDraft.approvalTierLabel("observe_only"), "只观察不动手")
        XCTAssertEqual(BotDraft.scopeOriginLabel("contract"), "项目")
    }

    // MARK: - 7. SkillDraft

    func testSkillDraftValidationMirrorsBackendLimits() {
        let valid = SkillDraft(
            name: "ma-dd-review", title: "并购尽调清单审查",
            description: "审查并购交易尽调清单与风险披露事项时使用",
            body: "# 步骤\n1. 核对清单\n2. 输出风险点"
        )
        XCTAssertTrue(valid.validationIssues.isEmpty)
        XCTAssertTrue(valid.canSave)

        XCTAssertTrue(SkillDraft(name: "", title: "标题", description: "描述", body: "正文").validationIssues.contains { $0.field == "name" })
        XCTAssertTrue(SkillDraft(name: "compact", title: "标题", description: "描述", body: "正文").validationIssues.contains { $0.field == "name" })
        XCTAssertTrue(SkillDraft(name: "ok-name", title: "", description: "描述", body: "正文").validationIssues.contains { $0.field == "title" })
        XCTAssertTrue(SkillDraft(name: "ok-name", title: String(repeating: "甲", count: 65), description: "描述", body: "正文").validationIssues.contains { $0.field == "title" })
        XCTAssertTrue(SkillDraft(name: "ok-name", title: "标题", description: "第一行\n第二行", body: "正文").validationIssues.contains { $0.field == "description" })
        XCTAssertTrue(SkillDraft(name: "ok-name", title: "标题", description: String(repeating: "甲", count: 401), body: "正文").validationIssues.contains { $0.field == "description" })
        XCTAssertTrue(SkillDraft(name: "ok-name", title: "标题", description: "描述", body: "").validationIssues.contains { $0.field == "body" })
        XCTAssertTrue(SkillDraft(name: "ok-name", title: "标题", description: "描述", body: String(repeating: "a", count: 32 * 1024 + 1)).validationIssues.contains { $0.field == "body" })
    }

    func testSkillDraftSlugRulesAndNormalization() {
        XCTAssertTrue(SkillDraft.isValidSlug("ma-dd-review"))
        XCTAssertTrue(SkillDraft.isValidSlug("a"))
        XCTAssertFalse(SkillDraft.isValidSlug("Upper"))
        XCTAssertFalse(SkillDraft.isValidSlug("a--b"))
        XCTAssertFalse(SkillDraft.isValidSlug("-lead"))
        XCTAssertFalse(SkillDraft.isValidSlug("trail-"))
        XCTAssertFalse(SkillDraft.isValidSlug("has space"))
        XCTAssertFalse(SkillDraft.isValidSlug(""))

        let draft = SkillDraft(
            key: "skill:01", name: "My Skill", title: "  示例技能  ",
            description: " 触发说明\n第二行\t补充 ", body: "\u{FEFF}# 标题\r\n正文\r\n", scope: " LAWYER "
        )
        let clean = draft.normalized
        XCTAssertEqual(clean.name, "my-skill", "与 SkillInstallSheet 一致：归一化时收紧 slug")
        XCTAssertEqual(clean.title, "示例技能")
        XCTAssertEqual(clean.description, "触发说明 第二行 补充")
        XCTAssertEqual(clean.body, "# 标题\n正文")
        XCTAssertEqual(clean.scope, "lawyer")
        XCTAssertTrue(clean.isEditingExisting)
        XCTAssertEqual(clean.id, "skill:01")
        XCTAssertTrue(clean.canSave)
    }

    func testSkillDraftFromSkillOutPreservesIdentityAndBody() {
        let skill = SkillOut(
            key: "skill:abc", name: "example-skill", title: "示例技能",
            description: "示例描述", scope: "lawyer", version: 3, reviewStatus: "none"
        )
        let draft = SkillDraft(from: skill, body: "# 正文")
        XCTAssertEqual(draft.key, "skill:abc")
        XCTAssertEqual(draft.name, "example-skill")
        XCTAssertEqual(draft.version, 3)
        XCTAssertEqual(draft.body, "# 正文")
        XCTAssertTrue(draft.isEditingExisting)
        XCTAssertEqual(SkillDraft().id, "new-skill")
    }

    // MARK: - 8. 源码守卫

    func testBridgeScriptsAndCoordinatorKeepSecurityAndJSGuards() throws {
        let scripts = try source("Apps/Shared/WebBridgeScripts.swift")
        let coordinator = try source("Apps/Shared/WebViewCoordinator.swift")
        let routerStart = try XCTUnwrap(scripts.range(of: "final class WebBridgeMessageRouter"))
        let router = String(scripts[routerStart.lowerBound...])
        let guardRange = try XCTUnwrap(router.range(of: "message.frameInfo.isMainFrame == true"))
        let allowRange = try XCTUnwrap(router.range(of: "coordinator.isAllowed(origin: message.frameInfo.securityOrigin)"))
        let dispatchRange = try XCTUnwrap(router.range(of: "coordinator.handleNativeBridgeEnvelope(envelope)"))
        XCTAssertLessThan(guardRange.lowerBound, dispatchRange.lowerBound, "v2 消息必须先校验主框架")
        XCTAssertLessThan(allowRange.lowerBound, dispatchRange.lowerBound, "v2 消息必须先校验同源白名单")
        XCTAssertTrue(scripts.contains("splitLayoutDocumentStartScript()"))
        XCTAssertTrue(scripts.contains("NativeBridgeProtocol.splitLayoutFlag"))
        XCTAssertTrue(scripts.contains("NativeBridgeEnvelope.decode(messageBody: message.body)"))
        XCTAssertTrue(scripts.contains("jsStringLiteral(json)"), "外发 JS 必须经 jsStringLiteral 转义")
        XCTAssertFalse(scripts.contains("window.webkit.messageHandlers.\\(messageHandlerName).postMessage({ v: 2"), "v2 上行不走手工拼 JS")

        XCTAssertTrue(coordinator.contains("WebBridgeMessageRouter(coordinator: coordinator)"))
        XCTAssertTrue(coordinator.contains("WebBridge.installUserScripts("))
        XCTAssertTrue(coordinator.contains("func dispatchUiAction(callId: String, action: String, payload: [String: JSONValue]) -> Bool"))
        XCTAssertTrue(coordinator.contains("func requestUiSnapshot(requestId: String) -> Bool"))
        XCTAssertTrue(coordinator.contains("func notifyOnlyOfficeDirty(_ event: OnlyOfficeDirtyEvent) -> Bool"))
        XCTAssertTrue(coordinator.contains("func applyPageZoom(_ textScale: CGFloat, to webView: WKWebView)"))
        XCTAssertTrue(coordinator.contains("webView.pageZoom = zoom"))
        XCTAssertFalse(coordinator.contains("textScale: CGFloat = 1.0"), "pageZoom 缺省用 optional，避免未接线时重置字号")
    }

    func testEditorsRespectPrivacyTokensAndAccessibilityGuards() throws {
        let bot = try source("FachuanKit/Sources/FachuanKitUI/BotEditorSheet.swift")
        let skill = try source("FachuanKit/Sources/FachuanKitUI/SkillEditorSheet.swift")
        let protocolFile = try source("FachuanKit/Sources/FachuanKitUI/NativeBridgeProtocol.swift")
        for (name, text) in [("BotEditorSheet", bot), ("SkillEditorSheet", skill), ("NativeBridgeProtocol", protocolFile)] {
            XCTAssertFalse(text.contains("CopilotStore"), "\(name) 不得依赖 CopilotStore")
            XCTAssertFalse(text.contains("AppModel"), "\(name) 不得依赖 AppModel")
            XCTAssertFalse(text.contains("import WebKit"), "\(name) 不得引入 WebKit")
        }
        XCTAssertTrue(bot.contains("@MainActor (BotDraft) async throws -> Void"))
        XCTAssertTrue(skill.contains("@MainActor (SkillDraft) async throws -> Void"))
        XCTAssertTrue(bot.contains(".accessibilityHidden(true)"))
        XCTAssertTrue(skill.contains(".accessibilityHidden(true)"))
        XCTAssertTrue(skill.contains("LineNumberedMarkdownEditor"))
        XCTAssertTrue(skill.contains("MarkdownContentView(text: draft.normalized.body, streaming: false)"))
        XCTAssertTrue(skill.contains("#if os(macOS)"))
        XCTAssertTrue(bot.contains("FachuanColor."), "必须使用设计令牌")
        XCTAssertFalse(bot.contains("FachuanColor.mutedForeground.opacity("), "文本 token 不得叠透明度")
        XCTAssertFalse(skill.contains("FachuanColor.mutedForeground.opacity("), "文本 token 不得叠透明度")
    }

    func testFrontendNativeBridgeHonoursSplitFlagAndNativeAuthHandler() throws {
        let ts = try frontendSource("frontend/src/features/copilot/nativeBridge.ts")
        XCTAssertTrue(ts.contains("resolveNativePost()"))
        XCTAssertTrue(ts.contains("nativeWindow().webkit?.messageHandlers"))
        XCTAssertTrue(ts.contains("'nativeAuth'"))
        XCTAssertTrue(ts.contains("__FACHUAN_NATIVE_SPLIT__"))
        XCTAssertTrue(ts.contains("if (!isNativeSplitLayout()) { existing?.remove(); return }"), "普通 Web 不得注入隐藏样式")
        XCTAssertTrue(ts.contains("aside[aria-label=\"Bot\"]"))
        XCTAssertTrue(ts.contains("export function installNativeBridge()"))
        XCTAssertTrue(ts.contains("type: 'contextSync'") || ts.contains("postV2('contextSync'"))
        XCTAssertTrue(ts.contains("postV2('uiActionAck'"))
        XCTAssertTrue(ts.contains("postV2('uiSnapshotReply'"))
        XCTAssertTrue(ts.contains("dispatchUiAction"))
        XCTAssertTrue(ts.contains("requestUiSnapshot"))
        XCTAssertTrue(ts.contains("onlyOfficeDirty"))
        XCTAssertTrue(ts.contains("runUiAction"))
        let lines = ts.split(separator: "\n", omittingEmptySubsequences: false).count - 1
        XCTAssertLessThanOrEqual(lines, 450, "前端生产源码不得超过 450 行红线")
    }
}

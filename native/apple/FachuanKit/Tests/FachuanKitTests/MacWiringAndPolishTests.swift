import XCTest
@testable import FachuanKit

final class MacWiringAndPolishTests: XCTestCase {
    func testDeadlineCalendarPlanExtractsCaseIDForScopedReconciliation() {
        let caseA = URL(string: "fachuan://case/42?fachuan_deadline_id=abc123:101")!
        let caseB = URL(string: "fachuan://case/99?fachuan_deadline_id=abc123:202")!
        let missing = URL(string: "fachuan://task-center?fachuan_deadline_id=abc123:303")!
        XCTAssertEqual(DeadlineCalendarPlan.caseId(fromItemURL: caseA), 42)
        XCTAssertEqual(DeadlineCalendarPlan.caseId(fromItemURL: caseB), 99)
        XCTAssertNil(DeadlineCalendarPlan.caseId(fromItemURL: missing))
        XCTAssertNil(DeadlineCalendarPlan.caseId(fromItemURL: nil))
    }

    @MainActor
    func testPseudonymMultiLaneStreamIsolationAndManualTerms() {
        let suiteName = "fachuan.test.pseudonym.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        PseudonymFeatureFlag.setManualTerms(["示例甲公司", "  ", "示例甲公司", "甲方代号"], in: defaults)
        XCTAssertEqual(Set(PseudonymFeatureFlag.manualTerms(in: defaults)), ["示例甲公司", "甲方代号"])

        let coord = PseudonymSessionCoordinator(isEnabled: { true })
        let sessionKey = "test-multi-lane-\(UUID().uuidString)"
        let masked = coord.pseudonymize(
            "示例甲公司应当向对方支付违约金。",
            sessionKey: sessionKey,
            manualTerms: ["示例甲公司"]
        )
        XCTAssertFalse(masked.contains("示例甲公司"))

        // Split placeholder across chunks on two concurrent lanes without cross-talk.
        let half = masked.index(masked.startIndex, offsetBy: min(4, masked.count))
        let part1 = String(masked[..<half])
        let part2 = String(masked[half...])

        let laneA1 = coord.consumeInbound(part1, sessionKey: sessionKey, channel: .delta, lane: "pi")
        let laneB1 = coord.consumeInbound(part1, sessionKey: sessionKey, channel: .delta, lane: "dsh")
        let laneA2 = coord.consumeInbound(part2, sessionKey: sessionKey, channel: .delta, lane: "pi")
            + coord.finishInbound(sessionKey: sessionKey, channel: .delta, lane: "pi")
        let laneB2 = coord.consumeInbound(part2, sessionKey: sessionKey, channel: .delta, lane: "dsh")
            + coord.finishInbound(sessionKey: sessionKey, channel: .delta, lane: "dsh")

        XCTAssertEqual(laneA1 + laneA2, "示例甲公司应当向对方支付违约金。")
        XCTAssertEqual(laneB1 + laneB2, "示例甲公司应当向对方支付违约金。")
        coord.clearSensitiveState(sessionKey: sessionKey)
        XCTAssertFalse(coord.isProtecting(sessionKey: sessionKey))
    }

    func testAttachmentIntakeExpandsDirectoriesAndSkipsHiddenAndSymlinks() throws {
        let root = FileManager.default.temporaryDirectory
            .appendingPathComponent("fachuan-intake-dir-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }

        let visible = root.appendingPathComponent("evidence.txt")
        let hidden = root.appendingPathComponent(".secret.txt")
        let nestedDir = root.appendingPathComponent("sub", isDirectory: true)
        try FileManager.default.createDirectory(at: nestedDir, withIntermediateDirectories: true)
        let nested = nestedDir.appendingPathComponent("note.txt")
        let symlink = root.appendingPathComponent("link.txt")

        try Data("正文A".utf8).write(to: visible)
        try Data("隐藏".utf8).write(to: hidden)
        try Data("正文B".utf8).write(to: nested)
        try FileManager.default.createSymbolicLink(at: symlink, withDestinationURL: visible)

        let result = AttachmentIntake.load(from: [root])
        let names = Set(result.loaded.map(\.filename))
        XCTAssertEqual(names, ["evidence.txt", "note.txt"])
        XCTAssertTrue(result.rejected.isEmpty)
    }

    func testSSEDecodesWorkReportCompactionSnapshotPageAndCitationAttachmentID() throws {
        let activityJSON = #"""
        {
          "type": "activity",
          "status": "thinking",
          "work": {
            "topic": "起草合同审查报告",
            "steps": [{"label": "核对违约条款", "state": "received"}],
            "artifacts": [{"artifact_id": "art-1", "filename": "审查意见.docx", "size": 2048}],
            "quotes": [{"cite_no": 1, "quote": "第十条 违约责任"}],
            "renewal": {"dates": ["2026-12-31"], "conflicts": [], "missing": [], "blocked": false, "degraded": false},
            "notice": "已核对核心条款",
            "resumed": false
          }
        }
        """#
        let activity = try JSONDecoder().decode(AgentStreamEvent.self, from: Data(activityJSON.utf8))
        XCTAssertEqual(activity.work?.topic, "起草合同审查报告")
        XCTAssertEqual(activity.work?.steps.first?.state, "received")
        XCTAssertEqual(activity.work?.artifacts.first?.artifactId, "art-1")
        XCTAssertEqual(activity.work?.renewal?.dates, ["2026-12-31"])

        let snapshotJSON = #"{"type":"ui_snapshot_request","request_id":"req-1","page":"case_detail","timeout_seconds":3}"#
        let snapshot = try JSONDecoder().decode(AgentStreamEvent.self, from: Data(snapshotJSON.utf8))
        XCTAssertEqual(snapshot.page, "case_detail")

        let citationsJSON = #"{"type":"citations","citations":[{"cite_no":1,"kind":"file","name":"附件.pdf","attachment_id":"att-99","text":"节选"}]}"#
        let citeEvent = try JSONDecoder().decode(AgentStreamEvent.self, from: Data(citationsJSON.utf8))
        XCTAssertEqual(citeEvent.citations?.first?.attachmentId, "att-99")
    }

    @MainActor
    func testNativeWebBridgeRelayTracksDirtyStateAndClearsOnLogout() {
        let relay = NativeWebBridgeRelay()
        relay.activeContext = WebActiveContextSnapshot(route: "/cases/7", caseId: 7, contractId: nil, subpath: "a.docx")
        relay.markOnlyOfficeDirty(ownerKind: "case", ownerId: 7, subpath: "a.docx", dirty: true)
        XCTAssertTrue(relay.isOnlyOfficeDirty(ownerKind: "case", ownerId: 7, subpath: "a.docx"))
        relay.markOnlyOfficeDirty(ownerKind: "case", ownerId: 7, subpath: "a.docx", dirty: false)
        XCTAssertFalse(relay.isOnlyOfficeDirty(ownerKind: "case", ownerId: 7, subpath: "a.docx"))

        relay.markOnlyOfficeDirty(ownerKind: "contract", ownerId: 3, subpath: "b.docx", dirty: true)
        relay.clearAccountState()
        XCTAssertNil(relay.activeContext)
        XCTAssertFalse(relay.isOnlyOfficeDirty(ownerKind: "contract", ownerId: 3, subpath: "b.docx"))
    }

    func testBotAndSkillCRUDPayloadsEncodeSnakeCase() throws {
        let bot = BotCreateRequest(
            name: "合同审查专员",
            agentKind: "pi",
            model: "kimi-2.6",
            scopeOrigin: "global",
            approvalTier: "normal",
            skills: ["contract-review"],
            instructions: "重点核对违约金上限"
        )
        let botData = try FachuanJSON.encoder().encode(bot)
        let botObj = try XCTUnwrap(JSONSerialization.jsonObject(with: botData) as? [String: Any])
        XCTAssertEqual(botObj["agent_kind"] as? String, "pi")
        XCTAssertEqual(botObj["scope_origin"] as? String, "global")
        XCTAssertEqual(botObj["approval_tier"] as? String, "normal")

        let skill = SkillUpdateRequest(
            title: "证据审查",
            description: "核对证据三性",
            body: "# 证据三性",
            version: 1
        )
        let skillData = try FachuanJSON.encoder().encode(skill)
        let skillObj = try XCTUnwrap(JSONSerialization.jsonObject(with: skillData) as? [String: Any])
        XCTAssertEqual(skillObj["title"] as? String, "证据审查")
        XCTAssertEqual(skillObj["body"] as? String, "# 证据三性")
    }
}

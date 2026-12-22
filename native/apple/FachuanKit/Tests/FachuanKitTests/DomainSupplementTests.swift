import XCTest
@testable import FachuanKit

final class DomainSupplementTests: XCTestCase {
    private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        try FachuanJSON.decoder().decode(T.self, from: Data(json.utf8))
    }

    func testDecodesBackgroundOut() throws {
        let json = """
        {"session_id":"s-1","running":1,"items":[
          {"kind":"agent_task","id":"t-1","label":"后台整理示例文档","status":"running","agent":"pi","started_at":"2026-12-20T09:00:00"}
        ]}
        """
        let out = try decode(BackgroundOut.self, json)
        XCTAssertEqual(out.sessionId, "s-1")
        XCTAssertEqual(out.running, 1)
        XCTAssertEqual(out.items.count, 1)
        XCTAssertEqual(out.items.first?.kind, "agent_task")
        XCTAssertEqual(out.items.first?.id, "t-1")
        XCTAssertEqual(out.items.first?.label, "后台整理示例文档")
        XCTAssertEqual(out.items.first?.status, "running")
        XCTAssertEqual(out.items.first?.agent, "pi")
        XCTAssertEqual(out.items.first?.startedAt, "2026-12-20T09:00:00")
    }

    func testDecodesSkillOut() throws {
        let json = """
        {"key":"skill:1","name":"example-skill","title":"示例技能","description":"示例说明","scope":"lawyer",
         "scope_weight":2,"source":"user","enabled":true,"editable":true,"version":3,"status":"active",
         "review_status":"pending","review_note":"示例备注","published_version":2,"has_unpublished_changes":true,
         "effective":true,"can_edit":true,"can_submit":true,"can_review":false,"can_archive":true,
         "can_restore":false,"can_promote":true}
        """
        let skill = try decode(SkillOut.self, json)
        XCTAssertEqual(skill.key, "skill:1")
        XCTAssertEqual(skill.name, "example-skill")
        XCTAssertEqual(skill.title, "示例技能")
        XCTAssertEqual(skill.scopeWeight, 2)
        XCTAssertEqual(skill.version, 3)
        XCTAssertEqual(skill.reviewStatus, "pending")
        XCTAssertEqual(skill.reviewNote, "示例备注")
        XCTAssertEqual(skill.publishedVersion, 2)
        XCTAssertTrue(skill.hasUnpublishedChanges)
        XCTAssertTrue(skill.canPromote)
        XCTAssertFalse(skill.canReview)

        let list = try decode(SkillListOut.self, """
        {"skills":[\(json)]}
        """)
        XCTAssertEqual(list.skills, [skill])
    }

    func testDecodesUsageSummary() throws {
        let json = """
        {"runs":10,"ok_runs":8,"error_runs":1,"cancelled_runs":1,"input_tokens":1000,"output_tokens":200,
         "total_tokens":1300,"cache_read_tokens":50,"cache_write_tokens":100,"cache_hit_rate":0.25,
         "tool_calls":7,"avg_duration_ms":1200.5,"error_rate":0.1,"month_tokens":9000,
         "budget_tokens":10000,"budget_warn":true}
        """
        let usage = try decode(UsageSummary.self, json)
        XCTAssertEqual(usage.runs, 10)
        XCTAssertEqual(usage.okRuns, 8)
        XCTAssertEqual(usage.errorRuns, 1)
        XCTAssertEqual(usage.cancelledRuns, 1)
        XCTAssertEqual(usage.totalTokens, 1300)
        XCTAssertEqual(usage.cacheHitRate, 0.25)
        XCTAssertEqual(usage.avgDurationMs, 1200.5)
        XCTAssertEqual(usage.errorRate, 0.1)
        XCTAssertEqual(usage.monthTokens, 9000)
        XCTAssertEqual(usage.budgetTokens, 10000)
        XCTAssertTrue(usage.budgetWarn)
    }

    func testDecodesFolderEntries() throws {
        let json = """
        {"browsable":true,"message":null,"path_display":"/示例案件/1-一审","subpath":"1-一审",
         "parent_subpath":"","folders":[{"name":"证据","subpath":"1-一审/证据"}],
         "files":[{"name":"示例合同.docx","subpath":"1-一审/示例合同.docx","size":2048,
                   "modified_at":"2026-12-20T09:00:00"}]}
        """
        let entries = try decode(FolderEntries.self, json)
        XCTAssertTrue(entries.browsable)
        XCTAssertNil(entries.message)
        XCTAssertEqual(entries.pathDisplay, "/示例案件/1-一审")
        XCTAssertEqual(entries.subpath, "1-一审")
        XCTAssertEqual(entries.parentSubpath, "")
        XCTAssertEqual(entries.folders, [FolderEntry(name: "证据", subpath: "1-一审/证据")])
        XCTAssertEqual(entries.files.first?.name, "示例合同.docx")
        XCTAssertEqual(entries.files.first?.size, 2048)
        XCTAssertEqual(entries.files.first?.modifiedAt, "2026-12-20T09:00:00")
    }

    func testDecodesGlobalSearchResult() throws {
        let json = """
        {"clients":[{"id":1,"title":"示例公司","subtitle":"示例客户","side":"","case_type":"","contract_name":""}],
         "cases":[{"id":2,"title":"示例案件","subtitle":"","side":"ours","case_type":"民事",
                   "contract_id":8,"contract_name":"示例合同"}],
         "contracts":[],"inbox":[],"court_sms":[],"contacts":[]}
        """
        let result = try decode(GlobalSearchResult.self, json)
        XCTAssertEqual(result.clients.first?.id, 1)
        XCTAssertEqual(result.clients.first?.title, "示例公司")
        XCTAssertEqual(result.cases.first?.side, "ours")
        XCTAssertEqual(result.cases.first?.caseType, "民事")
        XCTAssertEqual(result.cases.first?.contractId, 8)
        XCTAssertEqual(result.cases.first?.contractName, "示例合同")
        XCTAssertTrue(result.contracts.isEmpty)
        XCTAssertTrue(result.inbox.isEmpty)
        XCTAssertTrue(result.courtSms.isEmpty)
        XCTAssertTrue(result.contacts.isEmpty)
    }

    func testDecodesAgentTaskReceiptAndCancelReceipt() throws {
        let task = try decode(AgentTaskReceipt.self, """
        {"session_id":"s-1","task_id":"t-1","task_state":"queued","title":"示例任务"}
        """)
        XCTAssertEqual(task.sessionId, "s-1")
        XCTAssertEqual(task.taskId, "t-1")
        XCTAssertEqual(task.taskState, "queued")
        XCTAssertEqual(task.title, "示例任务")

        let cancel = try decode(TaskCancelReceipt.self, """
        {"success":true,"task_state":"cancelled","message":"示例取消"}
        """)
        XCTAssertTrue(cancel.success)
        XCTAssertEqual(cancel.taskState, "cancelled")
        XCTAssertEqual(cancel.message, "示例取消")
    }

    func testDecodesAttachmentReceiptWithRefFields() throws {
        let json = """
        {"attachment_id":"att-1","filename":"示例合同.docx","size":2048,"mime":"application/msword",
         "ref_owner_kind":"contract","ref_contract_id":8,"ref_subpath":"1-一审/示例合同.docx"}
        """
        let receipt = try decode(AttachmentReceipt.self, json)
        XCTAssertEqual(receipt.attachmentId, "att-1")
        XCTAssertEqual(receipt.refOwnerKind, "contract")
        XCTAssertEqual(receipt.refContractId, 8)
        XCTAssertEqual(receipt.refSubpath, "1-一审/示例合同.docx")

        let upload = try decode(AttachmentReceipt.self, """
        {"attachment_id":"att-2","filename":"示例.txt","size":10,"mime":"text/plain"}
        """)
        XCTAssertNil(upload.refOwnerKind)
        XCTAssertNil(upload.refContractId)
        XCTAssertNil(upload.refSubpath)

        XCTAssertEqual(
            AttachmentReceipt(attachmentId: "att-3", filename: "示例.txt", size: 10, mime: "text/plain").refSubpath,
            nil
        )
    }
}

import XCTest
@testable import FachuanKit

/// 附件上传回执契约回归（审计 mac-bot-audit-2026-12-26 §2 P0-1）：
/// 后端 Ninja 按响应模型序列化会为未传字段补默认值。旧版 `AttachmentOut` 的
/// `ref_owner_kind` 默认 `"contract"`、`ref_subpath` 默认 `""`，导致每个普通上传回执都是
/// `{"ref_owner_kind":"contract","ref_contract_id":null,"ref_subpath":""}` 的「半引用型」；
/// 原生旧引用判定只要三字段任一非 nil 就进文件夹引用分支，随后因 `refContractId == nil` 抛
/// 「无法确认附件归属，草稿已保留。」——所有附件上传必失败。
///
/// 本文件从「后端实况 JSON」出发锁死两条防线：
/// 1. 后端修复后（三字段均为 null / 缺省）必须走上传附件块；
/// 2. 即使收到旧后端的半引用型回执，Swift 也必须按上传处理（对齐 Android `isFolderRef` 三非空）；
/// 3. 三项齐全的真正引用型回执仍走 `Mention.refBlock`，且跨归属校验照旧生效。
final class AttachmentReceiptContractTests: XCTestCase {
    private func decode(_ json: String) throws -> AttachmentReceipt {
        try FachuanJSON.decoder().decode(AttachmentReceipt.self, from: Data(json.utf8))
    }

    private let contractScope = SessionScope(kind: .contract, refId: 1, title: "示例合同")
    private let caseScope = SessionScope(kind: .caseGroup, refId: 1, title: "示例案件")

    // MARK: - 后端实况：上传型回执不抛错，产出上传附件块

    /// 审计实测的旧后端 JSON 原文（半引用型残迹）——修复前后端实况就是这一串。
    func testLegacyBackendUploadReceiptWithDefaultRefFieldsProducesUploadBlock() throws {
        let receipt = try decode("""
        {"attachment_id":"abc-123","filename":"x.pdf","size":10,"mime":"application/pdf",
         "ref_owner_kind":"contract","ref_contract_id":null,"ref_subpath":""}
        """)
        XCTAssertEqual(receipt.attachmentId, "abc-123")
        XCTAssertEqual(receipt.refOwnerKind, "contract")
        XCTAssertNil(receipt.refContractId)
        XCTAssertEqual(receipt.refSubpath, "")

        let block = try OutgoingBuilder.attachmentBlock(receipt, scope: contractScope)
        XCTAssertEqual(block, "[已上传附件：x.pdf (attachment_id=abc-123)]")
        XCTAssertFalse(block.contains("已引用文件"))
    }

    /// 修复后的后端实况：三个引用字段序列化为 null（或整段省略），同样走上传附件块。
    func testFixedBackendUploadReceiptWithNullRefFieldsProducesUploadBlock() throws {
        let explicitNulls = try decode("""
        {"attachment_id":"abc-123","filename":"x.pdf","size":10,"mime":"application/pdf",
         "ref_owner_kind":null,"ref_contract_id":null,"ref_subpath":null}
        """)
        XCTAssertNil(explicitNulls.refOwnerKind)
        XCTAssertNil(explicitNulls.refContractId)
        XCTAssertNil(explicitNulls.refSubpath)
        XCTAssertEqual(
            try OutgoingBuilder.attachmentBlock(explicitNulls, scope: caseScope),
            "[已上传附件：x.pdf (attachment_id=abc-123)]"
        )

        let omitted = try decode("""
        {"attachment_id":"abc-124","filename":"y.docx","size":20,"mime":"application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
        """)
        XCTAssertNil(omitted.refOwnerKind)
        XCTAssertNil(omitted.refContractId)
        XCTAssertNil(omitted.refSubpath)
        XCTAssertEqual(
            try OutgoingBuilder.attachmentBlock(omitted, scope: caseScope),
            "[已上传附件：y.docx (attachment_id=abc-124)]"
        )
    }

    // MARK: - 边界：任一项为空/缺失都不算引用型（对齐 Android 三非空）

    func testEmptyRefOwnerKindFallsBackToUploadBlock() throws {
        // 旧 Schema 把 ref_owner_kind 改成 str | None 前，客户端也可能收到空串。
        let receipt = try decode("""
        {"attachment_id":"abc-123","filename":"x.pdf","size":10,"mime":"application/pdf",
         "ref_owner_kind":"","ref_contract_id":8,"ref_subpath":"1-一审/x.pdf"}
        """)
        XCTAssertEqual(
            try OutgoingBuilder.attachmentBlock(receipt, scope: contractScope),
            "[已上传附件：x.pdf (attachment_id=abc-123)]"
        )
    }

    func testMissingContractIdFallsBackToUploadBlock() throws {
        let receipt = try decode("""
        {"attachment_id":"abc-123","filename":"x.pdf","size":10,"mime":"application/pdf",
         "ref_owner_kind":"contract","ref_subpath":"1-一审/x.pdf"}
        """)
        XCTAssertNil(receipt.refContractId)
        XCTAssertEqual(
            try OutgoingBuilder.attachmentBlock(receipt, scope: contractScope),
            "[已上传附件：x.pdf (attachment_id=abc-123)]"
        )
    }

    func testEmptySubpathFallsBackToUploadBlock() throws {
        let receipt = try decode("""
        {"attachment_id":"abc-123","filename":"x.pdf","size":10,"mime":"application/pdf",
         "ref_owner_kind":"contract","ref_contract_id":8,"ref_subpath":""}
        """)
        XCTAssertEqual(
            try OutgoingBuilder.attachmentBlock(receipt, scope: contractScope),
            "[已上传附件：x.pdf (attachment_id=abc-123)]"
        )
    }

    func testMissingSubpathFallsBackToUploadBlock() throws {
        let receipt = try decode("""
        {"attachment_id":"abc-123","filename":"x.pdf","size":10,"mime":"application/pdf",
         "ref_owner_kind":"contract","ref_contract_id":8}
        """)
        XCTAssertNil(receipt.refSubpath)
        XCTAssertEqual(
            try OutgoingBuilder.attachmentBlock(receipt, scope: contractScope),
            "[已上传附件：x.pdf (attachment_id=abc-123)]"
        )
    }

    // MARK: - 真正引用型（三项齐全）仍走 Mention.refBlock，校验不放松

    func testCompleteFolderRefReceiptStillUsesRefBlock() throws {
        let receipt = try decode("""
        {"attachment_id":"ref-1","filename":"x.pdf","size":10,"mime":"application/pdf",
         "ref_owner_kind":"contract","ref_contract_id":8,"ref_subpath":"1-一审/x.pdf"}
        """)
        let block = try OutgoingBuilder.attachmentBlock(receipt, scope: SessionScope(kind: .contract, refId: 8))
        XCTAssertEqual(
            block,
            "[已引用文件：x.pdf (attachment_id=ref-1, contract_id=8, subpath=\"1-一审/x.pdf\")]"
        )
    }

    func testCompleteCaseFolderRefReceiptUsesCaseIdKey() throws {
        let receipt = try decode("""
        {"attachment_id":"ref-2","filename":"x.pdf","size":10,"mime":"application/pdf",
         "ref_owner_kind":"case","ref_contract_id":42,"ref_subpath":"2-证据/x.pdf"}
        """)
        let block = try OutgoingBuilder.attachmentBlock(receipt, scope: SessionScope(kind: .caseGroup, refId: 42))
        XCTAssertEqual(
            block,
            "[已引用文件：x.pdf (attachment_id=ref-2, case_id=42, subpath=\"2-证据/x.pdf\")]"
        )
    }

    func testCompleteFolderRefReceiptStillRejectsForeignScope() throws {
        let receipt = try decode("""
        {"attachment_id":"ref-3","filename":"x.pdf","size":10,"mime":"application/pdf",
         "ref_owner_kind":"contract","ref_contract_id":99,"ref_subpath":"1-一审/x.pdf"}
        """)
        XCTAssertThrowsError(try OutgoingBuilder.attachmentBlock(receipt, scope: contractScope)) { error in
            XCTAssertTrue(error.localizedDescription.contains("暂不支持跨业务引用"))
        }
    }

    func testCompleteFolderRefReceiptStillRejectsEscapeSubpath() throws {
        let receipt = try decode("""
        {"attachment_id":"ref-4","filename":"x.pdf","size":10,"mime":"application/pdf",
         "ref_owner_kind":"contract","ref_contract_id":8,"ref_subpath":"../x.pdf"}
        """)
        XCTAssertThrowsError(try OutgoingBuilder.attachmentBlock(receipt, scope: SessionScope(kind: .contract, refId: 8))) { error in
            XCTAssertTrue(error.localizedDescription.contains("引用缺少有效来源"))
        }
    }

    // MARK: - 无效 attachment_id 仍拒绝（防御不放松）

    func testInvalidAttachmentIdStillRejected() throws {
        let receipt = try decode("""
        {"attachment_id":"bad id!","filename":"x.pdf","size":10,"mime":"application/pdf",
         "ref_owner_kind":"contract","ref_contract_id":null,"ref_subpath":""}
        """)
        XCTAssertThrowsError(try OutgoingBuilder.attachmentBlock(receipt, scope: contractScope)) { error in
            XCTAssertTrue(error.localizedDescription.contains("未收到有效的附件回执"))
        }
    }

    // MARK: - 整条消息组装：上传型回执在旧代码里必抛，现在必须产出上传附件块

    func testMessageAssemblyWithLegacyUploadReceiptProducesUploadBlock() throws {
        var draft = ComposerDraft()
        let file = OutgoingAttachment(id: "file-1", filename: "x.pdf", mime: "application/pdf",
                                      data: Data("pdf".utf8))
        draft.text = "请看附件"
        draft.attachments = [DraftAttachment(file)]
        let owner = DraftOwner(
            selection: SelectionEpoch(key: draft.key, login: UUID(), generation: UUID()),
            editorID: UUID()
        )
        let intent = SendIntent(owner: owner, revision: draft.revision, mode: .message, targetRun: nil)
        let snapshot = SendSnapshot(intent: intent, draft: draft, scope: contractScope, agents: [])
        let receipt = try decode("""
        {"attachment_id":"abc-123","filename":"x.pdf","size":10,"mime":"application/pdf",
         "ref_owner_kind":"contract","ref_contract_id":null,"ref_subpath":""}
        """)

        let body = try OutgoingBuilder.message(snapshot, receipts: [file.id: receipt])
        XCTAssertTrue(body.contains("请看附件"))
        XCTAssertTrue(body.contains("[已上传附件：x.pdf (attachment_id=abc-123)]"))
        XCTAssertFalse(body.contains("已引用文件"))
    }
}

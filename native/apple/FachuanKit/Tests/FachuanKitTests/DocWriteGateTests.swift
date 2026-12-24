import XCTest
import SwiftUI
@testable import FachuanKit
@testable import FachuanKitUI

final class DocWriteGateTests: XCTestCase {
    private func validPreflight(
        ownerKind: String = "contract",
        ownerID: Int = 8,
        subpath: String = "1-一审/示例采购合同.docx",
        baseMtime: Double? = 1_734_000_000,
        candidateVersion: Int? = 3,
        adoptedCount: Int = 2,
        unadoptedCount: Int = 1,
        conflictCount: Int = 0,
        mirrorToCanvas: Bool = false,
        hasCanvasHolder: Bool = false,
        formatSupported: Bool = true
    ) -> WritePreflight {
        WritePreflight(
            ownerKind: ownerKind,
            ownerID: ownerID,
            subpath: subpath,
            baseMtime: baseMtime,
            candidateVersion: candidateVersion,
            adoptedCount: adoptedCount,
            unadoptedCount: unadoptedCount,
            conflictCount: conflictCount,
            mirrorToCanvas: mirrorToCanvas,
            hasCanvasHolder: hasCanvasHolder,
            formatSupported: formatSupported
        )
    }

    // MARK: - WritePreflight

    func testWriteBackDefaultsOffAndValidPreflightIsBlockedUntilExplicitlyEnabled() {
        XCTAssertFalse(DocWriteSettings().writeBackEnabled)
        XCTAssertFalse(DocWriteSettings.disabled.writeBackEnabled)
        XCTAssertTrue(DocWriteSettings.enabled.writeBackEnabled)

        let preflight = validPreflight()
        let defaultDecision = preflight.evaluate()
        XCTAssertFalse(defaultDecision.isAllowed)
        XCTAssertEqual(defaultDecision.blockReasons, [.writeBackDisabled])
        XCTAssertTrue(defaultDecision.message?.contains("默认关闭") == true)
        XCTAssertEqual(preflight.evaluate(settings: .enabled), .allowed)
    }

    func testWritePreflightAllowsWhenEnabledAndEveryAnchorAndVersionIsPresent() {
        let preflight = validPreflight(mirrorToCanvas: true, hasCanvasHolder: true)
        let decision = preflight.evaluate(settings: .enabled)
        XCTAssertEqual(decision, .allowed)
        XCTAssertNil(decision.message)
        XCTAssertEqual(preflight.adoptedCount, 2)
        XCTAssertEqual(preflight.unadoptedCount, 1)
        XCTAssertEqual(preflight.filename, "示例采购合同.docx")
    }

    func testMissingCandidateVersionBlocks() {
        for version in [nil, 0, -1] as [Int?] {
            let decision = validPreflight(candidateVersion: version).evaluate(settings: .enabled)
            XCTAssertFalse(decision.isAllowed, "缺少候选稿版本必须阻断: \(String(describing: version))")
            XCTAssertTrue(decision.blockReasons.contains(.missingCandidateVersion))
        }
    }

    func testConflictsBlock() {
        let decision = validPreflight(conflictCount: 2).evaluate(settings: .enabled)
        XCTAssertFalse(decision.isAllowed)
        XCTAssertEqual(decision.blockReasons, [.conflictsPresent])
        XCTAssertTrue(decision.message?.contains("冲突") == true)
    }

    func testMissingFileAnchorBlocks() {
        let noOwner = validPreflight(ownerID: 0).evaluate(settings: .enabled)
        let blankPath = validPreflight(subpath: "   ").evaluate(settings: .enabled)
        let unsupportedKind = validPreflight(ownerKind: "demo").evaluate(settings: .enabled)
        let traversal = validPreflight(subpath: "../合同.docx").evaluate(settings: .enabled)
        for decision in [noOwner, blankPath, unsupportedKind, traversal] {
            XCTAssertFalse(decision.isAllowed)
            XCTAssertTrue(decision.blockReasons.contains(.missingFileAnchor))
        }

        let noMtime = validPreflight(baseMtime: nil).evaluate(settings: .enabled)
        XCTAssertEqual(noMtime.blockReasons, [.missingBaseMtime])
    }

    func testUnsupportedFormatBlocks() {
        let decision = validPreflight(formatSupported: false).evaluate(settings: .enabled)
        XCTAssertEqual(decision.blockReasons, [.formatUnsupported])
        XCTAssertFalse(decision.isAllowed)
    }

    func testCanvasMirrorWithoutHeldCanvasBlocksButPlainDiskWriteStaysAllowed() {
        let unverifiable = validPreflight(mirrorToCanvas: true, hasCanvasHolder: false).evaluate(settings: .enabled)
        XCTAssertEqual(unverifiable.blockReasons, [.canvasMirrorUnverifiable])
        XCTAssertFalse(unverifiable.isAllowed)

        XCTAssertEqual(validPreflight(mirrorToCanvas: true, hasCanvasHolder: true).evaluate(settings: .enabled), .allowed)
        XCTAssertEqual(validPreflight(mirrorToCanvas: false, hasCanvasHolder: false).evaluate(settings: .enabled), .allowed)
        XCTAssertEqual(validPreflight(mirrorToCanvas: false, hasCanvasHolder: true).evaluate(settings: .enabled), .allowed)
    }

    func testPreflightCollectsAllBlockReasonsWhenNothingIsProvable() {
        let preflight = WritePreflight(
            ownerKind: "demo",
            ownerID: 0,
            subpath: "",
            baseMtime: nil,
            candidateVersion: nil,
            adoptedCount: 0,
            unadoptedCount: 0,
            conflictCount: 1,
            mirrorToCanvas: true,
            hasCanvasHolder: false,
            formatSupported: false
        )
        let decision = preflight.evaluate()
        XCTAssertFalse(decision.isAllowed)
        XCTAssertEqual(decision.blockReasons, [
            .writeBackDisabled,
            .missingFileAnchor,
            .missingBaseMtime,
            .missingCandidateVersion,
            .conflictsPresent,
            .formatUnsupported,
            .canvasMirrorUnverifiable,
        ])
    }

    // MARK: - WriteReceiptInterpreter

    func testAppliedDiskReceiptIsWritten() {
        let outcome = WriteReceiptInterpreter.interpret(WriteReceipt(applied: true))
        XCTAssertEqual(outcome, .written)
        XCTAssertEqual(outcome.title, "已写入")
        XCTAssertTrue(outcome.isConfirmedWrite)
        XCTAssertTrue(outcome.isDiskWriteConfirmed)
    }

    func testDiskReceiptWithMirrorAwaitsEditorProcessing() {
        let outcome = WriteReceiptInterpreter.interpret(
            WriteReceipt(applied: true, mode: "disk", wroteDisk: true, mirrorToCanvas: true)
        )
        XCTAssertEqual(outcome, .awaitingEditor)
        XCTAssertEqual(outcome.title, "等待编辑器处理")
        XCTAssertFalse(outcome.isConfirmedWrite)
        XCTAssertTrue(outcome.isDiskWriteConfirmed)
    }

    func testCanvasOnlyReceiptIsNeverReportedAsWritten() {
        let outcome = WriteReceiptInterpreter.interpret(
            WriteReceipt(applied: false, mode: "canvas", wroteDisk: false, mirrorToCanvas: false)
        )
        XCTAssertEqual(outcome, .canvasOnly)
        XCTAssertEqual(outcome.title, "仅画布")
        XCTAssertFalse(outcome.isConfirmedWrite)
        XCTAssertFalse(outcome.isDiskWriteConfirmed)
        XCTAssertTrue(outcome.message.contains("未写入磁盘"))

        // mirror 标记或 previous_seq 参数差异不能把仅画布升级成成功。
        let withMirrorFlag = WriteReceiptInterpreter.interpret(
            WriteReceipt(applied: false, mode: "canvas", wroteDisk: false, mirrorToCanvas: true)
        )
        XCTAssertEqual(withMirrorFlag, .canvasOnly)
        let contradictorySeq = WriteReceiptInterpreter.interpret(
            WriteReceipt(applied: false, mode: "canvas", wroteDisk: false, previousSeq: 4)
        )
        XCTAssertEqual(contradictorySeq, .needsVerification)
    }

    func testCanvasReceiptWithReasonIsFailure() {
        let outcome = WriteReceiptInterpreter.interpret(
            WriteReceipt(applied: false, mode: "canvas", wroteDisk: false, reason: "插件未握手")
        )
        XCTAssertEqual(outcome, .failed(reason: "插件未握手"))
        XCTAssertEqual(outcome.title, "失败")
        XCTAssertTrue(outcome.message.contains("插件未握手"))
    }

    func testHTTP200NeverProvesSuccessByItself() {
        let explicitFailure = WriteReceiptInterpreter.interpret(
            WriteReceipt(applied: false, mode: "disk", wroteDisk: true, reason: "找不到原文", httpStatus: 200)
        )
        XCTAssertEqual(explicitFailure, .failed(reason: "找不到原文"))

        let ambiguous = WriteReceiptInterpreter.interpret(
            WriteReceipt(applied: false, mode: "disk", wroteDisk: true, httpStatus: 200)
        )
        XCTAssertEqual(ambiguous, .needsVerification)

        let successClaimWithServerError = WriteReceiptInterpreter.interpret(
            WriteReceipt(applied: true, mode: "disk", wroteDisk: true, httpStatus: 500)
        )
        XCTAssertEqual(successClaimWithServerError, .needsVerification)
    }

    func testPreviousSeqAloneDoesNotProveSuccessAndMustBeConsistent() {
        let seqOnly = WriteReceiptInterpreter.interpret(
            WriteReceipt(applied: false, mode: "disk", wroteDisk: true, previousSeq: 7, httpStatus: 200)
        )
        XCTAssertEqual(seqOnly, .needsVerification)

        let negative = WriteReceiptInterpreter.interpret(
            WriteReceipt(applied: true, mode: "disk", wroteDisk: true, previousSeq: -1)
        )
        XCTAssertEqual(negative, .needsVerification)

        let valid = WriteReceiptInterpreter.interpret(
            WriteReceipt(applied: true, mode: "disk", wroteDisk: true, previousSeq: 7)
        )
        XCTAssertEqual(valid, .written)
    }

    func testWriteReceiptFromHTTPResponseCarriesStatusWithoutChangingVerdict() throws {
        let json = #"{"applied":true,"mode":"disk","wrote_disk":true,"mirror_to_canvas":false,"reason":""}"#
        let response = try FachuanJSON.decoder().decode(DocApplyResponse.self, from: Data(json.utf8))

        let ok = WriteReceipt(response: response, httpStatus: 200)
        XCTAssertEqual(ok.httpStatus, 200)
        XCTAssertNil(ok.previousSeq, "previous_seq 尚未由后端写回接口返回")
        XCTAssertEqual(WriteReceiptInterpreter.interpret(ok), .written)

        let wrapped = DocApplyHTTPResponse(response: response, httpStatus: 201)
        XCTAssertEqual(wrapped.httpStatus, 201)
        XCTAssertEqual(wrapped.response, response)

        // HTTP 状态进入回执后仍按原判据：200 不证明成功、500 也不能被 applied=true 掩盖。
        let failed = WriteReceipt(response: response, httpStatus: 500)
        XCTAssertEqual(WriteReceiptInterpreter.interpret(failed), .needsVerification)

        // DocApplySpanOut 没有 wrote_disk：沿用旧口径 wroteDisk ?? applied。
        let spanJSON = #"{"applied":true,"mode":"disk","reason":"","candidates":1,"how":"unique","rev_ids":[5],"file_url":"/file","mirror_to_canvas":true}"#
        let span = try FachuanJSON.decoder().decode(DocApplyResponse.self, from: Data(spanJSON.utf8))
        let spanReceipt = WriteReceipt(response: span, httpStatus: 201)
        XCTAssertTrue(spanReceipt.wroteDisk)
        XCTAssertTrue(spanReceipt.mirrorToCanvas)
        XCTAssertEqual(spanReceipt.httpStatus, 201)
        XCTAssertEqual(WriteReceiptInterpreter.interpret(spanReceipt), .awaitingEditor)
    }

    func testReceiptDecodesSnakeCaseAndDefaults() throws {
        // 真实网络路径走 `FachuanJSON.decoder()`（.convertFromSnakeCase）；
        // 用裸 JSONDecoder 测会把 CodingKeys rawValue 写错的 bug 漏过去。
        let canvasJSON = #"{"applied":false,"mode":"canvas","wrote_disk":false,"mirror_to_canvas":false,"previous_seq":0}"#
        let canvas = try FachuanJSON.decoder().decode(WriteReceipt.self, from: Data(canvasJSON.utf8))
        XCTAssertFalse(canvas.applied)
        XCTAssertEqual(canvas.mode, "canvas")
        XCTAssertFalse(canvas.wroteDisk)
        XCTAssertEqual(canvas.previousSeq, 0)
        XCTAssertEqual(WriteReceiptInterpreter.interpret(canvas), .canvasOnly)

        let diskJSON = #"{"applied":true,"mode":"disk","wrote_disk":true,"mirror_to_canvas":true,"previous_seq":7,"reason":""}"#
        let disk = try FachuanJSON.decoder().decode(WriteReceipt.self, from: Data(diskJSON.utf8))
        XCTAssertTrue(disk.applied)
        XCTAssertTrue(disk.wroteDisk)
        XCTAssertTrue(disk.mirrorToCanvas)
        XCTAssertEqual(disk.previousSeq, 7)
        XCTAssertEqual(WriteReceiptInterpreter.interpret(disk), .awaitingEditor)

        // 关键矛盾回执：`applied=true` 但 `wrote_disk=false` 必须解成 false，不能回落默认值 true。
        let contradictory = try FachuanJSON.decoder().decode(
            WriteReceipt.self,
            from: Data(#"{"applied":true,"mode":"disk","wrote_disk":false}"#.utf8)
        )
        XCTAssertFalse(contradictory.wroteDisk, "wrote_disk=false 不能被默认值覆盖成 true")
        XCTAssertEqual(WriteReceiptInterpreter.interpret(contradictory), .needsVerification)

        let minimal = try FachuanJSON.decoder().decode(WriteReceipt.self, from: Data(#"{"applied":true}"#.utf8))
        XCTAssertEqual(minimal.mode, "disk")
        XCTAssertTrue(minimal.wroteDisk)
        XCTAssertFalse(minimal.mirrorToCanvas)
        XCTAssertNil(minimal.previousSeq)
        XCTAssertNil(minimal.httpStatus, "响应体不含 http_status，解码器恒置 nil；状态码由传输层补传")
        XCTAssertEqual(WriteReceiptInterpreter.interpret(minimal), .written)
    }

    // MARK: - SnapshotTimelineModel

    func testSnapshotMetadataDecodesWithoutCarryingDocumentBody() throws {
        let json = #"""
        {
          "seq": 3,
          "sha256": "\u0061bcdef1234567890abcdef",
          "size": 2048,
          "reason": "ai_rewrite",
          "actor_kind": "ai",
          "actor_id": 9,
          "created_at": "2026-12-20T10:00:00Z",
          "content": "正文不应该进入时间线"
        }
        """#
        let snapshot = try FachuanJSON.decoder().decode(SnapshotMetadata.self, from: Data(json.utf8))
        XCTAssertEqual(snapshot.seq, 3)
        let expectedShort = "abcdef123456" // pragma: allowlist secret
        XCTAssertEqual(snapshot.shortSHA, expectedShort)
        XCTAssertEqual(snapshot.actorKind, "ai")
        XCTAssertEqual(snapshot.actorID, 9, "actor_id 在 convertFromSnakeCase 下必须解到 actorID")
        XCTAssertEqual(snapshot.createdAt, "2026-12-20T10:00:00Z")
        XCTAssertEqual(snapshot.size, 2048)
        XCTAssertEqual(snapshot.reason, "ai_rewrite")
        XCTAssertTrue(snapshot.isMetadataOnly)
        XCTAssertTrue(snapshot.summaryText.contains("v3"))
        XCTAssertTrue(snapshot.summaryText.contains("ai_rewrite"))
        XCTAssertFalse(snapshot.summaryText.contains("正文不应该进入时间线"))

        let timeline = SnapshotTimelineModel(snapshots: [snapshot])
        XCTAssertTrue(timeline.isMetadataOnly)
        XCTAssertEqual(timeline.newestSeq, 3)
        XCTAssertEqual(timeline.currentSeq, 3)
    }

    func testCompareIsParagraphLevelSummaryNotFullTextDiff() throws {
        let json = #"""
        {
          "found": true,
          "seq": 2,
          "total_paragraphs": 12,
          "changed_paragraphs": 2,
          "unchanged": false,
          "changed_indices": [1, 4],
          "old_sha256": "aaaa"
        }
        """#
        let compare = try FachuanJSON.decoder().decode(SnapshotCompare.self, from: Data(json.utf8))
        XCTAssertTrue(compare.found)
        XCTAssertTrue(compare.isParagraphLevelOnly)
        XCTAssertEqual(compare.changedIndices, [1, 4])
        XCTAssertEqual(compare.totalParagraphs, 12)
        XCTAssertEqual(compare.changedParagraphs, 2)
        XCTAssertFalse(compare.unchanged)
        XCTAssertEqual(compare.oldSHA256, "aaaa")
        XCTAssertTrue(compare.summaryText.contains("段落级对照"))
        XCTAssertFalse(compare.summaryText.contains("全文"))
        XCTAssertTrue(compare.summaryText.contains("12"))
        XCTAssertTrue(compare.summaryText.contains("2"))

        let missing = SnapshotCompare(found: false, reason: "快照不存在")
        XCTAssertTrue(missing.summaryText.contains("无法对照"))
        XCTAssertTrue(missing.summaryText.contains("快照不存在"))
    }

    func testMissingConcurrencyProtectionKeepsTimelineReadOnly() {
        let timeline = SnapshotTimelineModel(snapshots: [
            SnapshotMetadata(seq: 3, sha256: "ccc"),
            SnapshotMetadata(seq: 2, sha256: "bbb"),
            SnapshotMetadata(seq: 1, sha256: "aaa"),
        ])
        XCTAssertTrue(timeline.isReadOnly(concurrencyProtected: false))
        XCTAssertFalse(timeline.isReadOnly(concurrencyProtected: true))

        let blocked = timeline.restorePlan(for: 2, concurrencyProtected: false)
        XCTAssertFalse(blocked.canRestore)
        XCTAssertEqual(blocked, .readOnly(reason: "缺少并发保护：版本时间线保持只读，不能恢复。"))
        XCTAssertEqual(timeline.restorePlan(for: 2, concurrencyProtected: true), .ready(seq: 2))
        XCTAssertEqual(timeline.restorePlan(for: 99, concurrencyProtected: true), .unavailable(reason: "找不到第 99 版快照。"))
    }

    func testSnapshotRestoreReceiptDecodesSnakeCaseUnderFachuanJSON() throws {
        let json = #"{"restored":true,"reason":"","seq":2,"sha256":"bbbb","previous_seq":4}"#
        let receipt = try FachuanJSON.decoder().decode(SnapshotRestoreReceipt.self, from: Data(json.utf8))
        XCTAssertTrue(receipt.restored)
        XCTAssertEqual(receipt.seq, 2)
        XCTAssertEqual(receipt.sha256, "bbbb")
        XCTAssertEqual(receipt.previousSeq, 4, "previous_seq 不能被默认 0 吞掉")

        let itemsJSON = #"{"items":[{"seq":5,"sha256":"cccc","size":10,"reason":"restore","actor_kind":"human","actor_id":3,"created_at":"2026-12-20T11:00:00Z"}]}"#
        let list = try FachuanJSON.decoder().decode(DocSnapshotListResponse.self, from: Data(itemsJSON.utf8))
        XCTAssertEqual(list.items.count, 1)
        XCTAssertEqual(list.items.first?.actorID, 3)
        XCTAssertEqual(list.items.first?.actorKind, "human")

        let compareJSON = #"{"found":true,"reason":"","seq":5,"total_paragraphs":4,"changed_paragraphs":1,"unchanged":false,"changed_indices":[2],"old_sha256":""}"#
        let compare = try FachuanJSON.decoder().decode(DocCompareResponse.self, from: Data(compareJSON.utf8))
        XCTAssertEqual(compare.changedIndices, [2])
        XCTAssertEqual(compare.totalParagraphs, 4)

        let restoreJSON = #"{"restored":true,"reason":"","seq":1,"sha256":"dddd","previous_seq":6}"#
        let restore = try FachuanJSON.decoder().decode(DocRestoreResponse.self, from: Data(restoreJSON.utf8))
        XCTAssertEqual(restore.previousSeq, 6)
        XCTAssertEqual(restore.seq, 1)
    }

    func testDocApplyResponseDecodesRealBackendShapes() throws {
        // DocWriteResultOut: rev_ids/comment_ids 是 int 数组，failures/patches 是 dict 数组。
        let batchJSON = #"{"applied":true,"mode":"disk","reason":"","failed_index":null,"count":2,"rev_ids":[11,12],"comment_ids":[21],"failures":[{"index":0,"reason":"x"}],"author":"ai","file_url":"/api/v1/contracts/8/folder-file?subpath=a.docx","mirror_to_canvas":false,"patches":[{"selection":"a","suggested":"b"}],"wrote_disk":true}"#
        let batch = try FachuanJSON.decoder().decode(DocApplyResponse.self, from: Data(batchJSON.utf8))
        XCTAssertTrue(batch.applied)
        XCTAssertEqual(batch.revIds, [11, 12])
        XCTAssertEqual(batch.commentIds, [21])
        XCTAssertEqual(batch.failures?.count, 1)
        XCTAssertEqual(batch.patches?.count, 1)
        XCTAssertEqual(batch.count, 2)
        XCTAssertEqual(batch.wroteDisk, true)
        XCTAssertEqual(batch.fileUrl, "/api/v1/contracts/8/folder-file?subpath=a.docx")
        XCTAssertEqual(batch.mirrorToCanvas, false)

        // DocApplySpanOut 没有 wrote_disk / comment_ids / failures / patches 字段。
        let spanJSON = #"{"applied":true,"mode":"disk","reason":"","candidates":1,"how":"unique","author":"ai","rev_ids":[5],"file_url":"/file","mirror_to_canvas":true}"#
        let span = try FachuanJSON.decoder().decode(DocApplyResponse.self, from: Data(spanJSON.utf8))
        XCTAssertTrue(span.applied)
        XCTAssertEqual(span.revIds, [5])
        XCTAssertNil(span.wroteDisk)
        XCTAssertEqual(span.mirrorToCanvas, true)
        XCTAssertEqual(span.candidates, 1)
        XCTAssertEqual(span.how, "unique")

        let failed = try FachuanJSON.decoder().decode(
            DocApplyResponse.self,
            from: Data(#"{"applied":false,"mode":"disk","reason":"原文不唯一","failures":[{"index":1,"reason":"not found"}]}"#.utf8)
        )
        XCTAssertFalse(failed.applied)
        XCTAssertEqual(failed.reason, "原文不唯一")
        XCTAssertEqual(failed.failures?.first?.objectValue?["reason"]?.stringValue, "not found")
    }

    func testWritePreflightRejectsRawPathWithWhitespaceOrBackslash() {
        XCTAssertFalse(validPreflight(subpath: " 一审/合同.docx").hasFileAnchor)
        XCTAssertFalse(validPreflight(subpath: "一审/合同.docx ").hasFileAnchor)
        XCTAssertFalse(validPreflight(subpath: "一审\\合同.docx").hasFileAnchor)
        XCTAssertTrue(validPreflight(subpath: "一审/合同.docx").hasFileAnchor)
    }

    func testRestorePlanIsIndependentFromWithdrawDecision() {
        let timeline = SnapshotTimelineModel(snapshots: [
            SnapshotMetadata(seq: 3, sha256: "ccc"),
            SnapshotMetadata(seq: 2, sha256: "bbb"),
        ])
        XCTAssertFalse(timeline.restoreDependsOnWithdrawDecision)
        // 没有撤回/采纳状态参与，单独就能得到恢复计划。
        XCTAssertEqual(timeline.restorePlan(for: 2, concurrencyProtected: true), .ready(seq: 2))
    }

    func testSuccessfulRestoreExposesPreviousSeqAsRecoverableTarget() {
        let timeline = SnapshotTimelineModel(snapshots: [
            SnapshotMetadata(seq: 3, sha256: "ccc"),
            SnapshotMetadata(seq: 2, sha256: "bbb"),
        ])
        let receipt = SnapshotRestoreReceipt(restored: true, seq: 2, sha256: "bbb", previousSeq: 4)
        let updated = timeline.applyingRestoreReceipt(receipt)

        XCTAssertEqual(updated.currentSeq, 2)
        XCTAssertEqual(updated.recoverySeq, 4)
        XCTAssertEqual(updated.lastRestore, receipt)
        XCTAssertEqual(updated.recoveryRestorePlan(concurrencyProtected: true), .ready(seq: 4))
        XCTAssertFalse(updated.recoveryRestorePlan(concurrencyProtected: false).canRestore)
    }

    func testFailedRestoreKeepsOriginalDocumentTimelineAndRecovery() {
        let snapshots = [
            SnapshotMetadata(seq: 3, sha256: "ccc"),
            SnapshotMetadata(seq: 2, sha256: "bbb"),
            SnapshotMetadata(seq: 1, sha256: "aaa"),
        ]
        let timeline = SnapshotTimelineModel(snapshots: snapshots, currentSeq: 3, recoverySeq: 4)
        let failed = SnapshotRestoreReceipt(restored: false, reason: "文件已被他人修改")
        let afterFailure = timeline.applyingRestoreReceipt(failed)

        XCTAssertEqual(afterFailure.currentSeq, 3, "失败必须保留原稿")
        XCTAssertEqual(afterFailure.snapshots, timeline.snapshots)
        XCTAssertEqual(afterFailure.recoverySeq, 4)
        XCTAssertEqual(afterFailure.lastRestore, failed)
        XCTAssertTrue(afterFailure.restorePlan(for: 3, concurrencyProtected: true).canRestore)

        // 畸形成功回执（seq=0）同样不能改原稿指针。
        let malformed = SnapshotRestoreReceipt(restored: true, seq: 0, previousSeq: 9)
        let afterMalformed = timeline.applyingRestoreReceipt(malformed)
        XCTAssertEqual(afterMalformed.currentSeq, 3)
        XCTAssertEqual(afterMalformed.recoverySeq, 4)
    }

    func testRecoveryWithoutPreviousSeqIsUnavailable() {
        let timeline = SnapshotTimelineModel(snapshots: [SnapshotMetadata(seq: 3, sha256: "ccc")])
        XCTAssertEqual(
            timeline.recoveryRestorePlan(concurrencyProtected: true),
            .unavailable(reason: "没有可撤销恢复的 previous_seq。")
        )
    }

    func testReloadAutoSelectsNewCurrentSeqWhenFollowingLatest() {
        let timeline = SnapshotTimelineModel(snapshots: [
            SnapshotMetadata(seq: 3, sha256: "ccc"),
            SnapshotMetadata(seq: 2, sha256: "bbb"),
        ])
        let reloaded = timeline.applyingReload([
            SnapshotMetadata(seq: 4, sha256: "ddd"),
            SnapshotMetadata(seq: 3, sha256: "ccc"),
            SnapshotMetadata(seq: 2, sha256: "bbb"),
        ])
        XCTAssertEqual(reloaded.currentSeq, 4)
        XCTAssertEqual(reloaded.selectedSeq, 4, "写回出现新版本后应自动选中新的当前版")
        XCTAssertNil(reloaded.compare)
    }

    func testReloadKeepsUserSelectedOldVersion() {
        let timeline = SnapshotTimelineModel(
            snapshots: [
                SnapshotMetadata(seq: 3, sha256: "ccc"),
                SnapshotMetadata(seq: 2, sha256: "bbb"),
            ],
            selectedSeq: 2
        ).applying(compare: SnapshotCompare(found: true, seq: 2, totalParagraphs: 4, changedParagraphs: 1, changedIndices: [1]))
        let reloaded = timeline.applyingReload([
            SnapshotMetadata(seq: 4, sha256: "ddd"),
            SnapshotMetadata(seq: 3, sha256: "ccc"),
            SnapshotMetadata(seq: 2, sha256: "bbb"),
        ])
        XCTAssertEqual(reloaded.currentSeq, 4)
        XCTAssertEqual(reloaded.selectedSeq, 2, "用户手选的旧版本不能被刷新抢走")
        XCTAssertEqual(reloaded.compare?.seq, 2, "选中项未变时旧对照仍匹配")
    }

    func testReloadDropsStaleCompareWhenSelectionMovesToNewVersion() {
        let timeline = SnapshotTimelineModel(
            snapshots: [
                SnapshotMetadata(seq: 3, sha256: "ccc"),
                SnapshotMetadata(seq: 2, sha256: "bbb"),
            ],
            selectedSeq: 3
        ).applying(compare: SnapshotCompare(found: true, seq: 3, totalParagraphs: 4, changedParagraphs: 1, changedIndices: [2]))
        let reloaded = timeline.applyingReload([
            SnapshotMetadata(seq: 4, sha256: "ddd"),
            SnapshotMetadata(seq: 3, sha256: "ccc"),
            SnapshotMetadata(seq: 2, sha256: "bbb"),
        ])
        XCTAssertEqual(reloaded.selectedSeq, 4)
        XCTAssertNil(reloaded.compare, "选中项从 v3 自动切到 v4 后，旧对照摘要不能继续显示")
    }

    func testReloadNeverOverridesRestoredCurrentSeq() {
        let restored = SnapshotTimelineModel(
            snapshots: [
                SnapshotMetadata(seq: 4, sha256: "ddd"),
                SnapshotMetadata(seq: 3, sha256: "ccc"),
                SnapshotMetadata(seq: 2, sha256: "bbb"),
            ],
            currentSeq: 2,
            recoverySeq: 4
        )
        let reloaded = restored.applyingReload([
            SnapshotMetadata(seq: 5, sha256: "eee"),
            SnapshotMetadata(seq: 4, sha256: "ddd"),
            SnapshotMetadata(seq: 3, sha256: "ccc"),
            SnapshotMetadata(seq: 2, sha256: "bbb"),
        ])
        XCTAssertEqual(reloaded.currentSeq, 2, "恢复到旧版后 currentSeq 不允许被 max 覆盖")
        XCTAssertEqual(reloaded.recoverySeq, 4)
        XCTAssertNil(reloaded.selectedSeq)
    }

    func testFirstLoadFillsTimelineWithoutAutoSelecting() {
        let loaded = SnapshotTimelineModel().applyingReload([SnapshotMetadata(seq: 1, sha256: "aaa")])
        XCTAssertEqual(loaded.currentSeq, 1)
        XCTAssertNil(loaded.selectedSeq, "空→首次加载不触发自动选中")
        XCTAssertNil(loaded.applyingReload([]).currentSeq)
    }

    // MARK: - SnapshotRelativeTime

    func testSnapshotRelativeDateHandlesJustNowRelativeAndFallbacks() {
        let now = Date(timeIntervalSince1970: 1_797_761_100) // 2026-12-20T10:05:00Z
        XCTAssertEqual(fachuanRelativeDate("2026-12-20T10:04:50Z", now: now), "刚刚")
        XCTAssertEqual(fachuanRelativeDate("2026-12-20T10:00:00Z", now: now), "5分钟前")
        XCTAssertEqual(fachuanRelativeDate("2026-12-20T05:00:00Z", now: now), "5小时前")
        let older = fachuanRelativeDate("2025-06-15T12:00:00Z", now: now)
        XCTAssertNotEqual(older, String("2025-06-15T12:00:00Z".prefix(16)).replacingOccurrences(of: "T", with: " "))
        XCTAssertTrue(older.contains("2025"), "≥24 小时回退 fachuanShortDate 的跨年格式：\(older)")
        XCTAssertFalse(older.contains("前"), "≥24 小时不再显示相对措辞：\(older)")
        XCTAssertEqual(fachuanRelativeDate("", now: now), "")
        XCTAssertEqual(fachuanRelativeDate("not-a-date", now: now), "not-a-date")
        XCTAssertEqual(fachuanRelativeDate("not-a-date-but-too-long", now: now), "not-a-date-but-t")
        let absolute = fachuanAbsoluteDate("2026-12-20T10:00:00Z")
        XCTAssertEqual(absolute.count, 16)
        XCTAssertTrue(absolute.contains(":"))
        XCTAssertEqual(fachuanAbsoluteDate("not-a-date"), "not-a-date")
        XCTAssertEqual(fachuanAbsoluteDate(""), "")
    }

    // MARK: - CanvasAckPolicy

    func testCanvasAckRequiresRealHolderAndSuccessfulSync() {
        let allowed = CanvasAckPolicy.decide(
            holdsCanvas: true,
            mirrorRequested: true,
            syncSucceeded: true,
            fileURL: " /api/v1/contracts/8/folder-file?subpath=a.docx "
        )
        XCTAssertEqual(allowed, .ack(fileURL: "/api/v1/contracts/8/folder-file?subpath=a.docx"))
        XCTAssertTrue(allowed.shouldAck)
        XCTAssertTrue(CanvasAckPolicy.canAck(CanvasAckRequest(
            holdsCanvas: true,
            syncSucceeded: true,
            fileURL: "/api/v1/contracts/8/folder-file?subpath=a.docx"
        )))

        let noHolder = CanvasAckPolicy.decide(holdsCanvas: false, syncSucceeded: true, fileURL: "/file")
        XCTAssertEqual(noHolder, .deny(.noCanvasHolder))
        XCTAssertFalse(noHolder.shouldAck)

        let unsynced = CanvasAckPolicy.decide(holdsCanvas: true, syncSucceeded: false, fileURL: "/file")
        XCTAssertEqual(unsynced, .deny(.syncNotSucceeded))

        let noMirror = CanvasAckPolicy.decide(
            holdsCanvas: true,
            mirrorRequested: false,
            syncSucceeded: true,
            fileURL: "/file"
        )
        XCTAssertEqual(noMirror, .deny(.mirrorNotRequested))

        let noURL = CanvasAckPolicy.decide(holdsCanvas: true, syncSucceeded: true, fileURL: "  ")
        XCTAssertEqual(noURL, .deny(.missingFileURL))
    }

    // MARK: - WriteConfirmModel / WriteConfirmView

    func testWriteConfirmModelDefaultsOffDisablesConfirmationAndShowsReason() {
        let model = WriteConfirmModel(preflight: validPreflight(mirrorToCanvas: true, hasCanvasHolder: true))
        XCTAssertFalse(model.isWriteBackEnabled)
        XCTAssertFalse(model.canConfirm)
        XCTAssertEqual(model.gateStatusText, "写回关闭")
        XCTAssertEqual(model.blockReasons, [.writeBackDisabled])
        XCTAssertTrue(model.blockMessage?.contains("默认关闭") == true)

        var enabled = model
        enabled.settings = .enabled
        XCTAssertTrue(enabled.canConfirm)
        XCTAssertEqual(enabled.gateStatusText, "门禁通过")
        XCTAssertNil(enabled.blockMessage)

        var submitting = enabled
        submitting.isSubmitting = true
        XCTAssertFalse(submitting.canConfirm)
        XCTAssertEqual(submitting.confirmButtonTitle, "写回中…")
    }

    func testWriteConfirmModelShowsEveryRequiredField() {
        let preflight = validPreflight(
            adoptedCount: 3,
            unadoptedCount: 2,
            mirrorToCanvas: true,
            hasCanvasHolder: true
        )
        let model = WriteConfirmModel(
            preflight: preflight,
            settings: .enabled,
            filename: "采购合同（审阅稿）.docx",
            originalVersion: "原稿 v2",
            diffSummary: "段落级对照：共 12 段，3 段有改动。",
            canRestore: true
        )
        XCTAssertTrue(model.scopeText.contains("合同 #8"))
        XCTAssertTrue(model.scopeText.contains("1-一审/示例采购合同.docx"))
        XCTAssertEqual(model.filenameText, "采购合同（审阅稿）.docx")
        XCTAssertEqual(model.originalVersionText, "原稿 v2")
        XCTAssertEqual(model.candidateVersionText, "候选稿 v3")
        XCTAssertEqual(model.adoptionText, "已采纳 3 条 · 未采纳 2 条")
        XCTAssertEqual(model.diffSummaryText, "段落级对照：共 12 段，3 段有改动。")
        XCTAssertTrue(model.editorImpactText.contains("当前画布"))
        XCTAssertTrue(model.recoverabilityText.contains("可恢复"))

        var unverifiable = model
        unverifiable.preflight.mirrorToCanvas = true
        unverifiable.preflight.hasCanvasHolder = false
        XCTAssertTrue(unverifiable.editorImpactText.contains("无法验证"))
        XCTAssertFalse(unverifiable.canConfirm, "门禁不通过必须禁用")

        var notRestorable = model
        notRestorable.canRestore = false
        notRestorable.restoreNote = nil
        XCTAssertTrue(notRestorable.recoverabilityText.contains("不可恢复"))
        notRestorable.restoreNote = "恢复前请先关闭编辑器"
        XCTAssertEqual(notRestorable.recoverabilityText, "恢复前请先关闭编辑器")
    }

    func testWriteConfirmReceiptDetailsAndCopyTextStayRedacted() {
        let receipt = WriteReceipt(
            applied: false,
            mode: "canvas",
            wroteDisk: false,
            mirrorToCanvas: false,
            previousSeq: nil,
            reason: "插件未握手\n请重试",
            httpStatus: nil
        )
        let model = WriteConfirmModel(preflight: validPreflight(), receipt: receipt)
        let rows = model.receiptDetailRows
        XCTAssertEqual(rows.map { $0.label }, ["结论", "模式", "写盘", "画布镜像", "上一版本", "HTTP 状态", "原因"])
        XCTAssertEqual(rows[1].value, "canvas")
        XCTAssertEqual(rows[4].value, "未采集")
        XCTAssertEqual(rows[5].value, "未采集")
        XCTAssertEqual(rows[6].value, "插件未握手 请重试")
        XCTAssertTrue(model.receiptCopyText?.contains("mode: canvas") == true)
        XCTAssertTrue(model.receiptCopyText?.contains("wroteDisk: false") == true)
        XCTAssertTrue(model.receiptCopyText?.contains("httpStatus: 未采集") == true)
        XCTAssertFalse(model.receiptCopyText?.contains("1-一审") == true)
        XCTAssertFalse(model.receiptCopyText?.contains("示例采购合同") == true)
    }

    func testWriteConfirmReceiptRowsHandleMissingReceiptAndClientOnly() {
        let without = WriteConfirmModel(preflight: validPreflight())
        XCTAssertTrue(without.receiptDetailRows.isEmpty)
        XCTAssertNil(without.receiptCopyText)

        let client = WriteConfirmModel(
            preflight: validPreflight(),
            receipt: WriteReceipt(
                applied: false,
                mode: "",
                wroteDisk: false,
                mirrorToCanvas: false,
                reason: "网络错误：超时",
                httpStatus: 504
            ),
            receiptIsClientOnly: true
        )
        XCTAssertEqual(client.receiptDetailRows.first?.value, "未确认（未收到服务端回执）")
        XCTAssertEqual(client.receiptDetailRows[5].value, "504")
        XCTAssertTrue(client.receiptCopyText?.contains("wroteDisk: 未确认") == true)
        XCTAssertTrue(client.receiptCopyText?.contains("httpStatus: 504") == true)
    }

    @MainActor
    func testWriteConfirmViewIsValueDrivenWithDefaultNoOpAction() {
        let model = WriteConfirmModel(preflight: validPreflight())
        let view = WriteConfirmView(model: model)
        XCTAssertEqual(view.model, model)
        XCTAssertFalse(view.model.canConfirm)
        XCTAssertNil(view.onCancel)
        // 默认回调是空操作：不触发任何接口或状态变化。
        view.onConfirm()
        XCTAssertFalse(view.model.canConfirm)
    }
}

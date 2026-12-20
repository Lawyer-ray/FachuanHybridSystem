import XCTest
@testable import FachuanKit

final class MemoryNoteTests: XCTestCase {
    // MARK: - Helpers

    private func target(
        _ scope: MemoryNoteTargetScope = .caseFile,
        _ id: Int,
        trusted: Bool = true
    ) -> MemoryNoteTarget {
        MemoryNoteTarget(scope: scope, id: id, isTrusted: trusted)
    }

    private func ownedSession(
        _ id: String,
        owner: String = "lawyer-a",
        target: MemoryNoteTarget?
    ) -> MemoryNoteSessionAnchor {
        MemoryNoteSessionAnchor(
            sessionID: id,
            ownerID: owner,
            target: target,
            isOwnershipVerified: true
        )
    }

    // MARK: - 草稿默认值与 300 字上限

    func testDraftDefaultsAreUnverifiedInferenceAndUnconfirmed() {
        let draft = MemoryNoteDraft(content: "对方同意分期")

        XCTAssertEqual(draft.kind, .inference, "kind 不能默认已核验事实")
        XCTAssertFalse(draft.isConfirmedFact, "isConfirmedFact 默认 false")
        XCTAssertNil(draft.supersedeID, "supersedeID 可选")
        XCTAssertNil(draft.target)
        XCTAssertNil(draft.sessionID)
        XCTAssertEqual(draft.classification, .teamCaseNote)
        XCTAssertEqual(draft.characterCount, 6)
        XCTAssertEqual(draft.remainingCharacters, 294)
        XCTAssertFalse(draft.canPublish, "没有显式可信目标时不能发布团队案件笔记")
    }

    func testContentOverLimitIsRetainedWithoutTruncation() {
        let limitContent = String(repeating: "字", count: 300)
        var draft = MemoryNoteDraft(content: limitContent, target: target(.caseFile, 7))

        XCTAssertEqual(draft.characterCount, 300)
        XCTAssertEqual(draft.remainingCharacters, 0)
        XCTAssertEqual(draft.remainingText, "剩余 0 字")
        XCTAssertFalse(draft.isContentTooLong)
        XCTAssertTrue(draft.canPublish, "正好 300 字可以发布")

        let overLimit = String(repeating: "字", count: 301)
        draft.content = overLimit
        XCTAssertEqual(draft.content.count, 301, "草稿不得被截断")
        XCTAssertTrue(draft.isContentTooLong)
        XCTAssertEqual(draft.remainingText, "超出 1 字")
        XCTAssertFalse(draft.canPublish)
        XCTAssertTrue(draft.publishBlockReason?.contains("300") == true)

        var service = MemoryNoteService(currentUserID: "lawyer-a")
        let outcome = service.publish(draft)
        guard case let .retained(retained, reason) = outcome else {
            return XCTFail("超长草稿必须保留并返回原因")
        }
        XCTAssertEqual(reason, .contentTooLong)
        XCTAssertEqual(retained.content, overLimit)
        XCTAssertEqual(retained.content.count, 301, "拒绝时也保留完整原文")
        XCTAssertTrue(service.notes.isEmpty)
    }

    // MARK: - 仅预填不保存 / 会话归属锚定

    func testPrefillOnlyBuildsDraftWithoutSaving() {
        let source = String(repeating: "结", count: 420)
        let caseTarget = target(.caseFile, 12)
        let service = MemoryNoteService(
            currentUserID: "lawyer-a",
            sessions: ["s-1": ownedSession("s-1", target: caseTarget)]
        )

        let draft = service.prefill(from: source, sessionID: "s-1")

        XCTAssertEqual(draft.content.count, 420, "预填不截断，只做校验提示")
        XCTAssertEqual(draft.target, caseTarget, "已核验归属的会话可以锚定目标")
        XCTAssertEqual(draft.sessionID, "s-1")
        XCTAssertEqual(draft.kind, .inference)
        XCTAssertFalse(draft.isConfirmedFact)
        XCTAssertTrue(draft.isContentTooLong)
        XCTAssertTrue(service.notes.isEmpty, "预填绝不落库")
    }

    func testSessionIDAnchorsOwnershipAndUnownedSessionIsDenied() {
        let caseTarget = target(.caseFile, 9)
        var service = MemoryNoteService(
            currentUserID: "lawyer-a",
            sessions: [
                "s-1": ownedSession("s-1", owner: "lawyer-a", target: caseTarget),
                "s-2": ownedSession("s-2", owner: "lawyer-b", target: caseTarget),
            ]
        )

        let ownedDraft = service.prefill(from: "对方同意分期六个月", sessionID: "s-1")
        let published = service.publish(ownedDraft)
        guard case let .published(note, _) = published else {
            return XCTFail("本人已核验会话锚定的草稿应可发布")
        }
        XCTAssertEqual(note.sourceSessionID, "s-1")
        XCTAssertEqual(note.target, caseTarget)

        let unownedDraft = service.prefill(from: "对方同意分期六个月", sessionID: "s-2")
        XCTAssertEqual(unownedDraft.sessionID, "s-2")
        XCTAssertNil(unownedDraft.target, "非本人会话不能锚定目标")
        let denied = service.publish(unownedDraft)
        guard case let .retained(retained, reason) = denied else {
            return XCTFail("借用他人会话必须被拒并保留草稿")
        }
        XCTAssertEqual(reason, .permissionDenied)
        XCTAssertEqual(retained, unownedDraft)
        XCTAssertEqual(service.notes.count, 1)
    }

    // MARK: - 目标可信 / 锚点冲突 / 无明确目标

    func testMissingTargetRetainsDraft() {
        var service = MemoryNoteService(currentUserID: "lawyer-a")
        let draft = MemoryNoteDraft(content: "对方同意分期六个月")

        let outcome = service.publish(draft)
        guard case let .retained(retained, reason) = outcome else {
            return XCTFail("无明确目标必须保留草稿")
        }
        XCTAssertEqual(reason, .missingTarget)
        XCTAssertEqual(retained, draft)
        XCTAssertTrue(service.notes.isEmpty)
    }

    func testUntrustedTargetIsRejectedAndDraftRetained() {
        var service = MemoryNoteService(currentUserID: "lawyer-a")
        let untrusted = MemoryNoteTarget(scope: .caseFile, id: 5, isTrusted: false)
        let draft = MemoryNoteDraft(content: "对方同意分期六个月", target: untrusted)

        XCTAssertFalse(untrusted.isValid)
        XCTAssertFalse(draft.hasTrustedTarget)
        let outcome = service.publish(draft)
        guard case let .retained(retained, reason) = outcome else {
            return XCTFail("不可信目标必须保留草稿")
        }
        XCTAssertEqual(reason, .untrustedTarget)
        XCTAssertEqual(retained, draft)

        let invalidID = MemoryNoteDraft(
            content: "对方同意分期六个月",
            target: MemoryNoteTarget(scope: .contract, id: 0, isTrusted: true)
        )
        let invalidOutcome = service.publish(invalidID)
        guard case let .retained(invalidRetained, invalidReason) = invalidOutcome else {
            return XCTFail("无效 ID 必须保留草稿")
        }
        XCTAssertEqual(invalidReason, .missingTarget)
        XCTAssertEqual(invalidRetained, invalidID)
        XCTAssertTrue(service.notes.isEmpty)
    }

    func testAnchorConflictBetweenExplicitTargetAndSessionAnchorRetained() {
        let caseOne = target(.caseFile, 1)
        let caseTwo = target(.caseFile, 2)
        var service = MemoryNoteService(
            currentUserID: "lawyer-a",
            sessions: ["s-1": ownedSession("s-1", target: caseOne)]
        )
        let draft = MemoryNoteDraft(
            content: "对方同意分期六个月",
            target: caseTwo,
            sessionID: "s-1"
        )

        let outcome = service.publish(draft)
        guard case let .retained(retained, reason) = outcome else {
            return XCTFail("显式目标与会话锚点冲突必须保留草稿")
        }
        XCTAssertEqual(reason, .anchorConflict)
        XCTAssertEqual(retained, draft)
        XCTAssertTrue(service.notes.isEmpty)
    }

    func testAnchorConflictWhenSupersedingNoteFromDifferentCaseRetained() {
        let old = MemoryNote(
            id: "old-1",
            content: "旧判断",
            target: target(.caseFile, 2),
            revision: "r1"
        )
        var service = MemoryNoteService(notes: [old], currentUserID: "lawyer-a")
        let draft = MemoryNoteDraft(
            content: "新判断",
            target: target(.caseFile, 1),
            supersedeID: "old-1",
            baseRevision: "r1"
        )

        let outcome = service.publish(draft)
        guard case let .retained(retained, reason) = outcome else {
            return XCTFail("跨案推翻必须被拒")
        }
        XCTAssertEqual(reason, .anchorConflict)
        XCTAssertEqual(retained, draft)
        XCTAssertEqual(service.notes, [old], "旧笔记不得被标记或删除")
    }

    // MARK: - 同文跨案 / 权限不足

    func testCrossCaseDuplicateContentRetained() {
        let existing = MemoryNote(
            id: "n-1",
            content: "对方同意分期六个月",
            target: target(.caseFile, 1)
        )
        var service = MemoryNoteService(notes: [existing], currentUserID: "lawyer-a")

        let crossCase = MemoryNoteDraft(
            content: " 对方同意分期六个月 ",
            target: target(.caseFile, 2)
        )
        let outcome = service.publish(crossCase)
        guard case let .retained(retained, reason) = outcome else {
            return XCTFail("同文跨案必须保留草稿")
        }
        XCTAssertEqual(reason, .crossCaseDuplicate)
        XCTAssertEqual(retained, crossCase)
        XCTAssertEqual(service.notes.count, 1)

        let sameCase = MemoryNoteDraft(
            content: "对方同意分期六个月",
            target: target(.caseFile, 1)
        )
        let sameOutcome = service.publish(sameCase)
        guard case let .retained(sameRetained, sameReason) = sameOutcome else {
            return XCTFail("同目标重复也必须保留草稿")
        }
        XCTAssertEqual(sameReason, .duplicateOnSameTarget)
        XCTAssertEqual(sameRetained, sameCase)
        XCTAssertEqual(service.notes.count, 1)
    }

    func testPermissionDeniedRetainsDraft() {
        let draft = MemoryNoteDraft(
            content: "对方同意分期六个月",
            target: target(.caseFile, 3)
        )

        var noPublish = MemoryNoteService(currentUserID: "lawyer-a", canPublish: false)
        let denied = noPublish.publish(draft)
        guard case let .retained(noPublishDraft, noPublishReason) = denied else {
            return XCTFail("无发布权限必须保留草稿")
        }
        XCTAssertEqual(noPublishReason, .permissionDenied)
        XCTAssertEqual(noPublishDraft, draft)
        XCTAssertTrue(noPublish.notes.isEmpty)

        var restricted = MemoryNoteService(
            currentUserID: "lawyer-a",
            writableTargets: [target(.caseFile, 99)]
        )
        let restrictedOutcome = restricted.publish(draft)
        guard case let .retained(restrictedDraft, restrictedReason) = restrictedOutcome else {
            return XCTFail("不在可写目标内必须保留草稿")
        }
        XCTAssertEqual(restrictedReason, .permissionDenied)
        XCTAssertEqual(restrictedDraft, draft)
        XCTAssertTrue(restricted.notes.isEmpty)
    }

    // MARK: - 其他设备修改 / 推翻保留历史

    func testOtherDeviceModificationRetainsDraft() {
        let old = MemoryNote(
            id: "old-1",
            content: "旧判断",
            target: target(.caseFile, 1),
            revision: "rev-2"
        )
        var service = MemoryNoteService(notes: [old], currentUserID: "lawyer-a")
        let draft = MemoryNoteDraft(
            content: "新判断",
            target: target(.caseFile, 1),
            supersedeID: "old-1",
            baseRevision: "rev-1"
        )

        let outcome = service.publish(draft)
        guard case let .retained(retained, reason) = outcome else {
            return XCTFail("其他设备已修改时必须保留草稿")
        }
        XCTAssertEqual(reason, .modifiedOnOtherDevice)
        XCTAssertEqual(retained, draft)
        XCTAssertEqual(service.notes.count, 1)
        XCTAssertFalse(service.notes[0].isSuperseded)
    }

    func testMissingRevisionFieldDoesNotFabricateConflict() {
        let old = MemoryNote(
            id: "old-2",
            content: "旧判断二",
            target: target(.caseFile, 1),
            revision: nil
        )
        var service = MemoryNoteService(notes: [old], currentUserID: "lawyer-a")
        let draft = MemoryNoteDraft(
            content: "新判断二",
            target: target(.caseFile, 1),
            supersedeID: "old-2",
            baseRevision: "rev-local"
        )

        let outcome = service.publish(draft)
        guard case let .published(note, superseded) = outcome else {
            return XCTFail("服务端没给版本字段时不能虚构冲突")
        }
        XCTAssertEqual(note.supersedesID, "old-2")
        XCTAssertEqual(superseded?.id, "old-2")
        XCTAssertEqual(superseded?.isSuperseded, true)
    }

    func testSupersedeKeepsOldNoteInHistory() {
        let old = MemoryNote(
            id: "old-1",
            content: "对方同意分三期",
            target: target(.caseFile, 1),
            kind: .inference,
            isConfirmedFact: true,
            confirmedAt: "2026-12-19T10:00:00Z",
            confirmedBy: "李律师",
            createdAt: "2026-12-19T09:00:00Z",
            revision: "r1"
        )
        var service = MemoryNoteService(notes: [old], currentUserID: "lawyer-a")
        let draft = MemoryNoteDraft(
            content: "对方改为同意分六期",
            target: target(.caseFile, 1),
            kind: .correction,
            supersedeID: "old-1",
            baseRevision: "r1"
        )

        let outcome = service.publish(
            draft,
            receipt: MemoryNoteReceipt(
                id: "new-1",
                createdAt: "2026-12-20T09:00:00Z",
                revision: "r2"
            )
        )
        guard case let .published(note, superseded) = outcome else {
            return XCTFail("合法推翻应成功")
        }
        XCTAssertEqual(note.id, "new-1")
        XCTAssertEqual(note.supersedesID, "old-1")
        XCTAssertFalse(note.isConfirmedFact, "新条目仍是未确认判断")
        XCTAssertEqual(superseded?.id, "old-1")
        XCTAssertEqual(superseded?.isSuperseded, true)
        XCTAssertEqual(superseded?.supersededByID, "new-1")

        XCTAssertEqual(service.notes.count, 2, "旧笔记保留在历史里")
        let storedOld = service.notes.first { $0.id == "old-1" }
        XCTAssertEqual(storedOld?.content, "对方同意分三期", "旧正文不改不删")
        XCTAssertEqual(storedOld?.createdAt, "2026-12-19T09:00:00Z")
        XCTAssertEqual(storedOld?.confirmedBy, "李律师")
        XCTAssertEqual(service.teamNotes.map(\.id), ["new-1"], "生效列表只剩新条目")
        XCTAssertEqual(service.teamHistory.count, 2)
    }

    func testSupersededNoteCannotBeConfirmedOrSupersededAgain() {
        let old = MemoryNote(
            id: "old-1",
            content: "旧判断",
            target: target(.caseFile, 1),
            revision: "r1"
        )
        var service = MemoryNoteService(notes: [old], currentUserID: "lawyer-a")
        _ = service.publish(
            MemoryNoteDraft(
                content: "新判断",
                target: target(.caseFile, 1),
                supersedeID: "old-1",
                baseRevision: "r1"
            ),
            receipt: MemoryNoteReceipt(id: "new-1")
        )
        guard let storedOld = service.notes.first(where: { $0.id == "old-1" }) else {
            return XCTFail("旧笔记应仍在历史中")
        }

        let confirmDraft = service.prefill(editing: storedOld)
        let confirmOutcome = service.confirmFact(confirmDraft)
        guard case let .retained(_, confirmReason) = confirmOutcome else {
            return XCTFail("被推翻的旧笔记不能确认为事实")
        }
        XCTAssertEqual(confirmReason, .noteAlreadySuperseded)

        let again = MemoryNoteDraft(
            content: "再改一次",
            target: target(.caseFile, 1),
            supersedeID: "old-1",
            baseRevision: "r1"
        )
        let againOutcome = service.publish(again)
        guard case let .retained(_, againReason) = againOutcome else {
            return XCTFail("被推翻的旧笔记不能再次被推翻")
        }
        XCTAssertEqual(againReason, .noteAlreadySuperseded)
        XCTAssertEqual(service.notes.count, 2)
    }

    // MARK: - 确认是独立动作 / 推论不自动升格 / 不虚构字段

    func testPublishNeverAutoConfirmsAndConfirmIsIndependent() {
        var service = MemoryNoteService(currentUserID: "lawyer-a")
        var draft = MemoryNoteDraft(
            content: "对方可能同意分期",
            target: target(.caseFile, 1),
            kind: .inference
        )
        XCTAssertFalse(draft.isConfirmedFact)
        draft.isConfirmedFact = true

        let outcome = service.publish(draft)
        guard case let .published(note, _) = outcome else {
            return XCTFail("合法草稿应发布成功")
        }
        XCTAssertFalse(note.isConfirmedFact, "发布不是确认动作")
        XCTAssertNil(note.confirmedAt)
        XCTAssertNil(note.confirmedBy)
        XCTAssertEqual(note.kind, .inference, "推论不自动升格")

        let confirmDraft = service.prefill(editing: note)
        XCTAssertEqual(confirmDraft.existingNoteID, note.id)
        XCTAssertFalse(confirmDraft.isConfirmedFact)
        let confirmed = service.confirmFact(
            confirmDraft,
            confirmation: MemoryNoteConfirmation(
                confirmedBy: "王律师",
                confirmedAt: "2026-12-20T10:00:00Z",
                revision: "r2"
            )
        )
        guard case let .confirmed(updated) = confirmed else {
            return XCTFail("独立确认动作应成功")
        }
        XCTAssertTrue(updated.isConfirmedFact)
        XCTAssertEqual(updated.kind, .inference, "人工确认也不改写原笔记性质")
        XCTAssertEqual(updated.confirmedBy, "王律师")
        XCTAssertEqual(updated.confirmedAt, "2026-12-20T10:00:00Z")
        XCTAssertEqual(updated.revision, "r2")
        XCTAssertEqual(service.notes[0], updated)
    }

    func testConfirmWithoutFieldsDoesNotFabricateSourceTimeOrConfirmer() {
        let note = MemoryNote(
            id: "n-1",
            content: "对方同意分期六个月",
            target: target(.caseFile, 1),
            kind: .inference,
            isConfirmedFact: false,
            sourceSessionID: nil,
            createdAt: nil,
            revision: nil
        )
        var service = MemoryNoteService(notes: [note], currentUserID: "lawyer-a")
        let draft = service.prefill(editing: note)

        let outcome = service.confirmFact(draft)
        guard case let .confirmed(updated) = outcome else {
            return XCTFail("无回执字段时确认仍应成功但字段保持空")
        }
        XCTAssertTrue(updated.isConfirmedFact)
        XCTAssertNil(updated.confirmedBy, "不得用当前用户冒充确认人")
        XCTAssertNil(updated.confirmedAt, "不得用当前时间冒充确认时间")
        XCTAssertNil(updated.createdAt)
        XCTAssertNil(updated.sourceSessionID)
        XCTAssertEqual(updated.confirmationText, "已确认（确认人与时间未提供）")
        XCTAssertFalse(updated.confirmationText.contains("lawyer-a"))
        XCTAssertEqual(updated.sourceText, "来源未提供")
        XCTAssertEqual(updated.createdAtText, "创建时间未提供")
    }

    func testConfirmRejectsOtherDeviceModificationAndTooLongContent() {
        let note = MemoryNote(
            id: "n-1",
            content: "旧判断",
            target: target(.caseFile, 1),
            revision: "r2"
        )
        var service = MemoryNoteService(notes: [note], currentUserID: "lawyer-a")

        var staleDraft = service.prefill(editing: note)
        staleDraft.baseRevision = "r1"
        let staleOutcome = service.confirmFact(staleDraft)
        guard case let .retained(staleRetained, staleReason) = staleOutcome else {
            return XCTFail("其他设备修改后确认必须保留草稿")
        }
        XCTAssertEqual(staleReason, .modifiedOnOtherDevice)
        XCTAssertEqual(staleRetained, staleDraft)
        XCTAssertEqual(service.notes, [note])

        var tooLong = service.prefill(editing: note)
        tooLong.content = String(repeating: "字", count: 301)
        let longOutcome = service.confirmFact(tooLong)
        guard case let .retained(longRetained, longReason) = longOutcome else {
            return XCTFail("确认改写超长必须保留草稿")
        }
        XCTAssertEqual(longReason, .contentTooLong)
        XCTAssertEqual(longRetained.content.count, 301, "确认改写也不截断")
        XCTAssertEqual(service.notes, [note])
    }

    func testConfirmPermissionTargetAndAlreadyConfirmedGuards() {
        let note = MemoryNote(
            id: "n-1",
            content: "旧判断",
            target: target(.caseFile, 1),
            revision: "r1"
        )
        var deniedService = MemoryNoteService(
            notes: [note],
            currentUserID: "lawyer-a",
            canConfirmFacts: false
        )
        let deniedOutcome = deniedService.confirmFact(deniedService.prefill(editing: note))
        guard case let .retained(_, deniedReason) = deniedOutcome else {
            return XCTFail("无确认权限必须保留草稿")
        }
        XCTAssertEqual(deniedReason, .permissionDenied)

        var service = MemoryNoteService(notes: [note], currentUserID: "lawyer-a")
        let untrustedDraft = MemoryNoteDraft(
            content: "旧判断",
            target: MemoryNoteTarget(scope: .caseFile, id: 1, isTrusted: false),
            existingNoteID: "n-1",
            baseRevision: "r1"
        )
        let untrustedOutcome = service.confirmFact(untrustedDraft)
        guard case let .retained(_, untrustedReason) = untrustedOutcome else {
            return XCTFail("不可信目标不能确认")
        }
        XCTAssertEqual(untrustedReason, .untrustedTarget)

        let confirmedNote = MemoryNote(
            id: "n-2",
            content: "已确认事实",
            target: target(.caseFile, 1),
            isConfirmedFact: true,
            confirmedAt: "2026-12-20T10:00:00Z",
            confirmedBy: "王律师",
            revision: "r2"
        )
        var confirmedService = MemoryNoteService(notes: [confirmedNote], currentUserID: "lawyer-a")
        var confirmedDraft = confirmedService.prefill(editing: confirmedNote)
        confirmedDraft.isConfirmedFact = false
        let confirmedOutcome = confirmedService.confirmFact(confirmedDraft)
        guard case let .retained(_, confirmedReason) = confirmedOutcome else {
            return XCTFail("已确认事实不应重复确认")
        }
        XCTAssertEqual(confirmedReason, .alreadyConfirmed)
    }

    // MARK: - 三类区分 / 编辑器禁用条件

    func testClassificationSeparatesTemporaryTeamNotesAndPersonalPreferences() {
        let caseTarget = target(.caseFile, 4)
        var service = MemoryNoteService(currentUserID: "lawyer-a")

        let temporary = MemoryNoteDraft(
            content: "刚才那段先别存",
            target: caseTarget,
            classification: .sessionTemporary
        )
        let temporaryOutcome = service.publish(temporary)
        guard case let .retained(temporaryDraft, temporaryReason) = temporaryOutcome else {
            return XCTFail("当前会话临时信息不应落库")
        }
        XCTAssertEqual(temporaryReason, .sessionOnlyNotPublishable)
        XCTAssertEqual(temporaryDraft, temporary)
        XCTAssertFalse(MemoryNoteClassification.sessionTemporary.isPersisted)
        XCTAssertNil(temporary.visibilityWarning())

        let preference = MemoryNoteDraft(
            content: "文书先给结论再给理由",
            kind: .preference,
            classification: .personalPreference
        )
        XCTAssertTrue(preference.canPublish, "个人偏好不需要案件目标")
        let preferenceOutcome = service.publish(preference)
        guard case let .published(preferenceNote, _) = preferenceOutcome else {
            return XCTFail("个人偏好应可单独保存")
        }
        XCTAssertEqual(preferenceNote.classification, .personalPreference)
        XCTAssertNil(preferenceNote.target)
        XCTAssertTrue(service.teamNotes.isEmpty)
        XCTAssertEqual(service.personalPreferences.map(\.id), [preferenceNote.id])
        XCTAssertNil(preference.visibilityWarning(teamName: "并购组"))

        let teamDraft = MemoryNoteDraft(
            content: "对方同意六个月内分期",
            target: caseTarget,
            classification: .teamCaseNote
        )
        let teamOutcome = service.publish(teamDraft)
        guard case let .published(teamNote, _) = teamOutcome else {
            return XCTFail("团队案件笔记应发布成功")
        }
        XCTAssertEqual(service.teamNotes.map(\.id), [teamNote.id])
        XCTAssertEqual(service.personalPreferences.count, 1)
        XCTAssertTrue(MemoryNoteClassification.teamCaseNote.isTeamVisible)
        let warning = teamDraft.visibilityWarning(teamName: "并购组")
        XCTAssertTrue(warning?.contains("并购组") == true)
        XCTAssertTrue(warning?.contains("所有律师") == true)
        XCTAssertTrue(warning?.contains("不要写不该给同事看的内容") == true)
    }

    func testLengthBoundaryCountsUnicodeScalarsLikeServerPythonLen() {
        // 服务端 `len(str)` 按码点计；ZWJ emoji / 国旗在 Swift `Character` 里是 1，
        // 但 Python 是多个码点。本地必须提前拦住，否则服务端 400。
        let family = "👨‍👩‍👧‍👦"
        XCTAssertEqual(family.count, 1)
        XCTAssertEqual(family.unicodeScalars.count, 7)
        var draft = MemoryNoteDraft(
            content: String(repeating: family, count: 43),
            target: target(.caseFile, 3)
        )
        XCTAssertEqual(draft.characterCount, 301)
        XCTAssertTrue(draft.isContentTooLong, "43 × 7 = 301 码点，必须按服务端口径判超限")
        XCTAssertFalse(draft.canPublish)

        draft.content = String(repeating: family, count: 42) + "字"
        XCTAssertEqual(draft.characterCount, 295)
        XCTAssertFalse(draft.isContentTooLong)
        XCTAssertTrue(draft.canPublish)
    }

    func testWireMappingDoesNotMistakeLawyerMemoriesForPersonalOrDropKinds() {
        let base = MemoryNoteWire(
            id: "9", scope: "lawyer", kind: "procedure", content: "先发催款函",
            status: "active", confidence: 1, hitCount: 0, createdAt: "t",
            sourceSessionId: "", contractId: 8, caseId: nil,
            confirmedAt: "", confirmedBy: "", supersedesId: "", isSuperseded: false
        )
        let anchored = base.makeMemoryNote()
        XCTAssertEqual(anchored.classification, .teamCaseNote, "有项目锚点的 lawyer scope 笔记不是个人偏好")
        XCTAssertEqual(anchored.target, target(.contract, 8))
        XCTAssertEqual(anchored.kind, .procedure)

        var unanchored = base
        unanchored.contractId = nil
        XCTAssertEqual(unanchored.makeMemoryNote().classification, .personalPreference)
        XCTAssertNil(unanchored.makeMemoryNote().target)

        var correction = base
        correction.kind = "correction"
        XCTAssertEqual(correction.makeMemoryNote().kind, .correction)

        var fact = base
        fact.confirmedAt = "2026-12-20T10:00:00Z"
        fact.confirmedBy = "7"
        let confirmed = fact.makeMemoryNote()
        XCTAssertTrue(confirmed.isConfirmedFact)
        XCTAssertEqual(confirmed.confirmedBy, "7")
        XCTAssertEqual(fact.makeConfirmation().confirmedBy, "7")
        XCTAssertTrue(base.makeReceipt().id == "9")
    }

    func testEditorButtonsDisabledWithoutCallbackAndLocalValidation() {
        let caseTarget = target(.caseFile, 2)
        let draft = MemoryNoteDraft(content: "对方同意分期六个月", target: caseTarget)
        XCTAssertTrue(draft.canPublish)
        XCTAssertTrue(draft.publishDisabled(hasCallback: false), "无发布回调必须禁用")
        XCTAssertFalse(draft.publishDisabled(hasCallback: true))
        XCTAssertFalse(draft.canConfirmFact, "未发布的草稿不能直接确认事实")
        XCTAssertTrue(draft.confirmFactDisabled(hasCallback: true))

        let note = MemoryNote(
            id: "n-1",
            content: "对方同意分期六个月",
            target: caseTarget,
            revision: "r1"
        )
        let service = MemoryNoteService(notes: [note], currentUserID: "lawyer-a")
        let confirmDraft = service.prefill(editing: note)
        XCTAssertTrue(confirmDraft.canConfirmFact)
        XCTAssertTrue(confirmDraft.confirmFactDisabled(hasCallback: false), "无确认回调必须禁用")
        XCTAssertFalse(confirmDraft.confirmFactDisabled(hasCallback: true))

        var tooLong = draft
        tooLong.content = String(repeating: "字", count: 301)
        XCTAssertTrue(tooLong.publishDisabled(hasCallback: true))
    }
}

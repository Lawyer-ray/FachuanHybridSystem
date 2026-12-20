import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// C4 候选稿与逐条修订：纯合并、冲突阻断、撤销/重做、切案隔离与视图无回调禁用。
final class DraftArtifactTests: XCTestCase {
    // MARK: - 虚构样稿夹具

    private func alphaArtifact() -> DraftArtifact {
        let original = "合同第一条：货款以货物交付之日起算。\n合同第二条：逾期交付按日计付违约金。"
        let proposals = [
            RevisionProposal(
                stableID: "p1",
                documentVersion: 1,
                anchor: .snippet("货款以货物交付之日起算"),
                original: "货款以货物交付之日起算",
                candidate: "货款以签收单载明的签收之日起算",
                reason: "明确起算凭证",
                relatedCiteNos: [2],
                kind: .replace
            ),
            RevisionProposal(
                stableID: "p2",
                documentVersion: 1,
                anchor: .after("合同第一条：货款以货物交付之日起算。"),
                original: "",
                candidate: "\n合同第一条附注：签收仅证明交付数量，验收以验收单为准。",
                reason: "区分签收与验收",
                relatedCiteNos: [2],
                kind: .insert
            ),
        ]
        return DraftArtifact(
            artifactID: "alpha-artifact",
            sourceMessageID: "message-alpha",
            original: original,
            revisions: proposals
        )
    }

    private func betaArtifact() -> DraftArtifact {
        let original = "合同第三条：货物验收以双方签章为准。\n合同第四条：争议由合同签订地法院管辖。"
        let proposals = [
            RevisionProposal(
                stableID: "p1",
                documentVersion: 1,
                anchor: .snippet("双方签章"),
                original: "双方签章",
                candidate: "双方签署的验收单",
                reason: "明确验收形式",
                relatedCiteNos: [1],
                kind: .replace
            ),
            RevisionProposal(
                stableID: "p2",
                documentVersion: 1,
                anchor: .snippet("合同签订地法院"),
                original: "合同签订地法院",
                candidate: "被告住所地法院",
                reason: "调整管辖连接点",
                relatedCiteNos: [1],
                kind: .replace
            ),
        ]
        return DraftArtifact(
            artifactID: "beta-artifact",
            sourceMessageID: "message-beta",
            original: original,
            revisions: proposals
        )
    }

    private let alphaFirstOnlyCandidate = "合同第一条：货款以签收单载明的签收之日起算。\n合同第二条：逾期交付按日计付违约金。"
    private let alphaBothCandidate = "合同第一条：货款以签收单载明的签收之日起算。\n合同第一条附注：签收仅证明交付数量，验收以验收单为准。\n合同第二条：逾期交付按日计付违约金。"

    // MARK: - 1. 字段与输出边界

    func testArtifactFieldsAndStandaloneOutputBoundary() {
        let standalone = DraftArtifact(artifactID: "art-standalone", original: "虚构原文")
        XCTAssertEqual(standalone.artifactID, "art-standalone")
        XCTAssertNil(standalone.sourceMessageID)
        XCTAssertNil(standalone.documentKey)
        XCTAssertNil(standalone.baseVersion)
        XCTAssertEqual(standalone.original, "虚构原文")
        XCTAssertTrue(standalone.revisions.isEmpty)
        XCTAssertEqual(standalone.draftRevision, 1)
        XCTAssertEqual(standalone.decisionHistory.count, 1)
        XCTAssertFalse(standalone.hasFileAnchor)
        XCTAssertTrue(standalone.isStandalone)
        XCTAssertEqual(standalone.allowedActions, [.preview, .copy, .saveAs])

        let preview = standalone.mergedPreview()
        XCTAssertEqual(preview.candidate, "虚构原文")
        XCTAssertFalse(preview.hasFileAnchor)
        XCTAssertFalse(preview.canWriteBack, "C4 不调用写接口")
        XCTAssertEqual(preview.allowedActions, [.preview, .copy, .saveAs])
        XCTAssertEqual(DraftOutputAction.allCases, [.preview, .copy, .saveAs])

        // 只有文件身份、没有基线版本仍不算有文件锚。
        let partialAnchor = DraftArtifact(
            artifactID: "art-partial",
            documentKey: "case-1/虚构合同.docx",
            original: "虚构原文"
        )
        XCTAssertFalse(partialAnchor.hasFileAnchor)

        let anchored = DraftArtifact(
            artifactID: "art-anchored",
            sourceMessageID: "message-9",
            documentKey: "case-1/虚构合同.docx",
            baseVersion: "base-v7",
            original: "虚构原文"
        )
        XCTAssertTrue(anchored.hasFileAnchor)
        XCTAssertEqual(anchored.allowedActions, [.preview, .copy, .saveAs], "有文件锚的 C4 仍只预览/复制/另存")
        XCTAssertFalse(anchored.mergedPreview().canWriteBack)
    }

    // MARK: - 2. 样稿验收：只采纳第一处

    func testAlphaAcceptFirstOnlyDoesNotInsertSecond() {
        var artifact = alphaArtifact()
        artifact.accept("p1")

        let preview = artifact.mergedPreview()
        XCTAssertEqual(preview.items.count, 2)
        XCTAssertEqual(preview.items[0].state, .accepted)
        XCTAssertEqual(preview.items[0].appliedCandidate, "货款以签收单载明的签收之日起算")
        XCTAssertEqual(preview.items[1].state, .pending)
        XCTAssertNil(preview.items[1].appliedCandidate, "未决定的新增条款不插入")
        XCTAssertEqual(preview.acceptedCount, 1)
        XCTAssertEqual(preview.pendingCount, 1)
        XCTAssertEqual(preview.keptCount, 0)
        XCTAssertEqual(preview.conflictCount, 0)
        XCTAssertEqual(preview.appliedCount, 1)
        XCTAssertFalse(preview.hasConflicts)
        XCTAssertEqual(preview.candidate, alphaFirstOnlyCandidate)
        XCTAssertFalse(preview.candidate.contains("验收单为准"))
    }

    // MARK: - 3. 样稿验收：全部采纳、撤回、重做

    func testAlphaAcceptAllShowsTwoAppliedMarksAndUndoLeavesFirstOnly() {
        var artifact = alphaArtifact()
        artifact.accept("p1")
        let firstOnly = artifact.mergedPreview()
        XCTAssertTrue(firstOnly.isCurrent(for: artifact))

        artifact.accept("p2")
        let both = artifact.mergedPreview()
        XCTAssertTrue(firstOnly.isStale(for: artifact), "决定变化后旧预览失效")
        XCTAssertTrue(both.isCurrent(for: artifact))
        XCTAssertEqual(both.acceptedCount, 2)
        XCTAssertEqual(both.appliedCount, 2)
        XCTAssertTrue(both.items.allSatisfy(\.isApplied))
        XCTAssertTrue(both.items.allSatisfy { $0.appliedCandidate != nil })
        XCTAssertEqual(both.candidate, alphaBothCandidate)
        XCTAssertTrue(both.candidate.contains("签收单载明的签收之日"))
        XCTAssertTrue(both.candidate.contains("验收以验收单为准"))

        // 撤回一次：只剩第一处，第二处回到未决且不添加。
        XCTAssertTrue(artifact.undoDecision())
        let afterUndo = artifact.mergedPreview()
        XCTAssertEqual(afterUndo.candidate, firstOnly.candidate, "从固定原稿重算，与第一次预览一致")
        XCTAssertEqual(afterUndo.items[0].state, .accepted)
        XCTAssertEqual(afterUndo.items[1].state, .pending)
        XCTAssertEqual(afterUndo.appliedCount, 1)
        XCTAssertFalse(afterUndo.candidate.contains("验收单为准"))
        XCTAssertTrue(artifact.canRedo)

        // 重做：两处标记恢复。
        XCTAssertTrue(artifact.redoDecision())
        XCTAssertEqual(artifact.mergedPreview().candidate, alphaBothCandidate)
        XCTAssertEqual(artifact.mergedPreview().appliedCount, 2)

        // 撤回到底回到未决定态；边界不再撤回。
        XCTAssertTrue(artifact.undoDecision())
        XCTAssertTrue(artifact.undoDecision())
        let initial = artifact.mergedPreview()
        XCTAssertEqual(initial.candidate, artifact.original)
        XCTAssertEqual(initial.pendingCount, 2)
        XCTAssertFalse(artifact.undoDecision())
        XCTAssertFalse(artifact.canUndo)
    }

    // MARK: - 4. 新决定截断重做分支

    func testRedoBranchIsDroppedByNewDecision() {
        var artifact = alphaArtifact()
        artifact.accept("p1")
        artifact.accept("p2")
        XCTAssertTrue(artifact.undoDecision())
        XCTAssertTrue(artifact.canRedo)

        artifact.keep("p1")
        XCTAssertFalse(artifact.canRedo, "撤回后做出新决定，旧重做分支丢弃")
        XCTAssertFalse(artifact.redoDecision())
        let preview = artifact.mergedPreview()
        XCTAssertEqual(preview.candidate, artifact.original)
        XCTAssertEqual(preview.items[0].state, .kept)
        XCTAssertEqual(preview.items[1].state, .pending)
    }

    // MARK: - 5. 固定原稿重算，不在上次文本上 replaceAll

    func testMergeRecomputesFromFixedOriginalNotPreviousCandidate() {
        let original = "A 与 B"
        let proposals = [
            RevisionProposal(
                stableID: "r1",
                documentVersion: 1,
                anchor: .snippet("A"),
                original: "A",
                candidate: "B",
                reason: "把 A 改为 B",
                kind: .replace,
                decision: .accepted
            ),
            RevisionProposal(
                stableID: "r2",
                documentVersion: 1,
                anchor: .snippet("B"),
                original: "B",
                candidate: "C",
                reason: "把原稿的 B 改为 C",
                kind: .replace,
                decision: .accepted
            ),
        ]
        let artifact = DraftArtifact(artifactID: "fixed-original", original: original, revisions: proposals)
        let preview = artifact.mergedPreview()
        XCTAssertEqual(preview.acceptedCount, 2)
        XCTAssertEqual(preview.candidate, "B 与 C", "若在上次文本上连续 replaceAll 会得到 C 与 C")
        XCTAssertEqual(preview.appliedCount, 2)
    }

    // MARK: - 6. 唯一匹配：重复 / 缺失 / 重叠出现

    func testAmbiguousAndMissingAnchorsBecomeConflictsAndBlock() {
        let ambiguous = RevisionProposal(
            stableID: "dup",
            documentVersion: 1,
            anchor: .snippet("甲"),
            original: "甲",
            candidate: "丁",
            reason: "重复原文",
            kind: .replace,
            decision: .accepted
        )
        let missing = RevisionProposal(
            stableID: "missing",
            documentVersion: 1,
            anchor: .snippet("丙"),
            original: "丙",
            candidate: "戊",
            reason: "找不到原文",
            kind: .replace,
            decision: .accepted
        )
        let artifact = DraftArtifact(
            artifactID: "ambiguous",
            original: "甲甲 乙",
            revisions: [ambiguous, missing]
        )
        let preview = artifact.mergedPreview()
        XCTAssertEqual(preview.candidate, "甲甲 乙", "冲突建议不应用")
        XCTAssertEqual(preview.items[0].state, .conflict)
        XCTAssertEqual(preview.items[0].conflict, .ambiguousAnchor(occurrences: 2))
        XCTAssertTrue(preview.items[0].conflictReason?.contains("2 次") == true)
        XCTAssertNil(preview.items[0].appliedCandidate)
        XCTAssertEqual(preview.items[1].state, .conflict)
        XCTAssertEqual(preview.items[1].conflict, .anchorNotFound)
        XCTAssertTrue(preview.items[1].conflictReason?.contains("找不到") == true)
        XCTAssertEqual(preview.conflictCount, 2)
        XCTAssertTrue(preview.hasConflicts)
        XCTAssertTrue(preview.isBlockedByConflicts)
        XCTAssertFalse(preview.canWriteBack)

        // 重叠出现也算不唯一："aa" 在 "aaa" 中出现两次。
        let overlapOccurrence = DraftArtifact(
            artifactID: "overlap-occurrence",
            original: "aaa",
            revisions: [
                RevisionProposal(
                    stableID: "o1",
                    documentVersion: 1,
                    anchor: .snippet("aa"),
                    original: "aa",
                    candidate: "b",
                    reason: "重叠匹配测试",
                    decision: .accepted
                ),
            ]
        )
        XCTAssertEqual(
            overlapOccurrence.mergedPreview().items[0].conflict,
            .ambiguousAnchor(occurrences: 2)
        )
    }

    // MARK: - 7. 重叠修改阻断

    func testOverlappingAcceptedRevisionsBlockLaterOne() {
        let original = "甲方应于签收后付款"
        let first = RevisionProposal(
            stableID: "first",
            documentVersion: 1,
            anchor: .snippet("签收后付款"),
            original: "签收后付款",
            candidate: "验收合格后付款",
            reason: "改为验收后付款",
            kind: .replace,
            decision: .accepted
        )
        let second = RevisionProposal(
            stableID: "second",
            documentVersion: 1,
            anchor: .snippet("签收"),
            original: "签收",
            candidate: "签收并验收",
            reason: "在签收后补验收",
            kind: .replace,
            decision: .accepted
        )
        let artifact = DraftArtifact(
            artifactID: "overlap",
            original: original,
            revisions: [first, second]
        )
        let preview = artifact.mergedPreview()
        XCTAssertEqual(preview.items[0].state, .accepted)
        XCTAssertEqual(preview.items[1].state, .conflict)
        XCTAssertEqual(preview.items[1].conflict, .overlap(with: "first"))
        XCTAssertTrue(preview.items[1].conflictReason?.contains("first") == true)
        XCTAssertNil(preview.items[1].appliedCandidate)
        XCTAssertEqual(preview.candidate, "甲方应于验收合格后付款")
        XCTAssertEqual(preview.appliedCount, 1)
        XCTAssertEqual(preview.conflictCount, 1)
        XCTAssertTrue(preview.isBlockedByConflicts)

        // 插入点落在替换区间内部同样算重叠。
        let originalTwo = "甲乙丙"
        let replaceAll = RevisionProposal(
            stableID: "replace-all",
            documentVersion: 1,
            anchor: .snippet("甲乙丙"),
            original: "甲乙丙",
            candidate: "全改",
            reason: "整段替换",
            kind: .replace,
            decision: .accepted
        )
        let insertInside = RevisionProposal(
            stableID: "insert-inside",
            documentVersion: 1,
            anchor: .before("丙"),
            original: "",
            candidate: "插",
            reason: "插入被替换区间内部",
            kind: .insert,
            decision: .accepted
        )
        let collision = DraftArtifact(
            artifactID: "collision",
            original: originalTwo,
            revisions: [replaceAll, insertInside]
        )
        let collisionPreview = collision.mergedPreview()
        XCTAssertEqual(collisionPreview.candidate, "全改")
        XCTAssertEqual(collisionPreview.items[1].state, .conflict)
        XCTAssertEqual(collisionPreview.items[1].conflict, .overlap(with: "replace-all"))
    }

    // MARK: - 8. 过期锚

    func testStaleAnchorVersionBlocksProposal() {
        let stale = RevisionProposal(
            stableID: "stale",
            documentVersion: 1,
            anchor: .snippet("原文"),
            original: "原文",
            candidate: "改文",
            reason: "旧版本建议",
            kind: .replace,
            decision: .accepted
        )
        let artifact = DraftArtifact(
            artifactID: "stale-artifact",
            original: "原文",
            revisions: [stale],
            draftRevision: 2
        )
        let preview = artifact.mergedPreview()
        XCTAssertEqual(preview.items[0].state, .conflict)
        XCTAssertEqual(
            preview.items[0].conflict,
            .staleAnchor(proposalVersion: 1, currentVersion: 2)
        )
        XCTAssertTrue(preview.items[0].conflictReason?.contains("第 1 版") == true)
        XCTAssertTrue(preview.items[0].conflictReason?.contains("第 2 版") == true)
        XCTAssertEqual(preview.candidate, "原文")
        XCTAssertTrue(preview.isBlockedByConflicts)

        // 未决但锚点过期的建议同样标冲突，提示重新生成。
        var pendingArtifact = DraftArtifact(
            artifactID: "stale-pending",
            original: "原文",
            revisions: [
                RevisionProposal(
                    stableID: "pending-stale",
                    documentVersion: 1,
                    anchor: .snippet("原文"),
                    original: "原文",
                    candidate: "改文",
                    reason: "旧版本未决建议",
                    decision: .pending
                ),
            ],
            draftRevision: 3
        )
        XCTAssertEqual(pendingArtifact.mergedPreview().items[0].state, .conflict)
        // 保留原文可以解除冲突阻断。
        pendingArtifact.keep("pending-stale")
        let resolved = pendingArtifact.mergedPreview()
        XCTAssertEqual(resolved.items[0].state, .kept)
        XCTAssertFalse(resolved.hasConflicts)
    }

    // MARK: - 9. 纯插入必须有可靠定位

    func testPureInsertWithoutReliableLocationConflicts() {
        let unlocated = RevisionProposal(
            stableID: "insert-unlocated",
            documentVersion: 1,
            anchor: .unresolved,
            original: "",
            candidate: "新增条款",
            reason: "没有定位的纯插入",
            kind: .insert,
            decision: .accepted
        )
        let wrongAnchor = RevisionProposal(
            stableID: "insert-wrong-anchor",
            documentVersion: 1,
            anchor: .snippet("第一条"),
            original: "",
            candidate: "新增条款",
            reason: "片段锚不能明确前后位置",
            kind: .insert,
            decision: .accepted
        )
        let blocked = DraftArtifact(
            artifactID: "insert-blocked",
            original: "第一条\n第二条",
            revisions: [unlocated, wrongAnchor]
        )
        let preview = blocked.mergedPreview()
        XCTAssertEqual(preview.candidate, "第一条\n第二条")
        XCTAssertEqual(preview.items[0].state, .conflict)
        XCTAssertEqual(preview.items[0].conflict, .insertWithoutLocation)
        XCTAssertTrue(preview.items[0].conflictReason?.contains("缺少可靠定位") == true)
        XCTAssertEqual(preview.items[1].state, .conflict)
        XCTAssertEqual(preview.items[1].conflict, .anchorKindMismatch)
        XCTAssertEqual(preview.conflictCount, 2)

        let located = RevisionProposal(
            stableID: "insert-located",
            documentVersion: 1,
            anchor: .after("第一条"),
            original: "",
            candidate: "\n新增",
            reason: "在第一条后新增",
            kind: .insert,
            decision: .accepted
        )
        let applied = DraftArtifact(
            artifactID: "insert-applied",
            original: "第一条\n第二条",
            revisions: [located]
        )
        let appliedPreview = applied.mergedPreview()
        XCTAssertEqual(appliedPreview.items[0].state, .accepted)
        XCTAssertEqual(appliedPreview.candidate, "第一条\n新增\n第二条")
        XCTAssertEqual(appliedPreview.items[0].range, DraftTextRange(location: 3, length: 0))
    }

    // MARK: - 10. 段落锚

    func testParagraphAnchorRequiresExactParagraphTextAndIndex() {
        let original = "第一条 甲\n第二条 乙\n第三条 丙"
        let valid = RevisionProposal(
            stableID: "para-replace",
            documentVersion: 1,
            anchor: .paragraph(index: 1, text: "第二条 乙"),
            original: "第二条 乙",
            candidate: "第二条 乙（修订）",
            reason: "替换第二段",
            kind: .replace,
            decision: .accepted
        )
        let mismatch = RevisionProposal(
            stableID: "para-mismatch",
            documentVersion: 1,
            anchor: .paragraph(index: 2, text: "第二条 乙"),
            original: "第二条 乙",
            candidate: "错误候选",
            reason: "段序号与原文不符",
            kind: .replace,
            decision: .accepted
        )
        let outOfRange = RevisionProposal(
            stableID: "para-out-of-range",
            documentVersion: 1,
            anchor: .paragraph(index: 9, text: "不存在"),
            original: "不存在",
            candidate: "错误候选",
            reason: "越界段落",
            kind: .replace,
            decision: .accepted
        )
        let artifact = DraftArtifact(
            artifactID: "paragraphs",
            original: original,
            revisions: [valid, mismatch, outOfRange]
        )
        let preview = artifact.mergedPreview()
        XCTAssertEqual(preview.items[0].state, .accepted)
        XCTAssertEqual(preview.candidate, "第一条 甲\n第二条 乙（修订）\n第三条 丙")
        XCTAssertEqual(preview.items[1].state, .conflict)
        XCTAssertEqual(preview.items[1].conflict, .paragraphMismatch(index: 2))
        XCTAssertEqual(preview.items[2].state, .conflict)
        XCTAssertEqual(preview.items[2].conflict, .paragraphMismatch(index: 9))

        // 段落锚也可用于新增：插在该段正文之后。
        let paragraphInsert = RevisionProposal(
            stableID: "para-insert",
            documentVersion: 1,
            anchor: .paragraph(index: 0, text: "第一条 甲"),
            original: "",
            candidate: "\n插入段",
            reason: "第一段后插入",
            kind: .insert,
            decision: .accepted
        )
        let inserted = DraftArtifact(
            artifactID: "paragraph-insert",
            original: original,
            revisions: [paragraphInsert]
        ).mergedPreview()
        XCTAssertEqual(inserted.candidate, "第一条 甲\n插入段\n第二条 乙\n第三条 丙")
    }

    // MARK: - 11. 编辑候选稿后失效旧预览与旧锚

    func testEditingCandidateInvalidatesOldPreviewAndStalesProposals() {
        var artifact = alphaArtifact()
        artifact.accept("p1")
        let oldPreview = artifact.mergedPreview()
        XCTAssertTrue(oldPreview.isCurrent(for: artifact))

        let edited = "用户手动修订后的候选稿文本"
        artifact.editCandidate(to: edited)

        XCTAssertEqual(artifact.draftRevision, 2)
        XCTAssertEqual(artifact.original, edited)
        XCTAssertTrue(oldPreview.isStale(for: artifact), "编辑后旧预览失效")
        XCTAssertFalse(oldPreview.isCurrent(for: artifact))
        XCTAssertFalse(artifact.canUndo, "重新建立版本后旧决定历史失效")
        XCTAssertFalse(artifact.canRedo)

        let newPreview = artifact.mergedPreview()
        XCTAssertEqual(newPreview.candidate, edited, "编辑结果保留，不被旧建议覆盖")
        XCTAssertEqual(newPreview.draftRevision, 2)
        XCTAssertEqual(newPreview.items[0].state, .conflict)
        XCTAssertEqual(
            newPreview.items[0].conflict,
            .staleAnchor(proposalVersion: 1, currentVersion: 2)
        )
        XCTAssertTrue(newPreview.hasConflicts)
        XCTAssertTrue(newPreview.isBlockedByConflicts)

        // 相同文本不算有效编辑，不升级版本。
        let revisionBefore = artifact.draftRevision
        artifact.editCandidate(to: edited)
        XCTAssertEqual(artifact.draftRevision, revisionBefore)
    }

    // MARK: - 12. 保留原文可解除冲突

    func testKeepResolvesMarkedConflictAndKeepsOriginal() {
        var artifact = alphaArtifact()
        artifact.decide("p2", .conflict)
        let marked = artifact.mergedPreview()
        XCTAssertEqual(marked.items[1].state, .conflict)
        XCTAssertEqual(marked.items[1].conflict, .markedConflict)
        XCTAssertTrue(marked.hasConflicts)
        XCTAssertEqual(marked.candidate, artifact.original)

        artifact.keep("p2")
        let kept = artifact.mergedPreview()
        XCTAssertEqual(kept.items[1].state, .kept)
        XCTAssertNil(kept.items[1].conflict)
        XCTAssertEqual(kept.keptCount, 1)
        XCTAssertEqual(kept.conflictCount, 0)
        XCTAssertFalse(kept.hasConflicts)
        XCTAssertEqual(kept.candidate, artifact.original)

        artifact.accept("p1")
        let firstOnly = artifact.mergedPreview()
        XCTAssertEqual(firstOnly.appliedCount, 1)
        XCTAssertEqual(firstOnly.keptCount, 1)
        XCTAssertEqual(firstOnly.candidate, alphaFirstOnlyCandidate)
        XCTAssertFalse(firstOnly.candidate.contains("验收单为准"))
    }

    // MARK: - 13. 原件 / 候选稿比较

    func testDiffComparisonShowsVersionsCountsAndLineDiff() {
        var artifact = alphaArtifact()
        artifact.documentKey = "case-1/虚构合同.docx"
        artifact.baseVersion = "base-v7"
        artifact.accept("p1")
        artifact.keep("p2")

        let preview = artifact.mergedPreview()
        let comparison = artifact.diffComparison()
        XCTAssertEqual(comparison, preview.comparison)
        XCTAssertEqual(comparison, DraftDiffComparison(artifact: artifact))
        XCTAssertEqual(comparison.artifactID, "alpha-artifact")
        XCTAssertEqual(comparison.originalBaseVersion, "base-v7")
        XCTAssertEqual(comparison.documentRevision, 1)
        XCTAssertEqual(comparison.original, artifact.original)
        XCTAssertEqual(comparison.candidate, alphaFirstOnlyCandidate)
        XCTAssertEqual(comparison.acceptedCount, 1)
        XCTAssertEqual(comparison.keptCount, 1)
        XCTAssertEqual(comparison.pendingCount, 0)
        XCTAssertEqual(comparison.conflictCount, 0)
        XCTAssertEqual(comparison.appliedCount, 1)
        XCTAssertFalse(comparison.hasConflicts)
        XCTAssertFalse(comparison.hasPending)
        XCTAssertTrue(comparison.changedLineCount > 0)
        XCTAssertTrue(comparison.lines.contains { $0.kind == .delete && $0.text.contains("货款以货物交付之日起算") })
        XCTAssertTrue(comparison.lines.contains { $0.kind == .insert && $0.text.contains("货款以签收单载明的签收之日起算") })
        XCTAssertTrue(comparison.lines.contains { $0.kind == .equal && $0.text.contains("合同第二条") })
        XCTAssertTrue(comparison.summaryText.contains("原件 base-v7"))
        XCTAssertTrue(comparison.summaryText.contains("候选第 1 版"))
        XCTAssertTrue(comparison.summaryText.contains("采纳 1"))
        XCTAssertTrue(comparison.summaryText.contains("保留 1"))
        XCTAssertTrue(comparison.summaryText.contains("未决 0"))
        XCTAssertTrue(comparison.summaryText.contains("冲突 0"))

        let standaloneSummary = alphaArtifact().diffComparison().summaryText
        XCTAssertTrue(standaloneSummary.contains("独立新稿"))
    }

    // MARK: - 14. 决定历史记录与撤回/重做

    func testDecisionHistoryRecordsChangesAndUndoRedoRestoresSnapshots() {
        var artifact = alphaArtifact()
        XCTAssertEqual(artifact.decisionHistory.count, 1)
        XCTAssertEqual(
            artifact.decisionHistory[0].decisions,
            ["p1": .pending, "p2": .pending]
        )
        XCTAssertFalse(artifact.canUndo)
        XCTAssertFalse(artifact.canRedo)

        artifact.accept("p1")
        XCTAssertEqual(artifact.decisionHistory.count, 2)
        XCTAssertEqual(artifact.decisionHistory.last?.changedProposalID, "p1")
        XCTAssertEqual(artifact.decisionHistory.last?.decision, .accepted)
        XCTAssertEqual(artifact.currentDecisions["p1"], .accepted)

        artifact.keep("p2")
        XCTAssertEqual(artifact.decisionHistory.count, 3)
        XCTAssertEqual(artifact.decisionHistory.last?.changedProposalID, "p2")
        XCTAssertEqual(artifact.decisionHistory.last?.decision, .kept)

        // 重复设置同一决定与未知建议不产生新历史。
        artifact.accept("p1")
        artifact.decide("missing", .accepted)
        XCTAssertEqual(artifact.decisionHistory.count, 3)

        XCTAssertTrue(artifact.undoDecision())
        XCTAssertEqual(artifact.decisionCursor, 1)
        XCTAssertEqual(artifact.currentDecisions, ["p1": .accepted, "p2": .pending])
        XCTAssertTrue(artifact.canRedo)

        XCTAssertTrue(artifact.redoDecision())
        XCTAssertEqual(artifact.decisionCursor, 2)
        XCTAssertEqual(artifact.currentDecisions, ["p1": .accepted, "p2": .kept])

        artifact.revertToPending("p2")
        XCTAssertEqual(artifact.currentDecisions["p2"], .pending)
        XCTAssertFalse(artifact.canRedo, "新决定截断旧重做分支")
    }

    // MARK: - 15. 切案隔离：甲案 / 乙案独立，返回甲案完整恢复

    func testCaseSwitchKeepsIndependentDecisionsAndRestoresAlpha() {
        var alpha = alphaArtifact()
        alpha.accept("p1")
        alpha.accept("p2")
        XCTAssertTrue(alpha.undoDecision())
        let alphaExpected = alpha
        let alphaExpectedPreview = alpha.mergedPreview()
        XCTAssertEqual(alphaExpectedPreview.acceptedCount, 1)
        XCTAssertEqual(alphaExpectedPreview.pendingCount, 1)

        // 模拟切到乙案：只操作乙案自己的值，stableID 同为 p1/p2 也不串。
        var beta = betaArtifact()
        XCTAssertEqual(beta.mergedPreview().pendingCount, 2)
        beta.accept("p1")
        let betaPreview = beta.mergedPreview()
        XCTAssertEqual(betaPreview.candidate, "合同第三条：货物验收以双方签署的验收单为准。\n合同第四条：争议由合同签订地法院管辖。")
        XCTAssertEqual(betaPreview.acceptedCount, 1)
        XCTAssertEqual(betaPreview.pendingCount, 1)
        XCTAssertFalse(betaPreview.candidate.contains("签收单"))
        XCTAssertEqual(beta.currentDecisions, ["p1": .accepted, "p2": .pending])
        XCTAssertEqual(alpha.currentDecisions, ["p1": .accepted, "p2": .pending])
        // 乙案采纳 p1 后，甲案预览仍是甲案内容。
        let restoredAlpha = alpha
        XCTAssertEqual(restoredAlpha, alphaExpected)
        XCTAssertEqual(restoredAlpha.mergedPreview(), alphaExpectedPreview)
        XCTAssertEqual(restoredAlpha.mergedPreview().candidate, alphaFirstOnlyCandidate)
        XCTAssertEqual(beta.mergedPreview().candidate, betaPreview.candidate)

        // 返回甲案后仍可继续撤回 / 重做，决定历史完整恢复。
        var returned = restoredAlpha
        XCTAssertTrue(returned.canRedo)
        XCTAssertTrue(returned.redoDecision())
        XCTAssertEqual(returned.mergedPreview().candidate, alphaBothCandidate)

        // 两案均没有写回 / 恢复端点可调用：输出动作仅预览、复制、另存。
        for preview in [alphaExpectedPreview, betaPreview, returned.mergedPreview()] {
            XCTAssertEqual(preview.allowedActions, [.preview, .copy, .saveAs])
            XCTAssertFalse(preview.canWriteBack)
        }
    }

    // MARK: - 16. DraftPreviewView 值驱动；无回调禁用

    @MainActor
    func testDraftPreviewViewDisablesActionsWithoutCallbacks() {
        var artifact = alphaArtifact()
        artifact.accept("p1")
        let preview = artifact.mergedPreview()

        let bare = DraftPreviewView(preview: preview)
        XCTAssertFalse(bare.isDecideEnabled)
        XCTAssertFalse(bare.isUndoEnabled)
        XCTAssertFalse(bare.isRedoEnabled)
        XCTAssertFalse(bare.isCopyEnabled)
        XCTAssertFalse(bare.isSaveAsEnabled)
        for item in preview.items {
            XCTAssertFalse(bare.canAccept(item))
            XCTAssertFalse(bare.canKeep(item))
        }

        let wired = DraftPreviewView(
            preview: preview,
            onDecide: { _, _ in },
            onUndo: {},
            onRedo: {},
            onCopy: { _ in },
            onSaveAs: { _ in }
        )
        XCTAssertTrue(wired.isDecideEnabled)
        XCTAssertTrue(wired.isUndoEnabled)
        XCTAssertFalse(wired.isRedoEnabled, "preview 当前没有可重做的决定")
        XCTAssertTrue(wired.isCopyEnabled)
        XCTAssertTrue(wired.isSaveAsEnabled)

        let acceptedItem = preview.items[0]
        let pendingItem = preview.items[1]
        XCTAssertFalse(wired.canAccept(acceptedItem), "已采纳项不能重复采纳")
        XCTAssertTrue(wired.canKeep(acceptedItem))
        XCTAssertTrue(wired.canAccept(pendingItem))
        XCTAssertTrue(wired.canKeep(pendingItem))

        // 只给决定回调：撤回/重做/复制/另存仍禁用。
        let partial = DraftPreviewView(preview: preview, onDecide: { _, _ in })
        XCTAssertTrue(partial.isDecideEnabled)
        XCTAssertFalse(partial.isUndoEnabled)
        XCTAssertFalse(partial.isRedoEnabled)
        XCTAssertFalse(partial.isCopyEnabled)
        XCTAssertFalse(partial.isSaveAsEnabled)
        XCTAssertEqual(preview.allowedActions, [.preview, .copy, .saveAs])
    }

    @MainActor
    func testDraftPreviewViewConflictRowShowsReasonAndOnlyAllowsKeep() {
        var conflictArtifact = DraftArtifact(
            artifactID: "view-conflict",
            original: "重复 重复",
            revisions: [
                RevisionProposal(
                    stableID: "c1",
                    documentVersion: 1,
                    anchor: .snippet("重复"),
                    original: "重复",
                    candidate: "唯一",
                    reason: "无法唯一定位",
                    kind: .replace
                ),
            ]
        )
        conflictArtifact.accept("c1")
        let preview = conflictArtifact.mergedPreview()
        let item = preview.items[0]
        XCTAssertEqual(item.state, .conflict)
        XCTAssertEqual(item.conflictReason, "锚点片段在原文中出现 2 次，无法唯一匹配，未应用。")
        XCTAssertTrue(preview.hasConflicts)

        let view = DraftPreviewView(
            preview: preview,
            onDecide: { _, _ in },
            onUndo: {},
            onRedo: {}
        )
        XCTAssertFalse(view.canAccept(item), "冲突项不能采纳，需重新生成建议")
        XCTAssertTrue(view.canKeep(item), "冲突项可保留原文 / 不添加以解除阻断")
        XCTAssertTrue(view.isUndoEnabled)
        XCTAssertFalse(view.isRedoEnabled)
        XCTAssertFalse(view.isCopyEnabled)
        XCTAssertFalse(view.isSaveAsEnabled)
    }
}

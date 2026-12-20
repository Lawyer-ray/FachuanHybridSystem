import XCTest
@testable import FachuanKit

final class WorkspaceModelTests: XCTestCase {
    private let account = AccountNamespace(
        apiURL: URL(string: "https://app.example.test/api/v1")!,
        userID: 7
    )

    private func sourceKey(
        message: String = "local-m1",
        lane: String? = "pi",
        citeNo: Int = 1,
        session: String = "s1"
    ) -> SourceKey {
        SourceKey(
            account: account,
            session: session,
            stableMessageID: message,
            lane: lane,
            citeNo: citeNo
        )
    }

    private func makeCitation(
        citeNo: Int = 1,
        kind: String = "case",
        refId: Int? = 9,
        name: String = "某案",
        page: Int? = nil,
        clause: String? = nil,
        text: String? = nil
    ) -> Citation {
        Citation(
            citeNo: citeNo,
            kind: kind,
            refId: refId,
            name: name,
            page: page,
            clause: clause,
            chunkId: nil,
            text: text,
            keywords: nil
        )
    }

    // MARK: - 键与基础状态

    func testWorkspaceTabTitlesFollowOriginalRevisionDraftOrder() {
        XCTAssertEqual(WorkspaceTab.allCases, [.original, .revision, .draft])
        XCTAssertEqual(WorkspaceTab.original.title, "原文")
        XCTAssertEqual(WorkspaceTab.revision.title, "修订")
        XCTAssertEqual(WorkspaceTab.draft.title, "草稿")
    }

    func testSourceKeyScopesCiteNoToMessageLaneAndSession() {
        let k1 = sourceKey(message: "m-a", lane: "pi", citeNo: 1)
        XCTAssertEqual(k1, sourceKey(message: "m-a", lane: "pi", citeNo: 1))
        XCTAssertNotEqual(k1, sourceKey(message: "m-b", lane: "pi", citeNo: 1))
        XCTAssertNotEqual(k1, sourceKey(message: "m-a", lane: "dsh", citeNo: 1))
        XCTAssertNotEqual(k1, sourceKey(message: "m-a", lane: "pi", citeNo: 1, session: "s2"))
        XCTAssertNotEqual(k1, sourceKey(message: "m-a", lane: "pi", citeNo: 2))
        XCTAssertTrue(k1.isValid)
        XCTAssertFalse(sourceKey(citeNo: 0).isValid)
        XCTAssertFalse(sourceKey(message: "  ").isValid)
        XCTAssertFalse(sourceKey(session: "").isValid)
    }

    func testDocumentKeyIncludesBaseVersionAndValidatesTrustedSubpath() {
        let base = DocumentKey(
            account: account, ownerKind: .contract, ownerID: 8,
            subpath: "一审/合同.docx", baseVersion: "mtime-1"
        )
        XCTAssertEqual(base, DocumentKey(
            account: account, ownerKind: .contract, ownerID: 8,
            subpath: "一审/合同.docx", baseVersion: "mtime-1"
        ))
        XCTAssertNotEqual(base, DocumentKey(
            account: account, ownerKind: .contract, ownerID: 8,
            subpath: "一审/合同.docx", baseVersion: "mtime-2"
        ))
        XCTAssertNotEqual(base, DocumentKey(
            account: account, ownerKind: .caseGroup, ownerID: 8,
            subpath: "一审/合同.docx", baseVersion: "mtime-1"
        ))
        XCTAssertTrue(base.isValid)

        let badSubpaths = [
            "", " 一审/合同.docx", "一审/合同.docx ", "/一审/合同.docx",
            "一审/../合同.docx", "一审//合同.docx", "一审/./合同.docx",
            "一审/合同.docx/", "一审\\合同.docx",
        ]
        for bad in badSubpaths {
            XCTAssertNil(DocumentKey.trustedSubpath(bad), bad)
            let key = DocumentKey(account: account, ownerKind: .contract, ownerID: 8, subpath: bad)
            XCTAssertFalse(key.isValid, bad)
        }
        XCTAssertFalse(DocumentKey(account: account, ownerKind: .contract, ownerID: 0, subpath: "合同.docx").isValid)
    }

    func testBodyStateMapsEmptyCitationTextToMissing() {
        XCTAssertEqual(WorkspaceBodyState.from(text: nil), WorkspaceBodyState.missing)
        XCTAssertEqual(WorkspaceBodyState.from(text: ""), WorkspaceBodyState.missing)
        XCTAssertEqual(WorkspaceBodyState.from(text: " \n\t "), WorkspaceBodyState.missing)
        XCTAssertEqual(WorkspaceBodyState.from(text: "第五条 当事人应当……"), WorkspaceBodyState.available("第五条 当事人应当……"))
        XCTAssertTrue(WorkspaceBodyState.missing.isMissing)
        XCTAssertNil(WorkspaceBodyState.missing.text)
        XCTAssertEqual(WorkspaceBodyState.available("正文").text, "正文")
        XCTAssertFalse(WorkspaceBodyState.loading.isMissing)
        XCTAssertNotEqual(WorkspaceBodyState.failed("网络错误"), WorkspaceBodyState.missing)
    }

    // MARK: - 无选中不占位

    func testNoSelectionLeavesNoPlaceholderAndRejectsMutations() {
        var state = WindowWorkspaceState(account: account, session: "s1")
        XCTAssertFalse(state.isOpen)
        XCTAssertNil(state.selection)
        XCTAssertNil(state.currentTarget)
        XCTAssertNil(state.currentTab)
        XCTAssertNil(state.currentArtifactID)
        XCTAssertNil(state.currentArtifact)
        XCTAssertNil(state.currentBody)
        XCTAssertNil(state.currentDraft)
        XCTAssertNil(state.currentRevision)
        XCTAssertFalse(state.selectTab(.revision))
        XCTAssertFalse(state.editDraft("不应写入"))
        XCTAssertFalse(state.setRevision(RewriteArgs(original: "旧", replacement: "新")))
        XCTAssertFalse(state.setBodyState(.available("正文")))
        state.close()
        XCTAssertNil(state.selection)

        XCTAssertFalse(state.openCitation(sourceKey(citeNo: 0)))
        XCTAssertFalse(state.openCitation(sourceKey(message: " ")))
        XCTAssertNil(state.selection)
        XCTAssertFalse(state.isOpen)
    }

    // MARK: - 打开、幂等与返回

    func testReopeningSameCitationIsIdempotent() {
        var state = WindowWorkspaceState(account: account, session: "s1")
        let key = sourceKey()
        XCTAssertTrue(state.openCitation(key))
        XCTAssertEqual(state.currentTarget, WorkspaceSelection.Target.citation(key))
        XCTAssertEqual(state.currentTab, WorkspaceTab.original)
        XCTAssertEqual(state.currentBody, WorkspaceBodyState.missing)

        XCTAssertTrue(state.selectTab(.draft))
        XCTAssertTrue(state.editDraft("第一稿"))
        let revision = RewriteArgs(original: "旧句", replacement: "新句", filename: "合同.docx")
        XCTAssertTrue(state.setRevision(revision))
        XCTAssertTrue(state.selectTab(.revision))
        let before = state

        XCTAssertTrue(state.openCitation(key))
        XCTAssertEqual(state, before)
        XCTAssertEqual(state.currentTab, WorkspaceTab.revision)
        XCTAssertEqual(state.currentDraft?.text, "第一稿")
        XCTAssertEqual(state.currentDraft?.revision, 1)
        XCTAssertEqual(state.currentRevision, revision)
    }

    func testSwitchingCitationKeepsEarlierDraftAndRevision() {
        var state = WindowWorkspaceState(account: account, session: "s1")
        let first = sourceKey(message: "m1", citeNo: 1)
        let second = sourceKey(message: "m1", citeNo: 2)
        XCTAssertTrue(state.openCitation(first))
        XCTAssertTrue(state.editDraft("甲稿"))
        let revision = RewriteArgs(original: "原", replacement: "改")
        XCTAssertTrue(state.setRevision(revision))
        XCTAssertTrue(state.selectTab(.revision))
        let firstID = state.currentArtifactID

        XCTAssertTrue(state.openCitation(second))
        XCTAssertNotEqual(state.currentArtifactID, firstID)
        XCTAssertEqual(state.currentTab, WorkspaceTab.original)
        XCTAssertEqual(state.currentDraft?.text, "")
        XCTAssertNil(state.currentRevision)
        XCTAssertTrue(state.editDraft("乙稿"))

        XCTAssertTrue(state.openCitation(first))
        XCTAssertEqual(state.currentArtifactID, firstID)
        XCTAssertEqual(state.currentTab, WorkspaceTab.revision)
        XCTAssertEqual(state.currentDraft?.text, "甲稿")
        XCTAssertEqual(state.currentRevision, revision)
    }

    func testClosingPanelKeepsDraftAndRevision() {
        var state = WindowWorkspaceState(account: account, session: "s1")
        let key = sourceKey()
        XCTAssertTrue(state.openCitation(key))
        XCTAssertTrue(state.editDraft("保留稿"))
        let revision = RewriteArgs(original: "原文", replacement: "修订")
        XCTAssertTrue(state.setRevision(revision))
        XCTAssertTrue(state.selectTab(.draft))
        let artifactID = state.currentArtifactID
        state.close()

        XCTAssertFalse(state.isOpen)
        XCTAssertNil(state.selection)
        XCTAssertNil(state.currentArtifactID)
        XCTAssertNil(state.currentDraft)
        XCTAssertNil(state.currentRevision)
        XCTAssertFalse(state.editDraft("不应生效"))

        XCTAssertTrue(state.openCitation(key))
        XCTAssertEqual(state.currentArtifactID, artifactID)
        XCTAssertEqual(state.currentTab, WorkspaceTab.draft)
        XCTAssertEqual(state.currentDraft?.text, "保留稿")
        XCTAssertEqual(state.currentRevision, revision)
    }

    // MARK: - K1 作用域与正文状态

    func testCiteNoOneIsScopedToItsOwnMessageAndCitation() {
        var state = WindowWorkspaceState(account: account, session: "s1")
        let k1MessageA = sourceKey(message: "m-a", citeNo: 1)
        let k1MessageB = sourceKey(message: "m-b", citeNo: 1)
        let citationK1 = makeCitation(
            citeNo: 1, kind: "statute", refId: nil, name: "《民法典》第 577 条",
            clause: "577", text: "法条正文"
        )
        let citationK2 = makeCitation(
            citeNo: 2, kind: "statute", refId: nil, name: "《民法典》第 578 条",
            clause: "578", text: "另一条法条"
        )

        // 引用对象编号与 key 不一致：拒绝，不把别的 K 号正文挂到 K1 上。
        XCTAssertFalse(state.openCitation(k1MessageA, citation: citationK2))
        XCTAssertNil(state.selection)

        XCTAssertTrue(state.openCitation(k1MessageA, citation: citationK1))
        XCTAssertEqual(state.currentBody, WorkspaceBodyState.available("法条正文"))
        XCTAssertTrue(state.editDraft("消息 A 的稿"))

        // 另一条消息里的 K1 是另一个来源，不串稿。
        XCTAssertTrue(state.openCitation(k1MessageB, citation: citationK1))
        XCTAssertNotEqual(state.currentTarget, WorkspaceSelection.Target.citation(k1MessageA))
        XCTAssertEqual(state.currentDraft?.text, "")
        XCTAssertTrue(state.editDraft("消息 B 的稿"))

        // 同一条消息不同栏的 K1 也不共用草稿。
        let k1OtherLane = sourceKey(message: "m-a", lane: "dsh", citeNo: 1)
        XCTAssertTrue(state.openCitation(k1OtherLane))
        XCTAssertNotEqual(state.currentTarget, WorkspaceSelection.Target.citation(k1MessageA))
        XCTAssertEqual(state.currentDraft?.text, "")

        XCTAssertTrue(state.openCitation(k1MessageA))
        XCTAssertEqual(state.currentDraft?.text, "消息 A 的稿")
        XCTAssertEqual(state.currentBody, WorkspaceBodyState.available("法条正文"))
    }

    // MARK: - 切会话隔离

    func testSwitchSessionIsolatesSelectionDraftsAndStaleKeys() {
        var state = WindowWorkspaceState(account: account, session: "s1")
        let keyA = sourceKey(message: "m1", citeNo: 1, session: "s1")
        XCTAssertTrue(state.openCitation(keyA))
        XCTAssertTrue(state.editDraft("会话一草稿"))
        XCTAssertTrue(state.setRevision(RewriteArgs(original: "a", replacement: "b")))
        XCTAssertTrue(state.selectTab(.revision))
        let idA = state.currentArtifactID
        let doc = DocumentKey(account: account, ownerKind: .caseGroup, ownerID: 3, subpath: "卷宗.pdf", baseVersion: "v1")
        XCTAssertTrue(state.openDocument(doc))
        XCTAssertTrue(state.editDraft("会话一文档稿"))
        let docIDInS1 = state.currentArtifactID

        state.switchSession("s2")
        XCTAssertNil(state.selection)
        XCTAssertFalse(state.isOpen)
        XCTAssertFalse(state.openCitation(keyA))
        XCTAssertNil(state.selection)

        let keyB = sourceKey(message: "m1", citeNo: 1, session: "s2")
        XCTAssertTrue(state.openCitation(keyB))
        XCTAssertNotEqual(state.currentArtifactID, idA)
        XCTAssertEqual(state.currentTab, WorkspaceTab.original)
        XCTAssertEqual(state.currentDraft?.text, "")
        XCTAssertNil(state.currentRevision)
        XCTAssertTrue(state.editDraft("会话二草稿"))

        // 同一文档在两个会话也各有草稿。
        XCTAssertTrue(state.openDocument(doc))
        XCTAssertNotEqual(state.currentArtifactID, docIDInS1)
        XCTAssertEqual(state.currentDraft?.text, "")
        XCTAssertTrue(state.editDraft("会话二文档稿"))
        let docIDInS2 = state.currentArtifactID

        state.switchSession("s1")
        XCTAssertNil(state.selection)
        XCTAssertTrue(state.openCitation(keyA))
        XCTAssertEqual(state.currentArtifactID, idA)
        XCTAssertEqual(state.currentTab, WorkspaceTab.revision)
        XCTAssertEqual(state.currentDraft?.text, "会话一草稿")
        XCTAssertEqual(state.currentRevision, RewriteArgs(original: "a", replacement: "b"))
        XCTAssertTrue(state.openDocument(doc))
        XCTAssertEqual(state.currentArtifactID, docIDInS1)
        XCTAssertEqual(state.currentDraft?.text, "会话一文档稿")
        XCTAssertNotEqual(docIDInS1, docIDInS2)
    }

    // MARK: - 服务端 ID 绑定

    func testBindServerIDPreservesLocalStableMappingAndSelection() {
        var state = WindowWorkspaceState(account: account, session: "s1")
        let local = sourceKey(message: "local-1", lane: "pi", citeNo: 1)
        XCTAssertTrue(state.openCitation(local))
        XCTAssertTrue(state.editDraft("本地稿"))
        let selectionBefore = state.selection

        XCTAssertTrue(state.bindServerID(42, to: "local-1"))
        XCTAssertEqual(state.stableMessageID(forServerID: 42), "local-1")
        XCTAssertEqual(state.selection, selectionBefore)
        XCTAssertEqual(state.currentDraft?.text, "本地稿")
        XCTAssertEqual(state.sourceKey(forServerID: 42, lane: "pi", citeNo: 1), local)

        XCTAssertTrue(state.bindServerID(42, to: "local-1"))
        XCTAssertFalse(state.bindServerID(42, to: "local-2"))
        XCTAssertEqual(state.stableMessageID(forServerID: 42), "local-1")
        XCTAssertFalse(state.bindServerID(0, to: "local-1"))
        XCTAssertFalse(state.bindServerID(43, to: "  "))

        // 同一本地消息换了回执号，两号都保留指向本地稳定 ID。
        XCTAssertTrue(state.bindServerID(43, to: "local-1"))
        XCTAssertEqual(state.stableMessageID(forServerID: 43), "local-1")

        let restored = state.sourceKey(forServerID: 42, lane: "pi", citeNo: 1)
        XCTAssertEqual(restored, local)
        let snapshot = state
        XCTAssertTrue(state.openCitation(restored!))
        XCTAssertEqual(state, snapshot)
    }

    func testServerIDBindingIsScopedToSession() {
        var state = WindowWorkspaceState(account: account, session: "s1")
        XCTAssertTrue(state.bindServerID(42, to: "local-1"))
        XCTAssertEqual(state.stableMessageID(forServerID: 42), "local-1")

        state.switchSession("s2")
        XCTAssertNil(state.stableMessageID(forServerID: 42))
        XCTAssertNil(state.sourceKey(forServerID: 42, lane: "pi", citeNo: 1))

        state.switchSession("s1")
        XCTAssertEqual(state.stableMessageID(forServerID: 42), "local-1")
        XCTAssertEqual(
            state.sourceKey(forServerID: 42, lane: "pi", citeNo: 1),
            sourceKey(message: "local-1", lane: "pi", citeNo: 1)
        )
    }

    // MARK: - WorkspaceRoute

    func testRouteOpensDocumentOnlyForTrustedOwnerSubpathAndConsistentClaim() {
        let caseCitation = makeCitation(citeNo: 1, kind: "case", refId: 9, name: "某案")
        let caseRoute = WorkspaceRoute.resolve(
            account: account,
            citation: caseCitation,
            trustedOwner: WorkspaceOwner(kind: .caseGroup, id: 9),
            subpath: "一审/合同.docx",
            baseVersion: "mtime-3"
        )
        XCTAssertEqual(caseRoute, WorkspaceRoute.document(DocumentKey(
            account: account, ownerKind: .caseGroup, ownerID: 9,
            subpath: "一审/合同.docx", baseVersion: "mtime-3"
        )))

        let contractCitation = makeCitation(citeNo: 2, kind: "contract", refId: 4, name: "委托合同")
        guard case .document(let contractDoc) = WorkspaceRoute.resolve(
            account: account, citation: contractCitation,
            trustedOwner: WorkspaceOwner(kind: .contract, id: 4),
            subpath: "合同正文.docx"
        ) else { return XCTFail("归属一致的合同引用应打开文档") }
        XCTAssertEqual(contractDoc.ownerKind, WorkspaceOwnerKind.contract)
        XCTAssertEqual(contractDoc.ownerID, 4)
        XCTAssertNil(contractDoc.baseVersion)

        // file 引用自身不带 owner，可信任调用方给出的 owner+subpath。
        let fileCitation = makeCitation(citeNo: 3, kind: "file", refId: nil, name: "验收单.pdf")
        guard case .document(let fileDoc) = WorkspaceRoute.resolve(
            account: account, citation: fileCitation,
            trustedOwner: WorkspaceOwner(kind: .caseGroup, id: 9),
            subpath: "二审/验收单.pdf",
            baseVersion: "mtime-9"
        ) else { return XCTFail("可信 owner+subpath 的文件引用应打开文档") }
        XCTAssertEqual(fileDoc.subpath, "二审/验收单.pdf")
        XCTAssertEqual(fileDoc.baseVersion, "mtime-9")
    }

    func testRouteDegradesStatuteAndJudgmentToTextExcerpt() {
        let owner = WorkspaceOwner(kind: .caseGroup, id: 9)
        let statute = makeCitation(
            citeNo: 1, kind: "statute", refId: 9, name: "《民法典》第 577 条",
            page: 3, clause: "577", text: "当事人一方不履行合同义务…"
        )
        guard case .textExcerpt(let statuteExcerpt) = WorkspaceRoute.resolve(
            account: account, citation: statute, trustedOwner: owner, subpath: "一审/合同.docx"
        ) else { return XCTFail("法条必须降级为文字摘录") }
        XCTAssertEqual(statuteExcerpt.reason, WorkspaceRoute.ExcerptReason.statute)
        XCTAssertEqual(statuteExcerpt.title, "《民法典》第 577 条")
        XCTAssertEqual(statuteExcerpt.location, "第 577 条")
        XCTAssertEqual(statuteExcerpt.body, WorkspaceBodyState.available("当事人一方不履行合同义务…"))

        let judgment = makeCitation(citeNo: 2, kind: "judgment", refId: 9, name: "某判决", page: 4)
        guard case .textExcerpt(let judgmentExcerpt) = WorkspaceRoute.resolve(
            account: account, citation: judgment, trustedOwner: owner, subpath: "一审/合同.docx"
        ) else { return XCTFail("裁判文书必须降级为文字摘录") }
        XCTAssertEqual(judgmentExcerpt.reason, WorkspaceRoute.ExcerptReason.judgment)
        XCTAssertEqual(judgmentExcerpt.location, "第 4 页")
        XCTAssertEqual(judgmentExcerpt.body, WorkspaceBodyState.missing)
    }

    func testRouteDegradesMissingOwnerInvalidSubpathAndOwnerMismatch() {
        let caseCitation = makeCitation(citeNo: 1, kind: "case", refId: 9, name: "某案", text: "片段")
        let caseOwner = WorkspaceOwner(kind: .caseGroup, id: 9)

        func reason(_ citation: Citation, _ owner: WorkspaceOwner?, _ subpath: String?) -> WorkspaceRoute.ExcerptReason? {
            guard case .textExcerpt(let excerpt) = WorkspaceRoute.resolve(
                account: account, citation: citation, trustedOwner: owner, subpath: subpath
            ) else { return nil }
            return excerpt.reason
        }

        XCTAssertEqual(reason(caseCitation, nil, "一审/合同.docx"), WorkspaceRoute.ExcerptReason.missingOwner)
        XCTAssertEqual(
            reason(caseCitation, WorkspaceOwner(kind: .caseGroup, id: 0), "一审/合同.docx"),
            WorkspaceRoute.ExcerptReason.missingOwner
        )
        XCTAssertEqual(reason(caseCitation, caseOwner, "../合同.docx"), WorkspaceRoute.ExcerptReason.invalidSubpath)
        XCTAssertEqual(reason(caseCitation, caseOwner, "/一审/合同.docx"), WorkspaceRoute.ExcerptReason.invalidSubpath)
        XCTAssertEqual(reason(caseCitation, caseOwner, nil), WorkspaceRoute.ExcerptReason.invalidSubpath)
        XCTAssertEqual(
            reason(caseCitation, WorkspaceOwner(kind: .contract, id: 9), "一审/合同.docx"),
            WorkspaceRoute.ExcerptReason.ownerMismatch
        )
        XCTAssertEqual(
            reason(caseCitation, WorkspaceOwner(kind: .caseGroup, id: 10), "一审/合同.docx"),
            WorkspaceRoute.ExcerptReason.ownerMismatch
        )
        let noRef = makeCitation(citeNo: 2, kind: "case", refId: nil, name: "某案")
        XCTAssertEqual(reason(noRef, caseOwner, "一审/合同.docx"), WorkspaceRoute.ExcerptReason.missingOwner)
        let unknown = makeCitation(citeNo: 3, kind: "other", refId: 9, name: "未知")
        XCTAssertEqual(reason(unknown, caseOwner, "一审/合同.docx"), WorkspaceRoute.ExcerptReason.unsupportedKind)

        guard case .textExcerpt(let excerpt) = WorkspaceRoute.resolve(account: account, citation: caseCitation) else {
            return XCTFail("缺 owner 必须降级为文字摘录")
        }
        XCTAssertEqual(excerpt.body, WorkspaceBodyState.available("片段"))
        XCTAssertEqual(excerpt.title, "某案")
        XCTAssertEqual(excerpt.location, "未标注定位")
    }

    // MARK: - 文档路由接线

    func testTrustedDocumentRouteSelectsSharedDocumentArtifact() {
        var state = WindowWorkspaceState(account: account, session: "s1")
        let owner = WorkspaceOwner(kind: .caseGroup, id: 9)
        let docKey = DocumentKey(
            account: account, ownerKind: .caseGroup, ownerID: 9,
            subpath: "一审/合同.docx", baseVersion: "mtime-3"
        )
        let k1MessageA = sourceKey(message: "m-a", citeNo: 1)
        let k1MessageB = sourceKey(message: "m-b", citeNo: 1)
        let caseCitation = makeCitation(citeNo: 1, kind: "case", refId: 9, name: "某案", text: "案件摘要")

        XCTAssertTrue(state.openCitation(
            k1MessageA, citation: caseCitation, trustedOwner: owner,
            subpath: "一审/合同.docx", baseVersion: "mtime-3"
        ))
        XCTAssertEqual(state.currentTarget, WorkspaceSelection.Target.document(docKey))
        XCTAssertEqual(state.currentBody, WorkspaceBodyState.loading)
        XCTAssertEqual(state.currentTab, WorkspaceTab.original)
        XCTAssertTrue(state.setBodyState(.available("合同正文")))
        XCTAssertTrue(state.editDraft("文档草稿"))

        // 另一条消息的 K1 指向同一文档：落到同一份文档产物，草稿共享。
        XCTAssertTrue(state.openCitation(
            k1MessageB, citation: caseCitation, trustedOwner: owner,
            subpath: "一审/合同.docx", baseVersion: "mtime-3"
        ))
        XCTAssertEqual(state.currentTarget, WorkspaceSelection.Target.document(docKey))
        XCTAssertEqual(state.currentBody, WorkspaceBodyState.available("合同正文"))
        XCTAssertEqual(state.currentDraft?.text, "文档草稿")

        // 法条走文字摘录，不碰文档产物。
        let statute = makeCitation(
            citeNo: 2, kind: "statute", refId: nil, name: "《民法典》第 577 条",
            clause: "577", text: "法条正文"
        )
        let k2 = sourceKey(message: "m-b", citeNo: 2)
        XCTAssertTrue(state.openCitation(k2, citation: statute, trustedOwner: owner, subpath: "一审/合同.docx"))
        XCTAssertEqual(state.currentTarget, WorkspaceSelection.Target.citation(k2))
        XCTAssertEqual(state.currentBody, WorkspaceBodyState.available("法条正文"))
        XCTAssertEqual(state.currentDraft?.text, "")

        XCTAssertTrue(state.openDocument(docKey))
        XCTAssertEqual(state.currentBody, WorkspaceBodyState.available("合同正文"))
        XCTAssertEqual(state.currentDraft?.text, "文档草稿")
    }

    func testOpenDocumentRejectsForeignAccountAndUntrustedKey() {
        var state = WindowWorkspaceState(account: account, session: "s1")
        let otherAccount = AccountNamespace(
            apiURL: URL(string: "https://app.example.test/api/v1")!,
            userID: 8
        )
        XCTAssertNotEqual(otherAccount, account)
        let foreign = DocumentKey(account: otherAccount, ownerKind: .contract, ownerID: 4, subpath: "合同.docx")
        XCTAssertFalse(state.openDocument(foreign))
        XCTAssertFalse(state.openDocument(DocumentKey(account: account, ownerKind: .contract, ownerID: 4, subpath: "../合同.docx")))
        XCTAssertFalse(state.openDocument(DocumentKey(account: account, ownerKind: .contract, ownerID: 0, subpath: "合同.docx")))
        XCTAssertNil(state.selection)
    }

    func testDocumentBodyMovesFromLoadingToAvailableAndSurvivesReopen() {
        var state = WindowWorkspaceState(account: account, session: "s1")
        let doc = DocumentKey(
            account: account, ownerKind: .contract, ownerID: 4,
            subpath: "一审/合同.docx", baseVersion: "v1"
        )
        XCTAssertTrue(state.openDocument(doc))
        XCTAssertEqual(state.currentBody, WorkspaceBodyState.loading)
        XCTAssertTrue(state.selectTab(.draft))
        XCTAssertTrue(state.setBodyState(.failed("读取超时")))
        XCTAssertEqual(state.currentBody, WorkspaceBodyState.failed("读取超时"))
        XCTAssertTrue(state.setBodyState(.available("完整正文")))
        state.close()

        XCTAssertTrue(state.openDocument(doc))
        XCTAssertEqual(state.currentTab, WorkspaceTab.draft)
        XCTAssertEqual(state.currentBody, WorkspaceBodyState.available("完整正文"))
    }
}

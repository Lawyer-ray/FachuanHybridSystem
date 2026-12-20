import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

final class EvidenceModelTests: XCTestCase {
    private func citation(
        _ citeNo: Int,
        kind: String = "contract",
        refId: Int? = nil,
        name: String = "示例材料",
        page: Int? = nil,
        clause: String? = nil,
        chunkId: Int? = nil,
        text: String? = nil,
        keywords: [String]? = nil
    ) -> Citation {
        Citation(
            citeNo: citeNo,
            kind: kind,
            refId: refId,
            name: name,
            page: page,
            clause: clause,
            chunkId: chunkId,
            text: text,
            keywords: keywords
        )
    }

    private let caseScope = SessionScope(kind: .caseGroup, refId: 42, title: "示例案件")
    private let contractScope = SessionScope(kind: .contract, refId: 7, title: "示例合同")

    // MARK: - 归一引用

    func testNormalizeCitationsFiltersInvalidNumbersAndDedupesIdentical() {
        let raw = [
            citation(0, kind: "contract", refId: 7, name: "零号", text: "不应保留"),
            citation(-2, kind: "contract", refId: 7, name: "负号", text: "不应保留"),
            citation(
                1, kind: "Contract", refId: 7, name: " 合同.pdf ", page: 3,
                clause: "   ", text: "  正文  ", keywords: ["", " 违约金 ", "违约金"]
            ),
            citation(
                1, kind: "contract", refId: 7, name: "合同.pdf", page: 3,
                clause: nil, text: "正文", keywords: ["违约金"]
            ),
            citation(2, kind: "case", refId: 8, name: "案件", text: "另一段"),
        ]

        let normalized = EvidenceModel.normalizeCitations(raw)
        XCTAssertEqual(normalized.map(\.citeNo), [1, 2], "非正编号丢弃，同号同内容只留一条")
        XCTAssertEqual(normalized[0].kind, "contract")
        XCTAssertEqual(normalized[0].refId, 7)
        XCTAssertEqual(normalized[0].name, "合同.pdf")
        XCTAssertEqual(normalized[0].page, 3)
        XCTAssertNil(normalized[0].clause)
        XCTAssertEqual(normalized[0].text, "正文")
        XCTAssertEqual(normalized[0].keywords, ["违约金"])
        XCTAssertFalse(normalized[0].conflict)
        XCTAssertEqual(normalized[1].citeNo, 2)
        XCTAssertEqual(normalized[1].kind, "case")
    }

    func testNormalizeCitationsSameNumberConflictDoesNotPickEither() {
        let raw = [
            citation(1, kind: "contract", refId: 7, name: "先到", page: 1, text: "甲方"),
            citation(2, kind: "case", refId: 8, name: "正常", text: "乙方"),
            citation(1, kind: "contract", refId: 7, name: "后到", page: 2, text: "丙方"),
        ]

        let normalized = EvidenceModel.normalizeCitations(raw)
        XCTAssertEqual(normalized.map(\.citeNo), [1, 2], "冲突位置留在首次出现处")
        XCTAssertTrue(normalized[0].conflict)
        XCTAssertEqual(normalized[0].name, "", "不保留任一冲突条目的名字")
        XCTAssertNil(normalized[0].refId)
        XCTAssertNil(normalized[0].page)
        XCTAssertNil(normalized[0].text)
        XCTAssertNil(normalized[0].subpath)
        XCTAssertFalse(normalized[1].conflict)
        XCTAssertEqual(normalized[1].name, "正常")
        XCTAssertEqual(normalized[1].text, "乙方")
    }

    func testNormalizeCitationsKeepsExistingConflictMarker() {
        let items = [
            EvidenceItem(citeNo: 4, kind: "contract", refId: 9, name: "甲", text: "摘录", subpath: "一审/甲.pdf", conflict: true),
            EvidenceItem(citeNo: 5, kind: "contract", refId: 9, name: "乙", text: "摘录", subpath: "一审/乙.pdf"),
        ]

        let normalized = EvidenceModel.normalizeCitations(items)
        XCTAssertEqual(normalized.map(\.citeNo), [4, 5])
        XCTAssertTrue(normalized[0].conflict)
        XCTAssertNil(normalized[0].subpath)
        XCTAssertFalse(normalized[1].conflict)
        XCTAssertEqual(normalized[1].subpath, "一审/乙.pdf")
    }

    func testNormalizeCitationsClearsUntrustedPathsAndKeepsRelativePaths() {
        let items = [
            EvidenceItem(citeNo: 1, kind: "contract", refId: 7, name: "甲", subpath: " 1-一审/合同.pdf "),
            EvidenceItem(citeNo: 2, kind: "contract", refId: 7, name: "乙", subpath: "/etc/passwd"),
            EvidenceItem(citeNo: 3, kind: "contract", refId: 7, name: "丙", subpath: "../秘密.pdf"),
            EvidenceItem(citeNo: 4, kind: "contract", refId: 7, name: "丁", subpath: "一审/../合同.pdf"),
            EvidenceItem(citeNo: 5, kind: "contract", refId: 7, name: "戊", subpath: "一审//合同.pdf"),
            EvidenceItem(citeNo: 6, kind: "contract", refId: 7, name: "己", subpath: "./合同.pdf"),
            EvidenceItem(citeNo: 7, kind: "contract", refId: 7, name: "庚", subpath: "一审\\合同.pdf"),
            EvidenceItem(citeNo: 8, kind: "contract", refId: 7, name: "辛", subpath: "合同\"].pdf"),
            EvidenceItem(citeNo: 9, kind: "contract", refId: 7, name: "壬", subpath: "一审/合同\n.pdf"),
            EvidenceItem(citeNo: 10, kind: "contract", refId: 7, name: "癸", subpath: "~/.ssh/id_rsa"),
            EvidenceItem(citeNo: 11, kind: "contract", refId: 7, name: "子", subpath: "."),
        ]

        let normalized = EvidenceModel.normalizeCitations(items)
        XCTAssertEqual(normalized.count, 11)
        XCTAssertEqual(normalized[0].subpath, "1-一审/合同.pdf")
        for item in normalized.dropFirst() {
            XCTAssertNil(item.subpath, "K\(item.citeNo) 的不可信路径应被清空")
        }
        XCTAssertNil(EvidenceModel.trustedSubpath(""))
        XCTAssertNil(EvidenceModel.trustedSubpath("   "))
        XCTAssertEqual(EvidenceModel.trustedSubpath("证据/微信记录.txt"), "证据/微信记录.txt")
    }

    // MARK: - 定位口径

    func testLocationKindDistinguishesPrintedPageAndParsedParagraph() {
        XCTAssertEqual(EvidenceModel.locationKind(kind: "statute", page: 3, clause: nil), .printedPage(3))
        XCTAssertEqual(EvidenceModel.locationKind(kind: "judgment", page: 12, clause: nil), .printedPage(12))
        XCTAssertEqual(EvidenceModel.locationKind(kind: "contract", page: 4, clause: nil), .parsedParagraph(4))
        XCTAssertEqual(EvidenceModel.locationKind(kind: "case", page: 1, clause: nil), .parsedParagraph(1))
        XCTAssertEqual(EvidenceModel.locationKind(kind: "file", page: 2, clause: nil), .parsedParagraph(2))
        XCTAssertEqual(EvidenceModel.locationKind(kind: "unknown", page: 2, clause: nil), .parsedParagraph(2))
        XCTAssertEqual(EvidenceModel.locationKind(kind: "contract", page: 4, clause: " 7.2 "), .clause("7.2"))
        XCTAssertEqual(EvidenceModel.locationKind(kind: "statute", page: 3, clause: "第一条"), .clause("第一条"))
        XCTAssertEqual(EvidenceModel.locationKind(kind: "statute", page: 0, clause: nil), .none)
        XCTAssertEqual(EvidenceModel.locationKind(kind: "statute", page: nil, clause: nil), .none)

        XCTAssertEqual(
            EvidenceLocationKind.printedPage(3).label,
            CitationView.locationNote(page: 3, clause: nil, kind: "statute")
        )
        XCTAssertEqual(
            EvidenceLocationKind.parsedParagraph(4).label,
            CitationView.locationNote(page: 4, clause: nil, kind: "contract")
        )
        XCTAssertEqual(
            EvidenceLocationKind.clause("7.2").label,
            CitationView.locationNote(page: 4, clause: "7.2", kind: "contract")
        )
        XCTAssertEqual(
            EvidenceLocationKind.none.label,
            CitationView.locationNote(page: nil, clause: nil, kind: "contract")
        )
    }

    // MARK: - 来源状态

    func testResolveSourceCoversAllStates() {
        let excerpt = EvidenceItem(citeNo: 1, kind: "contract", refId: 7, name: "合同", text: "摘录正文")
        let noText = EvidenceItem(citeNo: 2, kind: "contract", refId: 7, name: "合同")
        let conflict = EvidenceItem(citeNo: 3, conflict: true)

        XCTAssertEqual(EvidenceModel.resolveSource(excerpt), .excerptOnly)
        XCTAssertEqual(EvidenceModel.resolveSource(noText), .noExcerpt)
        XCTAssertEqual(
            EvidenceModel.resolveSource(excerpt, facts: EvidenceSourceFacts(originalAvailable: true)),
            .hasOriginal
        )
        XCTAssertEqual(
            EvidenceModel.resolveSource(noText, facts: EvidenceSourceFacts(originalAvailable: true)),
            .hasOriginal
        )
        XCTAssertEqual(
            EvidenceModel.resolveSource(
                excerpt,
                facts: EvidenceSourceFacts(originalAvailable: true, permissionDenied: true)
            ),
            .noPermission
        )
        XCTAssertEqual(
            EvidenceModel.resolveSource(noText, facts: EvidenceSourceFacts(permissionDenied: true)),
            .noPermission,
            "无权限优先于无原文"
        )
        XCTAssertEqual(
            EvidenceModel.resolveSource(
                excerpt,
                facts: EvidenceSourceFacts(originalAvailable: true, currentVersion: "v2", excerptVersion: "v1")
            ),
            .versionChanged
        )
        XCTAssertEqual(
            EvidenceModel.resolveSource(
                excerpt,
                facts: EvidenceSourceFacts(originalAvailable: true, currentVersion: "v1", excerptVersion: "v1")
            ),
            .hasOriginal
        )
        XCTAssertEqual(
            EvidenceModel.resolveSource(
                excerpt,
                facts: EvidenceSourceFacts(originalAvailable: true, currentVersion: "v2", excerptVersion: nil)
            ),
            .hasOriginal,
            "缺摘录版本时不猜已变更"
        )
        XCTAssertEqual(
            EvidenceModel.resolveSource(conflict, facts: EvidenceSourceFacts(originalAvailable: true)),
            .conflict,
            "冲突优先于原件状态"
        )
    }

    // MARK: - 选段构建

    func testBuildSelectionQuoteGeneratesQuoteOnlyWhenAllFieldsTrustedAndOwned() {
        let caseResult = EvidenceModel.buildSelectionQuote(
            kind: "Case",
            ownerId: 42,
            subpath: " 证据/合同.pdf ",
            name: " 合同.pdf ",
            text: " 第一款 正文 ",
            scope: caseScope
        )
        XCTAssertEqual(
            caseResult,
            .selectionQuote(SelectionQuote(
                kind: "case", ownerId: 42, subpath: "证据/合同.pdf", name: "合同.pdf", text: "第一款 正文"
            ))
        )
        XCTAssertTrue(caseResult.isSelectionQuote)

        let contractResult = EvidenceModel.buildSelectionQuote(
            kind: "contract",
            ownerId: 7,
            subpath: "一审/合同.docx",
            name: "合同.docx",
            text: "正文",
            scope: contractScope
        )
        XCTAssertEqual(contractResult.quote?.kind, "contract")
        XCTAssertEqual(contractResult.quote?.ownerId, 7)
        XCTAssertEqual(contractResult.quote?.subpath, "一审/合同.docx")
    }

    func testBuildSelectionQuoteFallsBackToTextExcerptWithoutFabricatingSubpath() {
        XCTAssertEqual(
            EvidenceModel.buildSelectionQuote(
                kind: "case", ownerId: 42, subpath: "证据/合同.pdf", name: "合同.pdf", text: "正文",
                scope: contractScope
            ),
            .textExcerpt("正文"),
            "跨业务归属只能文字摘录"
        )
        XCTAssertEqual(
            EvidenceModel.buildSelectionQuote(
                kind: "contract", ownerId: 7, subpath: "证据/合同.pdf", name: "合同.pdf", text: "正文",
                scope: caseScope
            ),
            .textExcerpt("正文")
        )
        XCTAssertEqual(
            EvidenceModel.buildSelectionQuote(
                kind: "case", ownerId: 42, subpath: "证据/合同.pdf", name: "合同.pdf", text: "正文",
                scope: .chat
            ),
            .textExcerpt("正文")
        )
        XCTAssertEqual(
            EvidenceModel.buildSelectionQuote(
                kind: "case", ownerId: 42, subpath: "证据/合同.pdf", name: "合同.pdf", text: "正文",
                scope: nil
            ),
            .textExcerpt("正文")
        )
        XCTAssertEqual(
            EvidenceModel.buildSelectionQuote(
                kind: "statute", ownerId: 1, subpath: "证据/法条.pdf", name: "法条", text: "正文",
                scope: caseScope
            ),
            .textExcerpt("正文")
        )
        XCTAssertEqual(
            EvidenceModel.buildSelectionQuote(
                kind: "case", ownerId: 0, subpath: "证据/合同.pdf", name: "合同.pdf", text: "正文",
                scope: caseScope
            ),
            .textExcerpt("正文")
        )
        XCTAssertEqual(
            EvidenceModel.buildSelectionQuote(
                kind: "case", ownerId: 42, subpath: "../秘密.pdf", name: "合同.pdf", text: "正文",
                scope: caseScope
            ),
            .textExcerpt("正文")
        )
        XCTAssertEqual(
            EvidenceModel.buildSelectionQuote(
                kind: "case", ownerId: 42, subpath: nil, name: "合同.pdf", text: "正文",
                scope: caseScope
            ),
            .textExcerpt("正文"),
            "缺路径不伪造 subpath"
        )
        XCTAssertEqual(
            EvidenceModel.buildSelectionQuote(
                kind: "case", ownerId: 42, subpath: "证据/合同.pdf", name: "  ", text: "正文",
                scope: caseScope
            ),
            .textExcerpt("正文")
        )
        XCTAssertEqual(
            EvidenceModel.buildSelectionQuote(
                kind: "case", ownerId: 42, subpath: "证据/合同.pdf", name: "合同.pdf", text: "   ",
                scope: caseScope
            ),
            .unavailable(reason: "本轮没有保存原文")
        )
    }

    func testBuildSelectionQuoteFromEvidenceUsesNormalizedFieldsAndRejectsConflict() {
        let conflict = EvidenceItem(
            citeNo: 1, kind: "contract", refId: 7, name: "合同", text: "正文",
            subpath: "一审/合同.docx", conflict: true
        )
        XCTAssertEqual(
            EvidenceModel.buildSelectionQuote(evidence: conflict, scope: contractScope),
            .unavailable(reason: "来源编号冲突，未保留可信原文")
        )

        let noSubpath = EvidenceItem(citeNo: 2, kind: "contract", refId: 7, name: "合同", text: "正文")
        XCTAssertEqual(
            EvidenceModel.buildSelectionQuote(evidence: noSubpath, scope: contractScope),
            .textExcerpt("正文")
        )

        let trusted = EvidenceItem(
            citeNo: 3, kind: "contract", refId: 7, name: "合同", text: "正文", subpath: "一审/合同.docx"
        )
        let built = EvidenceModel.buildSelectionQuote(evidence: trusted, scope: contractScope)
        let quote = SelectionQuote(kind: "contract", ownerId: 7, subpath: "一审/合同.docx", name: "合同", text: "正文")
        XCTAssertEqual(built.quote, quote)
        XCTAssertEqual(built.insertionAction, .selection(quote))
        XCTAssertEqual(SelectionQuoteBuildResult.textExcerpt("正文").insertionAction, .textExcerpt("正文"))
        XCTAssertNil(SelectionQuoteBuildResult.unavailable(reason: "无正文").insertionAction)
    }

    func testIsQuoteTrustedChecksOwnershipAndAllFields() {
        let quote = SelectionQuote(kind: "case", ownerId: 42, subpath: "证据/合同.pdf", name: "合同.pdf", text: "正文")
        XCTAssertTrue(EvidenceModel.isQuoteTrusted(quote, scope: caseScope))
        XCTAssertFalse(EvidenceModel.isQuoteTrusted(quote, scope: SessionScope(kind: .caseGroup, refId: 43)))
        XCTAssertFalse(EvidenceModel.isQuoteTrusted(quote, scope: .chat))
        XCTAssertFalse(EvidenceModel.isQuoteTrusted(quote, scope: nil))
        XCTAssertFalse(EvidenceModel.isQuoteTrusted(
            SelectionQuote(kind: "case", ownerId: 42, subpath: "../合同.pdf", name: "合同.pdf", text: "正文"),
            scope: caseScope
        ))
        XCTAssertFalse(EvidenceModel.isQuoteTrusted(
            SelectionQuote(kind: "case", ownerId: 42, subpath: "证据/合同.pdf", name: "", text: "正文"),
            scope: caseScope
        ))
        XCTAssertFalse(EvidenceModel.isQuoteTrusted(
            SelectionQuote(kind: "case", ownerId: 42, subpath: "证据/合同.pdf", name: "合同.pdf", text: "  "),
            scope: caseScope
        ))
    }

    // MARK: - 带回输入

    private var quoteA: SelectionQuote {
        SelectionQuote(kind: "case", ownerId: 42, subpath: "证据/甲.pdf", name: "甲.pdf", text: "甲段")
    }

    private var quoteB: SelectionQuote {
        SelectionQuote(kind: "case", ownerId: 42, subpath: "证据/乙.pdf", name: "乙.pdf", text: "乙段")
    }

    func testPrepareQuoteInsertionInsertsWhenEmptyAndIsIdempotent() {
        let empty = QuoteInsertionState()
        let inserted = EvidenceModel.prepareQuoteInsertion(state: empty, action: .selection(quoteA), scope: caseScope)
        XCTAssertEqual(inserted.plan, .insert(quoteA))
        XCTAssertEqual(inserted.state.quote, quoteA)

        let again = EvidenceModel.prepareQuoteInsertion(state: inserted.state, action: .selection(quoteA), scope: caseScope)
        XCTAssertEqual(again.plan, .insert(quoteA))
        XCTAssertEqual(again.state.quote, quoteA)
    }

    func testPrepareQuoteInsertionAsksBeforeReplacingExisting() {
        let existing = QuoteInsertionState(quote: quoteA)
        let ask = EvidenceModel.prepareQuoteInsertion(state: existing, action: .selection(quoteB), scope: caseScope)
        XCTAssertEqual(ask.plan, .askReplace(existing: quoteA, incoming: quoteB))
        XCTAssertTrue(ask.plan.requiresConfirmation)
        XCTAssertEqual(ask.state.quote, quoteA, "询问阶段不覆盖原选段")

        let cancel = EvidenceModel.prepareQuoteInsertion(state: existing, action: .cancelReplace, scope: caseScope)
        XCTAssertEqual(cancel.plan, .none)
        XCTAssertEqual(cancel.state.quote, quoteA)

        let confirm = EvidenceModel.prepareQuoteInsertion(
            state: existing, action: .confirmReplace(quoteB), scope: caseScope
        )
        XCTAssertEqual(confirm.plan, .replace(quoteB))
        XCTAssertEqual(confirm.state.quote, quoteB)
    }

    func testPrepareQuoteInsertionRemovesExistingQuote() {
        let removed = EvidenceModel.prepareQuoteInsertion(
            state: QuoteInsertionState(quote: quoteA), action: .remove, scope: caseScope
        )
        XCTAssertEqual(removed.plan, .remove)
        XCTAssertNil(removed.state.quote)

        let emptyRemove = EvidenceModel.prepareQuoteInsertion(state: QuoteInsertionState(), action: .remove, scope: caseScope)
        XCTAssertEqual(emptyRemove.plan, .none)
    }

    func testPrepareQuoteInsertionTextExcerptAndUntrustedSelectionNeverFakeQuote() {
        let state = QuoteInsertionState(quote: quoteA)
        let text = EvidenceModel.prepareQuoteInsertion(
            state: state, action: .textExcerpt("  摘录文字  "), scope: caseScope
        )
        XCTAssertEqual(text.plan, .insertText("摘录文字"))
        XCTAssertEqual(text.state.quote, quoteA, "文字摘录不改已有选段")

        let blank = EvidenceModel.prepareQuoteInsertion(state: state, action: .textExcerpt("   "), scope: caseScope)
        XCTAssertEqual(blank.plan, .none)

        let foreign = SelectionQuote(kind: "case", ownerId: 99, subpath: "证据/乙.pdf", name: "乙.pdf", text: "乙段")
        let ownershipFallback = EvidenceModel.prepareQuoteInsertion(
            state: QuoteInsertionState(), action: .selection(foreign), scope: caseScope
        )
        XCTAssertEqual(ownershipFallback.plan, .insertText("乙段"), "归属不一致只作为文字摘录")
        XCTAssertNil(ownershipFallback.state.quote)
        XCTAssertNil(ownershipFallback.state.stashed)

        let badPath = SelectionQuote(kind: "case", ownerId: 42, subpath: "../乙.pdf", name: "乙.pdf", text: "乙段")
        let pathFallback = EvidenceModel.prepareQuoteInsertion(
            state: QuoteInsertionState(), action: .selection(badPath), scope: caseScope
        )
        XCTAssertEqual(pathFallback.plan, .insertText("乙段"))
        XCTAssertNil(pathFallback.state.quote)
    }

    func testPrepareQuoteInsertionScopeSwitchStashesAndRestores() {
        let case2 = SessionScope(kind: .caseGroup, refId: 43, title: "另一案件")
        let away = EvidenceModel.prepareQuoteInsertion(
            state: QuoteInsertionState(quote: quoteA), action: .switchScope(case2), scope: case2
        )
        XCTAssertEqual(away.plan, .remove)
        XCTAssertNil(away.state.quote)
        XCTAssertEqual(away.state.stashed, quoteA, "离开原业务时暂存选段")

        let back = EvidenceModel.prepareQuoteInsertion(
            state: away.state, action: .switchScope(caseScope), scope: caseScope
        )
        XCTAssertEqual(back.plan, .restore(quoteA))
        XCTAssertEqual(back.state.quote, quoteA)
        XCTAssertNil(back.state.stashed)

        let same = EvidenceModel.prepareQuoteInsertion(
            state: QuoteInsertionState(quote: quoteA), action: .switchScope(caseScope), scope: caseScope
        )
        XCTAssertEqual(same.plan, .none)
        XCTAssertEqual(same.state.quote, quoteA)

        let chat = EvidenceModel.prepareQuoteInsertion(
            state: QuoteInsertionState(quote: quoteA), action: .switchScope(.chat), scope: .chat
        )
        XCTAssertEqual(chat.plan, .remove)
        XCTAssertNil(chat.state.quote)
        XCTAssertEqual(chat.state.stashed, quoteA)
    }

    func testPrepareQuoteInsertionScopeSwitchRestoresMatchingStashAndKeepsVacatedQuote() {
        let case2 = SessionScope(kind: .caseGroup, refId: 43, title: "另一案件")
        let quote2 = SelectionQuote(kind: "case", ownerId: 43, subpath: "证据/乙.pdf", name: "乙.pdf", text: "乙段")
        let outcome = EvidenceModel.prepareQuoteInsertion(
            state: QuoteInsertionState(quote: quoteA, stashed: quote2),
            action: .switchScope(case2),
            scope: case2
        )
        XCTAssertEqual(outcome.plan, .restore(quote2))
        XCTAssertEqual(outcome.state.quote, quote2)
        XCTAssertEqual(outcome.state.stashed, quoteA)
    }

    func testPrepareQuoteInsertionReplacesStaleForeignQuoteWithoutAsking() {
        let case2 = SessionScope(kind: .caseGroup, refId: 43, title: "另一案件")
        let quote2 = SelectionQuote(kind: "case", ownerId: 43, subpath: "证据/乙.pdf", name: "乙.pdf", text: "乙段")
        let outcome = EvidenceModel.prepareQuoteInsertion(
            state: QuoteInsertionState(quote: quoteA), action: .selection(quote2), scope: case2
        )
        XCTAssertEqual(outcome.plan, .insert(quote2), "另一业务的旧选段不当作当前选段来询问")
        XCTAssertEqual(outcome.state.quote, quote2)
        XCTAssertEqual(outcome.state.stashed, quoteA)
    }

    // MARK: - 展示标签

    @MainActor
    func testEvidenceDisplayLabelsAndViewConstants() {
        XCTAssertEqual(EvidenceSourceState.allCases.count, 6)
        XCTAssertEqual(EvidenceSourceState.noExcerpt.label, "本轮没有保存原文")
        XCTAssertEqual(EvidenceSourceState.excerptOnly.label, "仅本轮摘录")
        XCTAssertEqual(EvidenceSourceState.hasOriginal.label, "有原件")
        XCTAssertEqual(EvidenceSourceState.versionChanged.label, "原件版本已变")
        XCTAssertEqual(EvidenceSourceState.noPermission.label, "无权查看原件")
        XCTAssertEqual(EvidenceSourceState.conflict.label, "来源编号冲突")
        XCTAssertNotNil(EvidenceSourceState.conflict.notice)
        XCTAssertNotNil(EvidenceSourceState.versionChanged.notice)
        XCTAssertNotNil(EvidenceSourceState.noPermission.notice)
        XCTAssertNil(EvidenceSourceState.hasOriginal.notice)

        XCTAssertEqual(EvidenceItem(citeNo: 1, kind: "statute", name: "示例法条").kindLabel, "法条")
        XCTAssertEqual(EvidenceItem(citeNo: 2, conflict: true).displayName, "来源冲突")
        XCTAssertEqual(EvidenceItem(citeNo: 3, name: "  ").displayName, "未命名来源")

        XCTAssertEqual(EvidenceView.missingExcerptMessage, "本轮没有保存原文")
        XCTAssertEqual(EvidenceView.quoteActionTitle, "引用此段")
        XCTAssertEqual(EvidenceView.insertExcerptActionTitle, "作为文字摘录插入")
        XCTAssertEqual(EvidenceView.copyActionTitle, "复制")
    }

    func testNormalizeCitationsHandlesDuplicateCiteNoConflictAndDisplay() {
        let first = Citation(citeNo: 1, kind: "contract", refId: 7, name: "合同.pdf", page: 3, text: "甲方")
        let conflicting = Citation(citeNo: 1, kind: "contract", refId: 7, name: "合同.pdf", page: 4, text: "乙方")
        let normalized = EvidenceModel.normalizeCitations([first, conflicting])
        XCTAssertEqual(normalized.count, 1)
        XCTAssertTrue(normalized[0].conflict)
        XCTAssertEqual(normalized[0].displayName, "来源冲突")
        XCTAssertEqual(normalized[0].kindLabel, "冲突")
        XCTAssertNil(normalized[0].excerptText, "冲突项不能插入或引用")

        // 同号同内容去重，保留首个位置。
        let dup = EvidenceModel.normalizeCitations([first, first])
        XCTAssertEqual(dup.count, 1)
        XCTAssertFalse(dup[0].conflict)
        XCTAssertEqual(dup[0].displayName, "合同.pdf")
        XCTAssertEqual(dup[0].excerptText, "甲方")
    }
}

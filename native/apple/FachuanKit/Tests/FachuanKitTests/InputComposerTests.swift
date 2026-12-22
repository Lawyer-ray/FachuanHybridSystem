import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// B3「紧凑输入、引用与发送模式」纯函数回归：UTF-16 选区、token 识别、查询去抖代次、
/// 材料折叠、空态快捷卡与 PIT-006 键盘裁决。
final class InputComposerTests: XCTestCase {
    func testComposerCursorReplacesUTF16SelectionWithoutSwallowingTrailingText() {
        let text = "甲方😀乙方\n第二行"
        let emojiRange = NSRange(location: 2, length: 2)
        let edited = ComposerCursor.replace(text: text, selection: emojiRange, with: "丙")
        XCTAssertEqual(edited.text, "甲方丙乙方\n第二行")
        XCTAssertEqual(edited.selection, ComposerSelection(location: 3, length: 0))
        XCTAssertTrue(edited.text.hasSuffix("乙方\n第二行"), "替换不能吞掉选区后的正文")

        let multiline = "第一行\n第二行\n第三行"
        let selected = NSRange(location: 1, length: 6)
        let multilineEdit = ComposerCursor.replace(text: multiline, selection: selected, with: "X")
        XCTAssertEqual(multilineEdit.text, "第X\n第三行")
        XCTAssertEqual(multilineEdit.selection.location, 2)
        XCTAssertTrue(multilineEdit.text.hasSuffix("\n第三行"))
    }

    func testComposerCursorEmojiAndChineseBoundaries() {
        let text = "😀中👨‍👩‍👧‍👦文"
        let ns = text as NSString
        XCTAssertEqual(ns.length, 15)
        XCTAssertEqual(ComposerCursor.graphemeBoundaryBefore(1, in: text), 0, "代理对内部向前回到 emoji 起点")
        XCTAssertEqual(ComposerCursor.graphemeBoundaryAfter(1, in: text), 2, "代理对内部向后到 emoji 终点")
        XCTAssertEqual(ComposerCursor.graphemeBoundaryBefore(5, in: text), 3, "组合 emoji 内部不能切开")
        XCTAssertEqual(ComposerCursor.graphemeBoundaryAfter(5, in: text), 14)

        let normalized = ComposerCursor.normalizedSelection(NSRange(location: 4, length: 2), in: text)
        XCTAssertEqual(normalized, NSRange(location: 3, length: 11))
        let edited = ComposerCursor.replace(text: text, selection: NSRange(location: 1, length: 1), with: "家")
        XCTAssertEqual(edited.text, "家中👨‍👩‍👧‍👦文", "误落在代理对内的选区对齐到整颗 emoji，不留下半个代理对")
        let familyEdit = ComposerCursor.replace(text: text, selection: normalized, with: "家")
        XCTAssertEqual(familyEdit.text, "😀中家文")
        XCTAssertEqual(familyEdit.selection.location, 4)

        let chinese = "原告提交了证据目录，被告未质证。"
        let ChineseNS = chinese as NSString
        let range = ChineseNS.range(of: "证据目录")
        let chineseEdit = ComposerCursor.replace(text: chinese, selection: range, with: "补充证据")
        XCTAssertEqual(chineseEdit.text, "原告提交了补充证据，被告未质证。")
        XCTAssertEqual(chineseEdit.selection.location, ChineseNS.range(of: "原告提交了").length + 4)
    }

    func testComposerCursorTokenOnlyAtActualCaretAndPit006KeyRouting() {
        let text = "请看 @证据 第3段"
        let caret = ("请看 @证据" as NSString).length
        let token = ComposerCursor.token(text: text, selection: ComposerSelection(location: caret))
        XCTAssertEqual(token, MentionToken(trigger: "@", query: "证据", start: 3, end: caret))
        XCTAssertEqual(token?.end, caret)
        XCTAssertNil(ComposerCursor.token(text: text, selection: ComposerSelection(location: caret, length: 2)), "有选区时不弹引用菜单")
        XCTAssertNil(ComposerCursor.token(text: text, selection: ComposerSelection(location: caret, isMarked: true)), "IME 合成期间不弹引用菜单")
        let afterSpace = ("请看 @证据 " as NSString).length
        XCTAssertNil(ComposerCursor.token(text: text, selection: ComposerSelection(location: afterSpace)), "光标后的 token 不参与")
        let end = (text as NSString).length
        XCTAssertNil(ComposerCursor.token(text: text, selection: ComposerSelection(location: end)))

        let replaced = ComposerCursor.replaceToken(
            text: "结合 @证据 第3段",
            selection: ComposerSelection(location: 6),
            token: MentionToken(trigger: "@", query: "证据", start: 3, end: 6),
            with: "@证据卷 "
        )
        XCTAssertEqual(replaced?.text, "结合 @证据卷  第3段")
        XCTAssertEqual(replaced?.selection.location, 8, "替换 token 后光标紧跟插入文本，不吞后文")

        // PIT-006：合成态 Enter 交还输入法（只确认候选），⌘↩ 一次提交，菜单键只作用于菜单。
        XCTAssertEqual(ComposerCursor.routeKey(.returnKey, isMarkedText: true, menuOpen: false), .pass)
        XCTAssertEqual(ComposerCursor.routeKey(.returnKey, isMarkedText: true, menuOpen: true), .pass)
        XCTAssertEqual(ComposerCursor.routeKey(.commandReturn, isMarkedText: true, menuOpen: false), .pass)
        XCTAssertEqual(ComposerCursor.routeKey(.commandReturn, isMarkedText: false, menuOpen: true), .submit)
        XCTAssertEqual(ComposerCursor.routeKey(.returnKey, isMarkedText: false, menuOpen: false), .insertNewline)
        XCTAssertEqual(ComposerCursor.routeKey(.upArrow, isMarkedText: false, menuOpen: true), .menuUp)
        XCTAssertEqual(ComposerCursor.routeKey(.downArrow, isMarkedText: false, menuOpen: true), .menuDown)
        XCTAssertEqual(ComposerCursor.routeKey(.returnKey, isMarkedText: false, menuOpen: true), .menuPick)
        XCTAssertEqual(ComposerCursor.routeKey(.escape, isMarkedText: false, menuOpen: true), .menuDismiss)
        XCTAssertEqual(ComposerCursor.routeKey(.escape, isMarkedText: false, menuOpen: false), .pass, "Esc 无菜单时不触发停止")
    }

    func testMentionQueryGateDropsStaleQueriesByGenerationCaretAndDraft() {
        var gate = MentionQueryGate()
        let first = gate.begin(query: "起", caretUTF16: 2, draftGeneration: "draft-1")
        let second = gate.begin(query: "起诉", caretUTF16: 3, draftGeneration: "draft-1")
        XCTAssertFalse(gate.accepts(first, query: "起", caretUTF16: 2, draftGeneration: "draft-1"), "旧查询代次必须丢弃")
        XCTAssertTrue(gate.accepts(second, query: "起诉", caretUTF16: 3, draftGeneration: "draft-1"))
        XCTAssertFalse(gate.accepts(second, query: "起诉", caretUTF16: 4, draftGeneration: "draft-1"), "光标移动后迟到结果作废")
        XCTAssertFalse(gate.accepts(second, query: "起诉", caretUTF16: 3, draftGeneration: "draft-2"), "切稿/新一代草稿后结果作废")
        gate.invalidate()
        XCTAssertFalse(gate.accepts(second, query: "起诉", caretUTF16: 3, draftGeneration: "draft-1"))
        XCTAssertEqual(Mention.queryDebounceMilliseconds, 150)
        XCTAssertEqual(Mention.queryDebounceNanoseconds, 150_000_000)
    }

    @MainActor
    func testMaterialFoldCountsHiddenItemsAndInvalidReason() throws {
        XCTAssertEqual(MaterialFoldModel.fold(total: 2, expanded: false), AttachmentFold(visibleCount: 2, hiddenCount: 0))
        XCTAssertEqual(MaterialFoldModel.fold(total: 7, expanded: false), AttachmentFold(visibleCount: 3, hiddenCount: 4))
        XCTAssertEqual(MaterialFoldModel.fold(total: 7, expanded: true), AttachmentFold(visibleCount: 7, hiddenCount: 0))

        let valid = DraftAttachment(OutgoingAttachment(
            filename: "合同.pdf", mime: "application/pdf", data: Data([1, 2, 3])
        ))
        XCTAssertNil(AttachmentChipsView.invalidReason(valid))
        let json = #"{"id":"a","filename":"旧材料.pdf","mime":"application/pdf","size":10}"#
        let restored = try JSONDecoder().decode(DraftAttachment.self, from: Data(json.utf8))
        XCTAssertTrue(restored.needsReselection)
        let reason = try XCTUnwrap(AttachmentChipsView.invalidReason(restored))
        XCTAssertTrue(reason.contains("重新选择"), "失效项要突出具体原因")
    }

    @MainActor
    func testEmptyStateQuickCardsOnlyPrefillWhenDraftHasContent() {
        XCTAssertEqual(BotComposerInput.quickPromptAction(hasExistingContent: false, background: false), .submit)
        XCTAssertEqual(BotComposerInput.quickPromptAction(hasExistingContent: true, background: false), .prefill)
        XCTAssertEqual(BotComposerInput.quickPromptAction(hasExistingContent: false, background: true), .prefill)

        XCTAssertEqual(BotChatView.generalQuickPrompts.map(\.label), ["今日待跟进", "到期期限"])
        XCTAssertEqual(BotChatView.scopeQuickPrompts.map(\.label), ["核对证据缺口", "整理时间线", "起草条款"])
        XCTAssertEqual(BotChatView.quickPrompts(for: nil), BotChatView.generalQuickPrompts)
        XCTAssertEqual(
            BotChatView.quickPrompts(for: SessionScope(kind: .caseGroup, refId: 1, title: "示例案件")),
            BotChatView.scopeQuickPrompts
        )
    }

    func testMentionStatusDistinguishesEmptyForbiddenOfflineAndPrioritizesCurrentCase() {
        let scope = SessionScope(kind: .caseGroup, refId: 1, title: "示例案件")
        let currentDoc = MentionCandidate(kind: "document", label: "本案证据.pdf", subpath: "证据/本案证据.pdf", ownerKind: "case", ownerId: 1)
        let currentRoot = MentionCandidate(kind: "case", refId: 1, label: "示例案件", subpath: ".", ownerKind: "case", ownerId: 1)
        let otherCase = MentionCandidate(kind: "case", refId: 2, label: "其他案件", subpath: ".", ownerKind: "case", ownerId: 2)
        let otherDoc = MentionCandidate(kind: "document", label: "他案证据.pdf", subpath: "证据/他案证据.pdf", ownerKind: "case", ownerId: 2)
        let prioritized = Mention.prioritize([otherCase, otherDoc, currentRoot, currentDoc], scope: scope)
        XCTAssertEqual(prioritized.map(\.label), ["本案证据.pdf", "示例案件", "其他案件", "他案证据.pdf"])
        XCTAssertNil(Mention.validationIssue(currentDoc, scope: scope))
        XCTAssertNotNil(Mention.validationIssue(otherDoc, scope: scope))
        XCTAssertNotNil(Mention.validationIssue(currentDoc, scope: .chat))

        XCTAssertEqual(Mention.menuStatus(candidates: [], isOffline: false, errorText: nil, query: "证据"), .empty(query: "证据"))
        XCTAssertEqual(Mention.menuStatus(candidates: [], isOffline: false, errorText: "请求失败（HTTP 403）", query: "证据"), .forbidden(query: "证据"))
        XCTAssertEqual(Mention.menuStatus(candidates: [], isOffline: true, errorText: nil, query: "证据"), .offline(query: "证据"))
        let notices = [
            MentionMenuStatus.empty(query: "证据").notice,
            MentionMenuStatus.forbidden(query: "证据").notice,
            MentionMenuStatus.offline(query: "证据").notice,
        ]
        XCTAssertEqual(Set(notices.compactMap { $0 }).count, 3, "空结果/无权限/离线必须给不同提示")
    }
}

import XCTest
#if os(macOS)
import AppKit
#endif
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

        // PIT-006：合成态 Enter 交还输入法（只确认候选），普通 Enter / ⌘↩ 发送，Shift+Enter 换行，菜单键只作用于菜单。
        XCTAssertEqual(ComposerCursor.routeKey(.returnKey, isMarkedText: true, menuOpen: false), .pass)
        XCTAssertEqual(ComposerCursor.routeKey(.returnKey, isMarkedText: true, menuOpen: true), .pass)
        XCTAssertEqual(ComposerCursor.routeKey(.commandReturn, isMarkedText: true, menuOpen: false), .pass)
        XCTAssertEqual(ComposerCursor.routeKey(.commandReturn, isMarkedText: false, menuOpen: true), .submit)
        XCTAssertEqual(ComposerCursor.routeKey(.returnKey, isMarkedText: false, menuOpen: false), .submit)
        XCTAssertEqual(ComposerCursor.routeKey(.shiftReturn, isMarkedText: false, menuOpen: false), .insertNewline)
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

    // MARK: - PIT-006 组词防护（PR-6）

    func testMirroredSelectionKeepsMarkedRangeOutOfBindingBounds() {
        // 组词期 binding 仍是已提交文本「你好」（UTF-16 len 2），原生选区含 marked「shi」= {5,0}。
        let text = "你好"
        let marked = ComposerSelection(location: 5, length: 0, isMarked: true)
        XCTAssertEqual(ComposerCursor.mirroredSelection(marked, in: text), marked, "组词态不拿旧 binding 归一组词选区")
        XCTAssertNil(ComposerCursor.token(text: text, selection: ComposerCursor.mirroredSelection(marked, in: text)))

        let committed = ComposerSelection(location: 5, length: 0, isMarked: false)
        XCTAssertEqual(
            ComposerCursor.mirroredSelection(committed, in: text),
            ComposerSelection(location: 2, length: 0),
            "非组词态仍 clamp 到 binding 长度并回到组合字符边界"
        )
    }

    /// W20-04 补口 ③：组词态（isMarked）必须同时挡住 canSend 与 canSteerNow，
    /// 避免「已有草稿文本 + 正在输入候选」时点发送/插话提交半成品。
    func testSendGateBlocksWhileMarkedTextComposing() {
        // 组词中：binding 里已有上一句「你好」，但 marked=false 才允许发送。
        XCTAssertFalse(ComposerCursor.canSend(
            isEnabled: true, isStreaming: false, text: "你好", isSteering: false, isMarked: true
        ))
        XCTAssertTrue(ComposerCursor.canSend(
            isEnabled: true, isStreaming: false, text: "你好", isSteering: false, isMarked: false
        ))
        // 其余既有门禁不被本补丁放松。
        XCTAssertFalse(ComposerCursor.canSend(
            isEnabled: true, isStreaming: false, text: " \n ", isSteering: false, isMarked: false
        ), "纯空白不可发送")
        XCTAssertFalse(ComposerCursor.canSend(
            isEnabled: false, isStreaming: false, text: "你好", isSteering: false, isMarked: false
        ))
        XCTAssertFalse(ComposerCursor.canSend(
            isEnabled: true, isStreaming: true, text: "你好", isSteering: false, isMarked: false
        ), "流式期间走插话而不是发送")
        XCTAssertFalse(ComposerCursor.canSend(
            isEnabled: true, isStreaming: false, text: "你好", isSteering: true, isMarked: false
        ))

        XCTAssertFalse(ComposerCursor.canSteerNow(
            isEnabled: true, isStreaming: true, canSteer: true, text: "你好", isSteering: false, isMarked: true
        ))
        XCTAssertTrue(ComposerCursor.canSteerNow(
            isEnabled: true, isStreaming: true, canSteer: true, text: "你好", isSteering: false, isMarked: false
        ))
        XCTAssertFalse(ComposerCursor.canSteerNow(
            isEnabled: true, isStreaming: true, canSteer: false, text: "你好", isSteering: false, isMarked: false
        ))
    }

    #if os(macOS)
    @MainActor
    func testEditorBridgeIsComposingTracksMarkedText() {
        let bridge = ComposerEditorBridge()
        XCTAssertFalse(bridge.isComposing, "未绑定编辑器时不认为在组词")
        let textView = NSTextView()
        bridge.textView = textView
        XCTAssertFalse(bridge.isComposing)
        XCTAssertTrue(ComposerCursor.canSend(
            isEnabled: true, isStreaming: false, text: "你好", isSteering: false, isMarked: bridge.isComposing
        ))
        textView.setMarkedText("候補", selectedRange: NSRange(location: 2, length: 0), replacementRange: NSRange(location: NSNotFound, length: 0))
        XCTAssertTrue(bridge.isComposing, "marked text 存在即组词中")
        XCTAssertTrue(textView.hasMarkedText())
        XCTAssertFalse(ComposerCursor.canSend(
            isEnabled: true, isStreaming: false, text: "你好候補", isSteering: false, isMarked: bridge.isComposing
        ), "原生 hasMarkedText 为真时发送门必须关闭")
        textView.insertText("候补", replacementRange: NSRange(location: NSNotFound, length: 0))
        XCTAssertFalse(bridge.isComposing, "提交候选后退出组词态")
        XCTAssertTrue(ComposerCursor.canSend(
            isEnabled: true, isStreaming: false, text: textView.string, isSteering: false, isMarked: bridge.isComposing
        ), "提交候选后恢复可发送")
    }
    #endif

    // MARK: - W24-01 Composer 显式 focus token

    func testComposerFocusGateConsumesEachTokenOnceAndRespectsGuards() {
        var gate = ComposerFocusGate()
        let first = UUID()
        let second = UUID()

        XCTAssertFalse(gate.wantsFocus(token: nil, isEnabled: true, hasMarkedText: false), "无令牌不抢焦点")
        XCTAssertTrue(gate.wantsFocus(token: first, isEnabled: true, hasMarkedText: false))
        XCTAssertFalse(gate.wantsFocus(token: first, isEnabled: false, hasMarkedText: false), "禁用态不抢")
        XCTAssertFalse(gate.wantsFocus(token: first, isEnabled: true, hasMarkedText: true), "IME 组词态不抢")
        gate.markHandled(first)
        XCTAssertFalse(gate.wantsFocus(token: first, isEnabled: true, hasMarkedText: false), "同一令牌只消费一次")
        XCTAssertTrue(gate.wantsFocus(token: second, isEnabled: true, hasMarkedText: false), "新令牌重新触发")
        gate.markHandled(nil)
        XCTAssertEqual(gate.lastHandledToken, first, "nil 令牌不覆盖已消费令牌")
    }

    func testComposerFocusRetryBudgetCoversColdStartAndKeepsTokenWhenWindowNotReady() {
        // 回归钉：旧 8×60ms≈420ms 不够冷启动窗口成为 key / sheet 退场；预算必须 ≥ 1.5s。
        XCTAssertGreaterThanOrEqual(
            ComposerFocusGate.retryAttemptLimit * ComposerFocusGate.retryIntervalMilliseconds,
            1500,
            "聚焦重试预算应覆盖冷启动窗口成为 key（≥1.5s）"
        )

        var gate = ComposerFocusGate()
        let token = UUID()
        // 窗口一直没 key（冷启动/后台/sheet 未关）：不消费令牌，留给窗口变 key 后重试。
        gate.finishRetryBudget(token: token, windowWasReady: false, hasMarkedText: false)
        XCTAssertTrue(gate.wantsFocus(token: token, isEnabled: true, hasMarkedText: false), "窗口未就绪不消费令牌")
        // IME 组词中：即使窗口已 key 也不消费，组词结束后还能再试。
        gate.finishRetryBudget(token: token, windowWasReady: true, hasMarkedText: true)
        XCTAssertTrue(gate.wantsFocus(token: token, isEnabled: true, hasMarkedText: false), "组词态不消费令牌")
        // 窗口已 key 但 makeFirstResponder 始终失败：消费令牌，避免迟到抢焦点。
        gate.finishRetryBudget(token: token, windowWasReady: true, hasMarkedText: false)
        XCTAssertFalse(gate.wantsFocus(token: token, isEnabled: true, hasMarkedText: false), "窗口就绪但失败应消费令牌")
    }
}

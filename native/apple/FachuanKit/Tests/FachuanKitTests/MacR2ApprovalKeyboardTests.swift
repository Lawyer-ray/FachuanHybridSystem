import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// macOS R2 · BENCHMARK NOW-6：审批 / 提问键盘裁决纯逻辑 + IME 组词守卫 + 源码守卫。
/// 全部虚构数据（无真实个人信息），不触碰真实键盘事件流。
final class MacR2ApprovalKeyboardTests: XCTestCase {

    // MARK: - ApprovalKeyboardDecision 规则矩阵

    private func decide(
        key: ApprovalKeyboardKey = .return,
        isComposing: Bool = false,
        canApprove: Bool = true,
        canDeny: Bool = true,
        requiresSecondConfirmation: Bool = false,
        confirmedSecondStep: Bool = false,
        isSubmitting: Bool = false,
        allowsEscapeDeny: Bool = false
    ) -> ApprovalKeyboardAction {
        ApprovalKeyboardDecision.decide(
            key: key,
            isComposing: isComposing,
            canApprove: canApprove,
            canDeny: canDeny,
            requiresSecondConfirmation: requiresSecondConfirmation,
            confirmedSecondStep: confirmedSecondStep,
            isSubmitting: isSubmitting,
            allowsEscapeDeny: allowsEscapeDeny
        )
    }

    func testComposingNeverTriggersAnyAction() {
        // IME 组词中：无论其他条件如何，Return / Escape 一律 none。
        XCTAssertEqual(decide(key: .return, isComposing: true), .none)
        XCTAssertEqual(decide(key: .escape, isComposing: true, allowsEscapeDeny: true), .none)
        XCTAssertEqual(decide(key: .return, isComposing: true, confirmedSecondStep: true), .none)
        XCTAssertEqual(decide(key: .escape, isComposing: true, canDeny: true, allowsEscapeDeny: true), .none)
        XCTAssertEqual(decide(key: .return, isComposing: true, requiresSecondConfirmation: false), .none)
    }

    func testSubmittingNeverTriggersAnyAction() {
        XCTAssertEqual(decide(key: .return, isSubmitting: true), .none)
        XCTAssertEqual(decide(key: .escape, isSubmitting: true, allowsEscapeDeny: true), .none)
        XCTAssertEqual(decide(key: .return, confirmedSecondStep: true, isSubmitting: true), .none)
    }

    func testLowRiskReturnApproves() {
        XCTAssertEqual(
            decide(key: .return, requiresSecondConfirmation: false, isSubmitting: false),
            .approve
        )
    }

    func testCriticalReturnWithoutSecondConfirmationReturnsNone() {
        // critical / needsSecondConfirmation 默认不得键盘批准。
        XCTAssertEqual(
            decide(key: .return, requiresSecondConfirmation: true, confirmedSecondStep: false),
            .none
        )
        XCTAssertEqual(
            decide(key: .return, canApprove: true, requiresSecondConfirmation: true, confirmedSecondStep: false),
            .none
        )
    }

    func testCriticalReturnWithExistingSecondConfirmationApproves() {
        XCTAssertEqual(
            decide(key: .return, requiresSecondConfirmation: true, confirmedSecondStep: true),
            .approve
        )
    }

    func testCanApproveFalseNeverApproves() {
        XCTAssertEqual(decide(key: .return, canApprove: false), .none)
        XCTAssertEqual(
            decide(key: .return, canApprove: false, requiresSecondConfirmation: true, confirmedSecondStep: true),
            .none
        )
    }

    func testEscapeDeniesOnlyWhenExplicitlyAllowedAndCanDeny() {
        // 默认（Sheet / 内联条 critical）Escape 不拒绝。
        XCTAssertEqual(decide(key: .escape, canDeny: true, allowsEscapeDeny: false), .none)
        // 内联条非 critical 且可拒绝：Escape = deny。
        XCTAssertEqual(decide(key: .escape, canDeny: true, allowsEscapeDeny: true), .deny)
        // 不可拒绝时仍是 none。
        XCTAssertEqual(decide(key: .escape, canDeny: false, allowsEscapeDeny: true), .none)
        // 即使允许 Escape 拒绝，critical（requiresSecondConfirmation）也由调用方传 allow=false；这里验证 canDeny 兜底。
        XCTAssertEqual(decide(key: .escape, canApprove: false, canDeny: true, allowsEscapeDeny: true), .deny)
    }

    func testEscapeDoesNotDependOnApprovePermission() {
        // 对象不明等场景：canApprove=false 但 canDeny=true，内联条仍可 Escape 拒绝（fail-closed 安全方向）。
        XCTAssertEqual(
            decide(key: .escape, canApprove: false, canDeny: true, allowsEscapeDeny: true),
            .deny
        )
        XCTAssertEqual(
            decide(key: .return, canApprove: false, canDeny: true, allowsEscapeDeny: true),
            .none
        )
    }

    // MARK: - ApprovalCardModel 安全不变量到键盘裁决的映射（fail-closed）

    private func approval(
        id: String = "ap-kb-1",
        riskLevel: String? = "low",
        needsSecondConfirmation: Bool = false,
        toolArgs: [String: JSONValue] = ["path": .string("示例目录/示例文档.docx")]
    ) -> PendingApproval {
        PendingApproval(
            approvalId: id,
            sessionId: "s-demo",
            toolName: "mcp__fachuan__read_folder_file",
            toolArgs: toolArgs,
            message: "示例审批",
            riskLevel: riskLevel,
            needsSecondConfirmation: needsSecondConfirmation
        )
    }

    func testLowRiskModelMapsToApproveOnReturn() {
        let model = ApprovalCardModel(approval: approval())
        XCTAssertTrue(model.canApprove)
        XCTAssertFalse(model.needsSecondConfirmation)
        let action = ApprovalKeyboardDecision.decide(
            key: .return,
            isComposing: false,
            canApprove: model.canApprove,
            canDeny: model.canReject,
            requiresSecondConfirmation: model.needsSecondConfirmation,
            confirmedSecondStep: false,
            isSubmitting: false,
            allowsEscapeDeny: !model.needsSecondConfirmation
        )
        XCTAssertEqual(action, .approve)
    }

    func testCriticalModelNeverKeyboardApprovesWithoutSecondStep() {
        let model = ApprovalCardModel(approval: approval(riskLevel: "critical"))
        XCTAssertTrue(model.canApprove)
        XCTAssertTrue(model.needsSecondConfirmation)
        let action = ApprovalKeyboardDecision.decide(
            key: .return,
            isComposing: false,
            canApprove: model.canApprove,
            canDeny: model.canReject,
            requiresSecondConfirmation: model.needsSecondConfirmation,
            confirmedSecondStep: false,
            isSubmitting: false,
            allowsEscapeDeny: !model.needsSecondConfirmation
        )
        XCTAssertEqual(action, .none, "critical 审批的 Enter 不得直接批准")
        let escape = ApprovalKeyboardDecision.decide(
            key: .escape,
            isComposing: false,
            canApprove: model.canApprove,
            canDeny: model.canReject,
            requiresSecondConfirmation: model.needsSecondConfirmation,
            confirmedSecondStep: false,
            isSubmitting: false,
            allowsEscapeDeny: !model.needsSecondConfirmation
        )
        XCTAssertEqual(escape, .none, "critical 审批的 Esc 不触发拒绝，避免误触")
    }

    func testNeedsSecondConfirmationFlagAlsoBlocksKeyboardApprove() {
        // riskLevel 普通但 needsSecondConfirmation=true：同样不允许直接 Enter 批准。
        let model = ApprovalCardModel(approval: approval(riskLevel: "high", needsSecondConfirmation: true))
        XCTAssertTrue(model.needsSecondConfirmation)
        let action = ApprovalKeyboardDecision.decide(
            key: .return,
            isComposing: false,
            canApprove: model.canApprove,
            canDeny: model.canReject,
            requiresSecondConfirmation: model.needsSecondConfirmation,
            confirmedSecondStep: false,
            isSubmitting: false,
            allowsEscapeDeny: true
        )
        XCTAssertEqual(action, .none)
    }

    func testBlockedApprovalModelNeverKeyboardApproves() {
        // 对象不明：approveBlockedReason != nil → canApprove=false → Return none，但 Escape 仍可拒绝。
        let noObject = PendingApproval(
            approvalId: "ap-kb-2",
            sessionId: "s-demo",
            toolName: "mcp__fachuan__delete_contract_file",
            toolArgs: [:],
            riskLevel: "low"
        )
        let model = ApprovalCardModel(approval: noObject)
        XCTAssertFalse(model.canApprove)
        XCTAssertTrue(model.canReject)
        XCTAssertEqual(
            ApprovalKeyboardDecision.decide(
                key: .return,
                isComposing: false,
                canApprove: model.canApprove,
                canDeny: model.canReject,
                requiresSecondConfirmation: model.needsSecondConfirmation,
                isSubmitting: false,
                allowsEscapeDeny: true
            ),
            .none
        )
        XCTAssertEqual(
            ApprovalKeyboardDecision.decide(
                key: .escape,
                isComposing: false,
                canApprove: model.canApprove,
                canDeny: model.canReject,
                requiresSecondConfirmation: model.needsSecondConfirmation,
                isSubmitting: false,
                allowsEscapeDeny: true
            ),
            .deny
        )
    }

    func testPeerHandledAndWaiterDeadRejectKeyboardDecision() {
        let base = approval()
        let peer = ApprovalCardModel(approval: base, peerHandled: true)
        XCTAssertFalse(peer.canApprove)
        XCTAssertFalse(peer.canReject)
        XCTAssertEqual(
            ApprovalKeyboardDecision.decide(
                key: .return,
                isComposing: false,
                canApprove: peer.canApprove,
                canDeny: peer.canReject,
                requiresSecondConfirmation: peer.needsSecondConfirmation,
                isSubmitting: false,
                allowsEscapeDeny: true
            ),
            .none
        )
        var dead = base
        dead.waiterDead = true
        let deadModel = ApprovalCardModel(approval: dead, isActionable: true)
        XCTAssertFalse(deadModel.canApprove)
        XCTAssertFalse(deadModel.canReject)
        XCTAssertEqual(
            ApprovalKeyboardDecision.decide(
                key: .escape,
                isComposing: false,
                canApprove: deadModel.canApprove,
                canDeny: deadModel.canReject,
                requiresSecondConfirmation: deadModel.needsSecondConfirmation,
                isSubmitting: false,
                allowsEscapeDeny: true
            ),
            .none
        )
    }

    func testSubmitStateBlocksKeyboardDecision() {
        for state: ApprovalSubmitState in [
            .submitting(approved: true),
            .decided(approved: true),
            .stale(message: "示例"),
            .rejected(message: "示例"),
            .networkFailed(message: "示例"),
        ] {
            XCTAssertTrue(state.blocksActions)
            XCTAssertEqual(
                ApprovalKeyboardDecision.decide(
                    key: .return,
                    isComposing: false,
                    canApprove: true,
                    canDeny: true,
                    requiresSecondConfirmation: false,
                    isSubmitting: state.blocksActions,
                    allowsEscapeDeny: true
                ),
                .none
            )
        }
        XCTAssertEqual(
            ApprovalKeyboardDecision.decide(
                key: .return,
                isComposing: false,
                canApprove: true,
                canDeny: true,
                requiresSecondConfirmation: false,
                isSubmitting: ApprovalSubmitState.idle.blocksActions,
                allowsEscapeDeny: true
            ),
            .approve
        )
    }

    // MARK: - QuestionKeyboardDecision

    func testQuestionReturnSubmitsOnlyWithAnswerAndNotComposing() {
        XCTAssertEqual(
            QuestionKeyboardDecision.decide(
                key: .return, isComposing: false, canSubmit: true, hasAnswer: true, isSubmitting: false
            ),
            .submit
        )
        // 组词中不提交。
        XCTAssertEqual(
            QuestionKeyboardDecision.decide(
                key: .return, isComposing: true, canSubmit: true, hasAnswer: true, isSubmitting: false
            ),
            .none
        )
        // 没有答案/选项时不提交（避免误走跳过）。
        XCTAssertEqual(
            QuestionKeyboardDecision.decide(
                key: .return, isComposing: false, canSubmit: true, hasAnswer: false, isSubmitting: false
            ),
            .none
        )
        // 不可提交 / 提交中不触发。
        XCTAssertEqual(
            QuestionKeyboardDecision.decide(
                key: .return, isComposing: false, canSubmit: false, hasAnswer: true, isSubmitting: false
            ),
            .none
        )
        XCTAssertEqual(
            QuestionKeyboardDecision.decide(
                key: .return, isComposing: false, canSubmit: true, hasAnswer: true, isSubmitting: true
            ),
            .none
        )
        // Escape 不进入提问提交决策（Sheet 的 Escape 由关闭按钮的 cancelAction 处理）。
        XCTAssertEqual(
            QuestionKeyboardDecision.decide(
                key: .escape, isComposing: false, canSubmit: true, hasAnswer: true, isSubmitting: false
            ),
            .none
        )
    }

    // MARK: - IME 组词守卫

    #if os(macOS)
    @MainActor
    func testComposingGuardReadsTextViewMarkedText() {
        let textView = NSTextView(frame: .zero)
        XCTAssertFalse(FachuanKeyboardComposing.isComposing(firstResponder: textView))
        textView.setMarkedText(
            "celue",
            selectedRange: NSRange(location: 6, length: 0),
            replacementRange: NSRange(location: NSNotFound, length: 0)
        )
        XCTAssertTrue(textView.hasMarkedText())
        XCTAssertTrue(FachuanKeyboardComposing.isComposing(firstResponder: textView))
        textView.unmarkText()
        XCTAssertFalse(FachuanKeyboardComposing.isComposing(firstResponder: textView))
        // 非文本响应者不视为组词。
        XCTAssertFalse(FachuanKeyboardComposing.isComposing(firstResponder: NSObject()))
        XCTAssertFalse(FachuanKeyboardComposing.isComposing(firstResponder: nil))
    }
    #else
    func testComposingGuardIsFalseOnIOS() {
        XCTAssertFalse(FachuanKeyboardComposing.isComposing())
    }
    #endif

    // MARK: - 源码守卫：不绑窗口级全局快捷键、不抢 Composer Enter

    private static let appleRoot: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent() // FachuanKitTests
        .deletingLastPathComponent() // Tests
        .deletingLastPathComponent() // FachuanKit
        .deletingLastPathComponent() // apple

    private func uiSource(_ name: String) throws -> String {
        try String(contentsOf: Self.appleRoot
            .appendingPathComponent("FachuanKit/Sources/FachuanKitUI/\(name)"), encoding: .utf8)
    }

    private func codeLines(_ text: String) -> [String] {
        text.components(separatedBy: .newlines).filter {
            !$0.trimmingCharacters(in: .whitespaces).hasPrefix("//")
        }
    }

    func testInlineApprovalBarDoesNotUseWindowLevelKeyboardShortcut() throws {
        let source = try uiSource("InlineApprovalBar.swift")
        let code = codeLines(source)
        XCTAssertFalse(
            code.contains { $0.contains(".keyboardShortcut") },
            "内联审批条不得用 .keyboardShortcut(.defaultAction) 绑窗口默认按钮，否则会抢 Composer 的 Enter"
        )
        XCTAssertTrue(source.contains(".focusable()"), "内联条必须显式 focusable，只有 Tab 聚焦时才响应键盘")
        XCTAssertTrue(source.contains(".focused($isKeyboardFocused)"))
        XCTAssertTrue(source.contains(".onKeyPress(.return)"), "内联条 Return 走 onKeyPress（非全局快捷键）")
        XCTAssertTrue(source.contains(".onKeyPress(.escape)"))
        XCTAssertTrue(source.contains("ApprovalKeyboardDecision.decide("), "内联条必须走纯决策函数")
        XCTAssertFalse(code.contains { $0.contains("addLocalMonitorForEvents") }, "不得加本地/全局 NSEvent 监听抢键")
    }

    func testApprovalSheetCriticalNeverGetsDefaultActionShortcut() throws {
        let source = try uiSource("ApprovalSheet.swift")
        XCTAssertTrue(source.contains("private var approveDefaultShortcut: KeyboardShortcut?"))
        XCTAssertTrue(source.contains("guard !model.needsSecondConfirmation, model.canApprove, !reasonFocused else { return nil }"))
        XCTAssertTrue(source.contains(".keyboardShortcut(approveDefaultShortcut)"),
                      "同意按钮通过可选快捷方式绑定：critical 时为 nil")
        XCTAssertTrue(source.contains(".keyboardShortcut(.cancelAction)"), "取消/关闭走 cancelAction")
        // 二次确认弹窗里默认按钮必须是「取消」；确认同意只能点击。
        let alertStart = try XCTUnwrap(source.range(of: "再次确认是否同意？"))
        let alertTail = String(source[alertStart.lowerBound...])
        XCTAssertTrue(alertTail.contains(".keyboardShortcut(.defaultAction)"))
        let confirmRange = try XCTUnwrap(alertTail.range(of: "确认同意"))
        let defaultRange = try XCTUnwrap(alertTail.range(of: ".keyboardShortcut(.defaultAction)"))
        XCTAssertLessThan(confirmRange.lowerBound, defaultRange.lowerBound)
        // defaultAction 必须挂在「取消」按钮之后（同一 alert 块里）。
        let cancelRange = try XCTUnwrap(alertTail.range(of: "Button(\"取消\", role: .cancel)"))
        XCTAssertLessThan(cancelRange.lowerBound, defaultRange.lowerBound,
                          "二次确认弹窗的 Return 默认动作只能落在「取消」，不得落在「确认同意」")
        XCTAssertTrue(source.contains("FachuanKeyboardComposing.isComposing()"),
                      "同意按钮必须实时检查 IME 组词态，组词中 Enter 不批准")
        XCTAssertFalse(codeLines(source).contains { $0.contains("addLocalMonitorForEvents") })
    }

    func testQuestionSheetEnterSubmitsOnlyWithAnswerAndEscCloses() throws {
        let source = try uiSource("QuestionSheet.swift")
        XCTAssertTrue(source.contains("private var submitDefaultShortcut: KeyboardShortcut?"))
        XCTAssertTrue(source.contains("guard hasAnswer, canInteract else { return nil }"))
        XCTAssertTrue(source.contains(".keyboardShortcut(submitDefaultShortcut)"))
        XCTAssertTrue(source.contains(".keyboardShortcut(.cancelAction)"))
        XCTAssertTrue(source.contains("FachuanKeyboardComposing.isComposing()"))
        // 提问 Sheet 不得把 Escape 映射成拒绝或跳过：只有 cancelAction 关闭。
        XCTAssertFalse(source.contains(".onExitCommand"))
    }
}

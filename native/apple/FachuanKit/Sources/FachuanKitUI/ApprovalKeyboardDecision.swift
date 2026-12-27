// 审批 / 提问的键盘裁决纯逻辑与 IME 组词守卫（BENCHMARK NOW-6）。
// 安全优先、默认 fail-closed：组词中 / 提交中 / 无权限 / critical 未二次确认时一律不触发裁决。
import Foundation
import SwiftUI
#if os(macOS)
import AppKit
#endif

/// 参与裁决的按键（只收 Return / Escape；其他键不进入决策）。
public enum ApprovalKeyboardKey: Equatable, Sendable {
    case `return`
    case escape
}

/// 内联审批条的键盘裁决结果。
public enum ApprovalKeyboardAction: Equatable, Sendable {
    case approve
    case deny
    case openDetail
    case none
}

/// 审批键盘裁决（纯函数，可在单测里钉死全部安全规则）：
/// - IME 组词中（`isComposing == true`）→ `.none`，绝不触发裁决；
/// - 提交中（`isSubmitting == true`）→ `.none`，防止重复提交；
/// - Return：仅 `canApprove` 且无需二次确认 → `.approve`；
///   需要二次确认（`critical` / `needsSecondConfirmation`）时，只有 `confirmedSecondStep == true` 才 `.approve`，
///   否则 `.none`；
/// - Escape：仅当 `allowsEscapeDeny == true` 且 `canDeny` 时 → `.deny`；Sheet 里永不把 Escape 映射成拒绝
///   （Escape 留给关闭 Sheet），内联条也只对非 critical 启用 Escape 拒绝，避免误拒。
public struct ApprovalKeyboardDecision: Equatable, Sendable {
    public static func decide(
        key: ApprovalKeyboardKey,
        isComposing: Bool,
        canApprove: Bool,
        canDeny: Bool,
        requiresSecondConfirmation: Bool,
        confirmedSecondStep: Bool = false,
        isSubmitting: Bool,
        allowsEscapeDeny: Bool = false
    ) -> ApprovalKeyboardAction {
        guard !isComposing, !isSubmitting else { return .none }
        switch key {
        case .return:
            guard canApprove else { return .none }
            if requiresSecondConfirmation {
                return confirmedSecondStep ? .approve : .none
            }
            return .approve
        case .escape:
            guard allowsEscapeDeny, canDeny else { return .none }
            return .deny
        }
    }
}

/// 提问 Sheet 的键盘裁决结果（Escape 关闭由 Sheet 的取消动作处理，不进入此决策）。
public enum QuestionKeyboardAction: Equatable, Sendable {
    case submit
    case none
}

/// 提问 Sheet 的 Return 决策（纯函数）：
/// 仅 Return + 非组词 + 可提交 + 已有答案/选项 + 非提交中 → `.submit`；其余一律 `.none`。
public struct QuestionKeyboardDecision: Equatable, Sendable {
    public static func decide(
        key: ApprovalKeyboardKey,
        isComposing: Bool,
        canSubmit: Bool,
        hasAnswer: Bool,
        isSubmitting: Bool
    ) -> QuestionKeyboardAction {
        guard key == .return, !isComposing, canSubmit, hasAnswer, !isSubmitting else { return .none }
        return .submit
    }
}

/// IME 组词态守卫：macOS 上读取当前 key window 第一响应者是否有 marked text（未上屏候选）。
public enum FachuanKeyboardComposing {
    #if os(macOS)
    /// 读取当前 key window 的第一响应者是否处于 IME 组词态。
    @MainActor
    public static func isComposing() -> Bool {
        isComposing(firstResponder: NSApp?.keyWindow?.firstResponder)
    }

    /// 测试与调用方显式传入第一响应者的判定口径：`NSTextView.hasMarkedText()` / `NSTextInputClient.hasMarkedText()`。
    @MainActor
    public static func isComposing(firstResponder: Any?) -> Bool {
        if let textView = firstResponder as? NSTextView {
            return textView.hasMarkedText()
        }
        if let client = firstResponder as? NSTextInputClient {
            return client.hasMarkedText()
        }
        return false
    }
    #else
    public static func isComposing() -> Bool { false }
    #endif
}

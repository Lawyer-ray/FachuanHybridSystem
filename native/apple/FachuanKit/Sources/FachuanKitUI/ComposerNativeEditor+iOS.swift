// iOS UIKit 原生编辑器（PIT-006：真实 UTF-16 选区、markedTextRange 组词门控、外接键盘 ⌘↩）。
#if os(iOS)
import SwiftUI
import UIKit
import FachuanKit

final class ComposerUITextView: UITextView {
    var onKey: ((ComposerKey, Bool) -> Bool)?

    override var keyCommands: [UIKeyCommand]? {
        var commands = super.keyCommands ?? []
        let up = UIKeyCommand(input: UIKeyCommand.inputUpArrow, modifierFlags: [], action: #selector(handleUp))
        let down = UIKeyCommand(input: UIKeyCommand.inputDownArrow, modifierFlags: [], action: #selector(handleDown))
        let escape = UIKeyCommand(input: UIKeyCommand.inputEscape, modifierFlags: [], action: #selector(handleEscape))
        let submit = UIKeyCommand(input: "\r", modifierFlags: .command, action: #selector(handleCommandReturn))
        commands.append(contentsOf: [up, down, escape, submit])
        return commands
    }

    private var isMarked: Bool { markedTextRange != nil }

    @objc private func handleUp() { _ = onKey?(.upArrow, isMarked) }
    @objc private func handleDown() { _ = onKey?(.downArrow, isMarked) }
    @objc private func handleEscape() { _ = onKey?(.escape, isMarked) }
    @objc private func handleCommandReturn() { _ = onKey?(.commandReturn, isMarked) }
}

struct ComposerNativeEditor: UIViewRepresentable {
    static let minHeight: CGFloat = 36
    static let maxHeight: CGFloat = 156
    /// 输入框正文基准字号（与 `FachuanType.body` 13pt 同值）；实际字号 = `fontPointSize(textScale:)`。
    nonisolated static let baseFontSize: CGFloat = FachuanTypeStyle.body.baseSize

    /// 纯函数：界面字号倍率 → 输入框字号。1.0 时精确 13pt（视觉不变）；0.9–1.6 按 `FachuanType.scaledSize` 取整。
    nonisolated static func fontPointSize(textScale: CGFloat) -> CGFloat {
        FachuanType.scaledSize(baseSize: baseFontSize, textScale: textScale)
    }

    @Binding var text: String
    let isEnabled: Bool
    let bridge: ComposerEditorBridge
    let onSelectionChange: (ComposerSelection) -> Void
    let onKey: (ComposerKey, Bool) -> Bool
    let onHeightChange: (CGFloat) -> Void
    var onFocusChange: ((Bool) -> Void)? = nil
    var onMarkedTextChange: ((Bool) -> Void)? = nil
    var onPasteAttachments: (([OutgoingAttachment]) -> Void)? = nil
    var onPasteFileURLs: (([URL]) -> Void)? = nil
    var focusRequest: UUID? = nil
    /// 由 `ComposerView` 从环境 `\.fachuanTextScale` 传入；默认 1.0 保持旧调用兼容。
    var textScale: CGFloat = FachuanTextScale.defaultValue

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIView(context: Context) -> ComposerUITextView {
        let tv = ComposerUITextView()
        tv.delegate = context.coordinator
        tv.backgroundColor = .clear
        tv.isEditable = isEnabled
        tv.isSelectable = true
        tv.isScrollEnabled = false
        tv.font = .systemFont(ofSize: Self.fontPointSize(textScale: textScale))
        tv.textColor = UIColor(FachuanColor.foreground)
        tv.textContainerInset = UIEdgeInsets(top: 2, left: 0, bottom: 2, right: 0)
        tv.textContainer.lineFragmentPadding = 0
        tv.autocorrectionType = .no
        tv.smartQuotesType = .no
        tv.smartDashesType = .no
        context.coordinator.textView = tv
        bridge.textView = tv
        tv.onKey = { [weak coordinator = context.coordinator] key, marked in
            coordinator?.handleKey(key, isMarked: marked) ?? false
        }
        context.coordinator.reportSelectionSoon()
        context.coordinator.reportHeightSoon()
        context.coordinator.requestFocusIfNeeded()
        return tv
    }

    func updateUIView(_ tv: ComposerUITextView, context: Context) {
        context.coordinator.parent = self
        tv.isEditable = isEnabled
        tv.isSelectable = isEnabled
        // 字号倍率变化：同步 tv.font + 已录入正文的字号，并重算输入框高度。
        let scale = textScale.isFinite ? textScale : FachuanTextScale.defaultValue
        if abs(context.coordinator.appliedTextScale - scale) > 0.0001 {
            context.coordinator.appliedTextScale = scale
            let font = UIFont.systemFont(ofSize: Self.fontPointSize(textScale: scale))
            tv.font = font
            tv.typingAttributes = [.font: font, .foregroundColor: UIColor(FachuanColor.foreground)]
            let storage = tv.textStorage
            if storage.length > 0 {
                storage.addAttribute(.font, value: font, range: NSRange(location: 0, length: storage.length))
            }
            tv.setNeedsLayout()
            context.coordinator.reportHeightSoon()
        }
        let length = (text as NSString).length
        let marked = tv.markedTextRange != nil
        if tv.text != text {
            guard !marked else { return }
            context.coordinator.isApplyingExternal = true
            tv.text = text
            context.coordinator.isApplyingExternal = false
            if let pending = bridge.consumePendingSelection() {
                tv.selectedRange = ComposerCursor.clampedRange(pending.range, utf16Length: length)
            } else {
                tv.selectedRange = NSRange(location: length, length: 0)
            }
            context.coordinator.reportSelectionSoon()
            context.coordinator.reportHeightSoon()
        } else if let pending = bridge.consumePendingSelection() {
            tv.selectedRange = ComposerCursor.clampedRange(pending.range, utf16Length: length)
            context.coordinator.reportSelectionSoon()
        }
        context.coordinator.requestFocusIfNeeded()
    }

    @MainActor
    final class Coordinator: NSObject, UITextViewDelegate {
        var parent: ComposerNativeEditor
        weak var textView: ComposerUITextView?
        var isApplyingExternal = false
        /// 最近一次同步到 UITextView 的界面字号倍率（避免每轮 updateUIView 重复重设字体/重排）。
        var appliedTextScale: CGFloat = FachuanTextScale.defaultValue
        private var lastHeight: CGFloat = 0
        private var focusGate = ComposerFocusGate()
        private var focusTask: Task<Void, Never>?
        private var focusTaskToken: UUID?
        private var needsFocusRecheck = false

        init(_ parent: ComposerNativeEditor) {
            self.parent = parent
            self.appliedTextScale = parent.textScale.isFinite ? parent.textScale : FachuanTextScale.defaultValue
        }

        /// iOS 同口径：显式焦点令牌 + 异步拉焦点，组词态不抢。
        func requestFocusIfNeeded() {
            guard focusTask == nil else {
                if parent.focusRequest != focusTaskToken { needsFocusRecheck = true }
                return
            }
            guard focusGate.wantsFocus(
                token: parent.focusRequest,
                isEnabled: parent.isEnabled,
                hasMarkedText: textView?.markedTextRange != nil
            ) else { return }
            focusTaskToken = parent.focusRequest
            focusTask = Task { @MainActor [weak self] in
                await self?.applyFocusWhenReady()
                guard let self else { return }
                self.focusTask = nil
                self.focusTaskToken = nil
                if self.needsFocusRecheck {
                    self.needsFocusRecheck = false
                    self.requestFocusIfNeeded()
                }
            }
        }

        private func applyFocusWhenReady() async {
            var windowWasReady = false
            for attempt in 0..<ComposerFocusGate.retryAttemptLimit {
                if attempt > 0 {
                    try? await Task.sleep(for: .milliseconds(ComposerFocusGate.retryIntervalMilliseconds))
                    if Task.isCancelled { return }
                }
                guard let tv = textView,
                      focusGate.wantsFocus(
                        token: parent.focusRequest,
                        isEnabled: parent.isEnabled,
                        hasMarkedText: tv.markedTextRange != nil
                      ) else { return }
                guard tv.window != nil,
                      tv.window?.rootViewController?.presentedViewController == nil else { continue }
                windowWasReady = true
                if tv.isFirstResponder || tv.becomeFirstResponder() {
                    focusGate.markHandled(parent.focusRequest)
                    return
                }
            }
            focusGate.finishRetryBudget(
                token: parent.focusRequest,
                windowWasReady: windowWasReady,
                hasMarkedText: textView?.markedTextRange != nil
            )
        }

        func textViewDidBeginEditing(_ textView: UITextView) {
            reportFocusSoon(true)
        }

        func textViewDidEndEditing(_ textView: UITextView) {
            reportFocusSoon(false)
        }

        func textView(_ textView: UITextView, shouldChangeTextIn range: NSRange, replacementText text: String) -> Bool {
            if text == "\n", textView.markedTextRange == nil {
                if parent.onKey(.returnKey, false) { return false }
            }
            return true
        }

        func textViewDidChange(_ textView: UITextView) {
            guard !isApplyingExternal, let textView = textView as? ComposerUITextView else { return }
            if parent.text != textView.text { parent.text = textView.text }
            reportSelection()
            reportHeightSoon()
        }

        func textViewDidChangeSelection(_ textView: UITextView) {
            guard !isApplyingExternal else { return }
            reportSelectionSoon()
        }

        func reportFocusSoon(_ focused: Bool) {
            Task { @MainActor [weak self] in
                self?.parent.onFocusChange?(focused)
            }
        }

        func reportSelection() {
            guard let textView else { return }
            let selection = ComposerSelection(
                range: textView.selectedRange,
                isMarked: textView.markedTextRange != nil
            )
            parent.onSelectionChange(selection)
        }

        func reportSelectionSoon() {
            Task { @MainActor [weak self] in self?.reportSelection() }
        }

        func reportHeightSoon() {
            Task { @MainActor [weak self] in self?.reportHeight() }
        }

        private func reportHeight() {
            guard let textView else { return }
            let width = max(1, textView.bounds.width)
            let fitted = textView.sizeThatFits(CGSize(width: width, height: .greatestFiniteMagnitude)).height
            let clamped = min(max(ceil(fitted), ComposerNativeEditor.minHeight), ComposerNativeEditor.maxHeight)
            guard abs(clamped - lastHeight) > 0.5 else { return }
            lastHeight = clamped
            parent.onHeightChange(clamped)
        }

        func handleKey(_ key: ComposerKey, isMarked: Bool) -> Bool {
            guard let textView else { return false }
            let handled = parent.onKey(key, isMarked || textView.markedTextRange != nil)
            if handled { reportSelectionSoon(); reportHeightSoon() }
            return handled
        }
    }
}
#endif

// 原生输入桥接与 macOS AppKit 编辑器（PIT-006：真实 UTF-16 选区、markedText 组词门控、粘贴文件/位图拦截）。
import SwiftUI
import FachuanKit
#if os(macOS)
import AppKit
#elseif os(iOS)
import UIKit
#endif

/// 父视图向原生编辑器下达「替换后把光标放到这里」的最小桥。
@MainActor
final class ComposerEditorBridge {
    #if os(macOS)
    weak var textView: NSTextView?
    #elseif os(iOS)
    weak var textView: UITextView?
    #endif
    private var pendingSelection: ComposerSelection?

    /// 原生编辑器当前是否处于 IME 组词态（实时读原生，不缓存；bridge 非 @Observable，不能用于驱动视图刷新）。
    var isComposing: Bool {
        #if os(macOS)
        textView?.hasMarkedText() ?? false
        #elseif os(iOS)
        textView?.markedTextRange != nil
        #endif
    }

    /// 只登记待应用选区；由 `updateNSView`/`updateUIView` 在同步完新正文后消费，
    /// 避免在 `tv.string` 尚未更新时直接设选区、随后又被外部同步覆盖回文末。
    func requestSelection(_ selection: ComposerSelection) {
        pendingSelection = selection
    }

    func consumePendingSelection() -> ComposerSelection? {
        defer { pendingSelection = nil }
        return pendingSelection
    }
}

#if os(macOS)
private extension ComposerKey {
    static func from(event: NSEvent) -> ComposerKey {
        let flags = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
        let isReturn = event.keyCode == 36 || event.keyCode == 76
        if isReturn {
            if flags.contains(.command) { return .commandReturn }
            if flags.contains(.shift) || flags.contains(.option) { return .shiftReturn }
            return .returnKey
        }
        if flags.contains(.command) { return .other }
        switch Int(event.keyCode) {
        case 126: return .upArrow
        case 125: return .downArrow
        case 53: return .escape
        default: return .other
        }
    }
}

final class ComposerNSTextView: NSTextView {
    var onKey: ((ComposerKey) -> Bool)?
    var onPasteAttachments: (([OutgoingAttachment]) -> Void)?
    var onPasteFileURLs: (([URL]) -> Void)?
    var onFocusChange: ((Bool) -> Void)?
    var onMarkedTextChange: ((Bool) -> Void)?

    /// 文本色是动态 NSColor；系统外观 / 高对比度切换后重设并重绘。
    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        textColor = NSColor(FachuanColor.foreground)
        needsDisplay = true
    }

    override func setMarkedText(_ string: Any, selectedRange: NSRange, replacementRange: NSRange) {
        super.setMarkedText(string, selectedRange: selectedRange, replacementRange: replacementRange)
        onMarkedTextChange?(hasMarkedText())
    }

    override func unmarkText() {
        super.unmarkText()
        onMarkedTextChange?(hasMarkedText())
    }

    override func insertText(_ string: Any, replacementRange: NSRange) {
        super.insertText(string, replacementRange: replacementRange)
        onMarkedTextChange?(hasMarkedText())
    }

    override func becomeFirstResponder() -> Bool {
        let accepted = super.becomeFirstResponder()
        if accepted { onFocusChange?(true) }
        return accepted
    }

    override func resignFirstResponder() -> Bool {
        let resigned = super.resignFirstResponder()
        if resigned { onFocusChange?(false) }
        return resigned
    }

    override func keyDown(with event: NSEvent) {
        if let onKey, onKey(.from(event: event)) { return }
        super.keyDown(with: event)
    }

    override func paste(_ sender: Any?) {
        let pb = NSPasteboard.general
        // 1) Finder / 微信里 ⌘C 复制的本地文件直贴为附件（全量交壳层预检，被拒文件会弹提示而非回落贴文件名）
        if let urls = pb.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL],
           !urls.isEmpty {
            let fileURLs = urls.filter(\.isFileURL)
            if !fileURLs.isEmpty {
                if let onPasteFileURLs {
                    onPasteFileURLs(fileURLs)
                    return
                }
                if let onPasteAttachments {
                    var loaded: [OutgoingAttachment] = []
                    for url in fileURLs {
                        let ext = url.pathExtension.lowercased()
                        guard DraftAttachment.allowedExtensions.contains(ext) else { continue }
                        let scoped = url.startAccessingSecurityScopedResource()
                        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
                        if let size = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize),
                           size > DraftAttachment.maxBytes { continue }
                        guard let data = try? Data(contentsOf: url), !data.isEmpty,
                              data.count <= DraftAttachment.maxBytes else { continue }
                        loaded.append(OutgoingAttachment(filename: url.lastPathComponent, mime: Self.mime(for: ext), data: data))
                    }
                    if !loaded.isEmpty {
                        onPasteAttachments(loaded)
                        return
                    }
                }
            }
        }
        // 2) 剪贴板位图（截图：PNG / TIFF / JPEG）；有纯文本时优先让系统粘贴文本
        let hasText = pb.string(forType: .string)?.isEmpty == false
        if !hasText, let onPasteAttachments {
            let candidates: [(NSPasteboard.PasteboardType, String, String)] = [
                (.png, "png", "image/png"),
                (.tiff, "tiff", "image/tiff"),
                (NSPasteboard.PasteboardType("public.jpeg"), "jpg", "image/jpeg"),
            ]
            for (type, ext, mime) in candidates {
                if let data = pb.data(forType: type), !data.isEmpty, data.count <= DraftAttachment.maxBytes {
                    let filename = "paste-\(Int(Date().timeIntervalSince1970)).\(ext)"
                    onPasteAttachments([OutgoingAttachment(filename: filename, mime: mime, data: data)])
                    return
                }
            }
        }
        super.paste(sender)
    }

    nonisolated private static func mime(for ext: String) -> String {
        switch ext {
        case "pdf": return "application/pdf"
        case "docx": return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        case "doc": return "application/msword"
        case "png": return "image/png"
        case "jpg", "jpeg": return "image/jpeg"
        case "tif", "tiff": return "image/tiff"
        case "txt": return "text/plain"
        default: return "application/octet-stream"
        }
    }
}

final class ComposerNSScrollView: NSScrollView {
    override func layout() {
        super.layout()
        guard let documentView else { return }
        var frame = documentView.frame
        let width = contentSize.width
        if abs(frame.size.width - width) > 0.5 {
            frame.size.width = width
            documentView.frame = frame
        }
    }
}

struct ComposerNativeEditor: NSViewRepresentable {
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

    func makeNSView(context: Context) -> ComposerNSScrollView {
        let scroll = ComposerNSScrollView()
        scroll.drawsBackground = false
        scroll.borderType = .noBorder
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        scroll.hasHorizontalScroller = false

        let tv = ComposerNSTextView(frame: .zero)
        tv.delegate = context.coordinator
        tv.isRichText = false
        tv.isEditable = isEnabled
        tv.isSelectable = true
        tv.drawsBackground = false
        tv.font = .systemFont(ofSize: Self.fontPointSize(textScale: textScale))
        tv.textColor = NSColor(FachuanColor.foreground)
        tv.textContainerInset = NSSize(width: 0, height: 2)
        tv.textContainer?.lineFragmentPadding = 0
        tv.isVerticallyResizable = true
        tv.isHorizontallyResizable = false
        tv.autoresizingMask = [.width]
        tv.textContainer?.widthTracksTextView = true
        tv.isAutomaticQuoteSubstitutionEnabled = false
        tv.isAutomaticDashSubstitutionEnabled = false
        tv.isAutomaticTextReplacementEnabled = false
        tv.allowsUndo = true
        scroll.documentView = tv

        context.coordinator.textView = tv
        bridge.textView = tv
        tv.onKey = { [weak coordinator = context.coordinator] key in
            coordinator?.handleKey(key) ?? false
        }
        tv.onPasteAttachments = { [weak coordinator = context.coordinator] items in
            coordinator?.parent.onPasteAttachments?(items)
        }
        tv.onPasteFileURLs = { [weak coordinator = context.coordinator] urls in
            coordinator?.parent.onPasteFileURLs?(urls)
        }
        tv.onFocusChange = { [weak coordinator = context.coordinator] focused in
            coordinator?.reportFocusSoon(focused)
        }
        tv.onMarkedTextChange = { [weak coordinator = context.coordinator] marked in
            coordinator?.reportMarkedText(marked)
        }
        context.coordinator.reportSelectionSoon()
        context.coordinator.reportHeightSoon()
        context.coordinator.requestFocusIfNeeded()
        return scroll
    }

    func updateNSView(_ scroll: ComposerNSScrollView, context: Context) {
        context.coordinator.parent = self
        guard let tv = scroll.documentView as? ComposerNSTextView else { return }
        tv.isEditable = isEnabled
        tv.isSelectable = isEnabled
        // 字号倍率变化：同步 tv.font + 已录入正文的字号，并重算输入框高度（单行 min/max 不变）。
        let scale = textScale.isFinite ? textScale : FachuanTextScale.defaultValue
        if abs(context.coordinator.appliedTextScale - scale) > 0.0001 {
            context.coordinator.appliedTextScale = scale
            let font = NSFont.systemFont(ofSize: Self.fontPointSize(textScale: scale))
            tv.font = font
            tv.typingAttributes = [.font: font, .foregroundColor: NSColor(FachuanColor.foreground)]
            if let storage = tv.textStorage, storage.length > 0 {
                storage.addAttribute(.font, value: font, range: NSRange(location: 0, length: storage.length))
            }
            tv.needsLayout = true
            context.coordinator.reportHeightSoon()
        }
        let length = (text as NSString).length
        if tv.string != text {
            // PIT-006：中文/日文输入法组词态不得从外部覆盖 tv.string，防止打断未上屏候选。
            guard !tv.hasMarkedText() else { return }
            context.coordinator.isApplyingExternal = true
            tv.string = text
            if let pending = bridge.consumePendingSelection() {
                tv.setSelectedRange(ComposerCursor.clampedRange(pending.range, utf16Length: length))
            } else {
                tv.setSelectedRange(NSRange(location: length, length: 0))
            }
            context.coordinator.isApplyingExternal = false
            context.coordinator.reportSelectionSoon()
            context.coordinator.reportHeightSoon()
        } else if let pending = bridge.consumePendingSelection() {
            context.coordinator.isApplyingExternal = true
            tv.setSelectedRange(ComposerCursor.clampedRange(pending.range, utf16Length: length))
            context.coordinator.isApplyingExternal = false
            context.coordinator.reportSelectionSoon()
        }
        context.coordinator.requestFocusIfNeeded()
    }

    @MainActor
    final class Coordinator: NSObject, NSTextViewDelegate {
        var parent: ComposerNativeEditor
        weak var textView: ComposerNSTextView?
        var isApplyingExternal = false
        /// 最近一次同步到 NSTextView 的界面字号倍率（避免每轮 updateNSView 重复重设字体/重排）。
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

        /// 显式 focus token → 异步拉焦点：等首帧入窗/窗口变 key/SwiftUI 提交完成，不 onAppear 硬抢。
        func requestFocusIfNeeded() {
            guard focusTask == nil else {
                // 旧任务仍在跑：只有令牌换了才需要在任务结束后复查，避免同令牌反复空转。
                if parent.focusRequest != focusTaskToken { needsFocusRecheck = true }
                return
            }
            guard focusGate.wantsFocus(
                token: parent.focusRequest,
                isEnabled: parent.isEnabled,
                hasMarkedText: textView?.hasMarkedText() ?? false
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
            // 首帧窗口可能尚未 key、或刚关闭 sheet：25 次尝试 / 24×60ms≈1.44s（旧 420ms 在冷启动/退场动画下不够）。
            for attempt in 0..<ComposerFocusGate.retryAttemptLimit {
                if attempt > 0 {
                    try? await Task.sleep(for: .milliseconds(ComposerFocusGate.retryIntervalMilliseconds))
                    if Task.isCancelled { return }
                }
                guard let tv = textView,
                      focusGate.wantsFocus(
                        token: parent.focusRequest,
                        isEnabled: parent.isEnabled,
                        hasMarkedText: tv.hasMarkedText()
                      ) else { return }
                guard let window = tv.window else { continue }
                // 模态 sheet / 窗口尚未 key：继续等（冷启动窗口变 key、关闭查找 sheet 退场动画都可能 >420ms）。
                guard window.attachedSheet == nil, window.isKeyWindow else { continue }
                windowWasReady = true
                if window.firstResponder === tv || window.makeFirstResponder(tv) {
                    focusGate.markHandled(parent.focusRequest)
                    return
                }
            }
            // 只有「窗口已 key 但 makeFirstResponder 失败」才消费令牌；窗口一直没 key 或组词中保留令牌，
            // 等窗口变 key / 下次视图更新再重试，且不会在其他窗口抢焦点。
            focusGate.finishRetryBudget(
                token: parent.focusRequest,
                windowWasReady: windowWasReady,
                hasMarkedText: textView?.hasMarkedText() ?? false
            )
        }

        func textDidChange(_ notification: Notification) {
            guard !isApplyingExternal, let textView else { return }
            if parent.text != textView.string { parent.text = textView.string }
            reportSelection()
            reportHeightSoon()
        }

        func textViewDidChangeSelection(_ notification: Notification) {
            guard !isApplyingExternal else { return }
            reportSelectionSoon()
        }

        func reportFocusSoon(_ focused: Bool) {
            Task { @MainActor [weak self] in
                self?.parent.onFocusChange?(focused)
            }
        }

        func reportMarkedText(_ marked: Bool) {
            parent.onMarkedTextChange?(marked)
            reportSelectionSoon()
        }

        func reportSelection() {
            guard let textView else { return }
            let selection = ComposerSelection(
                range: textView.selectedRange(),
                isMarked: textView.hasMarkedText()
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
            let height: CGFloat
            if let layoutManager = textView.layoutManager, let container = textView.textContainer {
                layoutManager.ensureLayout(for: container)
                height = layoutManager.usedRect(for: container).height + textView.textContainerInset.height * 2
            } else {
                let lines = min(8, max(1, textView.string.components(separatedBy: "\n").count))
                height = CGFloat(lines) * 17 + textView.textContainerInset.height * 2
            }
            let clamped = min(max(ceil(height), ComposerNativeEditor.minHeight), ComposerNativeEditor.maxHeight)
            guard abs(clamped - lastHeight) > 0.5 else { return }
            lastHeight = clamped
            parent.onHeightChange(clamped)
        }

        func handleKey(_ key: ComposerKey) -> Bool {
            guard let textView else { return false }
            let handled = parent.onKey(key, textView.hasMarkedText())
            if handled { reportSelectionSoon(); reportHeightSoon() }
            return handled
        }
    }
}
#endif

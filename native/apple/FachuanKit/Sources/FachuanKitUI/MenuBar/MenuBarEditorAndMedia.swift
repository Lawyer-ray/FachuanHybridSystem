import Foundation
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit
#if os(macOS)
import AppKit
#else
import UIKit
#endif

// 菜单栏三页签共用的多行纯文本编辑器、文件选择/拖拽加载、系统剪贴板与原件预览宿主。

// MARK: - Plain text editor（原生 NSTextView，自带占位符，修 IME 组词时 placeholder 叠加）

#if os(macOS)
private final class MenuBarNSTextView: NSTextView {
    var placeholderText: String = ""
    var placeholderColor: NSColor = .placeholderTextColor

    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        guard string.isEmpty, !hasMarkedText(), !placeholderText.isEmpty else { return }
        let attrs: [NSAttributedString.Key: Any] = [
            .font: font ?? NSFont.systemFont(ofSize: 12.5),
            .foregroundColor: placeholderColor,
        ]
        let inset = textContainerInset
        let padding = textContainer?.lineFragmentPadding ?? 0
        let width = max(0, bounds.width - inset.width * 2 - padding * 2)
        (placeholderText as NSString).draw(
            with: NSRect(x: inset.width + padding, y: inset.height, width: width, height: bounds.height),
            options: [.usesLineFragmentOrigin, .usesFontLeading],
            attributes: attrs
        )
    }

    override func didChangeText() {
        super.didChangeText()
        needsDisplay = true
    }

    override func setMarkedText(_ string: Any, selectedRange: NSRange, replacementRange: NSRange) {
        super.setMarkedText(string, selectedRange: selectedRange, replacementRange: replacementRange)
        needsDisplay = true
    }

    override func unmarkText() {
        super.unmarkText()
        needsDisplay = true
    }

    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        needsDisplay = true
    }
}

/// 菜单栏多行编辑区：原型 `.sms-input`（12.5px / 行高 1.62 / padding 11 12）。
public struct MenuBarPlainTextEditor: NSViewRepresentable {
    @Binding public var text: String
    public let placeholder: String
    public var fontSize: CGFloat = 12.5
    public var lineSpacing: CGFloat = 5.4
    public var verticalInset: CGFloat = 0
    public var bottomInset: CGFloat = 0
    public var onFocusChange: ((Bool) -> Void)? = nil

    public init(
        text: Binding<String>,
        placeholder: String,
        fontSize: CGFloat = 12.5,
        lineSpacing: CGFloat = 5.4,
        verticalInset: CGFloat = 0,
        bottomInset: CGFloat = 0,
        onFocusChange: ((Bool) -> Void)? = nil
    ) {
        self._text = text
        self.placeholder = placeholder
        self.fontSize = fontSize
        self.lineSpacing = lineSpacing
        self.verticalInset = verticalInset
        self.bottomInset = bottomInset
        self.onFocusChange = onFocusChange
    }

    public func makeCoordinator() -> Coordinator { Coordinator(self) }

    public func makeNSView(context: Context) -> NSScrollView {
        let scroll = ComposerNSScrollView()
        scroll.drawsBackground = false
        scroll.borderType = .noBorder
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        scroll.scrollerStyle = .overlay
        scroll.hasHorizontalScroller = false
        scroll.automaticallyAdjustsContentInsets = false

        let resolvedFont = Self.resolvedFontSize(baseSize: fontSize, textScale: context.environment.fachuanTextScale)
        let tv = MenuBarNSTextView(frame: NSRect(x: 0, y: 0, width: 320, height: 200))
        tv.delegate = context.coordinator
        tv.isRichText = false
        tv.isEditable = true
        tv.isSelectable = true
        tv.drawsBackground = false
        tv.font = .systemFont(ofSize: resolvedFont)
        tv.textColor = NSColor(FachuanColor.foreground)
        tv.insertionPointColor = NSColor(FachuanColor.foreground)
        tv.textContainerInset = NSSize(width: 0, height: verticalInset)
        tv.textContainer?.lineFragmentPadding = 0
        tv.isVerticallyResizable = true
        tv.isHorizontallyResizable = false
        tv.autoresizingMask = [.width]
        tv.textContainer?.widthTracksTextView = true
        tv.minSize = NSSize(width: 0, height: 0)
        tv.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        tv.isAutomaticQuoteSubstitutionEnabled = false
        tv.isAutomaticDashSubstitutionEnabled = false
        tv.isAutomaticTextReplacementEnabled = false
        tv.allowsUndo = true
        let paragraph = NSMutableParagraphStyle()
        paragraph.lineSpacing = lineSpacing
        tv.defaultParagraphStyle = paragraph
        tv.typingAttributes = [
            .font: NSFont.systemFont(ofSize: resolvedFont),
            .foregroundColor: NSColor(FachuanColor.foreground),
            .paragraphStyle: paragraph,
        ]
        tv.placeholderText = placeholder
        tv.placeholderColor = colorSchemePlaceholder(context)
        scroll.documentView = tv
        context.coordinator.textView = tv
        return scroll
    }

    public func updateNSView(_ scroll: NSScrollView, context: Context) {
        context.coordinator.parent = self
        guard let tv = scroll.documentView as? MenuBarNSTextView else { return }
        let resolvedFont = Self.resolvedFontSize(baseSize: fontSize, textScale: context.environment.fachuanTextScale)
        tv.font = .systemFont(ofSize: resolvedFont)
        let paragraph = NSMutableParagraphStyle()
        paragraph.lineSpacing = lineSpacing
        tv.defaultParagraphStyle = paragraph
        tv.placeholderText = placeholder
        tv.placeholderColor = colorSchemePlaceholder(context)
        tv.textContainerInset = NSSize(width: 0, height: verticalInset)
        if tv.string != text, !tv.hasMarkedText() {
            context.coordinator.isApplyingExternal = true
            tv.string = text
            let length = (text as NSString).length
            tv.setSelectedRange(NSRange(location: length, length: 0))
            tv.typingAttributes = [
                .font: NSFont.systemFont(ofSize: resolvedFont),
                .foregroundColor: NSColor(FachuanColor.foreground),
                .paragraphStyle: paragraph,
            ]
            context.coordinator.isApplyingExternal = false
        }
        tv.needsDisplay = true
        if let tvWidth = tv.textContainer?.containerSize.width, tvWidth > 0,
           abs(tv.frame.width - tvWidth) > 0.5 {
            tv.frame.size.width = tvWidth
        }
    }

    /// AppKit 文本视图不走 SwiftUI `.menuBarFont`：同样按 `fachuanTextScale` 缩放基准字号。
    nonisolated static func resolvedFontSize(baseSize: CGFloat, textScale: CGFloat) -> CGFloat {
        MenuBarFontMetrics.scaledSize(baseSize: baseSize, textScale: textScale)
    }

    private func colorSchemePlaceholder(_ context: Context) -> NSColor {
        // 与 `MenuBarTheme.fgSubtle` 同源（MenuBarPalette 亮/暗 hex），避免占位符用旧 #708394 脱离 AA 门禁。
        let hex = context.environment.colorScheme == .dark
            ? MenuBarPalette.fgSubtleDark
            : MenuBarPalette.fgSubtleLight
        return NSColor(
            srgbRed: CGFloat((hex >> 16) & 0xFF) / 255,
            green: CGFloat((hex >> 8) & 0xFF) / 255,
            blue: CGFloat(hex & 0xFF) / 255,
            alpha: 1
        )
    }

    @MainActor
    public final class Coordinator: NSObject, NSTextViewDelegate {
        var parent: MenuBarPlainTextEditor
        fileprivate weak var textView: MenuBarNSTextView?
        var isApplyingExternal = false

        init(_ parent: MenuBarPlainTextEditor) { self.parent = parent }

        public func textDidChange(_ notification: Notification) {
            guard !isApplyingExternal, let textView else { return }
            if parent.text != textView.string { parent.text = textView.string }
            textView.needsDisplay = true
        }

        public func textDidBeginEditing(_ notification: Notification) {
            parent.onFocusChange?(true)
        }

        public func textDidEndEditing(_ notification: Notification) {
            parent.onFocusChange?(false)
        }
    }
}
#else
public struct MenuBarPlainTextEditor: View {
    @Binding public var text: String
    public let placeholder: String
    public var fontSize: CGFloat = 12.5
    public var lineSpacing: CGFloat = 5.4
    public var verticalInset: CGFloat = 0
    public var bottomInset: CGFloat = 0
    public var onFocusChange: ((Bool) -> Void)? = nil

    @Environment(\.colorScheme) private var colorScheme

    public init(
        text: Binding<String>,
        placeholder: String,
        fontSize: CGFloat = 12.5,
        lineSpacing: CGFloat = 5.4,
        verticalInset: CGFloat = 0,
        bottomInset: CGFloat = 0,
        onFocusChange: ((Bool) -> Void)? = nil
    ) {
        self._text = text
        self.placeholder = placeholder
        self.fontSize = fontSize
        self.lineSpacing = lineSpacing
        self.verticalInset = verticalInset
        self.bottomInset = bottomInset
        self.onFocusChange = onFocusChange
    }

    public var body: some View {
        ZStack(alignment: .topLeading) {
            if text.isEmpty {
                Text(placeholder)
                    .menuBarFont(fontSize)
                    .foregroundStyle(MenuBarTheme().fgSubtle(for: colorScheme))
                    .padding(.top, verticalInset)
                    .allowsHitTesting(false)
            }
            TextEditor(text: $text)
                .menuBarFont(fontSize)
                .scrollContentBackground(.hidden)
                .padding(.top, verticalInset)
        }
    }
}
#endif

// MARK: - File picker / drop loader

public enum MenuBarFilePicker {
    public static let courtMaterialExtensions = ["pdf", "doc", "docx", "png", "jpg", "jpeg", "tif", "tiff"]
    public static let courtMaterialMaxBytes = 50 * 1024 * 1024

    /// 读取本地文件（NSOpenPanel / 拖拽 URL 共用）：返回成功项与被拒原因。
    public static func loadURLs(
        _ urls: [URL],
        allowedExtensions: Set<String>,
        maxBytes: Int
    ) -> (loaded: [OutgoingAttachment], rejected: [String]) {
        var loaded: [OutgoingAttachment] = []
        var rejected: [String] = []
        for url in urls {
            let filename = url.lastPathComponent
            guard !filename.isEmpty else {
                rejected.append("无法读取文件")
                continue
            }
            let ext = url.pathExtension.lowercased()
            guard allowedExtensions.contains(ext) else {
                rejected.append("\(filename)：不支持的格式")
                continue
            }
            let scoped = url.startAccessingSecurityScopedResource()
            defer { if scoped { url.stopAccessingSecurityScopedResource() } }
            if let size = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize), size > maxBytes {
                rejected.append("\(filename)：超过 \(maxBytes / (1024 * 1024))MB 上限")
                continue
            }
            guard let data = try? Data(contentsOf: url), !data.isEmpty, data.count <= maxBytes else {
                rejected.append("\(filename)：无法读取或超过上限")
                continue
            }
            loaded.append(OutgoingAttachment(
                filename: filename,
                mime: AttachmentIntake.mime(forExtension: ext),
                data: data
            ))
        }
        return (loaded, rejected)
    }

    #if os(macOS)
    /// 系统 NSOpenPanel（PDF / Word / 图片）。
    @MainActor
    public static func pickCourtMaterials() -> (loaded: [OutgoingAttachment], rejected: [String]) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = false
        panel.canChooseFiles = true
        panel.allowedContentTypes = courtContentTypes()
        let response = panel.runModal()
        guard response == .OK else { return ([], []) }
        return loadURLs(
            panel.urls,
            allowedExtensions: Set(courtMaterialExtensions),
            maxBytes: courtMaterialMaxBytes
        )
    }

    public static func courtContentTypes() -> [UTType] {
        courtMaterialExtensions.compactMap { UTType(filenameExtension: $0) }
    }

    @MainActor
    public static func pickVideoFile() -> URL? {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        panel.canChooseFiles = true
        panel.allowedContentTypes = [.mpeg4Movie, .quickTimeMovie, .movie]
        return panel.runModal() == .OK ? panel.url : nil
    }
    #else
    @MainActor
    public static func pickCourtMaterials() -> (loaded: [OutgoingAttachment], rejected: [String]) {
        ([], [])
    }

    @MainActor
    public static func pickVideoFile() -> URL? { nil }
    #endif
}

// MARK: - Clipboard / preview

public enum MenuBarClipboard {
    /// 把文件本体写入系统剪贴板（macOS NSPasteboard file-url，微信输入框 ⌘V 直接发出文件）。
    @discardableResult
    public static func writeFile(at url: URL) -> Bool {
        #if os(macOS)
        let pasteboard = NSPasteboard.general
        pasteboard.clearContents()
        return pasteboard.writeObjects([url as NSURL])
        #else
        return false
        #endif
    }

    /// 先落受管临时目录，再写系统剪贴板；退出/退登由 `MenuBarTemporaryFiles.cleanup()` 清理。
    @discardableResult
    public static func copyDownloadedFile(_ file: DownloadedFolderFile) -> Bool {
        guard let url = try? MenuBarTemporaryFiles.store(file) else { return false }
        return writeFile(at: url)
    }

    @discardableResult
    public static func writeText(_ text: String) -> Bool {
        #if os(macOS)
        let pasteboard = NSPasteboard.general
        pasteboard.clearContents()
        return pasteboard.setString(text, forType: .string)
        #else
        UIPasteboard.general.string = text
        return true
        #endif
    }

    /// 复制失败时的统一兜底：写文件名并返回给调用方提示。
    public static func fallbackFilename(_ filename: String) -> String? {
        let trimmed = filename.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, writeText(trimmed) else { return nil }
        return trimmed
    }
}

public struct MenuBarPreviewItem: Identifiable {
    public let id = UUID()
    public let file: DownloadedFolderFile

    public init(file: DownloadedFolderFile) {
        self.file = file
    }
}

/// 菜单栏内的原件预览层：与剧场层同口径，**占满 688×528 面板全幅**（不用 `.sheet`，
/// 否则弹窗比 688×528 的菜单栏窗口还大，会溢出成独立浮窗且出现双标题排）。
/// 顶栏 44pt：文件名 + 「保存副本…」+「关闭」，下接 `NativeFilePreviewView`（已关其内层标题条）。
public struct MenuBarFilePreviewSheet: View {
    public let file: DownloadedFolderFile
    public let onClose: () -> Void

    public init(file: DownloadedFolderFile, onClose: @escaping () -> Void) {
        self.file = file
        self.onClose = onClose
    }

    @Environment(\.colorScheme) private var colorScheme
    @State private var dragHint: String?

    private var theme: MenuBarTheme { MenuBarTheme() }

    public var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                Text(file.filename)
                    .menuBarFont(12.5, weight: .semibold)
                    .foregroundStyle(theme.fg(for: colorScheme))
                    .lineLimit(1)
                    .truncationMode(.middle)
                Spacer(minLength: 12)
                #if os(macOS)
                FilePromiseDragHandle(file: file) { operation in
                    dragHint = operation.isEmpty ? "拖出未完成；目标应用不接受拖拽时，用「保存副本…」。" : nil
                }
                Button("保存副本…") { saveCopy() }
                    .buttonStyle(MenuBarSecondaryButtonStyle(theme: theme, compact: true))
                #endif
                Button("关闭") { onClose() }
                    .buttonStyle(MenuBarQuietButtonStyle(theme: theme, compact: true))
                    .accessibilityLabel("关闭预览")
            }
            .padding(.horizontal, 16)
            .frame(height: 44)
            .background(theme.headFill(for: colorScheme))
            .overlay(alignment: .bottom) {
                Rectangle().fill(theme.hairline(for: colorScheme)).frame(height: 1)
            }

            if let dragHint {
                Text(dragHint)
                    .menuBarFont(11)
                    .foregroundStyle(theme.amberFg(for: colorScheme))
                    .padding(.horizontal, 16)
                    .padding(.top, 8)
            }

            NativeFilePreviewView(file: file, showsFileActionBar: false)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                .padding(.horizontal, 14)
                .padding(.top, 10)
                .padding(.bottom, 12)
        }
        .frame(width: 688, height: 528)
        .background(FachuanColor.background)
    }

    #if os(macOS)
    private func saveCopy() {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = file.filename
        panel.canCreateDirectories = true
        if panel.runModal() == .OK, let url = panel.url {
            try? file.data.write(to: url, options: [.atomic])
        }
    }
    #endif
}

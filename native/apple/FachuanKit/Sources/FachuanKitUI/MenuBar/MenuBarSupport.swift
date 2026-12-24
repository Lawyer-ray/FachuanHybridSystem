import Foundation
import Observation
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit
#if os(macOS)
import AppKit
#else
import UIKit
#endif

// 菜单栏三页签共用的轻量控件、文件选择/拖拽、系统剪贴板与预览宿主。
// 只依赖 FachuanKit 值类型 + `MenuBarTheme`，不依赖 AppModel。

// MARK: - Buttons

public struct MenuBarPrimaryButtonStyle: ButtonStyle {
    public let theme: MenuBarTheme
    public var compact: Bool

    public init(theme: MenuBarTheme, compact: Bool = false) {
        self.theme = theme
        self.compact = compact
    }

    public func makeBody(configuration: Configuration) -> some View {
        MenuBarButtonBody(configuration: configuration, theme: theme, style: .primary, compact: compact)
    }
}

public struct MenuBarSecondaryButtonStyle: ButtonStyle {
    public let theme: MenuBarTheme
    public var compact: Bool

    public init(theme: MenuBarTheme, compact: Bool = false) {
        self.theme = theme
        self.compact = compact
    }

    public func makeBody(configuration: Configuration) -> some View {
        MenuBarButtonBody(configuration: configuration, theme: theme, style: .secondary, compact: compact)
    }
}

public struct MenuBarQuietButtonStyle: ButtonStyle {
    public let theme: MenuBarTheme
    public var compact: Bool

    public init(theme: MenuBarTheme, compact: Bool = false) {
        self.theme = theme
        self.compact = compact
    }

    public func makeBody(configuration: Configuration) -> some View {
        MenuBarButtonBody(configuration: configuration, theme: theme, style: .quiet, compact: compact)
    }
}

/// 原型 `.btn` / `.btn-primary` / `.btn-sm` / `.btn-text` 四种按钮口径（数值取自 prototype-v10.html CSS）。
private struct MenuBarButtonBody: View {
    let configuration: ButtonStyleConfiguration
    let theme: MenuBarTheme
    enum Kind { case primary, secondary, quiet }
    let style: Kind
    let compact: Bool

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var colorSchemeContrast
    @Environment(\.isEnabled) private var isEnabled

    var body: some View {
        configuration.label
            .font(.system(size: compact ? 11.5 : 12, weight: style == .primary ? .semibold : .medium))
            .lineLimit(1)
            .foregroundStyle(foreground)
            .padding(.horizontal, style == .quiet ? (compact ? 7 : 9) : (compact ? 9 : 12))
            .frame(height: compact ? 26 : 32)
            .background { background }
            .overlay { overlay }
            .contentShape(shape)
            .opacity(isEnabled ? (configuration.isPressed ? 0.82 : 1) : 0.5)
    }

    private var shape: RoundedRectangle {
        RoundedRectangle(cornerRadius: style == .quiet ? 6 : (compact ? 7 : 10), style: .continuous)
    }

    private var foreground: Color {
        switch style {
        case .primary: return theme.accentForeground(for: colorScheme)
        case .secondary: return theme.fg(for: colorScheme)
        case .quiet: return theme.fgMuted(for: colorScheme)
        }
    }

    @ViewBuilder private var background: some View {
        switch style {
        case .primary:
            if reduceTransparency {
                shape.fill(theme.accent(for: colorScheme))
            } else {
                shape.fill(theme.accentGradient(for: colorScheme))
                    .shadow(color: theme.accentRing(for: colorScheme), radius: 7, x: 0, y: 4)
            }
        case .secondary:
            if reduceTransparency {
                shape.fill(FachuanColor.card)
            } else if configuration.isPressed {
                shape.fill(theme.surfaceActive(for: colorScheme))
            } else {
                shape.fill(theme.cardFillStrong(for: colorScheme))
            }
        case .quiet:
            if configuration.isPressed {
                shape.fill(theme.surfaceFill(for: colorScheme))
            } else {
                shape.fill(Color.clear)
            }
        }
    }

    @ViewBuilder private var overlay: some View {
        let strong = colorSchemeContrast == .increased
        switch style {
        case .primary:
            if strong {
                shape.strokeBorder(FachuanColor.borderStrong, lineWidth: 1.5)
            } else {
                shape.strokeBorder(Color(hex: 0xE4C88C).opacity(0.45), lineWidth: 1)
            }
        case .secondary:
            shape.strokeBorder(
                strong ? FachuanColor.borderStrong : theme.borderColor(for: colorScheme),
                lineWidth: strong ? 1.5 : 1
            )
        case .quiet:
            EmptyView()
        }
    }
}

// MARK: - Pills / labels

/// 原型 `.src-tag`：10px/650、padding 1px 6px、圆角 5px（一张网/邮箱/收款/发票/红票）。
public struct MenuBarTag: View {
    public let text: String
    public let foreground: Color
    public let background: Color
    public let border: Color

    public init(text: String, foreground: Color, background: Color, border: Color? = nil) {
        self.text = text
        self.foreground = foreground
        self.background = background
        self.border = border ?? .clear
    }

    public var body: some View {
        Text(text)
            .font(.system(size: 10, weight: .bold))
            .lineLimit(1)
            .foregroundStyle(foreground)
            .padding(.horizontal, 6)
            .padding(.vertical, 1)
            .background(background, in: RoundedRectangle(cornerRadius: 5, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 5, style: .continuous).strokeBorder(border, lineWidth: 0.75))
    }
}

/// 原型 `.status-text`：11px/650 纯文字状态（待配案 amber / 已归档 jade），不带底托。
public struct MenuBarStatusText: View {
    public let text: String
    public let color: Color

    public init(text: String, color: Color) {
        self.text = text
        self.color = color
    }

    public var body: some View {
        Text(text)
            .font(.system(size: 11, weight: .semibold))
            .lineLimit(1)
            .foregroundStyle(color)
            .fixedSize()
    }
}

public struct MenuBarErrorBanner: View {
    public let message: String?
    public let onDismiss: (() -> Void)?

    public init(message: String?, onDismiss: (() -> Void)? = nil) {
        self.message = message
        self.onDismiss = onDismiss
    }

    public var body: some View {
        if let message, !message.isEmpty {
            HStack(alignment: .top, spacing: 6) {
                Image(systemName: "exclamationmark.triangle.fill")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(FachuanColor.statusRedFg)
                    .accessibilityHidden(true)
                Text(message)
                    .font(.system(size: 11))
                    .foregroundStyle(FachuanColor.statusRedFg)
                    .lineLimit(3)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
                if let onDismiss {
                    Button(action: onDismiss) {
                        Image(systemName: "xmark")
                            .font(.system(size: 9, weight: .bold))
                            .foregroundStyle(FachuanColor.statusRedFg)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("关闭提示")
                }
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 6)
            .background(FachuanColor.statusRedBg, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                    .strokeBorder(FachuanColor.statusRed.opacity(0.35), lineWidth: 0.75)
            )
            .accessibilityElement(children: .combine)
        }
    }
}

public struct MenuBarEmptyState: View {
    public let symbol: String
    public let title: String
    public let detail: String?

    public init(symbol: String, title: String, detail: String? = nil) {
        self.symbol = symbol
        self.title = title
        self.detail = detail
    }

    public var body: some View {
        VStack(spacing: 6) {
            Image(systemName: symbol)
                .font(.system(size: 22, weight: .light))
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityHidden(true)
            Text(title)
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(FachuanColor.mutedForeground)
            if let detail, !detail.isEmpty {
                Text(detail)
                    .font(.system(size: 11))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .multilineTextAlignment(.center)
            }
        }
        .padding(20)
        .frame(maxWidth: .infinity)
    }
}

/// 搜索输入框（统一外观）。
/// 原型 `.search-wrap`：29pt 高、圆角 8、pane-card-strong 底 + border 描边。
public struct MenuBarSearchField: View {
    public let placeholder: String
    @Binding public var text: String

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    public init(_ placeholder: String, text: Binding<String>) {
        self.placeholder = placeholder
        self._text = text
    }

    private var subtle: Color {
        colorScheme == .dark ? Color(hex: 0x728894) : Color(hex: 0x708394)
    }

    public var body: some View {
        HStack(spacing: 6) {
            Image(systemName: "magnifyingglass")
                .font(.system(size: 11))
                .foregroundStyle(subtle)
                .accessibilityHidden(true)
            TextField("", text: $text, prompt: Text(placeholder).foregroundStyle(subtle))
                .textFieldStyle(.plain)
                .font(.system(size: 12))
                .foregroundStyle(colorScheme == .dark ? Color(hex: 0xEEF4F2) : Color(hex: 0x182330))
            if !text.isEmpty {
                Button {
                    text = ""
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(.system(size: 11))
                        .foregroundStyle(subtle)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("清除搜索")
            }
        }
        .padding(.horizontal, 9)
        .frame(height: 29)
        .background {
            let shape = RoundedRectangle(cornerRadius: 8, style: .continuous)
            if reduceTransparency {
                shape.fill(FachuanColor.card)
            } else {
                shape.fill(colorScheme == .dark ? Color(hex: 0x131E29).opacity(0.86) : Color.white.opacity(0.88))
            }
        }
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .strokeBorder(
                    colorScheme == .dark ? Color(hex: 0x82A8BA).opacity(0.24) : Color(hex: 0x7C94AE).opacity(0.28),
                    lineWidth: 1
                )
        )
    }
}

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

        let tv = MenuBarNSTextView(frame: NSRect(x: 0, y: 0, width: 320, height: 200))
        tv.delegate = context.coordinator
        tv.isRichText = false
        tv.isEditable = true
        tv.isSelectable = true
        tv.drawsBackground = false
        tv.font = .systemFont(ofSize: fontSize)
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
            .font: NSFont.systemFont(ofSize: fontSize),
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
        tv.font = .systemFont(ofSize: fontSize)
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
                .font: NSFont.systemFont(ofSize: fontSize),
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

    private func colorSchemePlaceholder(_ context: Context) -> NSColor {
        let dark = context.environment.colorScheme == .dark
        return dark
            ? NSColor(srgbRed: 0x72 / 255, green: 0x88 / 255, blue: 0x94 / 255, alpha: 1)
            : NSColor(srgbRed: 0x70 / 255, green: 0x83 / 255, blue: 0x94 / 255, alpha: 1)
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
                    .font(.system(size: fontSize))
                    .foregroundStyle(Color(hex: 0x708394))
                    .padding(.top, verticalInset)
                    .allowsHitTesting(false)
            }
            TextEditor(text: $text)
                .font(.system(size: fontSize))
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

    public static func pickVideoFile() -> URL? {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        panel.canChooseFiles = true
        panel.allowedContentTypes = [.mpeg4Movie, .quickTimeMovie, .movie]
        return panel.runModal() == .OK ? panel.url : nil
    }
    #else
    public static func pickCourtMaterials() -> (loaded: [OutgoingAttachment], rejected: [String]) {
        ([], [])
    }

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
                    .font(.system(size: 12.5, weight: .semibold))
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
                    .font(.system(size: 11))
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

/// 悬浮 toast 消息（窗口底部覆盖层，不参与布局）。
public struct MenuBarToastMessage: Equatable, Identifiable, Sendable {
    public enum Style: Equatable, Sendable {
        case success
        case error
        case info
    }

    public let id = UUID()
    public let text: String
    public let style: Style

    public init(text: String, style: Style = .success) {
        self.text = text
        self.style = style
    }

    public static func == (lhs: MenuBarToastMessage, rhs: MenuBarToastMessage) -> Bool {
        lhs.text == rhs.text && lhs.style == rhs.style
    }
}

public struct MenuBarToastView: View {
    public let toast: MenuBarToastMessage?
    public let theme: MenuBarTheme

    @Environment(\.colorScheme) private var colorScheme

    public init(toast: MenuBarToastMessage?, theme: MenuBarTheme) {
        self.toast = toast
        self.theme = theme
    }

    public var body: some View {
        if let toast {
            Text(toast.text)
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(Color(hex: 0xF4F7F5))
                .lineLimit(1)
                .padding(.horizontal, 15)
                .padding(.vertical, 8)
                .background(Color(hex: 0x101A24).opacity(0.94), in: Capsule())
                .overlay(Capsule().strokeBorder(theme.goldBorder(for: colorScheme), lineWidth: 1))
                .shadow(color: Color.black.opacity(0.28), radius: 15, x: 0, y: 10)
                .transition(.opacity)
                .accessibilityElement(children: .combine)
        }
    }
}

/// 通用「复制下载文件到剪贴板」状态文案：成功 / 不支持降级文件名 / 失败。
@MainActor
public enum MenuBarCopyOutcome {
    case copied
    case fallback(filename: String)
    case failed
}


// MARK: - 输入焦点追踪（休憩闲时判定用）

/// 菜单栏内所有文本输入框/文本编辑区共用同一焦点标志：任一处持有焦点时禁止自动进入休憩态。
@MainActor
@Observable
public final class MenuBarFocusTracker {
    public var textInputFocused: Bool = false

    public init() {}

    public func setTextInputFocused(_ focused: Bool) {
        textInputFocused = focused
    }
}

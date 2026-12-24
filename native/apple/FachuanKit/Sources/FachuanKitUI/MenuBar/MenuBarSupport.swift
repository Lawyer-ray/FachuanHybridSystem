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
            .font(.system(size: compact ? 11 : 12, weight: .semibold))
            .lineLimit(1)
            .foregroundStyle(foreground)
            .padding(.horizontal, compact ? 9 : 12)
            .frame(height: compact ? 26 : 32)
            .background { background }
            .overlay(shape.strokeBorder(border, lineWidth: colorSchemeContrast == .increased ? 1.5 : 1))
            .contentShape(shape)
            .opacity(isEnabled ? (configuration.isPressed ? 0.82 : 1) : 0.45)
    }

    private var shape: RoundedRectangle {
        RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
    }

    private var foreground: Color {
        switch style {
        case .primary: return .white
        case .secondary, .quiet: return FachuanColor.foreground
        }
    }

    @ViewBuilder private var background: some View {
        switch style {
        case .primary:
            if reduceTransparency {
                shape.fill(theme.accent(for: colorScheme))
            } else {
                shape.fill(theme.accentGradient(for: colorScheme))
            }
        case .secondary:
            if reduceTransparency {
                shape.fill(FachuanColor.secondary)
            } else {
                shape.fill(FachuanColor.secondary.opacity(0.82))
            }
        case .quiet:
            if configuration.isPressed {
                shape.fill(theme.surfaceFill(for: colorScheme))
            } else {
                shape.fill(Color.clear)
            }
        }
    }

    private var border: Color {
        switch style {
        case .primary: return colorSchemeContrast == .increased ? FachuanColor.borderStrong : Color.clear
        case .secondary: return colorSchemeContrast == .increased ? FachuanColor.borderStrong : theme.goldBorder(for: colorScheme)
        case .quiet: return .clear
        }
    }
}

// MARK: - Pills / labels

public struct MenuBarTag: View {
    public let text: String
    public let foreground: Color
    public let background: Color
    public let border: Color

    public init(text: String, foreground: Color, background: Color, border: Color? = nil) {
        self.text = text
        self.foreground = foreground
        self.background = background
        self.border = border ?? foreground.opacity(0.35)
    }

    public var body: some View {
        Text(text)
            .font(.system(size: 10, weight: .semibold))
            .lineLimit(1)
            .foregroundStyle(foreground)
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(background, in: Capsule())
            .overlay(Capsule().strokeBorder(border, lineWidth: 0.75))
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
public struct MenuBarSearchField: View {
    public let placeholder: String
    @Binding public var text: String

    public init(_ placeholder: String, text: Binding<String>) {
        self.placeholder = placeholder
        self._text = text
    }

    public var body: some View {
        HStack(spacing: 5) {
            Image(systemName: "magnifyingglass")
                .font(.system(size: 11))
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityHidden(true)
            TextField(placeholder, text: $text)
                .textFieldStyle(.plain)
                .font(.system(size: 12))
                .foregroundStyle(FachuanColor.foreground)
            if !text.isEmpty {
                Button {
                    text = ""
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(.system(size: 11))
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("清除搜索")
            }
        }
        .padding(.horizontal, 9)
        .frame(height: 28)
        .background(FachuanColor.card.opacity(0.80), in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                .strokeBorder(FachuanColor.border.opacity(0.9), lineWidth: 0.75)
        )
    }
}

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

/// 在菜单栏弹窗里展示原生原件预览（PDFKit / QuickLook），带关闭按钮。
public struct MenuBarFilePreviewSheet: View {
    public let file: DownloadedFolderFile

    public init(file: DownloadedFolderFile) {
        self.file = file
    }

    @Environment(\.dismiss) private var dismiss

    public var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Image(systemName: "doc.text")
                    .font(.system(size: 12))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
                Text(file.filename)
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Spacer(minLength: 0)
                Button("关闭") { dismiss() }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
            }
            NativeFilePreviewView(file: file)
                .frame(minWidth: 600, minHeight: 440)
        }
        .padding(12)
        .frame(width: 680, height: 540)
        .background(FachuanColor.background)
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

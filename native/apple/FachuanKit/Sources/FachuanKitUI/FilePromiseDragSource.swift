//
//  FilePromiseDragSource.swift
//  FachuanKitUI
//
//  macOS 沙盒安全的原件拖出（#15 / A2）：用 NSFilePromiseProvider 把内存里的原件数据
//  写到系统交给的 URL，不需要新增 entitlement，也不暴露容器临时目录路径。
//  设计依据见 docs/analysis/macos-ux-2026-12-22/findings/W40-05.md。
//

#if os(macOS)
import AppKit
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit

/// 拖出时冻结的不可变快照：拖拽会话开始后不再读取视图状态，避免切换/刷新后拖错文件。
struct FilePromiseSnapshot: Sendable, Equatable {
    let data: Data
    let filename: String
    let contentTypeIdentifier: String

    init(data: Data, filename: String, mimeType: String) {
        self.data = data
        self.filename = Self.sanitizedFilename(filename)
        self.contentTypeIdentifier = Self.contentType(mimeType: mimeType, filename: filename).identifier
    }

    /// `fileNameForType` 只接受基名：去路径、替换 `/` 与 `:`、去控制字符/首尾空白/前导点，空名回退 `file`。
    static func sanitizedFilename(_ raw: String) -> String {
        var name = (raw as NSString).lastPathComponent
        name = name
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: ":", with: "_")
            .replacingOccurrences(of: "\0", with: "")
        name = name.trimmingCharacters(in: .whitespacesAndNewlines)
        while name.hasPrefix(".") { name.removeFirst() }
        if name.isEmpty { name = "file" }
        return name
    }

    /// 优先按扩展名推导 UTI（后端 mime 常为 application/octet-stream），再按 mime，最后兜底 `public.data`。
    static func contentType(mimeType: String, filename: String) -> UTType {
        let ext = (filename as NSString).pathExtension
        if !ext.isEmpty, let byExtension = UTType(filenameExtension: ext) {
            return byExtension
        }
        if !mimeType.isEmpty, let byMime = UTType(mimeType: mimeType) {
            return byMime
        }
        return .data
    }
}

enum FilePromiseDragError: Error, Sendable {
    case missingSnapshot
}

/// 长期存活的单例 delegate：`NSFilePromiseProvider.delegate` 是 weak，不能随单次拖拽的临时对象释放。
/// 方法一律 `nonisolated`：macOS 15 的 file coordination 会从后台队列回调（MacPacker #493 的坑）。
final class FilePromiseDragDelegate: NSObject, NSFilePromiseProviderDelegate, @unchecked Sendable {
    static let shared = FilePromiseDragDelegate()

    private let queue: OperationQueue = {
        let queue = OperationQueue()
        queue.name = "top.xlaw.fachuan.file-promise"
        queue.qualityOfService = .userInitiated
        queue.maxConcurrentOperationCount = 1
        return queue
    }()

    override init() {
        super.init()
    }

    nonisolated func filePromiseProvider(
        _ filePromiseProvider: NSFilePromiseProvider,
        fileNameForType fileType: String
    ) -> String {
        (filePromiseProvider.userInfo as? FilePromiseSnapshot)?.filename ?? "file"
    }

    nonisolated func operationQueue(for filePromiseProvider: NSFilePromiseProvider) -> OperationQueue {
        queue
    }

    nonisolated func filePromiseProvider(
        _ filePromiseProvider: NSFilePromiseProvider,
        writePromiseTo url: URL,
        completionHandler: @escaping (Error?) -> Void
    ) {
        guard let snapshot = filePromiseProvider.userInfo as? FilePromiseSnapshot else {
            FachuanLog.record(.file_promise_missing_snapshot, level: .warning)
            completionHandler(FilePromiseDragError.missingSnapshot)
            return
        }
        // 目标 URL 由系统授权；防御性访问，返回 false 也继续写（Hotline 写法）。
        let accessing = url.startAccessingSecurityScopedResource()
        defer { if accessing { url.stopAccessingSecurityScopedResource() } }
        do {
            // 目标 URL 的 security scope 通常只授最终文件本身，不授所在目录的写权限；
            // `.atomic` 要在同目录建临时文件再 rename，微信/邮件等只授单文件的落点会失败（AUDIT P1-9）。
            // 直写只要求目标文件可写，因此这里不加 `.atomic`。
            try snapshot.data.write(to: url)
            completionHandler(nil)
        } catch {
            let nsError = error as NSError
            FachuanLog.record(.file_promise_write_failed, level: .warning, metadata: [
                "error_code": String(nsError.code),
            ])
            completionHandler(error)
        }
    }
}

/// 原生「拖出」按钮：按住拖到访达 / 邮件 / 微信，携带一个 NSFilePromiseProvider（只写副本，不移动原件）。
struct FilePromiseDragHandle: NSViewRepresentable {
    let file: DownloadedFolderFile
    var onDragFinished: (@MainActor (NSDragOperation) -> Void)?

    func makeNSView(context: Context) -> FilePromiseDragButton {
        let button = FilePromiseDragButton(frame: .zero)
        configure(button)
        return button
    }

    func updateNSView(_ nsView: FilePromiseDragButton, context: Context) {
        configure(nsView)
    }

    func sizeThatFits(_ proposal: ProposedViewSize, nsView: FilePromiseDragButton, context: Context) -> CGSize? {
        nsView.intrinsicContentSize
    }

    private func configure(_ button: FilePromiseDragButton) {
        button.file = file
        button.onDragFinished = onDragFinished
    }
}

@MainActor
final class FilePromiseDragButton: NSButton, NSDraggingSource {
    var file: DownloadedFolderFile?
    var onDragFinished: (@MainActor (NSDragOperation) -> Void)?
    private var pendingMouseDown: NSEvent?

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        configureAppearance()
    }

    required init?(coder: NSCoder) {
        super.init(coder: coder)
        configureAppearance()
    }

    private func configureAppearance() {
        title = "拖出"
        image = NSImage(systemSymbolName: "square.and.arrow.up", accessibilityDescription: "拖出文件")
        imagePosition = .imageLeading
        bezelStyle = .rounded
        controlSize = .small
        font = .systemFont(ofSize: NSFont.smallSystemFontSize)
        toolTip = "按住拖到访达、邮件或微信，另存一份副本（不会移动原件）"
        setContentHuggingPriority(.defaultHigh, for: .horizontal)
        setContentCompressionResistancePriority(.required, for: .horizontal)
    }

    override func mouseDown(with event: NSEvent) {
        pendingMouseDown = event
    }

    override func mouseDragged(with event: NSEvent) {
        guard let file, let mouseDown = pendingMouseDown else { return }
        pendingMouseDown = nil
        let snapshot = FilePromiseSnapshot(data: file.data, filename: file.filename, mimeType: file.mimeType)
        let provider = NSFilePromiseProvider(fileType: snapshot.contentTypeIdentifier, delegate: FilePromiseDragDelegate.shared)
        provider.userInfo = snapshot
        let item = NSDraggingItem(pasteboardWriter: provider)
        item.setDraggingFrame(bounds, contents: dragImage(for: snapshot))
        let session = beginDraggingSession(with: [item], event: mouseDown, source: self)
        session.animatesToStartingPositionsOnCancelOrFail = true
    }

    override func mouseUp(with event: NSEvent) {
        pendingMouseDown = nil
    }

    func draggingSession(_ session: NSDraggingSession, sourceOperationMaskFor context: NSDraggingContext) -> NSDragOperation {
        .copy
    }

    func draggingSession(_ session: NSDraggingSession, endedAt screenPoint: NSPoint, operation: NSDragOperation) {
        onDragFinished?(operation)
    }

    private func dragImage(for snapshot: FilePromiseSnapshot) -> NSImage {
        let text = snapshot.filename as NSString
        let attributes: [NSAttributedString.Key: Any] = [
            .font: NSFont.systemFont(ofSize: NSFont.smallSystemFontSize),
            .foregroundColor: NSColor.labelColor,
        ]
        let textSize = text.size(withAttributes: attributes)
        let size = NSSize(width: min(ceil(textSize.width) + 16, 220), height: ceil(textSize.height) + 8)
        return NSImage(size: size, flipped: false) { rect in
            NSColor.windowBackgroundColor.withAlphaComponent(0.92).setFill()
            NSBezierPath(roundedRect: rect.insetBy(dx: 0.5, dy: 0.5), xRadius: 4, yRadius: 4).fill()
            text.draw(in: rect.insetBy(dx: 8, dy: 4), withAttributes: attributes)
            return true
        }
    }
}
#endif

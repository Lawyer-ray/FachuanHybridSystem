// BotChatView 会话导出、整段复制与附件导入/拖拽/粘贴校验。
import Foundation
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit

extension BotChatView {
    var pendingSensitiveCopyBinding: Binding<Bool> {
        Binding(
            get: { pendingSensitiveCopy != nil },
            set: { presented in if !presented { pendingSensitiveCopy = nil } }
        )
    }

    /// 「复制整段答复」：与导出同源（`SessionExporter` 的可见性/脱敏/范围说明），不另写格式。
    /// 含思考或工具调用记录时先弹确认，避免无意把内部推理粘贴到外部文档。
    func copySession(markdown: Bool, includeThinking: Bool = false, includeTools: Bool = false) {
        let options = SessionExportOptions(includeThinking: includeThinking, includeTools: includeTools)
        let payload = SessionExporter.clipboardPayload(messages, markdown: markdown, options: options)
        guard payload.preflight.loadedCount > 0 else {
            exportNotice = "当前没有可复制的答复。"
            return
        }
        if payload.requiresSensitiveConfirmation {
            pendingSensitiveCopy = payload
            return
        }
        finishCopy(payload)
    }

    func finishCopy(_ payload: SessionExporter.SessionClipboardPayload) {
        fachuanCopy(payload.text)
        let scope = payload.preflight.completeness == .complete ? "完整" : "部分记录（partial）"
        let sensitive = payload.preflight.includesSensitiveData ? "，含思考与工具" : ""
        exportNotice = "已复制整段答复：\(payload.preflight.loadedCount) 条消息，\(scope)\(sensitive)；已附范围与脱敏说明"
    }

    func exportSession(
        format: SessionExportFormat,
        includeThinking: Bool = false,
        includeTools: Bool = false,
        jsonMode: SessionJSONExportMode = .full
    ) {
        let options = SessionExportOptions(includeThinking: includeThinking, includeTools: includeTools)
        let preflight = SessionExporter.preflight(messages, options: options)
        exportNotice = [preflight.rangeNotice, preflight.sensitivityNotice].compactMap { $0 }.joined(separator: " ")
        let text: String
        switch format {
        case .markdown: text = SessionExporter.toMarkdown(messages, options: options)
        case .plainText: text = SessionExporter.toPlainText(messages, options: options)
        case .json: text = SessionExporter.toJSON(messages, mode: jsonMode, options: options)
        }
        #if os(macOS)
        let panel = NSSavePanel()
        panel.nameFieldStringValue = SessionExporter.filename(messages, format: format)
        panel.isExtensionHidden = false
        panel.canCreateDirectories = true
        if panel.runModal() == .OK, let url = panel.url {
            do {
                try text.write(to: url, atomically: true, encoding: .utf8)
                exportNotice = "已导出\(preflight.completeness == .complete ? "完整" : "部分")记录：\(url.lastPathComponent)"
            } catch {
                exportNotice = "导出失败：\(error.localizedDescription)"
            }
        }
        #else
        // iOS：写到临时目录并调起系统分享；分享结束后删除本应用生成的临时文件。
        let url = SessionExportTemporaryFiles.temporaryURL(filename: SessionExporter.filename(messages, format: format))
        if (try? text.write(to: url, atomically: true, encoding: .utf8)) != nil {
            let activity = UIActivityViewController(activityItems: [url], applicationActivities: nil)
            activity.completionWithItemsHandler = { (_: UIActivity.ActivityType?, _: Bool, _: [Any]?, _: Error?) in
                _ = SessionExportTemporaryFiles.removeTemporaryFile(at: url)
            }
            if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first,
               let root = scene.windows.first?.rootViewController {
                root.present(activity, animated: true)
            }
        }
        #endif
    }

    /// 旧面板的关闭事件不能关闭下一份草稿的面板，迟到的错误也不能在新上下文显示。
    var presentingImporter: Binding<Bool> {
        guard let owner = input.owner else { return .constant(false) }
        return Binding(get: { importerOwner == owner }, set: { presented in
            if !presented, importerOwner == owner { importerOwner = nil }
        })
    }

    func handleImport(_ result: Result<[URL], Error>) {
        guard input.isCurrent() else { return }
        switch result {
        case .success(let urls): addAttachments(from: urls)
        case .failure: attachmentNotice = "无法读取所选文件，请重新选择。"
        }
    }

    #if os(macOS)
    func handleDrop(_ providers: [NSItemProvider]) -> Bool {
        let files = providers.filter { $0.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) }
        guard input.scopeConfirmed, !files.isEmpty else { return false }
        // 捕获当前输入的回调；顺序读取，不让多个 provider 并发修改同一个数组。
        Task { @MainActor in
            var urls: [URL] = []
            for provider in files {
                let url: URL? = await withCheckedContinuation { continuation in
                    Self.loadDroppedFileURL(from: provider) { resolved in
                        continuation.resume(returning: resolved)
                    }
                }
                guard input.isCurrent(), !Task.isCancelled else { return }
                if let url, url.isFileURL { urls.append(url) }
            }
            addAttachments(from: urls, unreadable: files.count - urls.count)
        }
        return true
    }

    /// Swift 6：`NSItemProvider.loadObject` 在 XPC 后台队列回调，同步 `nonisolated static` 包装避免继承 `@MainActor` 崩溃。
    nonisolated private static func loadDroppedFileURL(
        from provider: NSItemProvider,
        completion: @escaping @Sendable (URL?) -> Void
    ) {
        provider.loadObject(ofClass: NSURL.self) { item, _ in
            completion(item as? URL)
        }
    }
    #endif

    func addAttachments(from urls: [URL], unreadable: Int = 0) {
        var loaded: [OutgoingAttachment] = []
        var rejected: [String] = unreadable > 0 ? ["有 \(unreadable) 个文件无法读取，请重新选择。"] : []
        for url in urls {
            guard url.isFileURL else { rejected.append("仅支持本地文件"); continue }
            let scoped = url.startAccessingSecurityScopedResource()
            defer { if scoped { url.stopAccessingSecurityScopedResource() } }
            let filename = url.lastPathComponent
            let ext = url.pathExtension.lowercased()
            guard Self.allowedExtensions.contains(ext) else {
                rejected.append("\(filename)：不支持的格式")
                continue
            }
            if let size = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize),
               size > Self.maxAttachmentBytes {
                rejected.append("\(filename)：超过 \(Self.maxAttachmentLimitText)")
                continue
            }
            guard let data = try? Data(contentsOf: url), data.count <= Self.maxAttachmentBytes else {
                rejected.append("\(filename)：无法读取或超过 \(Self.maxAttachmentLimitText)")
                continue
            }
            loaded.append(OutgoingAttachment(filename: filename, mime: Self.mime(forExtension: ext), data: data))
        }
        appendAttachments(loaded, rejected: rejected)
    }

    /// 剪贴板图片：同样过格式/体量预检，再追加到待发附件
    func addPastedAttachment(_ attachment: OutgoingAttachment) {
        guard input.isCurrent() else { return }
        let ext = (attachment.filename as NSString).pathExtension.lowercased()
        guard Self.allowedExtensions.contains(ext) else {
            attachmentNotice = "\(attachment.filename)：不支持的格式"
            return
        }
        guard attachment.data.count <= Self.maxAttachmentBytes else {
            attachmentNotice = "\(attachment.filename)：超过 \(Self.maxAttachmentLimitText)"
            return
        }
        appendAttachments([attachment], rejected: [])
    }

    /// 被拒的附件必须说出原因：静默 `continue` 会让律师以为自己选上了。
    private func appendAttachments(_ loaded: [OutgoingAttachment], rejected: [String]) {
        if !loaded.isEmpty { input.addAttachments(loaded) }
        attachmentNotice = rejected.isEmpty ? nil : rejected.joined(separator: "；")
    }

    private static let allowedExtensions = DraftAttachment.allowedExtensions
    private static let maxAttachmentBytes = DraftAttachment.maxBytes
    private static let maxAttachmentLimitText = "20MB"
    private static func mime(forExtension ext: String) -> String {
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

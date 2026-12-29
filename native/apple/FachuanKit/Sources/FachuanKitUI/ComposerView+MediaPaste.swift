// ComposerView 媒体导入（iOS 相册加载）与 macOS 粘贴图片/文件兜底处理。
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit
#if os(iOS)
import PhotosUI
#endif

extension ComposerView {
    #if os(iOS)
    func loadPickedPhotos(_ items: [PhotosPickerItem]) {
        guard let onPasteAttachment else { return }
        Task { @MainActor in
            for (idx, item) in items.enumerated() {
                guard let rawData = try? await item.loadTransferable(type: Data.self),
                      !rawData.isEmpty else { continue }
                // 相册原图可能是 HEIC / 超尺寸大图：后台转码成长边 ≤1600px 的 JPEG（含 EXIF 方向纠正）。
                let jpegData = await Task.detached(priority: .userInitiated) {
                    AttachmentImagePipeline.transcodeJPEG(data: rawData)
                }.value
                guard let jpegData, !jpegData.isEmpty,
                      jpegData.count <= DraftAttachment.maxBytes else { continue }
                let filename = "photo-\(Int(Date().timeIntervalSince1970))-\(idx + 1).jpg"
                onPasteAttachment(OutgoingAttachment(filename: filename, mime: "image/jpeg", data: jpegData))
            }
        }
    }
    #endif

    #if os(macOS)
    /// 剪贴板里的图片或 Finder 文件直接成附件（兜底入口）。
    func handlePaste(_ providers: [NSItemProvider]) {
        guard let onPasteAttachment else { return }
        for provider in providers {
            if provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
                Self.loadPastedFileAttachment(from: provider) { payload in
                    guard let payload else { return }
                    Task { @MainActor in onPasteAttachment(payload) }
                }
                continue
            }
            let kind: (identifier: String, ext: String, mime: String)
            if provider.hasItemConformingToTypeIdentifier(UTType.png.identifier) {
                kind = (UTType.png.identifier, "png", "image/png")
            } else if provider.hasItemConformingToTypeIdentifier(UTType.jpeg.identifier) {
                kind = (UTType.jpeg.identifier, "jpg", "image/jpeg")
            } else if provider.hasItemConformingToTypeIdentifier(UTType.tiff.identifier) {
                kind = (UTType.tiff.identifier, "tiff", "image/tiff")
            } else {
                continue
            }
            let filename = "paste-\(Int(Date().timeIntervalSince1970)).\(kind.ext)"
            Self.loadPastedImageAttachment(
                from: provider,
                typeIdentifier: kind.identifier,
                filename: filename,
                mime: kind.mime
            ) { payload in
                guard let payload else { return }
                Task { @MainActor in onPasteAttachment(payload) }
            }
        }
    }

    /// Swift 6：`NSItemProvider` 回调在后台 XPC 队列执行，同步 `nonisolated static` 包装避免继承 `@MainActor` 崩溃且不跨越 async sending 边界。
    nonisolated private static func loadPastedFileAttachment(
        from provider: NSItemProvider,
        completion: @escaping @Sendable (OutgoingAttachment?) -> Void
    ) {
        provider.loadObject(ofClass: NSURL.self) { item, _ in
            guard let url = item as? URL, url.isFileURL else {
                completion(nil)
                return
            }
            let ext = url.pathExtension.lowercased()
            guard DraftAttachment.allowedExtensions.contains(ext) else {
                completion(nil)
                return
            }
            let scoped = url.startAccessingSecurityScopedResource()
            defer { if scoped { url.stopAccessingSecurityScopedResource() } }
            guard let data = try? Data(contentsOf: url), !data.isEmpty,
                  data.count <= DraftAttachment.maxBytes else {
                completion(nil)
                return
            }
            completion(OutgoingAttachment(
                filename: url.lastPathComponent,
                mime: Self.mime(for: ext),
                data: data
            ))
        }
    }

    nonisolated private static func loadPastedImageAttachment(
        from provider: NSItemProvider,
        typeIdentifier: String,
        filename: String,
        mime: String,
        completion: @escaping @Sendable (OutgoingAttachment?) -> Void
    ) {
        provider.loadDataRepresentation(forTypeIdentifier: typeIdentifier) { data, _ in
            guard let data, !data.isEmpty, data.count <= DraftAttachment.maxBytes else {
                completion(nil)
                return
            }
            completion(OutgoingAttachment(filename: filename, mime: mime, data: data))
        }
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
    #endif
}

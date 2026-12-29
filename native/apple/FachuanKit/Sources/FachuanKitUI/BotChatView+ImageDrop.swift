// macOS 拖拽图片与文件夹递归展开支持（从 BotChatView+ExportAndAttachments 拆分以守住行数棘轮）。
#if os(macOS)
import AppKit
import Foundation
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit

extension BotChatView {
    /// 支持拖入本地文件、整个案卷文件夹（按 `AttachmentIntake` 递归展开）以及浏览器/预览拖出的纯图片。
    func handleDroppedProviders(_ providers: [NSItemProvider]) -> Bool {
        let fileProviders = providers.filter { $0.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) }
        let imageProviders = providers.filter {
            !$0.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier)
                && $0.hasItemConformingToTypeIdentifier(UTType.image.identifier)
        }
        guard input.scopeConfirmed, (!fileProviders.isEmpty || !imageProviders.isEmpty) else { return false }

        Task { @MainActor in
            if !fileProviders.isEmpty {
                var urls: [URL] = []
                for provider in fileProviders {
                    let url: URL? = await withCheckedContinuation { continuation in
                        Self.loadDroppedFileURL(from: provider) { resolved in
                            continuation.resume(returning: resolved)
                        }
                    }
                    guard input.isCurrent(), !Task.isCancelled else { return }
                    if let url, url.isFileURL { urls.append(url) }
                }
                let intake = AttachmentIntake.load(from: urls)
                if !intake.loaded.isEmpty { input.addAttachments(intake.loaded) }
                var reasons = intake.rejected
                let unreadable = fileProviders.count - urls.count
                if unreadable > 0 { reasons.insert("有 \(unreadable) 个文件无法读取，请重新选择。", at: 0) }
                attachmentNotice = reasons.isEmpty ? nil : reasons.joined(separator: "；")
            }

            for (idx, provider) in imageProviders.enumerated() {
                let pngData: Data? = await withCheckedContinuation { continuation in
                    Self.loadDroppedImagePNG(from: provider) { data in
                        continuation.resume(returning: data)
                    }
                }
                guard input.isCurrent(), !Task.isCancelled else { return }
                if let pngData, !pngData.isEmpty {
                    let stamp = Int(Date().timeIntervalSince1970)
                    let name = idx == 0 ? "拖入图片-\(stamp).png" : "拖入图片-\(stamp)-\(idx + 1).png"
                    addPastedAttachment(OutgoingAttachment(filename: name, mime: "image/png", data: pngData))
                } else {
                    attachmentNotice = "无法读取拖入的图片，请改用复制粘贴或保存后拖入。"
                }
            }
        }
        return true
    }

    nonisolated private static func loadDroppedFileURL(
        from provider: NSItemProvider,
        completion: @escaping @Sendable (URL?) -> Void
    ) {
        provider.loadObject(ofClass: NSURL.self) { item, _ in
            completion(item as? URL)
        }
    }

    nonisolated private static func loadDroppedImagePNG(
        from provider: NSItemProvider,
        completion: @escaping @Sendable (Data?) -> Void
    ) {
        provider.loadDataRepresentation(forTypeIdentifier: UTType.image.identifier) { data, _ in
            guard let data, let image = NSImage(data: data),
                  let tiff = image.tiffRepresentation,
                  let rep = NSBitmapImageRep(data: tiff),
                  let png = rep.representation(using: .png, properties: [:]) else {
                completion(nil)
                return
            }
            completion(png)
        }
    }
}
#endif

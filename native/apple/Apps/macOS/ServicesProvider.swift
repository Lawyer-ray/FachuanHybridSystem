#if os(macOS)
import AppKit
import Foundation
import FachuanKit

/// macOS 系统级 `NSServices` 服务提供者：
/// 支持在 Finder / Word / Preview / Safari 中选中文本或文件，右键「服务 → 发送到法穿SI Copilot 审阅」。
final class FachuanServicesProvider: NSObject, @unchecked Sendable {
    static let shared = FachuanServicesProvider()

    @objc func handleFachuanService(
        _ pboard: NSPasteboard,
        userData: String?,
        error: AutoreleasingUnsafeMutablePointer<NSString?>
    ) {
        var urls: [URL] = []
        if let rawURLs = pboard.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL] {
            urls = rawURLs
        }
        let text = pboard.string(forType: .string)?.trimmingCharacters(in: .whitespacesAndNewlines)

        Task { @MainActor in
            if !urls.isEmpty {
                var attachments: [OutgoingAttachment] = []
                for url in urls.prefix(10) {
                    let ext = url.pathExtension.lowercased()
                    guard DraftAttachment.allowedExtensions.contains(ext) else { continue }
                    guard let data = try? Data(contentsOf: url),
                          !data.isEmpty,
                          data.count <= DraftAttachment.maxBytes else { continue }
                    attachments.append(OutgoingAttachment(
                        filename: url.lastPathComponent,
                        mime: Self.mime(for: ext),
                        data: data
                    ))
                }
                if !attachments.isEmpty {
                    NotificationCenter.default.post(
                        name: .fachuanSharedAttachmentsFromEcosystem,
                        object: nil,
                        userInfo: ["attachments": attachments]
                    )
                }
            }
            if let text, !text.isEmpty {
                NotificationCenter.default.post(
                    name: .fachuanQuickPromptFromEcosystem,
                    object: nil,
                    userInfo: ["text": text, "autoSend": false]
                )
            }
            NSApp.activate(ignoringOtherApps: true)
        }
    }

    private static func mime(for ext: String) -> String {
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
#endif

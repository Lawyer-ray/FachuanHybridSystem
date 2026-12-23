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
                let files = urls
                let intake = await Task.detached(priority: .userInitiated) {
                    AttachmentIntake.load(from: files)
                }.value
                if !intake.loaded.isEmpty {
                    NotificationCenter.default.post(
                        name: .fachuanSharedAttachmentsFromEcosystem,
                        object: nil,
                        userInfo: ["attachments": intake.loaded]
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
}
#endif

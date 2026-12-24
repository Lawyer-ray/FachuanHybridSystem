import SwiftUI
import UIKit
import UniformTypeIdentifiers
import FachuanKit

/// iOS Share Extension：接收微信 / 邮件 / Safari / 文件 App 分享的合同 PDF、Word、图片或条款文本，
/// 暂存至 App Group 加密保护容器并通过 `fachuan://share-intake/<batchID>` 移交主 App。
final class ShareViewController: UIViewController {
    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .systemBackground

        let indicator = UIActivityIndicatorView(style: .medium)
        indicator.translatesAutoresizingMaskIntoConstraints = false
        indicator.startAnimating()

        let label = UILabel()
        label.text = "正在带入法穿SI Copilot…"
        label.font = .preferredFont(forTextStyle: .callout)
        label.textColor = .secondaryLabel
        label.translatesAutoresizingMaskIntoConstraints = false

        let stack = UIStackView(arrangedSubviews: [indicator, label])
        stack.axis = .vertical
        stack.spacing = 10
        stack.alignment = .center
        stack.translatesAutoresizingMaskIntoConstraints = false

        view.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.centerXAnchor.constraint(equalTo: view.centerXAnchor),
            stack.centerYAnchor.constraint(equalTo: view.centerYAnchor)
        ])

        Task { @MainActor in
            await processSharedItems()
        }
    }

    @MainActor
    private func processSharedItems() async {
        guard let items = extensionContext?.inputItems as? [NSExtensionItem] else {
            finish()
            return
        }

        var collectedTexts: [String] = []
        var collectedAttachments: [OutgoingAttachment] = []

        for item in items {
            if let attributed = item.attributedContentText?.string,
               !attributed.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                collectedTexts.append(attributed)
            }
            for provider in item.attachments ?? [] {
                if let file = await loadFileAttachment(from: provider) {
                    collectedAttachments.append(file)
                } else if let text = await loadPlainText(from: provider) {
                    collectedTexts.append(text)
                }
            }
        }

        let mergedText = collectedTexts
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
            .joined(separator: "\n")

        guard !mergedText.isEmpty || !collectedAttachments.isEmpty else {
            finish()
            return
        }

        if let batchID = try? AppGroupHandoff.stageBatch(
            text: mergedText.isEmpty ? nil : mergedText,
            attachments: collectedAttachments
        ), let url = URL(string: "fachuan://share-intake/\(batchID)") {
            openHostURL(url)
        }
        finish()
    }

    private func loadFileAttachment(from provider: NSItemProvider) async -> OutgoingAttachment? {
        let supported: [(UTType, String, String)] = [
            (.pdf, "pdf", "application/pdf"),
            (.png, "png", "image/png"),
            (.jpeg, "jpg", "image/jpeg"),
            (.tiff, "tiff", "image/tiff"),
            (.plainText, "txt", "text/plain"),
            (.fileURL, "", "application/octet-stream")
        ]

        for (type, defaultExt, defaultMime) in supported {
            guard provider.hasItemConformingToTypeIdentifier(type.identifier) else { continue }
            if type == .fileURL {
                if let url = await loadFileURL(from: provider) {
                    let ext = url.pathExtension.lowercased()
                    guard DraftAttachment.allowedExtensions.contains(ext) else { continue }
                    let scoped = url.startAccessingSecurityScopedResource()
                    defer { if scoped { url.stopAccessingSecurityScopedResource() } }
                    guard let data = try? Data(contentsOf: url),
                          !data.isEmpty,
                          data.count <= DraftAttachment.maxBytes else { continue }
                    return OutgoingAttachment(
                        filename: url.lastPathComponent,
                        mime: Self.mime(for: ext),
                        data: data
                    )
                }
            } else if type != .plainText {
                if let data = await loadData(from: provider, typeIdentifier: type.identifier),
                   !data.isEmpty,
                   data.count <= DraftAttachment.maxBytes {
                    let suggested = provider.suggestedName ?? "shared-\(Int(Date().timeIntervalSince1970))"
                    let filename = suggested.hasSuffix(".\(defaultExt)") ? suggested : "\(suggested).\(defaultExt)"
                    return OutgoingAttachment(filename: filename, mime: defaultMime, data: data)
                }
            }
        }
        return nil
    }

    private func loadFileURL(from provider: NSItemProvider) async -> URL? {
        await withCheckedContinuation { continuation in
            Self.loadObjectURL(from: provider) { url in
                continuation.resume(returning: url)
            }
        }
    }

    private func loadData(from provider: NSItemProvider, typeIdentifier: String) async -> Data? {
        await withCheckedContinuation { continuation in
            Self.loadRawData(from: provider, typeIdentifier: typeIdentifier) { data in
                continuation.resume(returning: data)
            }
        }
    }

    private func loadPlainText(from provider: NSItemProvider) async -> String? {
        if provider.hasItemConformingToTypeIdentifier(UTType.plainText.identifier) {
            return await withCheckedContinuation { continuation in
                Self.loadObjectString(from: provider) { text in
                    continuation.resume(returning: text)
                }
            }
        }
        if provider.hasItemConformingToTypeIdentifier(UTType.url.identifier) {
            return await withCheckedContinuation { continuation in
                Self.loadObjectURL(from: provider) { url in
                    continuation.resume(returning: url?.absoluteString)
                }
            }
        }
        return nil
    }

    nonisolated private static func loadObjectURL(
        from provider: NSItemProvider,
        completion: @escaping @Sendable (URL?) -> Void
    ) {
        provider.loadObject(ofClass: NSURL.self) { item, _ in
            completion(item as? URL)
        }
    }

    nonisolated private static func loadObjectString(
        from provider: NSItemProvider,
        completion: @escaping @Sendable (String?) -> Void
    ) {
        provider.loadObject(ofClass: NSString.self) { item, _ in
            completion(item as? String)
        }
    }

    nonisolated private static func loadRawData(
        from provider: NSItemProvider,
        typeIdentifier: String,
        completion: @escaping @Sendable (Data?) -> Void
    ) {
        provider.loadDataRepresentation(forTypeIdentifier: typeIdentifier) { data, _ in
            completion(data)
        }
    }

    @MainActor
    private func openHostURL(_ url: URL) {
        var responder: UIResponder? = self
        while let current = responder {
            if let application = current as? UIApplication {
                application.open(url, options: [:], completionHandler: nil)
                return
            }
            responder = current.next
        }
    }

    @MainActor
    private func finish() {
        extensionContext?.completeRequest(returningItems: nil, completionHandler: nil)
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

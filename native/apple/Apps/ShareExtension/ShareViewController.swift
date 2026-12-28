import SwiftUI
import UIKit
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
        nonisolated(unsafe) let items = (extensionContext?.inputItems as? [NSExtensionItem]) ?? []
        let payload = await ShareItemExtractor.extract(from: items)
        let attachments = payload.files.map {
            OutgoingAttachment(filename: $0.filename, mime: $0.mime, data: $0.data)
        }
        let text = payload.mergedText
        guard text != nil || !attachments.isEmpty else {
            finish()
            return
        }

        if let batchID = try? AppGroupHandoff.stageBatch(text: text, attachments: attachments),
           let url = URL(string: "fachuan://share-intake/\(batchID)") {
            openHostURL(url)
        }
        finish()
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
}

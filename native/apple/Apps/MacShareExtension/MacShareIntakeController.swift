import AppKit
import Foundation
import FachuanKit

/// macOS Share Extension 与 Finder 快速操作共用的归属确认小窗。
///
/// 流程：`ShareItemExtractor` 提取 → 选择落点（默认当前活跃案件）→
/// `AppGroupHandoff.stageBatch` 写入共享容器 → `fachuan://share-intake/<batchID>` 秒交主 App。
/// 窗口只显示数量摘要，不显示分享正文与原始文件名；任何失败都只给通用提示，不写日志。
@MainActor
class MacShareIntakeController: NSViewController {
    private struct DestinationOption {
        let title: String
        let value: AppGroupHandoff.ShareBatchDestination
    }

    private static let destinationOptions: [DestinationOption] = [
        DestinationOption(title: "当前活跃案件", value: .activeCase),
        DestinationOption(title: "作为新对话草稿", value: .newChatDraft),
        DestinationOption(title: "送入法院短信客户材料直投", value: .courtSmsMaterial),
    ]

    private let titleLabel = NSTextField(labelWithString: "归档至法穿")
    private let summaryLabel = NSTextField(labelWithString: "正在读取分享内容…")
    private let destinationPopup = NSPopUpButton(frame: .zero, pullsDown: false)
    private let statusLabel = NSTextField(labelWithString: "")
    private let confirmButton = NSButton(title: "归档至法穿", target: nil, action: nil)
    private let cancelButton = NSButton(title: "取消", target: nil, action: nil)

    private var payload: ShareExtractedPayload?
    private var isStaging = false

    override func loadView() {
        let root = NSView(frame: NSRect(x: 0, y: 0, width: 420, height: 220))
        configureControls()

        let buttonRow = NSStackView(views: [cancelButton, confirmButton])
        buttonRow.orientation = .horizontal
        buttonRow.spacing = 10
        buttonRow.alignment = .centerY

        let stack = NSStackView(views: [titleLabel, summaryLabel, destinationPopup, statusLabel, buttonRow])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 12
        stack.translatesAutoresizingMaskIntoConstraints = false

        root.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: root.leadingAnchor, constant: 20),
            stack.trailingAnchor.constraint(equalTo: root.trailingAnchor, constant: -20),
            stack.topAnchor.constraint(equalTo: root.topAnchor, constant: 20),
            summaryLabel.widthAnchor.constraint(equalToConstant: 380),
            destinationPopup.widthAnchor.constraint(equalToConstant: 380),
            statusLabel.widthAnchor.constraint(equalToConstant: 380),
        ])
        view = root
    }

    override func viewDidLoad() {
        super.viewDidLoad()
        preferredContentSize = NSSize(width: 420, height: 240)
        Task { @MainActor in
            await loadSharedItems()
        }
    }

    private func configureControls() {
        titleLabel.font = NSFont.systemFont(ofSize: 15, weight: .semibold)
        titleLabel.textColor = .labelColor

        summaryLabel.font = NSFont.systemFont(ofSize: 12)
        summaryLabel.textColor = .secondaryLabelColor
        summaryLabel.maximumNumberOfLines = 2
        summaryLabel.lineBreakMode = .byTruncatingTail
        summaryLabel.preferredMaxLayoutWidth = 380

        statusLabel.font = NSFont.systemFont(ofSize: 12)
        statusLabel.textColor = .secondaryLabelColor
        statusLabel.maximumNumberOfLines = 2
        statusLabel.lineBreakMode = .byTruncatingTail
        statusLabel.preferredMaxLayoutWidth = 380

        destinationPopup.removeAllItems()
        for option in Self.destinationOptions {
            destinationPopup.addItem(withTitle: option.title)
        }
        destinationPopup.selectItem(at: 0)
        destinationPopup.font = NSFont.systemFont(ofSize: 13)
        destinationPopup.toolTip = "材料带入后的归属"

        confirmButton.bezelStyle = .rounded
        confirmButton.keyEquivalent = "\r"
        confirmButton.target = self
        confirmButton.action = #selector(confirmPressed)
        confirmButton.isEnabled = false

        cancelButton.bezelStyle = .rounded
        cancelButton.keyEquivalent = "\u{1b}"
        cancelButton.target = self
        cancelButton.action = #selector(cancelPressed)
    }

    private func loadSharedItems() async {
        // NSExtensionItem 非 Sendable：本方法在 MainActor，提取器为 nonisolated async，
        // 用 nonisolated(unsafe) 显式声明这条一次性交接（items 提取后不再复用）。
        nonisolated(unsafe) let items = (extensionContext?.inputItems as? [NSExtensionItem]) ?? []
        let extracted = await ShareItemExtractor.extract(from: items)
        payload = extracted

        var parts: [String] = []
        if !extracted.files.isEmpty {
            parts.append("\(extracted.files.count) 个文件")
        }
        if extracted.text != nil {
            parts.append("1 段文本")
        }
        if !extracted.urls.isEmpty {
            parts.append("\(extracted.urls.count) 个链接")
        }
        guard !parts.isEmpty else {
            summaryLabel.stringValue = "未找到可归档的 PDF、Word、图片、文本或链接"
            statusLabel.stringValue = extracted.rejected.isEmpty
                ? ""
                : "已忽略 \(extracted.rejected.count) 项（格式不支持或超过 \(ShareItemExtractor.maxBytesText)）"
            confirmButton.isEnabled = false
            return
        }

        summaryLabel.stringValue = "将带入：" + parts.joined(separator: " · ")
        statusLabel.stringValue = extracted.rejected.isEmpty
            ? "仅暂存到本机共享容器，主 App 读取后立即销毁"
            : "已忽略 \(extracted.rejected.count) 项（格式不支持或超过 \(ShareItemExtractor.maxBytesText)）"
        confirmButton.isEnabled = true
    }

    @objc private func confirmPressed() {
        guard !isStaging, let payload else { return }
        let index = destinationPopup.indexOfSelectedItem
        let destination = Self.destinationOptions.indices.contains(index)
            ? Self.destinationOptions[index].value
            : AppGroupHandoff.ShareBatchDestination.activeCase
        let attachments = payload.files.map {
            OutgoingAttachment(filename: $0.filename, mime: $0.mime, data: $0.data)
        }
        let text = payload.mergedText
        guard text != nil || !attachments.isEmpty else { return }

        isStaging = true
        confirmButton.isEnabled = false
        cancelButton.isEnabled = false
        statusLabel.textColor = .secondaryLabelColor
        statusLabel.stringValue = "正在写入本机共享容器…"

        Task { @MainActor in
            let batchID: String? = await Task.detached(priority: .userInitiated) {
                try? AppGroupHandoff.stageBatch(
                    text: text,
                    attachments: attachments,
                    destination: destination
                )
            }.value
            guard let batchID, let url = URL(string: "fachuan://share-intake/\(batchID)") else {
                showStagingFailure()
                return
            }
            if NSWorkspace.shared.open(url) {
                extensionContext?.completeRequest(returningItems: nil, completionHandler: nil)
            } else {
                showStagingFailure()
            }
        }
    }

    @objc private func cancelPressed() {
        guard !isStaging else { return }
        extensionContext?.cancelRequest(withError: NSError(domain: NSCocoaErrorDomain, code: NSUserCancelledError))
    }

    private func showStagingFailure() {
        isStaging = false
        confirmButton.isEnabled = true
        cancelButton.isEnabled = true
        statusLabel.textColor = .systemRed
        statusLabel.stringValue = "无法写入共享容器，请确认法穿已安装并允许扩展访问"
    }
}

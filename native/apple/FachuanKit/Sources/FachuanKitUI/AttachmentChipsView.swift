import SwiftUI
import FachuanKit

/// 材料条折叠模型（纯函数）：超过上限时只露出前几份，其余收成「另有 N 份」。
public struct AttachmentFold: Equatable, Sendable {
    public let visibleCount: Int
    public let hiddenCount: Int

    public init(visibleCount: Int, hiddenCount: Int) {
        self.visibleCount = visibleCount
        self.hiddenCount = hiddenCount
    }
}

public enum MaterialFoldModel {
    public static let defaultLimit = 3
    public static let mentionLimit = 4

    public static func fold(total: Int, expanded: Bool, limit: Int = defaultLimit) -> AttachmentFold {
        let count = max(0, total)
        guard limit > 0, count > limit, !expanded else {
            return AttachmentFold(visibleCount: count, hiddenCount: 0)
        }
        return AttachmentFold(visibleCount: limit, hiddenCount: count - limit)
    }
}

/// 使用本地 ID 移除，而非可能已在异步回调间变化的数组下标。
public struct AttachmentChipsView: View {
    public let attachments: [DraftAttachment]
    public let onRemove: (String) -> Void
    public let foldLimit: Int
    @State private var expanded = false
    @State private var selectedAttachmentID: String?
    @Environment(\.fachuanPrivacyShielded) private var privacyShielded

    public init(
        attachments: [DraftAttachment],
        onRemove: @escaping (String) -> Void,
        foldLimit: Int = MaterialFoldModel.defaultLimit
    ) {
        self.attachments = attachments
        self.onRemove = onRemove
        self.foldLimit = foldLimit
    }

    /// 失效项给出明确原因，而不是只换一个颜色。
    public static func invalidReason(_ attachment: DraftAttachment) -> String? {
        attachment.needsReselection ? "原件已失效，需重新选择" : nil
    }

    /// 空格速览目标：优先悬停选中的有效附件，否则回落到第一份可本地预览的附件。
    private var quickLookAttachment: DraftAttachment? {
        if let selectedAttachmentID,
           let match = attachments.first(where: { $0.id == selectedAttachmentID }),
           match.data != nil {
            return match
        }
        return attachments.first(where: { $0.data != nil })
    }

    public var body: some View {
        if !attachments.isEmpty {
            let fold = MaterialFoldModel.fold(total: attachments.count, expanded: expanded, limit: foldLimit)
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(Array(attachments.prefix(fold.visibleCount))) { attachment in
                        chip(attachment)
                    }
                    if fold.hiddenCount > 0 {
                        Button {
                            expanded = true
                        } label: {
                            Text("另有 \(fold.hiddenCount) 份")
                                .font(FachuanType.meta)
                                .foregroundStyle(FachuanColor.foreground)
                                .padding(.horizontal, FachuanSpacing.sm)
                                .padding(.vertical, 4)
                                .background(FachuanColor.secondary, in: Capsule())
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("展开另外 \(fold.hiddenCount) 份材料")
                    } else if expanded && attachments.count > foldLimit {
                        Button("收起") {
                            expanded = false
                        }
                        .font(FachuanType.meta)
                        .buttonStyle(.plain)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(.horizontal, FachuanSpacing.xs)
                    }
                }
                .padding(.horizontal, FachuanSpacing.lg)
                .padding(.vertical, FachuanSpacing.xs)
            }
            .fachuanQuickLookOnSpace(
                isTextInputFocused: false,
                isPrivacyShielded: privacyShielded || FachuanFilePreviewAccess.isPrivacyShielded(),
                hasSelection: quickLookAttachment != nil
            ) {
                if !FachuanFilePreviewAccess.isPrivacyShielded(),
                   let attachment = quickLookAttachment, let data = attachment.data {
                    _ = QuickLookLocalPreview.shared.present(data: data, filename: attachment.filename)
                }
            }
        }
    }

    @ViewBuilder
    private func chip(_ attachment: DraftAttachment) -> some View {
        let invalid = Self.invalidReason(attachment)
        let shape = RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
        HStack(spacing: 6) {
            Image(systemName: invalid == nil ? "doc" : "exclamationmark.triangle.fill")
                .font(.system(size: 9.5, weight: .medium))
                .foregroundStyle(invalid == nil ? FachuanColor.primary : FachuanColor.statusYellowFg)
                .accessibilityHidden(true)
                .frame(width: 18, height: 18)
                .background(
                    (invalid == nil ? FachuanColor.primary : FachuanColor.statusYellow).opacity(0.09),
                    in: RoundedRectangle(cornerRadius: FachuanRadius.tag, style: .continuous)
                )
            VStack(alignment: .leading, spacing: 1) {
                HStack(spacing: FachuanSpacing.xs) {
                    Text(attachment.filename)
                        .font(FachuanType.meta)
                        .foregroundStyle(invalid == nil ? FachuanColor.foreground : FachuanColor.statusYellowFg)
                        .lineLimit(1)
                    if invalid == nil {
                        Text(fachuanFileSize(attachment.size))
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .monospacedDigit()
                            .lineLimit(1)
                    }
                }
                if let invalid {
                    Text("失效：\(invalid)")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.statusYellowFg)
                        .lineLimit(1)
                }
            }
            Button { onRemove(attachment.id) } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 9, weight: .semibold))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(width: 18, height: 18)
                    .contentShape(Rectangle())
                    .accessibilityHidden(true)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("移除附件 \(attachment.filename)")
        }
        .padding(.vertical, 4)
        .padding(.leading, 6)
        .padding(.trailing, 4)
        .background(
            invalid == nil ? FachuanColor.card : FachuanColor.statusYellowBg,
            in: shape
        )
        .overlay(
            shape.strokeBorder(
                invalid == nil ? FachuanColor.border.opacity(0.75) : FachuanColor.statusYellowFg.opacity(0.5),
                lineWidth: 0.75
            )
        )
        .help(invalid.map { "\(attachment.filename)：\($0)" } ?? "\(attachment.filename)（\(fachuanFileSize(attachment.size))）")
        .onHover { hovering in
            if hovering {
                selectedAttachmentID = attachment.id
            } else if selectedAttachmentID == attachment.id && attachments.count > 1 {
                selectedAttachmentID = nil
            }
        }
        // MAC-01：附件芯片右键（QuickLook 速览 / 另存 / 发送到微信 / 复制文件 / 移除）。
        .fachuanContextMenu(
            items: ContextMenuPlanner.attachmentChip(
                isDraft: true,
                hasLocalData: attachment.data != nil,
                needsReselection: attachment.needsReselection,
                canDownload: false,
                canRemove: true,
                capabilities: ContextMenuCapabilities(
                    isLoggedIn: true,
                    isPrivacyShielded: FachuanFilePreviewAccess.isPrivacyShielded(),
                    hasWeChatService: MacSharingBridge.isWeChatAvailable
                )
            )
        ) { action in
            switch action {
            case "attachment.quickLook":
                if let data = attachment.data {
                    _ = QuickLookLocalPreview.shared.present(data: data, filename: attachment.filename)
                }
            case "attachment.saveAs":
                if let data = attachment.data {
                    _ = fachuanSaveData(data, suggestedName: attachment.filename)
                }
            case "attachment.sendToWeChat":
                if let data = attachment.data {
                    _ = MacSharingBridge.deliverData(data, filename: attachment.filename, preferWeChat: true)
                }
            case "attachment.copyToPasteboard":
                if let data = attachment.data {
                    _ = MacSharingBridge.deliverData(data, filename: attachment.filename, preferWeChat: false)
                }
            case "attachment.removeFromDraft":
                onRemove(attachment.id)
            default:
                break
            }
        }
    }
}

#Preview("Attachment chips") {
    AttachmentChipsView(attachments: [DraftAttachment(OutgoingAttachment(
        filename: "合同.pdf", mime: "application/pdf", data: Data(repeating: 0, count: 1024 * 340)
    ))], onRemove: { _ in })
}

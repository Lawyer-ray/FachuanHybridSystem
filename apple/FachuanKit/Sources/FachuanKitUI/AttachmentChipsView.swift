import SwiftUI
import FachuanKit

/// 使用本地 ID 移除，而非可能已在异步回调间变化的数组下标。
public struct AttachmentChipsView: View {
    public let attachments: [DraftAttachment]
    public let onRemove: (String) -> Void

    public init(attachments: [DraftAttachment], onRemove: @escaping (String) -> Void) {
        self.attachments = attachments
        self.onRemove = onRemove
    }

    public var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: FachuanSpacing.sm) {
                ForEach(attachments) { attachment in
                    HStack(spacing: FachuanSpacing.xs) {
                        Image(systemName: attachment.needsReselection ? "exclamationmark.triangle" : "doc")
                            .font(FachuanType.meta)
                        Text(attachment.filename + (attachment.needsReselection ? " · 需重新选择" : " · \(attachment.size) B"))
                            .font(FachuanType.meta)
                            .lineLimit(1)
                        Button { onRemove(attachment.id) } label: {
                            Image(systemName: "xmark").font(FachuanType.micro)
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("移除附件 \(attachment.filename)")
                    }
                    .foregroundStyle(attachment.needsReselection ? FachuanColor.statusYellowFg : FachuanColor.foreground)
                    .padding(.horizontal, FachuanSpacing.sm)
                    .padding(.vertical, FachuanSpacing.xs)
                    .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.tag))
                }
            }
            .padding(.horizontal, FachuanSpacing.md)
            .padding(.vertical, FachuanSpacing.xs)
        }
    }
}

#Preview("Attachment chips") {
    AttachmentChipsView(attachments: [DraftAttachment(OutgoingAttachment(
        filename: "合同.pdf", mime: "application/pdf", data: Data(repeating: 0, count: 1024)
    ))], onRemove: { _ in })
}

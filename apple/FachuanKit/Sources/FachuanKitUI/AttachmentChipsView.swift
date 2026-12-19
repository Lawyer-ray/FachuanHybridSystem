// 待发送附件芯片行（带真实文件名/MIME，回调按索引移除）。
import SwiftUI
import FachuanKit

public struct AttachmentChipsView: View {
    public let attachments: [OutgoingAttachment]
    public let onRemove: (Int) -> Void

    public init(attachments: [OutgoingAttachment], onRemove: @escaping (Int) -> Void) {
        self.attachments = attachments
        self.onRemove = onRemove
    }

    public var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: FachuanSpacing.sm) {
                ForEach(Array(attachments.enumerated()), id: \.offset) { index, attachment in
                    HStack(spacing: FachuanSpacing.xs) {
                        Image(systemName: "doc").font(FachuanType.meta)
                        Text("\(attachment.filename) · \(attachment.data.count) B")
                            .font(FachuanType.meta)
                            .lineLimit(1)
                        Button {
                            onRemove(index)
                        } label: {
                            Image(systemName: "xmark").font(FachuanType.micro)
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("移除附件")
                    }
                    .foregroundStyle(FachuanColor.foreground)
                    .padding(.horizontal, FachuanSpacing.sm)
                    .padding(.vertical, FachuanSpacing.xs)
                    .background(
                        FachuanColor.muted,
                        in: RoundedRectangle(cornerRadius: FachuanRadius.tag)
                    )
                }
            }
            .padding(.horizontal, FachuanSpacing.md)
            .padding(.vertical, FachuanSpacing.xs)
        }
    }
}

#Preview("Attachment chips") {
    AttachmentChipsView(
        attachments: [
            OutgoingAttachment(filename: "合同.pdf", mime: "application/pdf", data: Data(repeating: 0, count: 1024)),
            OutgoingAttachment(filename: "证据.png", mime: "image/png", data: Data(repeating: 1, count: 2048)),
        ],
        onRemove: { _ in }
    )
    .background(FachuanColor.background)
}

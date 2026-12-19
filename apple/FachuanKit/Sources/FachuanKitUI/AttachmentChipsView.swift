// 待发送附件芯片行（附件以 Data 传入，回调按索引移除）。
import SwiftUI

public struct AttachmentChipsView: View {
    public let attachments: [Data]
    public let onRemove: (Int) -> Void

    public init(attachments: [Data], onRemove: @escaping (Int) -> Void) {
        self.attachments = attachments
        self.onRemove = onRemove
    }

    public var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: FachuanSpacing.sm) {
                ForEach(Array(attachments.enumerated()), id: \.offset) { index, data in
                    HStack(spacing: FachuanSpacing.xs) {
                        Image(systemName: "doc").font(FachuanType.meta)
                        Text("附件 \(index + 1) · \(data.count) B").font(FachuanType.meta)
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
        attachments: [Data(repeating: 0, count: 1024), Data(repeating: 1, count: 2048)],
        onRemove: { _ in }
    )
    .background(FachuanColor.background)
}

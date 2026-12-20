// 输入框上方的待发引用：框选引用条（QuotedBar）与 `@` 引用 chip 行（MentionChips）。
//
// 引用是结构化状态，不是草稿文本：输入框保持空白供自由提问，引用随消息出站
// （出站协议块由 `Transcript.buildSelectionQuoteBlock` / `Mention.refBlock` 拼）。
// 对齐 Web `SelectionQuoteBar` 与 `PendingChips` 的 MentionChip。
import SwiftUI
import FachuanKit

/// 选段引用条：选区文本（截断 2 行）+ 来源名 + 移除钮。
public struct QuotedBar: View {
    public let quote: SelectionQuote
    public let onRemove: () -> Void

    public init(quote: SelectionQuote, onRemove: @escaping () -> Void) {
        self.quote = quote
        self.onRemove = onRemove
    }

    public var body: some View {
        HStack(alignment: .top, spacing: FachuanSpacing.sm) {
            Image(systemName: "quote.opening")
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.primary)
                .frame(width: 26, height: 26)
                .background(
                    FachuanColor.primary.opacity(0.1),
                    in: RoundedRectangle(cornerRadius: FachuanRadius.card)
                )
            VStack(alignment: .leading, spacing: 1) {
                Text(quote.text)
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(2)
                    .multilineTextAlignment(.leading)
                Text("已引用 · \(quote.name)")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
            }
            Spacer(minLength: 0)
            Button(action: onRemove) {
                Image(systemName: "xmark")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(width: 20, height: 20)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("移除引用选段")
            .help("移除引用（不影响编辑器里的选中）")
        }
        .padding(.vertical, 6)
        .padding(.leading, FachuanSpacing.md)
        .padding(.trailing, FachuanSpacing.xs)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            FachuanColor.secondary.opacity(0.5),
            in: RoundedRectangle(cornerRadius: FachuanRadius.card)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
        .padding(.horizontal, FachuanSpacing.md)
        .padding(.vertical, FachuanSpacing.xs)
    }
}

/// 已选 `@` 引用的 chip 行：种类图标 + label + 种类中文名 + 移除钮。
///
/// 只显示 label：出站协议块（`[已引用文件：… (contract_id=…)]`）是给模型读的，
/// 塞进 chip 会把一行撑成一屏。
public struct MentionChips: View {
    public let mentions: [MentionCandidate]
    public let onRemove: (Int) -> Void

    public init(mentions: [MentionCandidate], onRemove: @escaping (Int) -> Void) {
        self.mentions = mentions
        self.onRemove = onRemove
    }

    public var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: FachuanSpacing.xs) {
                ForEach(Array(mentions.enumerated()), id: \.offset) { index, mention in
                    chip(mention, index: index)
                }
            }
            .padding(.horizontal, FachuanSpacing.md)
            .padding(.vertical, FachuanSpacing.xs)
        }
    }

    private func chip(_ mention: MentionCandidate, index: Int) -> some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: MentionMenuModel.kindIcon(mention.kind))
                .font(.system(size: 9, weight: .medium))
                .foregroundStyle(FachuanColor.primary)
                .frame(width: 18, height: 18)
                .background(
                    FachuanColor.primary.opacity(0.1),
                    in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                )
            Text(mention.kind == "folder" ? "\(mention.label)/" : mention.label)
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.foreground)
                .lineLimit(1)
            Text(MentionMenuModel.kindTitle(mention.kind))
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
            Button {
                onRemove(index)
            } label: {
                Image(systemName: "xmark")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(width: 20, height: 20)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("移除引用 \(mention.label)")
        }
        .padding(.vertical, 4)
        .padding(.leading, FachuanSpacing.sm)
        .padding(.trailing, 2)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
        .help("\(MentionMenuModel.kindTitle(mention.kind))：\(mention.label)")
    }
}

#Preview("Quoted bar") {
    VStack(alignment: .leading, spacing: 0) {
        QuotedBar(
            quote: SelectionQuote(
                kind: "contract", ownerId: 2, subpath: "示例合同.docx",
                name: "示例合同.docx", text: "示例条款：乙方应在收到发票后三十日内支付全部价款。"
            ),
            onRemove: {}
        )
        MentionChips(
            mentions: [
                MentionCandidate(kind: "case", refId: 1, label: "示例案件", ownerKind: "case", ownerId: 1),
                MentionCandidate(kind: "folder", label: "证据材料", subpath: "证据材料", ownerKind: "contract", ownerId: 2),
            ],
            onRemove: { _ in }
        )
    }
    .frame(width: 380)
    .background(FachuanColor.background)
}

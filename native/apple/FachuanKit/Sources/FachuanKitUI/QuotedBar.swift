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
                .font(.system(size: 10, weight: .semibold))
                .foregroundStyle(FachuanColor.primary)
                .accessibilityHidden(true)
                .frame(width: 24, height: 24)
                .background(
                    FachuanColor.primary.opacity(0.08),
                    in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                )
            VStack(alignment: .leading, spacing: 2) {
                Text(quote.text)
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(2)
                    .multilineTextAlignment(.leading)
                Text(quote.subpath.isEmpty || quote.subpath == quote.name
                    ? "已引用 · \(quote.name)"
                    : "已引用 · \(quote.name) · \(quote.subpath)")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
            }
            Spacer(minLength: 0)
            Button(action: onRemove) {
                Image(systemName: "xmark")
                    .font(.system(size: 9, weight: .semibold))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(width: 20, height: 20)
                    .contentShape(Rectangle())
                    .accessibilityHidden(true)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("移除引用选段")
            .help("移除引用（不影响编辑器里的选中）")
        }
        .padding(.vertical, 7)
        .padding(.leading, 10)
        .padding(.trailing, 6)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            FachuanColor.card,
            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                .strokeBorder(FachuanColor.border.opacity(0.75), lineWidth: 0.75)
        )
        .padding(.horizontal, FachuanSpacing.lg)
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
    public let scope: SessionScope?
    public let foldLimit: Int
    @State private var expanded = false

    public init(
        mentions: [MentionCandidate],
        onRemove: @escaping (Int) -> Void,
        scope: SessionScope? = nil,
        foldLimit: Int = MaterialFoldModel.mentionLimit
    ) {
        self.mentions = mentions
        self.onRemove = onRemove
        self.scope = scope
        self.foldLimit = foldLimit
    }

    public var body: some View {
        if !mentions.isEmpty {
            let fold = MaterialFoldModel.fold(total: mentions.count, expanded: expanded, limit: foldLimit)
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(Array(mentions.prefix(fold.visibleCount).enumerated()), id: \.offset) { index, mention in
                        chip(mention, index: index)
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
                        .accessibilityLabel("展开另外 \(fold.hiddenCount) 份引用")
                    } else if expanded && mentions.count > foldLimit {
                        Button("收起") { expanded = false }
                            .font(FachuanType.meta)
                            .buttonStyle(.plain)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                }
                .padding(.horizontal, FachuanSpacing.lg)
                .padding(.vertical, FachuanSpacing.xs)
            }
        }
    }

    private func chip(_ mention: MentionCandidate, index: Int) -> some View {
        let issue = Mention.validationIssue(mention, scope: scope)
        let shape = RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
        return HStack(spacing: 6) {
            Image(systemName: issue == nil ? MentionMenuModel.kindIcon(mention.kind) : "exclamationmark.triangle.fill")
                .font(.system(size: 9.5, weight: .medium))
                .foregroundStyle(issue == nil ? FachuanColor.primary : FachuanColor.statusYellowFg)
                .accessibilityHidden(true)
                .frame(width: 18, height: 18)
                .background(
                    (issue == nil ? FachuanColor.primary : FachuanColor.statusYellow).opacity(0.09),
                    in: RoundedRectangle(cornerRadius: FachuanRadius.tag, style: .continuous)
                )
            VStack(alignment: .leading, spacing: 1) {
                HStack(spacing: FachuanSpacing.xs) {
                    Text(mention.kind == "folder" ? "\(mention.label)/" : mention.label)
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                    Text(MentionMenuModel.kindTitle(mention.kind))
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
                if let issue {
                    Text("失效：\(issue)")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.statusYellowFg)
                        .lineLimit(1)
                }
            }
            Button {
                onRemove(index)
            } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 9, weight: .semibold))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(width: 18, height: 18)
                    .contentShape(Rectangle())
                    .accessibilityHidden(true)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("移除引用 \(mention.label)")
        }
        .padding(.vertical, 4)
        .padding(.leading, 6)
        .padding(.trailing, 4)
        .background(issue == nil ? FachuanColor.card : FachuanColor.statusYellowBg, in: shape)
        .overlay(
            shape.strokeBorder(
                issue == nil ? FachuanColor.border.opacity(0.75) : FachuanColor.statusYellowFg.opacity(0.5),
                lineWidth: 0.75
            )
        )
        .help(issue.map { "\(MentionMenuModel.kindTitle(mention.kind))：\(mention.label) · \($0)" } ?? "\(MentionMenuModel.kindTitle(mention.kind))：\(mention.label)")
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

// 可信节选来源卡：状态 / 种类 / 名称 / 定位 / 正文 + 关键词高亮，以及带回输入的回调。
//
// 值驱动：不读取 CopilotStore，也不自行改草稿；「引用此段」是否可用完全由
// `EvidenceModel.buildSelectionQuote` 判定，不可信时只能作为文字摘录插入。
import SwiftUI
import FachuanKit

public struct EvidenceView: View {
    public static let missingExcerptMessage = "本轮没有保存原文"
    public static let quoteActionTitle = "引用此段"
    public static let insertExcerptActionTitle = "作为文字摘录插入"
    public static let copyActionTitle = "复制"

    public let evidence: EvidenceItem
    public let state: EvidenceSourceState
    public let scope: SessionScope?
    public let onQuote: ((SelectionQuote) -> Void)?
    public let onInsertExcerpt: ((String) -> Void)?
    public let onCopy: ((String) -> Void)?

    public init(
        evidence: EvidenceItem,
        state: EvidenceSourceState? = nil,
        scope: SessionScope? = nil,
        onQuote: ((SelectionQuote) -> Void)? = nil,
        onInsertExcerpt: ((String) -> Void)? = nil,
        onCopy: ((String) -> Void)? = nil
    ) {
        self.evidence = evidence
        self.state = state ?? EvidenceModel.resolveSource(evidence)
        self.scope = scope
        self.onQuote = onQuote
        self.onInsertExcerpt = onInsertExcerpt
        self.onCopy = onCopy
    }

    private var quoteResult: SelectionQuoteBuildResult {
        EvidenceModel.buildSelectionQuote(evidence: evidence, scope: scope)
    }

    private var excerpt: String? { evidence.excerptText }

    private var kindTitle: String { evidence.kindLabel }

    private var locationLabel: String {
        EvidenceModel.locationKind(for: evidence).label
    }

    private var stateColors: (foreground: Color, background: Color) {
        switch state {
        case .hasOriginal:
            return (FachuanColor.statusGreenFg, FachuanColor.statusGreenBg)
        case .excerptOnly:
            return (FachuanColor.statusBlueFg, FachuanColor.statusBlueBg)
        case .versionChanged:
            return (FachuanColor.statusYellowFg, FachuanColor.statusYellowBg)
        case .noPermission, .conflict:
            return (FachuanColor.statusRedFg, FachuanColor.statusRedBg)
        case .noExcerpt:
            return (FachuanColor.mutedForeground, FachuanColor.muted)
        }
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            header

            Text(evidence.displayName)
                .font(FachuanType.lead)
                .foregroundStyle(FachuanColor.foreground)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)

            HStack(spacing: FachuanSpacing.xs) {
                Image(systemName: "mappin.and.ellipse")
                    .font(FachuanType.micro)
                    .accessibilityHidden(true)
                    .foregroundStyle(FachuanColor.mutedForeground)
                Text(locationLabel)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }

            Rectangle()
                .fill(FachuanColor.border.opacity(0.7))
                .frame(height: 1)

            if let excerpt {
                ScrollView {
                    Text(highlighted(excerpt))
                        .font(FachuanType.small)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineSpacing(4)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxHeight: 220)
            } else {
                Text(Self.missingExcerptMessage)
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }

            if let notice = state.notice {
                Text(notice)
                    .font(FachuanType.micro)
                    .foregroundStyle(stateColors.foreground)
                    .fixedSize(horizontal: false, vertical: true)
            }

            actions
        }
        .padding(FachuanSpacing.md)
        .frame(width: 340, alignment: .leading)
        .background(FachuanColor.card)
    }

    private var header: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Text("K\(evidence.citeNo)")
                .font(FachuanType.micro.weight(.medium))
                .foregroundStyle(FachuanColor.mutedForeground)
                .monospacedDigit()
                .padding(.horizontal, 5)
                .padding(.vertical, 1)
                .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.tag))

            Text(kindTitle)
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.statusBlueFg)
                .padding(.horizontal, FachuanSpacing.xs)
                .padding(.vertical, 1)
                .background(FachuanColor.statusBlueBg, in: Capsule())

            Text(state.label)
                .font(FachuanType.micro)
                .foregroundStyle(stateColors.foreground)
                .padding(.horizontal, FachuanSpacing.xs)
                .padding(.vertical, 1)
                .background(stateColors.background, in: Capsule())

            Spacer(minLength: 0)
        }
    }

    private var actions: some View {
        HStack(spacing: FachuanSpacing.sm) {
            Button {
                if let quote = quoteResult.quote { onQuote?(quote) }
            } label: {
                Label(Self.quoteActionTitle, systemImage: "quote.opening")
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(quoteResult.quote == nil)
            .help(quoteResult.quote == nil
                ? "来源缺少可信归属或路径，只能作为文字摘录插入"
                : "作为选段引用随下一条消息发送")

            Button {
                if let excerpt { onInsertExcerpt?(excerpt) }
            } label: {
                Label(Self.insertExcerptActionTitle, systemImage: "text.insert")
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(excerpt == nil)
            .help("只把文字插入输入框，不建立业务引用")

            Button {
                if let excerpt { onCopy?(excerpt) }
            } label: {
                Label(Self.copyActionTitle, systemImage: "doc.on.doc")
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(excerpt == nil)
        }
    }

    /// 正文按命中关键词涂黄底；关键词缺失或为空时整段不高亮。
    private func highlighted(_ text: String) -> AttributedString {
        let ranges = CitationView.highlightNSRanges(text, keywords: evidence.keywords ?? [])
        guard !ranges.isEmpty else { return AttributedString(text) }
        let ns = text as NSString
        var result = AttributedString()
        var cursor = 0
        for range in ranges {
            guard range.location >= cursor, range.location + range.length <= ns.length else { continue }
            if range.location > cursor {
                result += AttributedString(
                    ns.substring(with: NSRange(location: cursor, length: range.location - cursor))
                )
            }
            var hit = AttributedString(ns.substring(with: range))
            hit.backgroundColor = FachuanColor.statusYellowBg
            hit.foregroundColor = FachuanColor.statusYellowFg
            result += hit
            cursor = range.location + range.length
        }
        if cursor < ns.length {
            result += AttributedString(ns.substring(from: cursor))
        }
        return result
    }
}

#Preview("Evidence card") {
    let scope = SessionScope(kind: .contract, refId: 7, title: "示例委托合同")
    VStack(spacing: FachuanSpacing.md) {
        EvidenceView(
            evidence: EvidenceItem(
                citeNo: 1,
                kind: "contract",
                refId: 7,
                name: "示例采购合同.pdf",
                page: 12,
                text: "第十二条 乙方逾期交付的，每日按合同总额的千分之三向甲方支付违约金。",
                keywords: ["违约金", "逾期交付"],
                subpath: "1-一审/示例采购合同.pdf"
            ),
            scope: scope
        )
        EvidenceView(
            evidence: EvidenceItem(citeNo: 2, kind: "contract", refId: 7, name: "示例采购合同.pdf"),
            scope: scope
        )
    }
    .padding()
    .background(FachuanColor.background)
}

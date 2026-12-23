// 引用 / 摘录动作栏：成果区（WorkspaceView）与证据卡（EvidenceView）共用的一套按钮。
//
// 收敛点：标题、图标、禁用条件、悬停说明只在 `EvidenceActionBar` 一处维护；
// 「引用此段」是否可用由 `EvidenceModel.buildSelectionQuote` 判定，摘录为空/全空白
// 或未提供回调时对应动作禁用。不读取 CopilotStore，也不自行改草稿。
import SwiftUI
import FachuanKit

/// 三个动作的可用性判定（纯逻辑，便于单测）。
public struct EvidenceActionAvailability: Equatable, Sendable {
    public let canQuote: Bool
    public let canInsertExcerpt: Bool
    public let canCopy: Bool

    public init(
        quote: SelectionQuote?,
        excerpt: String?,
        hasQuoteHandler: Bool,
        hasInsertExcerptHandler: Bool,
        hasCopyHandler: Bool
    ) {
        let trimmed = excerpt?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let hasExcerpt = !trimmed.isEmpty
        self.canQuote = quote != nil && hasQuoteHandler
        self.canInsertExcerpt = hasExcerpt && hasInsertExcerptHandler
        self.canCopy = hasExcerpt && hasCopyHandler
    }
}

public struct EvidenceActionBar: View {
    public static let quoteActionTitle = "引用此段"
    public static let insertExcerptActionTitle = "作为文字摘录插入"
    public static let copyActionTitle = "复制"

    public static let quoteUnavailableHelp = "来源缺少可信归属或路径，只能作为文字摘录插入"
    public static let quoteAvailableHelp = "作为选段引用随下一条消息发送"
    public static let quoteHandlerMissingHelp = "当前上下文未提供引用动作"
    public static let insertExcerptHelp = "只把文字插入输入框，不建立业务引用"
    public static let copyHelp = "复制摘录文字到剪贴板"

    public let quote: SelectionQuote?
    public let excerpt: String?
    public let onQuote: ((SelectionQuote) -> Void)?
    public let onInsertExcerpt: ((String) -> Void)?
    public let onCopy: ((String) -> Void)?

    public init(
        quote: SelectionQuote?,
        excerpt: String?,
        onQuote: ((SelectionQuote) -> Void)? = nil,
        onInsertExcerpt: ((String) -> Void)? = nil,
        onCopy: ((String) -> Void)? = nil
    ) {
        self.quote = quote
        self.excerpt = excerpt
        self.onQuote = onQuote
        self.onInsertExcerpt = onInsertExcerpt
        self.onCopy = onCopy
    }

    private var availability: EvidenceActionAvailability {
        EvidenceActionAvailability(
            quote: quote,
            excerpt: excerpt,
            hasQuoteHandler: onQuote != nil,
            hasInsertExcerptHandler: onInsertExcerpt != nil,
            hasCopyHandler: onCopy != nil
        )
    }

    /// 与 `EvidenceModel.excerptText` 同一口径：去首尾空白后为空视为无摘录。
    private var trimmedExcerpt: String? {
        guard let excerpt else { return nil }
        let trimmed = excerpt.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }

    private var quoteHelp: String {
        if quote == nil { return Self.quoteUnavailableHelp }
        if onQuote == nil { return Self.quoteHandlerMissingHelp }
        return Self.quoteAvailableHelp
    }

    public var body: some View {
        HStack(spacing: FachuanSpacing.sm) {
            Button {
                if let quote, let onQuote { onQuote(quote) }
            } label: {
                Label(Self.quoteActionTitle, systemImage: "quote.opening")
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(!availability.canQuote)
            .help(quoteHelp)
            .accessibilityIdentifier("evidence.action.quote")

            Button {
                if let trimmedExcerpt, let onInsertExcerpt { onInsertExcerpt(trimmedExcerpt) }
            } label: {
                Label(Self.insertExcerptActionTitle, systemImage: "text.insert")
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(!availability.canInsertExcerpt)
            .help(Self.insertExcerptHelp)
            .accessibilityIdentifier("evidence.action.insertExcerpt")

            Button {
                if let trimmedExcerpt, let onCopy { onCopy(trimmedExcerpt) }
            } label: {
                Label(Self.copyActionTitle, systemImage: "doc.on.doc")
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(!availability.canCopy)
            .help(Self.copyHelp)
            .accessibilityIdentifier("evidence.action.copy")
            Spacer(minLength: 0)
        }
    }
}

#Preview("Evidence action bar") {
    let quote = SelectionQuote(
        kind: "contract",
        ownerId: 7,
        subpath: "1-一审/示例采购合同.pdf",
        name: "示例采购合同.pdf",
        text: "第十二条 示例条款"
    )
    VStack(alignment: .leading, spacing: FachuanSpacing.md) {
        EvidenceActionBar(
            quote: quote,
            excerpt: "第十二条 示例条款",
            onQuote: { _ in },
            onInsertExcerpt: { _ in },
            onCopy: { _ in }
        )
        EvidenceActionBar(
            quote: nil,
            excerpt: "   ",
            onQuote: { _ in },
            onInsertExcerpt: { _ in },
            onCopy: { _ in }
        )
        EvidenceActionBar(quote: quote, excerpt: "第十二条 示例条款")
    }
    .padding()
    .background(FachuanColor.background)
}

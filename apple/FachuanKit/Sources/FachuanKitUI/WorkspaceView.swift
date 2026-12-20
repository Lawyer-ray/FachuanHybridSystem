import SwiftUI
import FachuanKit

/// C1 成果区检查器：同一个可返回的三页签（原文 / 修订 / 草稿），完全值驱动。
///
/// 没有选中目标时不占位（宿主用 `state.isOpen` 判断）；切引用或关面板不丢草稿，
/// 面板本身不访问 Store、不拼下载链接、不执行写入。
public struct WorkspaceView: View {
    public let state: WindowWorkspaceState
    public let bodyState: WorkspaceBodyState
    public let onSelectTab: (WorkspaceTab) -> Void
    public let onClose: () -> Void
    public let onEditDraft: ((String) -> Void)?
    public let evidenceScope: SessionScope?
    public let onQuoteEvidence: ((SelectionQuote) -> Void)?
    public let onInsertExcerpt: ((String) -> Void)?
    /// 当前选中的引用载荷；用于在成果区内继续「引用此段 / 作为文字摘录插入」。
    public let sourceCitation: Citation?

    public init(
        state: WindowWorkspaceState,
        bodyState: WorkspaceBodyState,
        onSelectTab: @escaping (WorkspaceTab) -> Void,
        onClose: @escaping () -> Void,
        onEditDraft: ((String) -> Void)? = nil,
        evidenceScope: SessionScope? = nil,
        onQuoteEvidence: ((SelectionQuote) -> Void)? = nil,
        onInsertExcerpt: ((String) -> Void)? = nil,
        sourceCitation: Citation? = nil
    ) {
        self.state = state
        self.bodyState = bodyState
        self.onSelectTab = onSelectTab
        self.onClose = onClose
        self.onEditDraft = onEditDraft
        self.evidenceScope = evidenceScope
        self.onQuoteEvidence = onQuoteEvidence
        self.onInsertExcerpt = onInsertExcerpt
        self.sourceCitation = sourceCitation
    }

    public var body: some View {
        if state.isOpen, let selection = state.selection {
            VStack(alignment: .leading, spacing: 0) {
                header(selection)
                Divider().overlay(FachuanColor.border)
                tabBar(selection)
                Divider().overlay(FachuanColor.border)
                content(selection)
            }
            .background(FachuanColor.card)
            .accessibilityIdentifier("workspace.inspector")
        }
    }

    private var targetTitle: String {
        switch state.selection?.target {
        case .citation(let key): return "来源 K\(key.citeNo)"
        case .document(let key): return key.subpath
        case nil: return ""
        }
    }

    private var targetSubtitle: String {
        switch state.selection?.target {
        case .citation(let key): return "本条消息 \(key.stableMessageID)"
        case .document(let key):
            let owner = key.ownerKind == .caseGroup ? "案件" : "合同"
            return "\(owner) #\(key.ownerID)" + (key.baseVersion.map { " · 基线 \($0)" } ?? "")
        case nil: return ""
        }
    }

    private func header(_ selection: WorkspaceSelection) -> some View {
        HStack(alignment: .top, spacing: FachuanSpacing.sm) {
            VStack(alignment: .leading, spacing: 2) {
                Text(targetTitle)
                    .font(FachuanType.lead)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Text(targetSubtitle)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
            }
            Spacer(minLength: 0)
            Button(action: onClose) {
                Image(systemName: "xmark")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("关闭成果区")
        }
        .padding(FachuanSpacing.md)
    }

    private func tabBar(_ selection: WorkspaceSelection) -> some View {
        HStack(spacing: FachuanSpacing.xs) {
            ForEach(WorkspaceTab.allCases, id: \.self) { tab in
                let active = selection.tab == tab
                Button {
                    onSelectTab(tab)
                } label: {
                    Text(tab.title)
                        .font(FachuanType.small.weight(active ? .semibold : .regular))
                        .foregroundStyle(active ? FachuanColor.foreground : FachuanColor.mutedForeground)
                        .padding(.horizontal, FachuanSpacing.sm)
                        .padding(.vertical, 6)
                        .background(active ? FachuanColor.muted : Color.clear,
                                    in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(active ? .isSelected : [])
                .accessibilityIdentifier("workspace.tab.\(tab.rawValue)")
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.vertical, FachuanSpacing.xs)
    }

    @ViewBuilder
    private func content(_ selection: WorkspaceSelection) -> some View {
        switch selection.tab {
        case .original:
            originalTab(selection)
        case .revision:
            revisionTab
        case .draft:
            draftTab
        }
    }

    @ViewBuilder
    private func originalTab(_ selection: WorkspaceSelection) -> some View {
        if case .citation = selection.target {
            VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
                EvidencePreviewView(
                    layer: .citationSnapshot,
                    state: bodyState.isMissing ? .noExcerpt : .excerptOnly,
                    sourceName: targetTitle,
                    excerpt: bodyState.text,
                    anchor: nil
                )
                citationActions
            }
            .padding(FachuanSpacing.sm)
        } else {
            VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
                Text(bodyState.isMissing ? "原件尚未打开，先显示本轮节选。" : "已打开原件（只读）")
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
                if let text = bodyState.text {
                    ScrollView { Text(text).font(FachuanType.body).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }
                } else {
                    Text("暂无正文，可重试打开原件。")
                        .font(FachuanType.small)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
            }
            .padding(FachuanSpacing.md)
        }
    }

    /// C2：成果区里的引用动作。引用载荷带可信归属+路径且目标匹配时才能组成选段，
    /// 否则只能显式作为文字摘录插入或复制，不伪造结构化引用。
    @ViewBuilder
    private var citationActions: some View {
        let evidence = citationEvidence
        let quoteResult = EvidenceModel.buildSelectionQuote(evidence: evidence, scope: evidenceScope)
        let excerpt = bodyState.text ?? sourceCitation?.text
        HStack(spacing: FachuanSpacing.sm) {
            Button("引用此段") {
                if let quote = quoteResult.quote { onQuoteEvidence?(quote) }
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(quoteResult.quote == nil || onQuoteEvidence == nil)
            .help(quoteResult.quote == nil
                ? "来源缺少可信归属或路径，只能作为文字摘录插入"
                : "作为选段引用随下一条消息发送")

            Button("作为文字摘录插入") {
                if let excerpt, !excerpt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    onInsertExcerpt?(excerpt)
                }
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(excerpt?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ?? true || onInsertExcerpt == nil)

            Button("复制") {
                if let excerpt, !excerpt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    fachuanCopy(excerpt)
                }
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(excerpt?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ?? true)
            Spacer(minLength: 0)
        }
    }

    private var citationEvidence: EvidenceItem {
        guard let citation = sourceCitation else {
            return EvidenceItem(citeNo: Int.max, name: targetTitle)
        }
        var item = EvidenceModel.normalizeCitations([citation]).first ?? EvidenceItem(citation)
        if let text = bodyState.text, !text.isEmpty { item.text = text }
        if item.name.isEmpty { item.name = targetTitle }
        return item
    }

    private var revisionTab: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            Text(state.currentRevision == nil ? "当前没有待审修订。" : "修订来自工具调用参数，仅作解释，不自动写回。")
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.mutedForeground)
            if let rewrite = state.currentRevision {
                DiffView(original: rewrite.original, replacement: rewrite.replacement, filename: rewrite.filename)
            }
        }
        .padding(FachuanSpacing.md)
    }

    private var draftTab: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            Text("候选稿（本地草稿，仅预览 / 复制 / 另存）")
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
            if let edit = onEditDraft, let draft = state.currentDraft {
                TextEditor(text: Binding(get: { draft.text }, set: { edit($0) }))
                    .font(FachuanType.body)
                    .frame(minHeight: 180)
                    .accessibilityIdentifier("workspace.draft.editor")
            } else if let draft = state.currentDraft {
                ScrollView { Text(draft.text).font(FachuanType.body).textSelection(.enabled) }
            } else {
                Text("暂无草稿正文。")
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
        }
        .padding(FachuanSpacing.md)
    }
}

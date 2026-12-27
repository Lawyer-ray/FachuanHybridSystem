import SwiftUI
import FachuanKit

/// 候选稿与逐条修订视图：值驱动，不直接依赖 CopilotStore，也不调用任何写接口。
///
/// 只接收一个 `DraftPreview` 与可选闭包；没有回调时对应操作禁用。
/// 逐条「采纳 / 保留原文（新增为不添加）」、撤回 / 重做决定、冲突原因、原件对照都在这里。
public struct DraftPreviewView: View {
    public let preview: DraftPreview
    public let onDecide: ((String, RevisionProposal.Decision) -> Void)?
    public let onUndo: (() -> Void)?
    public let onRedo: (() -> Void)?
    public let onCopy: ((String) -> Void)?
    public let onSaveAs: ((String) -> Void)?
    /// MAC-10：导出标准 Word 红线修订稿（含 <w:ins>/<w:del>/<w:comment>）。
    public let onExportTrackedDocx: ((DraftPreview) -> Void)?

    @State private var showsOriginalComparison = false

    public init(
        preview: DraftPreview,
        onDecide: ((String, RevisionProposal.Decision) -> Void)? = nil,
        onUndo: (() -> Void)? = nil,
        onRedo: (() -> Void)? = nil,
        onCopy: ((String) -> Void)? = nil,
        onSaveAs: ((String) -> Void)? = nil,
        onExportTrackedDocx: ((DraftPreview) -> Void)? = nil
    ) {
        self.preview = preview
        self.onDecide = onDecide
        self.onUndo = onUndo
        self.onRedo = onRedo
        self.onCopy = onCopy
        self.onSaveAs = onSaveAs
        self.onExportTrackedDocx = onExportTrackedDocx
    }

    // MARK: - 值驱动的可用性（无回调禁用 / 冲突不可采纳）

    public var isDecideEnabled: Bool { onDecide != nil }
    public var isUndoEnabled: Bool { onUndo != nil && preview.canUndo }
    public var isRedoEnabled: Bool { onRedo != nil && preview.canRedo }
    public var isCopyEnabled: Bool { onCopy != nil }
    public var isSaveAsEnabled: Bool { onSaveAs != nil }

    public func canAccept(_ item: DraftRevisionItem) -> Bool {
        onDecide != nil && item.state != .accepted && item.state != .conflict
    }

    public func canKeep(_ item: DraftRevisionItem) -> Bool {
        onDecide != nil && item.state != .kept
    }

    // MARK: - Body

    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.md) {
            header
            toolbar
            candidateSection
            if preview.hasConflicts {
                conflictBanner
            }
            VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
                ForEach(preview.items) { item in
                    revisionRow(item)
                }
            }
            footer
        }
        .padding(FachuanSpacing.md)
        .background(
            FachuanColor.card.opacity(0.6),
            in: RoundedRectangle(cornerRadius: FachuanRadius.card)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border.opacity(0.7), lineWidth: 1)
        )
    }

    private var header: some View {
        HStack(alignment: .center, spacing: FachuanSpacing.sm) {
            Text("候选稿")
                .font(FachuanType.title)
                .foregroundStyle(FachuanColor.foreground)
            Text("第 \(preview.draftRevision) 版")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .padding(.horizontal, FachuanSpacing.sm)
                .padding(.vertical, 2)
                .background(FachuanColor.muted, in: Capsule())
            Spacer()
            Text(anchorLabel)
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(1)
        }
    }

    private var anchorLabel: String {
        if preview.hasFileAnchor, let documentKey = preview.documentKey,
           let baseVersion = preview.baseVersion {
            return "文件 \(documentKey) · 基线 \(baseVersion)"
        }
        return "独立新稿 · 仅预览/复制/另存"
    }

    private var toolbar: some View {
        HStack(spacing: FachuanSpacing.sm) {
            Button("撤回") { onUndo?() }
                .disabled(!isUndoEnabled)
                .accessibilityIdentifier("draft.undo")
            Button("重做") { onRedo?() }
                .disabled(!isRedoEnabled)
                .accessibilityIdentifier("draft.redo")
            Button(showsOriginalComparison ? "收起原件对照" : "原件对照") {
                showsOriginalComparison.toggle()
            }
            .accessibilityIdentifier("draft.compare")
            Spacer()
            Button("复制") { onCopy?(preview.candidate) }
                .disabled(!isCopyEnabled)
                .accessibilityIdentifier("draft.copy")
            Button("另存…") { onSaveAs?(preview.candidate) }
                .disabled(!isSaveAsEnabled)
                .accessibilityIdentifier("draft.saveAs")
            Button("导出 Word 红线修订稿") { onExportTrackedDocx?(preview) }
                .disabled(onExportTrackedDocx == nil || preview.hasConflicts)
                .accessibilityIdentifier("draft.exportTrackedDocx")
        }
        .font(FachuanType.small)
        .buttonStyle(.bordered)
    }

    @ViewBuilder
    private var candidateSection: some View {
        if showsOriginalComparison {
            let comparison = preview.comparison
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                Text("原件对照 · \(comparison.summaryText)")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                if let version = comparison.originalBaseVersion {
                    Text("左：原件 \(version) ｜ 右：候选第 \(comparison.documentRevision) 版")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                } else {
                    Text("原件（独立新稿，无文件基线） ｜ 候选第 \(comparison.documentRevision) 版")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
                if comparison.changedLineCount == 0 {
                    Text("候选稿与原件一致，没有应用任何改动。")
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                } else {
                    DiffView(lines: comparison.lines, filename: preview.documentKey ?? "候选稿")
                }
            }
        } else {
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                Text("候选稿预览（未决项沿用原文，未确认新增不插入）")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                Text(preview.candidate.isEmpty ? "（空）" : preview.candidate)
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.foreground)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(FachuanSpacing.sm)
                    .background(
                        FachuanColor.background,
                        in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                    )
            }
        }
    }

    private var conflictBanner: some View {
        HStack(alignment: .top, spacing: FachuanSpacing.xs) {
            Image(systemName: "exclamationmark.triangle.fill")
                .foregroundStyle(FachuanColor.statusRedFg)
                .accessibilityHidden(true)
            Text("有 \(preview.conflictCount) 条冲突，已阻断写回；冲突解决前不会应用，也不会修改原文件。")
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.statusRedFg)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(FachuanSpacing.sm)
        .background(
            FachuanColor.statusRedBg,
            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
        )
        .accessibilityIdentifier("draft.conflictBanner")
    }

    private func revisionRow(_ item: DraftRevisionItem) -> some View {
        let proposal = item.proposal
        return VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            HStack(alignment: .center, spacing: FachuanSpacing.xs) {
                Text(kindLabel(proposal.kind))
                    .font(FachuanType.micro)
                    .foregroundStyle(kindColor(proposal.kind))
                    .padding(.horizontal, FachuanSpacing.sm)
                    .padding(.vertical, 2)
                    .background(kindBackground(proposal.kind), in: Capsule())
                Text(stateLabel(item))
                    .font(FachuanType.micro)
                    .foregroundStyle(stateColor(item.state))
                    .padding(.horizontal, FachuanSpacing.sm)
                    .padding(.vertical, 2)
                    .background(stateBackground(item.state), in: Capsule())
                ForEach(proposal.relatedCiteNos, id: \.self) { citeNo in
                    Text("K\(citeNo)")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.statusBlueFg)
                        .padding(.horizontal, 4)
                        .padding(.vertical, 1)
                        .background(FachuanColor.statusBlueBg, in: Capsule())
                }
                Spacer()
                Button("采纳") {
                    onDecide?(proposal.stableID, .accepted)
                }
                .disabled(!canAccept(item))
                .accessibilityIdentifier("draft.item.\(proposal.stableID).accept")
                Button(proposal.kind == .insert ? "不添加" : "保留原文") {
                    onDecide?(proposal.stableID, .kept)
                }
                .disabled(!canKeep(item))
                .accessibilityIdentifier("draft.item.\(proposal.stableID).keep")
            }
            .font(FachuanType.small)
            .buttonStyle(.bordered)

            if !proposal.reason.isEmpty {
                Text(proposal.reason)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            if let conflict = item.conflict {
                Text(conflict.message)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.statusRedFg)
                    .accessibilityIdentifier("draft.item.\(proposal.stableID).conflict")
            }
            changeLines(item)
        }
        .padding(FachuanSpacing.sm)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            FachuanColor.background.opacity(0.7),
            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                .stroke(FachuanColor.border.opacity(0.7), lineWidth: 1)
        )
    }

    @ViewBuilder
    private func changeLines(_ item: DraftRevisionItem) -> some View {
        let proposal = item.proposal
        VStack(alignment: .leading, spacing: 2) {
            if proposal.kind != .insert, !proposal.original.isEmpty {
                HStack(alignment: .top, spacing: FachuanSpacing.xs) {
                    Text("-")
                        .foregroundStyle(FachuanColor.statusRedFg)
                    Text(proposal.original)
                        .foregroundStyle(FachuanColor.statusRedFg)
                        .textSelection(.enabled)
                }
                .font(FachuanType.meta.monospaced())
            }
            if !proposal.candidate.isEmpty {
                HStack(alignment: .top, spacing: FachuanSpacing.xs) {
                    Text("+")
                        .foregroundStyle(FachuanColor.statusGreenFg)
                    Text(proposal.candidate)
                        .foregroundStyle(FachuanColor.statusGreenFg)
                        .textSelection(.enabled)
                }
                .font(FachuanType.meta.monospaced())
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var footer: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            Text("采纳 \(preview.acceptedCount) · 保留 \(preview.keptCount) · 未决 \(preview.pendingCount) · 冲突 \(preview.conflictCount)")
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
            if preview.isStandalone {
                Text("独立新稿仅支持预览、复制或显式另存，不会写回任何原文件。")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
            } else {
                Text("本页只改变候选稿；写回原文件是独立的受控步骤。")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
        }
    }

    private func kindLabel(_ kind: RevisionProposal.Kind) -> String {
        switch kind {
        case .replace: return "替换"
        case .insert: return "新增"
        case .conflict: return "冲突"
        }
    }

    private func kindColor(_ kind: RevisionProposal.Kind) -> Color {
        switch kind {
        case .replace: return FachuanColor.statusBlueFg
        case .insert: return FachuanColor.statusGreenFg
        case .conflict: return FachuanColor.statusRedFg
        }
    }

    private func kindBackground(_ kind: RevisionProposal.Kind) -> Color {
        switch kind {
        case .replace: return FachuanColor.statusBlueBg
        case .insert: return FachuanColor.statusGreenBg
        case .conflict: return FachuanColor.statusRedBg
        }
    }

    private func stateLabel(_ item: DraftRevisionItem) -> String {
        switch item.state {
        case .pending: return "未决"
        case .accepted: return "已采纳"
        case .kept: return "保留原文"
        case .conflict: return "冲突"
        }
    }

    private func stateColor(_ state: RevisionProposal.Decision) -> Color {
        switch state {
        case .pending: return FachuanColor.statusYellowFg
        case .accepted: return FachuanColor.statusGreenFg
        case .kept: return FachuanColor.mutedForeground
        case .conflict: return FachuanColor.statusRedFg
        }
    }

    private func stateBackground(_ state: RevisionProposal.Decision) -> Color {
        switch state {
        case .pending: return FachuanColor.statusYellowBg
        case .accepted: return FachuanColor.statusGreenBg
        case .kept: return FachuanColor.muted
        case .conflict: return FachuanColor.statusRedBg
        }
    }
}

#Preview("候选稿") {
    let proposals = [
        RevisionProposal(
            stableID: "p1",
            documentVersion: 1,
            anchor: .snippet("货款以货物交付之日起算"),
            original: "货款以货物交付之日起算",
            candidate: "货款以签收单载明的签收之日起算",
            reason: "明确起算凭证",
            relatedCiteNos: [2],
            kind: .replace
        ),
        RevisionProposal(
            stableID: "p2",
            documentVersion: 1,
            anchor: .after("合同第一条：货款以货物交付之日起算。"),
            original: "",
            candidate: "\n合同第一条附注：签收仅证明交付数量，验收以验收单为准。",
            reason: "区分签收与验收",
            relatedCiteNos: [2],
            kind: .insert
        ),
    ]
    var artifact = DraftArtifact(
        artifactID: "preview-demo",
        original: "合同第一条：货款以货物交付之日起算。\n合同第二条：逾期交付按日计付违约金。",
        revisions: proposals
    )
    artifact.accept("p1")
    return DraftPreviewView(
        preview: artifact.mergedPreview(),
        onDecide: { id, decision in
            if decision == .accepted { artifact.accept(id) } else { artifact.keep(id) }
        },
        onUndo: { _ = artifact.undoDecision() },
        onRedo: { _ = artifact.redoDecision() },
        onCopy: { _ in },
        onSaveAs: { _ in }
    )
    .padding()
    .background(FachuanColor.background)
}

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
    /// C3：按可信 `(ownerKind, ownerId, subpath)` 拉取原件字节供 PDFKit / QuickLook 预览。
    public let onLoadFolderFile: ((String, Int, String) async throws -> DownloadedFolderFile)?
    /// C3：本机核验记录（支持 / 不支持 / 需补证），明确标记「仅本机未同步」。
    public let verificationRecords: [EvidenceVerificationRecord]
    public let onRecordVerification: ((VerificationDecision, String) -> Void)?
    /// C4：候选稿预览（逐条采纳 / 保留原文 / 撤回 / 重做）。
    public let draftPreview: DraftPreview?
    public let onDraftDecide: ((String, RevisionProposal.Decision) -> Void)?
    public let onDraftUndo: (() -> Void)?
    public let onDraftRedo: (() -> Void)?
    /// C5：显式触发受控写回确认面板（写回默认关闭）。
    public let writeBackEnabled: Bool
    public let onRequestWriteBack: (() -> Void)?
    public let onRequestStructuredWriteBack: ((WorkspaceWriteBackRequest) -> Void)?
    /// 在 Web 标签打开对应合同/案件页面。
    public let onOpenInWeb: (() -> Void)?
    /// C6：当前选中文件的版本时间线状态（nil = 还没绑定时不显示面板）。
    public let snapshotTimeline: SnapshotTimelineState?
    public let onSnapshotAnchorChange: (((ownerKind: String, ownerId: Int, subpath: String)?) -> Void)?
    public let onTimelineRefresh: (() -> Void)?
    public let onTimelineSelect: ((Int?) -> Void)?
    public let onTimelineCompare: ((Int) -> Void)?
    public let onTimelineRestore: ((Int) -> Void)?

    @State private var loadedFile: DownloadedFolderFile?
    @State private var isLoadingFile = false
    @State private var fileLoadError: String?
    @State private var loadedFileKey: String?
    @State private var draftSaveNotice: String?
    /// 每次点「在原件中定位」递增，驱动 PDF 预览重新跳到锚点位置。
    @State private var locateRequest = 0
    @Environment(\.fachuanPrivacyShielded) private var fachuanPrivacyShielded

    public init(
        state: WindowWorkspaceState,
        bodyState: WorkspaceBodyState,
        onSelectTab: @escaping (WorkspaceTab) -> Void,
        onClose: @escaping () -> Void,
        onEditDraft: ((String) -> Void)? = nil,
        evidenceScope: SessionScope? = nil,
        onQuoteEvidence: ((SelectionQuote) -> Void)? = nil,
        onInsertExcerpt: ((String) -> Void)? = nil,
        sourceCitation: Citation? = nil,
        onLoadFolderFile: ((String, Int, String) async throws -> DownloadedFolderFile)? = nil,
        verificationRecords: [EvidenceVerificationRecord] = [],
        onRecordVerification: ((VerificationDecision, String) -> Void)? = nil,
        draftPreview: DraftPreview? = nil,
        onDraftDecide: ((String, RevisionProposal.Decision) -> Void)? = nil,
        onDraftUndo: (() -> Void)? = nil,
        onDraftRedo: (() -> Void)? = nil,
        writeBackEnabled: Bool = false,
        onRequestWriteBack: (() -> Void)? = nil,
        onRequestStructuredWriteBack: ((WorkspaceWriteBackRequest) -> Void)? = nil,
        onOpenInWeb: (() -> Void)? = nil,
        snapshotTimeline: SnapshotTimelineState? = nil,
        onSnapshotAnchorChange: (((ownerKind: String, ownerId: Int, subpath: String)?) -> Void)? = nil,
        onTimelineRefresh: (() -> Void)? = nil,
        onTimelineSelect: ((Int?) -> Void)? = nil,
        onTimelineCompare: ((Int) -> Void)? = nil,
        onTimelineRestore: ((Int) -> Void)? = nil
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
        self.onLoadFolderFile = onLoadFolderFile
        self.verificationRecords = verificationRecords
        self.onRecordVerification = onRecordVerification
        self.draftPreview = draftPreview
        self.onDraftDecide = onDraftDecide
        self.onDraftUndo = onDraftUndo
        self.onDraftRedo = onDraftRedo
        self.writeBackEnabled = writeBackEnabled
        self.onRequestWriteBack = onRequestWriteBack
        self.onRequestStructuredWriteBack = onRequestStructuredWriteBack
        self.onOpenInWeb = onOpenInWeb
        self.snapshotTimeline = snapshotTimeline
        self.onSnapshotAnchorChange = onSnapshotAnchorChange
        self.onTimelineRefresh = onTimelineRefresh
        self.onTimelineSelect = onTimelineSelect
        self.onTimelineCompare = onTimelineCompare
        self.onTimelineRestore = onTimelineRestore
    }

    public var body: some View {
        if state.isOpen, let selection = state.selection {
            let anchor = trustedFileAnchor
            let anchorKey = anchor.map(fileAnchorKey)
            VStack(alignment: .leading, spacing: 0) {
                header(selection)
                Divider().overlay(FachuanColor.border)
                tabBar(selection)
                Divider().overlay(FachuanColor.border)
                content(selection)
            }
            .background(FachuanColor.card)
            .accessibilityIdentifier("workspace.inspector")
            .task(id: anchorKey) {
                onSnapshotAnchorChange?(anchor)
            }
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

    private var trustedFileAnchor: (ownerKind: String, ownerId: Int, subpath: String)? {
        if case .document(let key) = state.selection?.target, key.isValid {
            return (key.ownerKind == .caseGroup ? "case" : "contract", key.ownerID, key.subpath)
        }
        guard let scope = evidenceScope, scope.kind != .chat, let refId = scope.refId, refId > 0 else {
            return nil
        }
        let candidateSubpath = DocumentKey.trustedSubpath(draftPreview?.documentKey)
            ?? DocumentKey.trustedSubpath(state.currentRevision?.subpath)
            ?? DocumentKey.trustedSubpath(state.currentRevision?.filename)
            ?? DocumentKey.trustedSubpath(sourceCitation?.name)
        guard let subpath = candidateSubpath, subpath.contains(".") else {
            return nil
        }
        return (scope.kind == .caseGroup ? "case" : "contract", refId, subpath)
    }

    private func fileAnchorKey(_ anchor: (ownerKind: String, ownerId: Int, subpath: String)) -> String {
        "\(anchor.ownerKind):\(anchor.ownerId):\(anchor.subpath)"
    }
    @ViewBuilder
    private func originalTab(_ selection: WorkspaceSelection) -> some View {
        let anchor = trustedFileAnchor
        let currentKey = anchor.map(fileAnchorKey)
        let evidenceAnchor = evidencePageAnchor
        ScrollView {
            VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
                if case .citation = selection.target {
                    EvidencePreviewView(
                        layer: loadedFile != nil && loadedFileKey == currentKey ? .authorizedFolderFile : .citationSnapshot,
                        state: loadedFile != nil && loadedFileKey == currentKey
                            ? .currentFileUnverifiedVersion
                            : (bodyState.isMissing ? .noExcerpt : .excerptOnly),
                        sourceName: targetTitle,
                        excerpt: bodyState.text,
                        anchor: evidenceAnchor,
                        records: verificationRecords,
                        onRecord: onRecordVerification,
                        onLocate: locateAction(anchor: anchor, currentKey: currentKey, evidenceAnchor: evidenceAnchor)
                    )
                    citationActions
                } else {
                    Text(loadedFile != nil && loadedFileKey == currentKey ? "已打开原件（只读；未确认与引用版本一致）" : "原件尚未打开，可点击下方按钮读取。")
                        .font(FachuanType.small)
                        .foregroundStyle(FachuanColor.mutedForeground)
                    if let text = bodyState.text {
                        Text(text).font(FachuanType.body).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                    }
                }

                if let anchor, let onLoadFolderFile {
                    HStack(spacing: FachuanSpacing.sm) {
                        Button(isLoadingFile ? "正在读取原件…" : (loadedFileKey == currentKey && loadedFile != nil ? "重新读取原件" : "打开原件（PDF / Quick Look）")) {
                            loadOriginalFile(anchor: anchor, loader: onLoadFolderFile)
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                        .disabled(isLoadingFile)
                        if let onOpenInWeb {
                            Button("在 Web 打开") { onOpenInWeb() }
                                .buttonStyle(.borderless)
                                .controlSize(.small)
                        }
                    }
                }
                LocalWordEditActionHost(anchor: anchor, accountIdentifier: state.account.identifier, loadedFile: loadedFileKey == currentKey ? loadedFile : nil, baseVersion: draftPreview?.baseVersion)
                WorkspacePowerActionStrip(loadedFile: loadedFileKey == currentKey ? loadedFile : nil)

                if let fileLoadError {
                    Text(fileLoadError)
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.statusRedFg)
                }

                if let loadedFile, loadedFileKey == currentKey {
                    NativeFilePreviewView(
                        file: loadedFile,
                        searchQuery: bodyState.text ?? sourceCitation?.text,
                        pageAnchor: evidenceAnchor,
                        locateRequest: locateRequest,
                        visionAccount: state.account,
                        onQuoteVisionText: onInsertExcerpt
                    )
                    .frame(minHeight: 340).modifier(WorkspaceSpaceQuickLookModifier(file: loadedFile))
                }

                if let snapshotTimeline, anchor != nil {
                    SnapshotTimelineView(
                        state: snapshotTimeline,
                        onRefresh: onTimelineRefresh,
                        onSelect: onTimelineSelect,
                        onCompare: onTimelineCompare,
                        onRestore: onTimelineRestore,
                        onOpenInWeb: onOpenInWeb
                    )
                }
            }
            .padding(FachuanSpacing.sm)
        }
        .onChange(of: currentKey) { _, next in
            if loadedFileKey != next {
                loadedFile = nil
                fileLoadError = nil
                loadedFileKey = nil
                locateRequest = 0
            }
        }
    }
    /// 点「在原件中定位」：原件未打开时先读取，已打开时只递增定位令牌让 PDF 重新跳转。
    private func locateAction(
        anchor: (ownerKind: String, ownerId: Int, subpath: String)?,
        currentKey: String?,
        evidenceAnchor: EvidencePageAnchor
    ) -> (() -> Void)? {
        guard evidenceAnchor.isLocatable, let anchor, let onLoadFolderFile else { return nil }
        return {
            locateRequest &+= 1
            if loadedFile == nil || loadedFileKey != currentKey {
                loadOriginalFile(anchor: anchor, loader: onLoadFolderFile)
            }
        }
    }

    private func loadOriginalFile(
        anchor: (ownerKind: String, ownerId: Int, subpath: String),
        loader: @escaping (String, Int, String) async throws -> DownloadedFolderFile
    ) {
        let key = fileAnchorKey(anchor)
        isLoadingFile = true
        fileLoadError = nil
        Task { @MainActor in
            do {
                let file = try await loader(anchor.ownerKind, anchor.ownerId, anchor.subpath)
                guard trustedFileAnchor.map(fileAnchorKey) == key else { return }
                loadedFile = file
                loadedFileKey = key
                isLoadingFile = false
            } catch {
                guard trustedFileAnchor.map(fileAnchorKey) == key else { return }
                fileLoadError = "读取原件失败：\(error.localizedDescription)"
                isLoadingFile = false
            }
        }
    }
    /// C2：成果区里的引用动作。引用载荷带可信归属+路径且目标匹配时才能组成选段，
    /// 否则只能显式作为文字摘录插入或复制，不伪造结构化引用。
    /// 按钮实现统一在 `EvidenceActionBar`（与证据卡 `EvidenceView` 共用）。
    @ViewBuilder
    private var citationActions: some View {
        let quoteResult = EvidenceModel.buildSelectionQuote(evidence: citationEvidence, scope: evidenceScope)
        EvidenceActionBar(
            quote: quoteResult.quote,
            excerpt: bodyState.text ?? sourceCitation?.text,
            onQuote: onQuoteEvidence,
            onInsertExcerpt: onInsertExcerpt,
            onCopy: { fachuanCopy($0) }
        )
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

    /// 引用节选优先取本轮保存的正文，其次回退到引用载荷。
    private var evidenceExcerpt: String? {
        if let text = bodyState.text, !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return text
        }
        return sourceCitation?.text
    }

    /// 把 `Citation` 交给纯函数 `EvidenceVerifier.pageAnchor`：
    /// 没有可核验的版本/页映射时，contract 等类型只会落到按节选查找，不伪造物理页。
    var evidencePageAnchor: EvidencePageAnchor {
        EvidenceVerifier.pageAnchor(
            kind: sourceCitation?.kind ?? "",
            page: sourceCitation?.page,
            excerpt: evidenceExcerpt,
            citationVersion: nil,
            verifiedVersion: nil,
            pageMappingMatches: false
        )
    }

    private var hasWriteBackHandler: Bool {
        onRequestStructuredWriteBack != nil || onRequestWriteBack != nil
    }

    private func triggerWriteBackReview() {
        if let onRequestStructuredWriteBack {
            onRequestStructuredWriteBack(buildWriteBackRequest())
        } else {
            onRequestWriteBack?()
        }
    }

    private func buildWriteBackRequest() -> WorkspaceWriteBackRequest {
        let anchor = trustedFileAnchor
        let currentKey = anchor.map(fileAnchorKey)
        let loadedMtime: Double? = {
            if let loadedFile, loadedFileKey == currentKey {
                return DocWriteTimestampParser.parseEpochSeconds(loadedFile.lastModified)
            }
            if case .document(let key) = state.selection?.target {
                return DocWriteTimestampParser.parseEpochSeconds(key.baseVersion)
            }
            return DocWriteTimestampParser.parseEpochSeconds(draftPreview?.baseVersion)
        }()
        let draftText = state.currentDraft?.text ?? draftPreview?.candidate ?? ""
        if let preview = draftPreview {
            let patches: [DocApplyBatchRequest.Patch] = preview.items.compactMap { item in
                guard item.isApplied else { return nil }
                let orig = item.proposal.original.trimmingCharacters(in: .whitespacesAndNewlines)
                let cand = item.proposal.candidate.trimmingCharacters(in: .whitespacesAndNewlines)
                guard !orig.isEmpty, !cand.isEmpty else { return nil }
                return DocApplyBatchRequest.Patch(selection: item.proposal.original, suggested: item.proposal.candidate)
            }
            return WorkspaceWriteBackRequest(
                ownerKind: anchor?.ownerKind ?? "",
                ownerID: anchor?.ownerId ?? 0,
                subpath: anchor?.subpath ?? "",
                baseMtime: loadedMtime,
                candidateVersion: patches.isEmpty ? nil : preview.draftRevision,
                adoptedCount: patches.count,
                unadoptedCount: preview.pendingCount + preview.keptCount,
                conflictCount: preview.conflictCount,
                diffSummary: patches.isEmpty
                    ? "尚未采纳任何可定位修订（请先在「修订」页逐条点采纳；独立新稿请直接复制或另存）"
                    : preview.comparison.summaryText,
                patches: patches,
                draftText: draftText
            )
        }
        if let rewrite = state.currentRevision,
           !rewrite.original.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
           !rewrite.replacement.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return WorkspaceWriteBackRequest(
                ownerKind: anchor?.ownerKind ?? "",
                ownerID: anchor?.ownerId ?? 0,
                subpath: anchor?.subpath ?? "",
                baseMtime: loadedMtime,
                candidateVersion: 1,
                adoptedCount: 1,
                unadoptedCount: 0,
                conflictCount: 0,
                diffSummary: "单段工具改写候选（原片段 → 改写建议）",
                patches: [DocApplyBatchRequest.Patch(selection: rewrite.original, suggested: rewrite.replacement)],
                draftText: draftText
            )
        }
        return WorkspaceWriteBackRequest(
            ownerKind: anchor?.ownerKind ?? "",
            ownerID: anchor?.ownerId ?? 0,
            subpath: anchor?.subpath ?? "",
            baseMtime: loadedMtime,
            candidateVersion: nil,
            adoptedCount: 0,
            unadoptedCount: 0,
            conflictCount: 0,
            diffSummary: "当前草稿无原文定位锚点，仅支持预览/复制/另存，不能直接覆写原 DOCX。",
            patches: [],
            draftText: draftText
        )
    }

    private var revisionTab: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
                if let draftPreview {
                    if hasWriteBackHandler {
                        HStack {
                            Spacer(minLength: 0)
                            Button(writeBackEnabled ? "审阅并写回原 DOCX…" : "写回已关闭（设置中开启）") {
                                triggerWriteBackReview()
                            }
                            .buttonStyle(.bordered)
                            .controlSize(.mini)
                        }
                    }
                    DraftPreviewView(
                        preview: draftPreview,
                        onDecide: onDraftDecide,
                        onUndo: onDraftUndo,
                        onRedo: onDraftRedo,
                        onCopy: { fachuanCopy($0) },
                        onSaveAs: { text in
                            let name = fachuanDraftSaveName(documentKey: draftPreview.documentKey, draftRevision: draftPreview.draftRevision)
                            draftSaveNotice = fachuanSaveText(text, suggestedName: name).map { "已另存为 \($0)（不覆盖原文件）" } ?? "已取消另存"
                        },
                        onExportTrackedDocx: { draftSaveNotice = fachuanExportTrackedDocx($0, isPrivacyShielded: fachuanPrivacyShielded) }
                    )
                    if let draftSaveNotice {
                        Text(draftSaveNotice)
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .accessibilityIdentifier("workspace.draft.saveNotice")
                    }
                } else if let rewrite = state.currentRevision {
                    HStack {
                        Text("修订来自工具调用参数，仅作解释，不自动写回。")
                            .font(FachuanType.small)
                            .foregroundStyle(FachuanColor.mutedForeground)
                        Spacer(minLength: 0)
                        if hasWriteBackHandler {
                            Button(writeBackEnabled ? "审阅并写回原 DOCX…" : "写回已关闭（设置中开启）") {
                                triggerWriteBackReview()
                            }
                            .buttonStyle(.bordered)
                            .controlSize(.mini)
                        }
                    }
                    DiffView(original: rewrite.original, replacement: rewrite.replacement, filename: rewrite.filename)
                } else {
                    Text("当前没有待审修订。可在助手回复的「…」菜单选择「生成候选稿」，或点击工具改写行的修订差异。")
                        .font(FachuanType.small)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
            }
            .padding(FachuanSpacing.md)
        }
    }

    private var draftTab: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            HStack {
                Text("候选稿（本地草稿，仅预览 / 复制 / 另存）")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                Spacer(minLength: 0)
                if hasWriteBackHandler {
                    Button(writeBackEnabled ? "审阅并写回原 DOCX…" : "写回已关闭（设置中开启）") {
                        triggerWriteBackReview()
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.mini)
                    .disabled(state.currentDraft?.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ?? true)
                }
            }
            if let edit = onEditDraft, let draft = state.currentDraft {
                TextEditor(text: Binding(get: { draft.text }, set: { edit($0) }))
                    .font(FachuanType.body)
                    .frame(minHeight: 180)
                    .accessibilityIdentifier("workspace.draft.editor")
            } else if let draft = state.currentDraft {
                ScrollView { Text(draft.text).font(FachuanType.body).textSelection(.enabled) }
            } else {
                Text("暂无草稿正文。可在助手回复的「…」菜单选择「生成候选稿」。")
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            if let draft = state.currentDraft, !draft.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                HStack(spacing: FachuanSpacing.sm) {
                    Button("复制") { fachuanCopy(draft.text) }
                        .buttonStyle(.bordered)
                        .controlSize(.mini)
                    Button("另存…") {
                        let name = fachuanDraftSaveName(documentKey: draftPreview?.documentKey, draftRevision: Int(draft.revision))
                        draftSaveNotice = fachuanSaveText(draft.text, suggestedName: name).map { "已另存为 \($0)" } ?? "已取消另存"
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.mini)
                    Spacer(minLength: 0)
                }
                if let draftSaveNotice {
                    Text(draftSaveNotice)
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .accessibilityIdentifier("workspace.draft.saveNotice")
                }
            }
        }
        .padding(FachuanSpacing.md)
    }
}

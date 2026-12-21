import SwiftUI
import FachuanKit

/// 无回调禁用规则：所有外部动作都必须在没有回调时置灰，避免出现「点了没反应」的假按钮。
public enum ReviewSynthesisViewRules {
    public static func submitDisabled(
        onSubmit: (() -> Void)?,
        isSubmitting: Bool,
        job: SynthesisJobPresentation?,
        scopeBlockedReason: ReviewScopeBlockReason?,
        blockedReason: String?
    ) -> Bool {
        if onSubmit == nil { return true }
        if isSubmitting || (job?.isActive ?? false) { return true }
        if scopeBlockedReason != nil { return true }
        if let blockedReason, !blockedReason.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return true
        }
        return false
    }

    public static func cancelDisabled(
        onCancel: (() -> Void)?,
        job: SynthesisJobPresentation?,
        isCancelling: Bool
    ) -> Bool {
        guard onCancel != nil else { return true }
        guard let job, job.isActive, job.canCancel else { return true }
        return isCancelling
    }

    public static func configurationDisabled(job: SynthesisJobPresentation?, isSubmitting: Bool) -> Bool {
        isSubmitting || (job?.isActive ?? false)
    }

    public static func laneJumpDisabled(onOpenLane: ((String) -> Void)?) -> Bool {
        onOpenLane == nil
    }

    public static func adoptDisabled(callback: (() -> Void)?, isSubmitting: Bool) -> Bool {
        callback == nil || isSubmitting
    }

    public static func noteDisabled(onChange: ((String) -> Void)?, isSubmitting: Bool) -> Bool {
        onChange == nil || isSubmitting
    }
}

/// 一轮多答下方的评审 / 综合 / 采纳区（纯值驱动，不直接依赖任何 Observable 模型）。
///
/// 视图只消费值：评审范围、服务端选项、评审结果与分歧、综合状态、未纳入栏、采纳说明；
/// 所有动作通过可选闭包注入，回调为空时对应控件禁用。
public struct ReviewSynthesisView: View {
    public let scope: ReviewScope?
    public let scopeBlockedReason: ReviewScopeBlockReason?
    public let options: ReviewOptions?
    public let optionsError: String?
    public let review: ReviewPresentation?
    public let reviewError: String?
    public let reviewIsRunning: Bool
    public let synthesisJob: SynthesisJobPresentation?
    public let synthesis: SynthesisPresentation?
    public let synthesisError: String?
    public let submissionNotice: String?
    public let synthesisBlockedReason: String?
    public let isSubmittingSynthesis: Bool
    public let isCancellingSynthesis: Bool
    public let withReview: Bool
    public let selectedKind: String
    public let availableKinds: [String]
    public let selectedModel: String
    public let availableModels: [String]?
    public let adoption: AdoptionPresentation?
    public let adoptionNote: String
    public let adoptionIsSubmitting: Bool
    public let adoptionError: String?
    public let canRunReview: Bool

    public let onRunReview: (() -> Void)?
    public let onSubmitSynthesis: (() -> Void)?
    public let onCancelSynthesis: (() -> Void)?
    public let onToggleReview: ((Bool) -> Void)?
    public let onSelectKind: ((String) -> Void)?
    public let onSelectModel: ((String) -> Void)?
    public let onOpenLane: ((String) -> Void)?
    public let onAdoptLane: ((String) -> Void)?
    public let onAdoptMerged: (() -> Void)?
    public let onAdoptionNoteChange: ((String) -> Void)?

    @State private var openLane: String?

    public init(
        scope: ReviewScope? = nil,
        scopeBlockedReason: ReviewScopeBlockReason? = nil,
        options: ReviewOptions? = nil,
        optionsError: String? = nil,
        review: ReviewPresentation? = nil,
        reviewError: String? = nil,
        reviewIsRunning: Bool = false,
        synthesisJob: SynthesisJobPresentation? = nil,
        synthesis: SynthesisPresentation? = nil,
        synthesisError: String? = nil,
        submissionNotice: String? = nil,
        synthesisBlockedReason: String? = nil,
        isSubmittingSynthesis: Bool = false,
        isCancellingSynthesis: Bool = false,
        withReview: Bool = true,
        selectedKind: String = "pi",
        availableKinds: [String] = ["pi"],
        selectedModel: String = "",
        availableModels: [String]? = nil,
        adoption: AdoptionPresentation? = nil,
        adoptionNote: String = "",
        adoptionIsSubmitting: Bool = false,
        adoptionError: String? = nil,
        canRunReview: Bool = false,
        onRunReview: (() -> Void)? = nil,
        onSubmitSynthesis: (() -> Void)? = nil,
        onCancelSynthesis: (() -> Void)? = nil,
        onToggleReview: ((Bool) -> Void)? = nil,
        onSelectKind: ((String) -> Void)? = nil,
        onSelectModel: ((String) -> Void)? = nil,
        onOpenLane: ((String) -> Void)? = nil,
        onAdoptLane: ((String) -> Void)? = nil,
        onAdoptMerged: (() -> Void)? = nil,
        onAdoptionNoteChange: ((String) -> Void)? = nil
    ) {
        self.scope = scope
        self.scopeBlockedReason = scopeBlockedReason
        self.options = options
        self.optionsError = optionsError
        self.review = review
        self.reviewError = reviewError
        self.reviewIsRunning = reviewIsRunning
        self.synthesisJob = synthesisJob
        self.synthesis = synthesis
        self.synthesisError = synthesisError
        self.submissionNotice = submissionNotice
        self.synthesisBlockedReason = synthesisBlockedReason
        self.isSubmittingSynthesis = isSubmittingSynthesis
        self.isCancellingSynthesis = isCancellingSynthesis
        self.withReview = withReview
        self.selectedKind = selectedKind
        self.availableKinds = availableKinds
        self.selectedModel = selectedModel
        self.availableModels = availableModels
        self.adoption = adoption
        self.adoptionNote = adoptionNote
        self.adoptionIsSubmitting = adoptionIsSubmitting
        self.adoptionError = adoptionError
        self.canRunReview = canRunReview
        self.onRunReview = onRunReview
        self.onSubmitSynthesis = onSubmitSynthesis
        self.onCancelSynthesis = onCancelSynthesis
        self.onToggleReview = onToggleReview
        self.onSelectKind = onSelectKind
        self.onSelectModel = onSelectModel
        self.onOpenLane = onOpenLane
        self.onAdoptLane = onAdoptLane
        self.onAdoptMerged = onAdoptMerged
        self.onAdoptionNoteChange = onAdoptionNoteChange
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            scopeSection
            optionsSection
            synthesisToolbar
            synthesisStatus
            if let review {
                reviewCard(review)
            }
            if let synthesis, synthesis.isRenderable {
                synthesisCard(synthesis)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .font(FachuanType.small)
    }

    // MARK: - Scope / options

    private var scopeSection: some View {
        Group {
            if let scopeBlockedReason {
                Text(scopeBlockedReason.displayText)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.statusYellowFg)
            } else if let scope {
                Text("评审范围：第 \(scope.turn.value) 轮 · 参与栏：\(scope.agents.map(ReviewSynthesisAgentLabel.label(for:)).joined(separator: "、"))")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
            } else {
                Text("评审范围尚未确认（需要服务端的权威轮次映射）")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
        }
        .accessibilityIdentifier("review-synthesis-scope")
    }

    private var optionsSection: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            if let options {
                Text("评分标准：\(options.rubricIds.isEmpty ? "无" : options.rubricIds.joined(separator: "、")) · 最多 \(options.maxLanes) 栏")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                Text("评审模型：\(options.judgeModels.isEmpty ? "平台无可用评审模型" : options.judgeModels.joined(separator: "、"))")
                    .font(FachuanType.meta)
                    .foregroundStyle(options.judgeModels.isEmpty ? FachuanColor.statusYellowFg : FachuanColor.mutedForeground)
            } else if let optionsError {
                Text("读取评审选项失败：\(optionsError)")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.statusYellowFg)
            } else {
                Text("评审选项尚未从服务端加载")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
        }
        .accessibilityIdentifier("review-synthesis-options")
    }

    // MARK: - Toolbar

    private var configurationLocked: Bool {
        ReviewSynthesisViewRules.configurationDisabled(job: synthesisJob, isSubmitting: isSubmittingSynthesis)
    }

    private var runButtonTitle: String {
        if isSubmittingSynthesis { return "提交中…" }
        if let job = synthesisJob, job.isActive { return job.progressText }
        if synthesis != nil { return "重新生成" }
        return "生成综合结论"
    }

    private var synthesisToolbar: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .center, spacing: FachuanSpacing.sm) {
                    runButton
                    if onRunReview != nil { reviewOnlyButton }
                    if synthesisJob?.isActive == true { cancelButton }
                    Spacer(minLength: 0)
                    configurationControls
                }
                VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
                    HStack(spacing: FachuanSpacing.sm) {
                        runButton
                        if onRunReview != nil { reviewOnlyButton }
                        if synthesisJob?.isActive == true { cancelButton }
                    }
                    configurationControls
                }
            }
        }
    }

    private var runButton: some View {
        Button(action: { onSubmitSynthesis?() }) {
            Text(runButtonTitle)
                .font(FachuanType.small.weight(.medium))
        }
        .buttonStyle(.borderedProminent)
        .controlSize(.small)
        .disabled(ReviewSynthesisViewRules.submitDisabled(
            onSubmit: onSubmitSynthesis,
            isSubmitting: isSubmittingSynthesis,
            job: synthesisJob,
            scopeBlockedReason: scopeBlockedReason,
            blockedReason: synthesisBlockedReason
        ))
        .accessibilityIdentifier("review-synthesis-submit")
    }

    private var cancelButton: some View {
        Button("取消") { onCancelSynthesis?() }
            .font(FachuanType.small)
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(ReviewSynthesisViewRules.cancelDisabled(
                onCancel: onCancelSynthesis,
                job: synthesisJob,
                isCancelling: isCancellingSynthesis
            ))
            .accessibilityIdentifier("review-synthesis-cancel")
    }

    private var reviewOnlyButton: some View {
        Button(reviewIsRunning ? "评审中…" : "仅跑评审") { onRunReview?() }
            .font(FachuanType.small)
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(onRunReview == nil || !canRunReview || reviewIsRunning || configurationLocked)
            .accessibilityIdentifier("review-only-run")
    }

    private var configurationControls: some View {
        HStack(spacing: FachuanSpacing.sm) {
            if !availableKinds.isEmpty {
                Picker("执行", selection: Binding(
                    get: { selectedKind },
                    set: { next in onSelectKind?(next) }
                )) {
                    ForEach(availableKinds, id: \.self) { kindOption in
                        Text(ReviewSynthesisAgentLabel.label(for: kindOption)).tag(kindOption)
                    }
                }
                .labelsHidden()
                .controlSize(.small)
                .disabled(configurationLocked || onSelectKind == nil)
                .accessibilityIdentifier("review-synthesis-kind")
            } else if !selectedKind.isEmpty {
                Text("执行：\(ReviewSynthesisAgentLabel.label(for: selectedKind))")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }

            Picker("模型", selection: Binding(
                get: { selectedModel },
                set: { next in onSelectModel?(next) }
            )) {
                Text("自动").tag("")
                ForEach(modelOptions, id: \.self) { modelOption in
                    Text(modelOption).tag(modelOption)
                }
            }
            .labelsHidden()
            .controlSize(.small)
            .disabled(configurationLocked || onSelectModel == nil)
            .accessibilityIdentifier("review-synthesis-model")

            Toggle("先评审", isOn: Binding(
                get: { withReview },
                set: { next in onToggleReview?(next) }
            ))
            .controlSize(.small)
            .font(FachuanType.small)
            .disabled(configurationLocked || onToggleReview == nil)
            .help("先跑一轮评分标准评审（约 5 万 token），把评分与共识/分歧作为综合的取舍依据")
            .accessibilityIdentifier("review-synthesis-with-review")
        }
    }

    private var modelOptions: [String] {
        var seen = Set<String>()
        var out: [String] = []
        for item in availableModels ?? [] where seen.insert(item).inserted {
            out.append(item)
        }
        return out
    }

    // MARK: - Status

    @ViewBuilder
    private var synthesisStatus: some View {
        if let synthesisBlockedReason, !synthesisBlockedReason.isEmpty {
            Text(synthesisBlockedReason)
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.statusYellowFg)
                .accessibilityIdentifier("review-synthesis-blocked")
        }
        if let options, options.judgeModels.isEmpty, withReview {
            Text("平台无可用评审模型，请关闭「先评审」或联系管理员配置")
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.statusYellowFg)
        }
        if let submissionNotice, !submissionNotice.isEmpty {
            Text(submissionNotice)
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.statusBlueFg)
                .accessibilityIdentifier("review-synthesis-reused")
        }
        if let job = synthesisJob {
            VStack(alignment: .leading, spacing: 2) {
                Text("综合状态：\(job.phaseText) · \(job.statusText)")
                    .font(FachuanType.meta)
                    .foregroundStyle(job.status == .failed ? FachuanColor.statusRedFg : FachuanColor.mutedForeground)
                    .accessibilityIdentifier("review-synthesis-status")
                if job.cancelRequested && job.isActive {
                    Text("已请求取消，等待后台停止（尚未取消）")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.statusYellowFg)
                }
                if job.phase == .finished && job.status == .succeeded, job.reviewEnabled {
                    Text("本次综合前已跑评审，完成后的评审结果可回读")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
                if !job.error.isEmpty {
                    Text("失败原因：\(job.error)")
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.statusRedFg)
                }
            }
        }
        if reviewIsRunning {
            Text("评审中…")
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
        }
        if let reviewError, !reviewError.isEmpty {
            Text("评审失败：\(reviewError)")
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.statusRedFg)
        }
        if let synthesisError, !synthesisError.isEmpty {
            Text("综合失败：\(synthesisError)")
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.statusRedFg)
        }
    }

    // MARK: - Review card

    private func reviewCard(_ review: ReviewPresentation) -> some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            HStack(alignment: .firstTextBaseline, spacing: FachuanSpacing.xs) {
                Text("评审")
                    .font(FachuanType.small.weight(.medium))
                    .foregroundStyle(FachuanColor.foreground)
                Text(review.headline.isEmpty ? "本轮评审没有给出一句话结论" : review.headline)
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(2)
                Spacer(minLength: 0)
            }
            if !review.stageNotice.isEmpty {
                Text(review.stageNotice)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            Text(review.scoreDisclaimer)
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityIdentifier("review-synthesis-score-disclaimer")

            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                ForEach(review.lanes) { lane in
                    laneRow(lane)
                }
            }

            clustersSection(review)

            if !review.disagreements.isEmpty {
                VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                    Text("分歧点（同一条评分项各栏判断相反）")
                        .font(FachuanType.meta.weight(.medium))
                        .foregroundStyle(FachuanColor.mutedForeground)
                    ForEach(review.disagreements) { pair in
                        disagreementView(pair)
                    }
                }
            }

            if !review.unverified.isEmpty {
                VStack(alignment: .leading, spacing: 2) {
                    Text(review.unverifiedNotice)
                        .font(FachuanType.meta.weight(.medium))
                        .foregroundStyle(FachuanColor.mutedForeground)
                    ForEach(review.unverified, id: \.self) { item in
                        Text("· \(item)")
                            .font(FachuanType.meta)
                            .foregroundStyle(FachuanColor.foreground)
                    }
                }
            }

            let extraLimits = review.limitations.filter {
                $0 != review.stageNotice && $0 != review.scoreDisclaimer
            }
            if !extraLimits.isEmpty {
                VStack(alignment: .leading, spacing: 2) {
                    ForEach(extraLimits, id: \.self) { item in
                        Text("限制：\(item)")
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                }
            }

            adoptionBar(lanes: review.lanes)
        }
        .padding(FachuanSpacing.sm)
        .background(FachuanColor.secondary.opacity(0.45), in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
        .accessibilityIdentifier("review-synthesis-review-card")
    }

    private func laneRow(_ lane: ReviewLanePresentation) -> some View {
        let isOpen = openLane == lane.lane
        return VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            HStack(alignment: .firstTextBaseline, spacing: FachuanSpacing.sm) {
                Text(lane.label)
                    .font(FachuanType.small.weight(.medium))
                    .foregroundStyle(FachuanColor.foreground)
                Text(lane.oneLine)
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(2)
                Spacer(minLength: 0)
                Button(lane.scoreText) {
                    openLane = isOpen ? nil : lane.lane
                }
                .font(FachuanType.meta.monospacedDigit())
                .buttonStyle(.plain)
                .foregroundStyle(FachuanColor.foreground.opacity(0.85))
                .help("点开看逐条评分项判定与 judge 引用的原文；\(lane.scoreDetail)")
                .accessibilityIdentifier("review-lane-score-\(lane.lane)")
            }
            if isOpen {
                Text(lane.scoreDetail)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                if lane.verdicts.isEmpty {
                    Text("该栏没有逐条判定")
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                } else {
                    VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                        ForEach(lane.verdicts) { verdict in
                            verdictRow(verdict)
                        }
                    }
                    .padding(.leading, FachuanSpacing.sm)
                    .overlay(alignment: .leading) {
                        Rectangle().fill(FachuanColor.border).frame(width: 2)
                    }
                }
            }
        }
    }

    private func verdictRow(_ verdict: ReviewVerdictPresentation) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(alignment: .firstTextBaseline, spacing: FachuanSpacing.xs) {
                Text(verdict.rubricId)
                    .font(FachuanType.micro.monospaced())
                    .foregroundStyle(FachuanColor.mutedForeground)
                Text(verdict.statusText)
                    .font(FachuanType.meta)
                    .foregroundStyle(verdictTone(verdict.met))
                if !verdict.judgeModel.isEmpty {
                    Text(verdict.judgeModel)
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
                if verdict.attempts > 1 {
                    Text("重试 \(verdict.attempts) 次")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
            }
            if !verdict.explanation.isEmpty {
                Text(verdict.explanation)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            if !verdict.evidenceQuote.isEmpty {
                Text("“\(verdict.evidenceQuote)”")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.foreground.opacity(0.8))
            }
        }
    }

    private func verdictTone(_ met: Bool?) -> Color {
        switch met {
        case .some(true): return FachuanColor.statusGreenFg
        case .some(false): return FachuanColor.destructive
        case .none: return FachuanColor.statusYellowFg
        }
    }

    @ViewBuilder
    private func clustersSection(_ review: ReviewPresentation) -> some View {
        if !review.clustersErrorText.isEmpty {
            VStack(alignment: .leading, spacing: 2) {
                Text("共识 / 分歧")
                    .font(FachuanType.meta.weight(.medium))
                    .foregroundStyle(FachuanColor.mutedForeground)
                Text(review.clustersErrorText)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.statusYellowFg)
                    .accessibilityIdentifier("review-clusters-error")
            }
        } else if !review.clusters.isEmpty {
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                Text("共识 / 分歧（同一立场的栏归为一簇）")
                    .font(FachuanType.meta.weight(.medium))
                    .foregroundStyle(FachuanColor.mutedForeground)
                ForEach(review.clusters) { cluster in
                    HStack(alignment: .firstTextBaseline, spacing: FachuanSpacing.xs) {
                        Text("\(cluster.titleText)：\(cluster.membersText)")
                            .font(FachuanType.meta)
                            .foregroundStyle(FachuanColor.foreground)
                        if cluster.isConsensus, cluster.emphasized, let representative = cluster.representativeLabel {
                            Text("代表 \(representative)")
                                .font(FachuanType.micro)
                                .foregroundStyle(FachuanColor.mutedForeground)
                        }
                    }
                    .padding(.horizontal, FachuanSpacing.sm)
                    .padding(.vertical, FachuanSpacing.xs)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(
                        cluster.emphasized ? FachuanColor.background.opacity(0.7) : FachuanColor.background.opacity(0.35),
                        in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                            .stroke(cluster.emphasized ? FachuanColor.foreground.opacity(0.3) : FachuanColor.border, lineWidth: 1)
                    )
                }
                if let tieNotice = review.clustersTieNotice {
                    Text(tieNotice)
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
            }
        }
    }

    private func disagreementView(_ pair: ReviewDisagreement) -> some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            Text(pair.rubricId)
                .font(FachuanType.micro.monospaced())
                .foregroundStyle(FachuanColor.mutedForeground)
            ForEach(pair.sides) { side in
                VStack(alignment: .leading, spacing: 2) {
                    Text("\(side.label) · \(side.metText)")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.statusRedFg)
                    if side.evidenceQuote.isEmpty {
                        Text("（judge 未附原文）")
                            .font(FachuanType.meta)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    } else {
                        Text("“\(side.evidenceQuote)”")
                            .font(FachuanType.meta)
                            .foregroundStyle(FachuanColor.foreground)
                    }
                }
                .padding(FachuanSpacing.xs)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(FachuanColor.background.opacity(0.6), in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
                .overlay(
                    RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                        .stroke(FachuanColor.border, lineWidth: 1)
                )
            }
        }
    }

    // MARK: - Adoption

    private func adoptionBar(lanes: [ReviewLanePresentation]) -> some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            Text("取舍记录（\(AdoptionPresentation.effectText)）")
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
            HStack(spacing: FachuanSpacing.xs) {
                ForEach(lanes) { lane in
                    Button("记录取舍：\(lane.label)") { onAdoptLane?(lane.lane) }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                        .disabled(ReviewSynthesisViewRules.adoptDisabled(
                            callback: onAdoptLane == nil ? nil : {},
                            isSubmitting: adoptionIsSubmitting
                        ))
                        .accessibilityIdentifier("review-adopt-\(lane.lane)")
                }
                Button("标为合并") { onAdoptMerged?() }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .disabled(ReviewSynthesisViewRules.adoptDisabled(
                        callback: onAdoptMerged,
                        isSubmitting: adoptionIsSubmitting
                    ))
                    .accessibilityIdentifier("review-adopt-merged")
            }
            TextField("理由（可选，留痕用）", text: Binding(
                get: { adoptionNote },
                set: { next in onAdoptionNoteChange?(next) }
            ))
            .textFieldStyle(.roundedBorder)
            .font(FachuanType.meta)
            .disabled(ReviewSynthesisViewRules.noteDisabled(
                onChange: onAdoptionNoteChange,
                isSubmitting: adoptionIsSubmitting
            ))
            .accessibilityIdentifier("review-adoption-note")
            if let adoption {
                Text(adoption.displayText)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityIdentifier("review-adoption-state")
            }
            if let adoptionError, !adoptionError.isEmpty {
                Text(adoptionError)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.destructive)
            }
        }
        .padding(.top, FachuanSpacing.xs)
        .overlay(alignment: .top) {
            Rectangle().fill(FachuanColor.border).frame(height: 1)
        }
    }

    // MARK: - Synthesis card

    private func synthesisCard(_ synthesis: SynthesisPresentation) -> some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            HStack(alignment: .firstTextBaseline, spacing: FachuanSpacing.sm) {
                Text("综合结论")
                    .font(FachuanType.small.weight(.medium))
                    .foregroundStyle(FachuanColor.foreground)
                if !synthesis.model.isEmpty {
                    Text(synthesis.model)
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(1)
                }
                if let tokenText = synthesis.tokenSummaryText {
                    Text(tokenText)
                        .font(FachuanType.micro.monospacedDigit())
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
                Spacer(minLength: 0)
            }

            MarkdownContentView(
                text: synthesis.text,
                streaming: false,
                stableID: synthesis.synthesisId
            )

            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                if !synthesis.lanesUsed.isEmpty {
                    laneButtonsRow(
                        title: "\(SynthesisPresentation.lanesUsedTitle)：",
                        lanes: synthesis.lanesUsed.map { (lane: $0.lane, text: $0.label) },
                        identifierPrefix: "synthesis-lane-used"
                    )
                    .accessibilityIdentifier("synthesis-lanes-used")
                }
                if !synthesis.dropped.isEmpty {
                    laneButtonsRow(
                        title: "\(SynthesisPresentation.droppedTitle)：",
                        lanes: synthesis.dropped.map { (lane: $0.lane, text: "\($0.label)（\($0.reasonText)）") },
                        identifierPrefix: "synthesis-lane-dropped",
                        tint: FachuanColor.statusYellowFg
                    )
                    .accessibilityIdentifier("synthesis-lanes-dropped")
                }
                if !synthesis.citations.isEmpty {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(SynthesisPresentation.citationsTitle)
                            .font(FachuanType.meta.weight(.medium))
                            .foregroundStyle(FachuanColor.mutedForeground)
                        ForEach(synthesis.citations) { citation in
                            HStack(alignment: .firstTextBaseline, spacing: FachuanSpacing.xs) {
                                laneJumpButton(
                                    lane: citation.lane,
                                    text: citation.label,
                                    identifier: "synthesis-citation-lane-\(citation.lane)"
                                )
                                Text("· \(citation.quote)")
                                    .font(FachuanType.meta)
                                    .foregroundStyle(FachuanColor.foreground)
                            }
                        }
                    }
                    .accessibilityIdentifier("synthesis-citations")
                }
                if !synthesis.unverified.isEmpty {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(SynthesisPresentation.unverifiedTitle)
                            .font(FachuanType.meta.weight(.medium))
                            .foregroundStyle(FachuanColor.mutedForeground)
                        ForEach(synthesis.unverified, id: \.self) { item in
                            Text("· \(item)")
                                .font(FachuanType.meta)
                                .foregroundStyle(FachuanColor.foreground)
                        }
                    }
                    .accessibilityIdentifier("synthesis-unverified")
                }
            }
            .padding(.top, FachuanSpacing.xs)
            .overlay(alignment: .top) {
                Rectangle().fill(FachuanColor.border).frame(height: 1)
            }
        }
        .padding(FachuanSpacing.sm)
        .background(FachuanColor.secondary.opacity(0.3), in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
        .accessibilityIdentifier("review-synthesis-card")
    }

    private func laneButtonsRow(
        title: String,
        lanes: [(lane: String, text: String)],
        identifierPrefix: String,
        tint: Color = FachuanColor.foreground
    ) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(alignment: .center, spacing: FachuanSpacing.xs) {
                Text(title)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                ForEach(Array(lanes.enumerated()), id: \.offset) { index, item in
                    laneJumpButton(
                        lane: item.lane,
                        text: item.text,
                        identifier: "\(identifierPrefix)-\(index)",
                        tint: tint
                    )
                }
            }
        }
    }

    private func laneJumpButton(
        lane: String,
        text: String,
        identifier: String,
        tint: Color = FachuanColor.foreground
    ) -> some View {
        Button(text) { onOpenLane?(lane) }
            .font(FachuanType.meta)
            .foregroundStyle(tint)
            .buttonStyle(.plain)
            .padding(.horizontal, FachuanSpacing.xs)
            .padding(.vertical, 1)
            .background(FachuanColor.background.opacity(0.8), in: RoundedRectangle(cornerRadius: FachuanRadius.tag))
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.tag)
                    .stroke(FachuanColor.border, lineWidth: 1)
            )
            .disabled(ReviewSynthesisViewRules.laneJumpDisabled(onOpenLane: onOpenLane))
            .help("跳回原栏回答")
            .accessibilityIdentifier("\(identifier)-jump")
    }
}

#Preview("Review / Synthesis / Adoption") {
    let scope = ReviewScope(
        sessionId: "session-demo",
        turn: ReviewTurn(2)!,
        userMessageId: 11,
        agents: ["pi", "claude-agent"]
    )
    let review = ReviewPresentation.make(from: ReviewResult(
        reviewId: "rev-demo",
        sessionId: "session-demo",
        turn: 2,
        rubricId: "contract_qa",
        lanes: [
            ReviewLane(lane: "pi", valid: 2, yes: 2, score: 1.0, oneLine: "要件齐全"),
            ReviewLane(lane: "claude-agent", valid: 1, yes: 0, score: 0, oneLine: "遗漏催告前提"),
        ],
        verdicts: [
            ReviewVerdict(rubricId: "r1", lane: "pi", criteriaMet: true, evidenceQuote: "示例原文一"),
            ReviewVerdict(rubricId: "r1", lane: "claude-agent", criteriaMet: false, evidenceQuote: "示例原文二"),
            ReviewVerdict(rubricId: "r2", lane: "claude-agent", criteriaMet: nil, unscoredReason: "timeout"),
        ],
        headline: "Pi 更完整；Claude Agent 对催告前提有异议",
        unverified: ["《示例办法》第 7 条"],
        clusters: [ReviewCluster(memberIds: ["pi", "claude-agent"], representativeId: "", tie: true)]
    ))
    let synthesis = SynthesisPresentation.make(from: SynthesisResult(
        synthesisId: "syn-demo",
        sessionId: "session-demo",
        turn: 2,
        text: "## 综合结论\n\n- 示例要点一\n- 示例要点二",
        model: "demo-model",
        lanesUsed: ["pi"],
        dropped: [SynthesisDropped(lane: "claude-agent", reason: "failed")],
        citations: [SynthesisCitation(lane: "pi", quote: "示例原文一")],
        unverified: ["《示例办法》第 7 条"],
        tokens: ["prompt": 120, "completion": 80, "total": 200]
    ))
    let job = SynthesisJobPresentation.make(job: SynthesisJob(
        jobId: "job-demo",
        sessionId: "session-demo",
        turn: 2,
        status: .running,
        stage: "verify"
    ))
    let adoption = AdoptionPresentation.make(record: AdoptionRecord(
        reviewId: "rev-demo",
        lane: "pi",
        merged: false,
        note: "更完整",
        adoptedAt: "2026-12-20T10:00:00+08:00"
    ))
    ScrollView {
        ReviewSynthesisView(
            scope: scope,
            options: ReviewOptions(rubricIds: ["contract_qa"], judgeModels: ["demo-model"], maxLanes: 5),
            review: review,
            synthesisJob: job,
            synthesis: synthesis,
            availableKinds: ["pi", "claude-agent"],
            availableModels: ["demo-model"],
            adoption: adoption,
            onSubmitSynthesis: {},
            onCancelSynthesis: {},
            onToggleReview: { _ in },
            onSelectKind: { _ in },
            onSelectModel: { _ in },
            onOpenLane: { _ in },
            onAdoptLane: { _ in },
            onAdoptMerged: {},
            onAdoptionNoteChange: { _ in }
        )
        .padding()
        .frame(maxWidth: 780)
    }
    .background(FachuanColor.background)
}

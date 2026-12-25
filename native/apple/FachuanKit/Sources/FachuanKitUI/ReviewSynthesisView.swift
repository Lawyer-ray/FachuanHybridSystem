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

    @State var openLane: String?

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
}

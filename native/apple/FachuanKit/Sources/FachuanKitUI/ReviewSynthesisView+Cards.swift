import SwiftUI
import FachuanKit

extension ReviewSynthesisView {
    // MARK: - Review card

    func reviewCard(_ review: ReviewPresentation) -> some View {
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

    func synthesisCard(_ synthesis: SynthesisPresentation) -> some View {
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

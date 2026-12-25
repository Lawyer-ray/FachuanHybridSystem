import Foundation
import Observation

// MARK: - 评审视图值

public struct ReviewVerdictPresentation: Equatable, Sendable, Identifiable {
    public let rubricId: String
    public let lane: String
    public let met: Bool?
    public let statusText: String
    public let explanation: String
    public let evidenceQuote: String
    public let judgeModel: String
    public let attempts: Int
    public let unscoredReasonText: String

    public var id: String { "\(lane)|\(rubricId)" }
}

public struct ReviewLanePresentation: Equatable, Sendable, Identifiable {
    public let lane: String
    public let label: String
    public let valid: Int
    public let yes: Int
    public let score: Double?
    public let scorePercent: Int?
    public let scoreText: String
    public let scoreDetail: String
    public let oneLine: String
    public let verdicts: [ReviewVerdictPresentation]

    public var id: String { lane }
}

public struct ReviewDisagreementSide: Equatable, Sendable, Identifiable {
    public let lane: String
    public let label: String
    public let met: Bool
    public let evidenceQuote: String
    public let metText: String

    public var id: String { lane }
}

public struct ReviewDisagreement: Equatable, Sendable, Identifiable {
    public let rubricId: String
    public let sides: [ReviewDisagreementSide]

    public var id: String { rubricId }
}

public struct ReviewClusterPresentation: Equatable, Sendable, Identifiable {
    public let index: Int
    public let memberIds: [String]
    public let memberLabels: [String]
    public let representativeId: String
    public let representativeLabel: String?
    public let tie: Bool
    public let emphasized: Bool
    public let isConsensus: Bool
    public let titleText: String
    public let membersText: String

    public var id: Int { index }
}

/// 评审卡的全部展示值。评分只表示评分标准通过比例，不折算成败诉/胜诉概率。
public struct ReviewPresentation: Equatable, Sendable {
    public let reviewId: String
    public let sessionId: String
    public let turn: Int
    public let rubricId: String
    public let rubricVersion: String
    public let stage: String
    public let headline: String
    public let lanes: [ReviewLanePresentation]
    public let verdicts: [ReviewVerdictPresentation]
    public let disagreements: [ReviewDisagreement]
    public let clusters: [ReviewClusterPresentation]
    public let clustersError: String
    public let unverified: [String]
    public let tokens: [String: Int]
    public let limitations: [String]
    public let scoreDisclaimer: String
    public let stageNotice: String

    public static let scoreDisclaimerText = "评分是评分标准条目的通过比例，不是胜诉概率，也不预测裁判结果"
    public static let shadowNoticeText = "影子模式：评审只展示与留痕，不触发任何自动动作"

    public var clustersErrorText: String {
        clustersError.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            ? ""
            : "未成团：\(clustersError)（不是三份全异）"
    }

    public var clustersTieNotice: String? {
        clusters.contains(where: \.tie) ? "没有可判定的代表（各簇并列，未做推荐）" : nil
    }

    public var unverifiedNotice: String {
        "未核验（本轮检索没兜住，不等于引用有误）"
    }

    public func verdicts(forLane lane: String) -> [ReviewVerdictPresentation] {
        verdicts.filter { $0.lane == lane }
    }

    public static func make(from review: ReviewResult) -> ReviewPresentation {
        let verdictPresentations = review.verdicts.map(verdictPresentation)
        let disagreements = disagreementPresentations(from: review.verdicts)

        let tied = review.clusters.contains(where: \.tie)
        let clusterPresentations = review.clusters.enumerated().map { index, cluster -> ReviewClusterPresentation in
            let labels = cluster.memberIds.map(ReviewSynthesisAgentLabel.label(for:))
            let isConsensus = cluster.memberIds.count > 1
            let emphasized = !tied && !cluster.tie
            let representative = emphasized ? cluster.representativeId : ""
            return ReviewClusterPresentation(
                index: index,
                memberIds: cluster.memberIds,
                memberLabels: labels,
                representativeId: representative,
                representativeLabel: representative.isEmpty ? nil : ReviewSynthesisAgentLabel.label(for: representative),
                tie: cluster.tie,
                emphasized: emphasized,
                isConsensus: isConsensus,
                titleText: isConsensus ? "共识" : "单独立场",
                membersText: labels.joined(separator: "、")
            )
        }

        let lanes = review.lanes.map { lane -> ReviewLanePresentation in
            let percent: Int? = lane.score.map { Int(($0 * 100).rounded()) }
            let scoreText: String
            let scoreDetail: String
            if let percent {
                scoreText = "\(percent)%"
                scoreDetail = "评分标准通过 \(lane.yes)/\(lane.valid)（不是胜诉概率）"
            } else {
                scoreText = "无有效判定"
                scoreDetail = "有效票 \(lane.valid)（通过 \(lane.yes)）；无有效判定不是 0 分"
            }
            return ReviewLanePresentation(
                lane: lane.lane,
                label: ReviewSynthesisAgentLabel.label(for: lane.lane),
                valid: lane.valid,
                yes: lane.yes,
                score: lane.score,
                scorePercent: percent,
                scoreText: scoreText,
                scoreDetail: scoreDetail,
                oneLine: lane.oneLine,
                verdicts: verdictPresentations.filter { $0.lane == lane.lane }
            )
        }

        var limitations: [String] = []
        if review.stage == "shadow" {
            limitations.append(shadowNoticeText)
        }
        limitations.append(scoreDisclaimerText)
        let unscoredLanes = lanes.filter { $0.score == nil }.map(\.label)
        if !unscoredLanes.isEmpty {
            limitations.append("\(unscoredLanes.joined(separator: "、")) 无有效判定（不是 0 分）")
        }
        if verdictPresentations.contains(where: { $0.met == nil }) {
            limitations.append("判不了（超时/解析失败等）不计入有效票，也不算答错")
        }
        if !review.clustersError.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            limitations.append("未成团：\(review.clustersError)（不是三份全异）")
        }
        if !review.unverified.isEmpty {
            limitations.append("未核验项只表示本轮检索没兜住，不等于引用有误")
        }

        return ReviewPresentation(
            reviewId: review.reviewId,
            sessionId: review.sessionId,
            turn: review.turn,
            rubricId: review.rubricId,
            rubricVersion: review.rubricVersion,
            stage: review.stage,
            headline: review.headline,
            lanes: lanes,
            verdicts: verdictPresentations,
            disagreements: disagreements,
            clusters: clusterPresentations,
            clustersError: review.clustersError,
            unverified: review.unverified,
            tokens: review.tokens,
            limitations: limitations,
            scoreDisclaimer: scoreDisclaimerText,
            stageNotice: review.stage == "shadow" ? shadowNoticeText : ""
        )
    }

    private static func verdictPresentation(_ verdict: ReviewVerdict) -> ReviewVerdictPresentation {
        let reason: String
        if verdict.criteriaMet == nil {
            reason = unscoredReasonLabel(verdict.unscoredReason)
        } else {
            reason = ""
        }
        let statusText: String
        switch verdict.criteriaMet {
        case .some(true):
            statusText = "通过"
        case .some(false):
            statusText = "不通过"
        case .none:
            statusText = reason.isEmpty ? "判不了" : "判不了 · \(reason)"
        }
        return ReviewVerdictPresentation(
            rubricId: verdict.rubricId,
            lane: verdict.lane,
            met: verdict.criteriaMet,
            statusText: statusText,
            explanation: verdict.explanation,
            evidenceQuote: verdict.evidenceQuote,
            judgeModel: verdict.judgeModel,
            attempts: verdict.attempts,
            unscoredReasonText: reason
        )
    }

    private static func unscoredReasonLabel(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        switch trimmed {
        case "parse_failed": return "判定解析失败"
        case "protocol_deviation": return "未按评分协议作答"
        case "timeout": return "judge 超时"
        case "judge_error": return "judge 调用失败"
        case "empty_response": return "judge 返回空正文"
        default: return trimmed
        }
    }

    private static func disagreementPresentations(from verdicts: [ReviewVerdict]) -> [ReviewDisagreement] {
        var order: [String] = []
        var grouped: [String: [ReviewVerdict]] = [:]
        for verdict in verdicts where verdict.criteriaMet != nil {
            if grouped[verdict.rubricId] == nil { order.append(verdict.rubricId) }
            grouped[verdict.rubricId, default: []].append(verdict)
        }
        return order.compactMap { rubricId in
            let items = grouped[rubricId] ?? []
            let hasMet = items.contains { $0.criteriaMet == true }
            let hasUnmet = items.contains { $0.criteriaMet == false }
            guard hasMet, hasUnmet else { return nil }
            return ReviewDisagreement(
                rubricId: rubricId,
                sides: items.compactMap { item in
                    guard let met = item.criteriaMet else { return nil }
                    return ReviewDisagreementSide(
                        lane: item.lane,
                        label: ReviewSynthesisAgentLabel.label(for: item.lane),
                        met: met,
                        evidenceQuote: item.evidenceQuote,
                        metText: met ? "认为成立" : "认为不成立"
                    )
                }
            )
        }
    }
}

// MARK: - ReviewModel

@MainActor
@Observable
public final class ReviewModel {
    public private(set) var scope: ReviewScope?
    public private(set) var scopeBlockedReason: ReviewScopeBlockReason?
    public private(set) var options: ReviewOptions?
    public private(set) var isLoadingOptions = false
    public private(set) var optionsError: String?
    public private(set) var selectedRubricId: String?
    public private(set) var selectedJudgeModels: [String] = []
    public private(set) var result: ReviewResult?
    public private(set) var presentation: ReviewPresentation?
    public private(set) var isLoadingResult = false
    public private(set) var isRunning = false
    public private(set) var errorMessage: String?

    private let api: any ReviewSynthesisAPI
    private var generation = UUID()

    public init(api: any ReviewSynthesisAPI) {
        self.api = api
    }

    public var availableRubricIds: [String] { options?.rubricIds ?? [] }
    public var availableJudgeModels: [String] { options?.judgeModels ?? [] }

    /// 当前实际会提交的 rubric：只能来自服务端选项，不做硬编码兜底。
    public var effectiveRubricId: String? {
        guard let options else { return nil }
        if let selectedRubricId, options.rubricIds.contains(selectedRubricId) { return selectedRubricId }
        return options.rubricIds.first
    }

    /// 不能触发评审的原因；空值才可运行。选项未从服务端拿到时阻断。
    public var reviewBlockedReason: String? {
        if let scopeBlockedReason { return scopeBlockedReason.displayText }
        guard scope != nil else { return "尚未确认评审范围与权威轮次" }
        if isLoadingOptions { return "正在读取服务端评审选项" }
        if let optionsError { return "读取评审选项失败：\(optionsError)" }
        guard let options else { return "尚未获取服务端评审选项" }
        if options.rubricIds.isEmpty { return "平台无可用评分标准" }
        if options.judgeModels.isEmpty { return "平台无可用评审模型" }
        return nil
    }

    public var canRunReview: Bool {
        reviewBlockedReason == nil && !isRunning && !isLoadingResult
    }

    /// 接收权威解析结果；范围变化会清掉旧结果，避免把别轮评审挂到当前轮。
    public func updateScope(_ resolution: ReviewScopeResolution) {
        let nextScope = resolution.scope
        let nextBlocked = resolution.blockedReason
        if nextScope != scope || nextBlocked != scopeBlockedReason {
            generation = UUID()
            result = nil
            presentation = nil
            errorMessage = nil
            isLoadingResult = false
            isRunning = false
        }
        scope = nextScope
        scopeBlockedReason = nextBlocked
    }

    public func loadOptions() async {
        isLoadingOptions = true
        optionsError = nil
        do {
            let fetched = try await api.fetchReviewOptions()
            options = fetched
            isLoadingOptions = false
            if let current = selectedRubricId, fetched.rubricIds.contains(current) {
                selectedRubricId = current
            } else {
                selectedRubricId = fetched.rubricIds.first
            }
            selectedJudgeModels = selectedJudgeModels.filter { fetched.judgeModels.contains($0) }
        } catch {
            isLoadingOptions = false
            options = nil
            selectedRubricId = nil
            selectedJudgeModels = []
            optionsError = ReviewSynthesisFailure.message(error)
        }
    }

    public func selectRubric(_ id: String) {
        guard let options, options.rubricIds.contains(id) else { return }
        selectedRubricId = id
    }

    /// 只允许选择服务端清单里的 judge 模型；去重保序。
    public func setJudgeModels(_ models: [String]) {
        guard let options else {
            selectedJudgeModels = []
            return
        }
        var seen = Set<String>()
        selectedJudgeModels = models.filter { options.judgeModels.contains($0) && seen.insert($0).inserted }
    }

    public func runReview() async {
        guard let scope,
              scopeBlockedReason == nil,
              reviewBlockedReason == nil,
              let rubricId = effectiveRubricId,
              !isRunning else { return }
        let runGeneration = generation
        isRunning = true
        errorMessage = nil
        let request = ReviewRunRequest(
            turn: scope.turnValue,
            agents: scope.agents,
            rubricId: rubricId,
            judgeModels: selectedJudgeModels
        )
        do {
            let response = try await api.runReview(sessionId: scope.sessionId, request: request)
            isRunning = false
            guard runGeneration == generation else { return }
            accept(response, expected: scope)
        } catch {
            isRunning = false
            guard runGeneration == generation else { return }
            errorMessage = ReviewSynthesisFailure.message(error)
        }
    }

    /// 回放已落库评审；404 是正常态（该轮没有评审卡），不弹错。
    public func loadReview() async {
        guard let scope, scopeBlockedReason == nil else { return }
        let loadGeneration = generation
        isLoadingResult = true
        errorMessage = nil
        do {
            let response = try await api.fetchReview(sessionId: scope.sessionId, turn: scope.turnValue)
            isLoadingResult = false
            guard loadGeneration == generation else { return }
            accept(response, expected: scope)
        } catch {
            isLoadingResult = false
            guard loadGeneration == generation else { return }
            if ReviewSynthesisFailure.isNotFound(error) {
                result = nil
                presentation = nil
                return
            }
            errorMessage = ReviewSynthesisFailure.message(error)
        }
    }

    public func reset() {
        generation = UUID()
        scope = nil
        scopeBlockedReason = nil
        result = nil
        presentation = nil
        errorMessage = nil
        isLoadingResult = false
        isRunning = false
    }

    private func accept(_ review: ReviewResult, expected: ReviewScope) {
        guard review.sessionId == expected.sessionId, review.turn == expected.turnValue else {
            errorMessage = "评审结果与当前会话轮次不一致，未展示"
            return
        }
        result = review
        presentation = ReviewPresentation.make(from: review)
    }
}

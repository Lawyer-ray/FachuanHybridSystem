import XCTest
import Foundation
import FachuanKitUI
@testable import FachuanKit

actor MockReviewSynthesisAPI: ReviewSynthesisAPI {
    var optionsResult = ReviewOptions(rubricIds: ["server_rubric"], judgeModels: ["server_judge"], maxLanes: 5)
    var optionsError: FachuanAPIError?
    var reviewRunResult: ReviewResult?
    var reviewRunError: FachuanAPIError?
    var reviewFetchResult: ReviewResult?
    var reviewFetchError: FachuanAPIError?
    var synthesisResult: SynthesisResult?
    var synthesisFetchError: FachuanAPIError?
    var startReceipt: SynthesisJob?
    var startError: FachuanAPIError?
    var latestJob: SynthesisJob?
    var latestJobError: FachuanAPIError?
    var queuedJobUpdates: [SynthesisJob] = []
    var cancelReceipt: SynthesisJob?
    var cancelError: FachuanAPIError?
    var adoptError: FachuanAPIError?
    var fetchAdoptionError: FachuanAPIError?
    var adoptionEnvelopes: [String: AdoptionEnvelope] = [:]
    var adoptionReceipts: [String: AdoptionRecord] = [:]

    var fetchOptionsCalls = 0
    var fetchReviewCalls: [(String, Int)] = []
    var runReviewCalls: [(String, ReviewRunRequest)] = []
    var fetchSynthesisCalls: [(String, Int)] = []
    var startSynthesisCalls: [(String, SynthesisStartRequest)] = []
    var latestJobCalls: [(String, Int)] = []
    var fetchJobCalls: [(String, String)] = []
    var cancelCalls: [(String, String)] = []
    var adoptCalls: [(String, AdoptionRequest)] = []
    var fetchAdoptionCalls: [String] = []

    func setOptionsResult(_ value: ReviewOptions) { optionsResult = value }
    func setOptionsError(_ value: FachuanAPIError?) { optionsError = value }
    func setReviewRunResult(_ value: ReviewResult?) { reviewRunResult = value }
    func setReviewRunError(_ value: FachuanAPIError?) { reviewRunError = value }
    func setReviewFetchResult(_ value: ReviewResult?) { reviewFetchResult = value }
    func setReviewFetchError(_ value: FachuanAPIError?) { reviewFetchError = value }
    func setSynthesisResult(_ value: SynthesisResult?) { synthesisResult = value }
    func setSynthesisFetchError(_ value: FachuanAPIError?) { synthesisFetchError = value }
    func setStartReceipt(_ value: SynthesisJob?) { startReceipt = value }
    func setStartError(_ value: FachuanAPIError?) { startError = value }
    func setLatestJob(_ value: SynthesisJob?) { latestJob = value }
    func setLatestJobError(_ value: FachuanAPIError?) { latestJobError = value }
    func enqueueJobUpdate(_ value: SynthesisJob) { queuedJobUpdates.append(value) }
    func setCancelReceipt(_ value: SynthesisJob?) { cancelReceipt = value }
    func setCancelError(_ value: FachuanAPIError?) { cancelError = value }
    func setAdoptError(_ value: FachuanAPIError?) { adoptError = value }
    func setFetchAdoptionError(_ value: FachuanAPIError?) { fetchAdoptionError = value }
    func setAdoptionEnvelope(_ value: AdoptionEnvelope, for reviewId: String) { adoptionEnvelopes[reviewId] = value }
    func setAdoptionReceipt(_ value: AdoptionRecord, for reviewId: String) { adoptionReceipts[reviewId] = value }

    func fetchReviewOptions() async throws -> ReviewOptions {
        fetchOptionsCalls += 1
        if let optionsError { throw optionsError }
        return optionsResult
    }

    func fetchReview(sessionId: String, turn: Int) async throws -> ReviewResult {
        fetchReviewCalls.append((sessionId, turn))
        if let reviewFetchError { throw reviewFetchError }
        if let reviewFetchResult { return reviewFetchResult }
        throw FachuanAPIError.http(status: 404, body: "{}")
    }

    func runReview(sessionId: String, request: ReviewRunRequest) async throws -> ReviewResult {
        runReviewCalls.append((sessionId, request))
        if let reviewRunError { throw reviewRunError }
        if let reviewRunResult { return reviewRunResult }
        throw FachuanAPIError.http(status: 404, body: "{}")
    }

    func fetchSynthesis(sessionId: String, turn: Int) async throws -> SynthesisResult {
        fetchSynthesisCalls.append((sessionId, turn))
        if let synthesisFetchError { throw synthesisFetchError }
        if let synthesisResult { return synthesisResult }
        throw FachuanAPIError.http(status: 404, body: "{}")
    }

    func startSynthesisJob(sessionId: String, request: SynthesisStartRequest) async throws -> SynthesisJob {
        startSynthesisCalls.append((sessionId, request))
        if let startError { throw startError }
        if let startReceipt { return startReceipt }
        throw FachuanAPIError.network("缺少测试回执")
    }

    func fetchLatestSynthesisJob(sessionId: String, turn: Int) async throws -> SynthesisJob {
        latestJobCalls.append((sessionId, turn))
        if let latestJobError { throw latestJobError }
        if let latestJob { return latestJob }
        throw FachuanAPIError.http(status: 404, body: "{}")
    }

    func fetchSynthesisJob(sessionId: String, jobId: String) async throws -> SynthesisJob {
        fetchJobCalls.append((sessionId, jobId))
        if !queuedJobUpdates.isEmpty {
            return queuedJobUpdates.removeFirst()
        }
        if let latestJob { return latestJob }
        if let startReceipt { return startReceipt }
        throw FachuanAPIError.http(status: 404, body: "{}")
    }

    func cancelSynthesisJob(sessionId: String, jobId: String) async throws -> SynthesisJob {
        cancelCalls.append((sessionId, jobId))
        if let cancelError { throw cancelError }
        if let cancelReceipt { return cancelReceipt }
        if let latestJob { return latestJob }
        if let startReceipt { return startReceipt }
        throw FachuanAPIError.http(status: 404, body: "{}")
    }

    func adoptReview(reviewId: String, request: AdoptionRequest) async throws -> AdoptionRecord {
        adoptCalls.append((reviewId, request))
        if let adoptError { throw adoptError }
        if let receipt = adoptionReceipts[reviewId] { return receipt }
        return AdoptionRecord(
            reviewId: reviewId,
            lane: request.lane,
            merged: request.merged,
            note: request.note,
            adoptedAt: "2026-12-20T10:00:00+08:00"
        )
    }

    func fetchReviewAdoption(reviewId: String) async throws -> AdoptionEnvelope {
        fetchAdoptionCalls.append(reviewId)
        if let fetchAdoptionError { throw fetchAdoptionError }
        return adoptionEnvelopes[reviewId] ?? AdoptionEnvelope(adoption: nil)
    }
}

@MainActor
final class ReviewSynthesisTests: XCTestCase {
    private func scope(
        sessionId: String = "session-a",
        turn: Int = 2,
        agents: [String] = ["pi", "dsh"]
    ) -> ReviewScope {
        ReviewScope(
            sessionId: sessionId,
            turn: ReviewTurn(turn)!,
            userMessageId: 10,
            agents: agents
        )
    }

    private func job(
        jobId: String = "job-1",
        sessionId: String = "session-a",
        turn: Int = 2,
        status: SynthesisJobStatus = .queued,
        stage: String = "",
        error: String = "",
        cancelRequested: Bool = false,
        review: Bool = true,
        created: Bool = false,
        updatedAt: String = "2026-12-20T10:00:01+08:00",
        synthesis: SynthesisResult? = nil
    ) -> SynthesisJob {
        SynthesisJob(
            jobId: jobId,
            sessionId: sessionId,
            turn: turn,
            status: status,
            stage: stage,
            error: error,
            cancelRequested: cancelRequested,
            review: review,
            created: created,
            createdAt: "2026-12-20T10:00:00+08:00",
            updatedAt: updatedAt,
            synthesis: synthesis
        )
    }

    private func synthesisResult(
        synthesisId: String = "syn-1",
        sessionId: String = "session-a",
        turn: Int = 2,
        text: String = "综合结论正文"
    ) -> SynthesisResult {
        SynthesisResult(
            synthesisId: synthesisId,
            sessionId: sessionId,
            turn: turn,
            text: text,
            model: "server-model",
            lanesUsed: ["pi"],
            dropped: [],
            citations: [],
            unverified: [],
            tokens: [:]
        )
    }

    // MARK: 1. 权威轮次

    func testReviewTurnUsesOnlyServerAuthoritativeMapping() {
        XCTAssertNil(ReviewTurn(0))
        XCTAssertNil(ReviewTurn(-2))
        XCTAssertEqual(ReviewTurn(1)?.value, 1)

        // 加载窗口里的顺序/消息 ID 都不是轮次：没有服务端显式标注就必须阻断。
        let unannotated = ReviewTurnMapping.fromServerAnnotations([
            .init(sessionId: "s", messageId: 41, role: "user", serverTurn: nil),
            .init(sessionId: "s", messageId: 42, role: "user", serverTurn: nil),
            .init(sessionId: "s", messageId: 43, role: "assistant", serverTurn: 9),
        ])
        XCTAssertEqual(
            ReviewScopeResolver.resolve(sessionId: "s", userMessageId: 42, mapping: unannotated, agents: ["pi"]),
            .blocked(.missingAuthoritativeTurnMapping)
        )
        XCTAssertEqual(
            ReviewScopeResolver.resolve(sessionId: "s", userMessageId: 42, mapping: nil, agents: ["pi"]),
            .blocked(.missingAuthoritativeTurnMapping)
        )

        let annotated = ReviewTurnMapping.fromServerAnnotations([
            .init(sessionId: "s", messageId: 900, role: "user", serverTurn: 4)
        ])
        let resolved = ReviewScopeResolver.resolve(
            sessionId: "s", userMessageId: 900, mapping: annotated, agents: ["pi", "dsh", "pi"]
        )
        guard case .ready(let resolvedScope) = resolved else {
            return XCTFail("有服务端权威映射时应解析成功")
        }
        XCTAssertEqual(resolvedScope.turnValue, 4, "不能取加载下标 1，也不能取消息 ID 900")
        XCTAssertEqual(resolvedScope.agents, ["pi", "dsh"])
        XCTAssertEqual(
            ReviewScopeResolver.resolve(sessionId: "s", userMessageId: 2, mapping: annotated, agents: ["pi"]),
            .blocked(.missingAuthoritativeTurnMapping)
        )

        let conflicting = ReviewTurnMapping(entries: [
            .init(sessionId: "s", userMessageId: 900, turn: 4),
            .init(sessionId: "s", userMessageId: 900, turn: 5),
        ])
        XCTAssertEqual(
            ReviewScopeResolver.resolve(sessionId: "s", userMessageId: 900, mapping: conflicting, agents: ["pi"]),
            .blocked(.missingAuthoritativeTurnMapping)
        )
        XCTAssertEqual(
            ReviewScopeResolver.resolve(sessionId: "s", userMessageId: 900, mapping: annotated,
                                        agents: ["pi", "dsh", "qoder"], maxLanes: 2),
            .blocked(.exceedsServerLaneLimit(2))
        )
    }

    // MARK: 2. ReviewModel 阻断 / 选项 / 结果

    func testReviewModelBlockedWithoutAuthoritativeScopeNeverCallsService() async {
        let mock = MockReviewSynthesisAPI()
        let model = ReviewModel(api: mock)
        model.updateScope(.blocked(.missingAuthoritativeTurnMapping))
        XCTAssertFalse(model.canRunReview)
        XCTAssertNotNil(model.reviewBlockedReason)

        await mock.setOptionsResult(ReviewOptions(rubricIds: ["server_rubric"], judgeModels: ["server_judge"], maxLanes: 5))
        await model.loadOptions()
        await model.runReview()

        let runCalls = await mock.runReviewCalls
        XCTAssertTrue(runCalls.isEmpty)
        XCTAssertNil(model.presentation)
    }

    func testReviewOptionsComeOnlyFromServerAndEmptyJudgeModelsBlocks() async {
        let mock = MockReviewSynthesisAPI()
        let model = ReviewModel(api: mock)
        model.updateScope(.ready(scope()))

        XCTAssertNil(model.options)
        XCTAssertTrue(model.availableRubricIds.isEmpty)
        XCTAssertTrue(model.availableJudgeModels.isEmpty)
        XCTAssertNotNil(model.reviewBlockedReason)

        await model.runReview()
        let callsBeforeOptions = await mock.runReviewCalls
        XCTAssertTrue(callsBeforeOptions.isEmpty, "选项未从服务端取得前不能编造 rubric 提交")

        await mock.setOptionsResult(ReviewOptions(
            rubricIds: ["server_rubric_a"],
            judgeModels: ["server_judge_1"],
            maxLanes: 3
        ))
        await model.loadOptions()
        XCTAssertEqual(model.selectedRubricId, "server_rubric_a")
        XCTAssertEqual(model.availableJudgeModels, ["server_judge_1"])
        XCTAssertTrue(model.canRunReview)

        model.selectRubric("invented_rubric")
        XCTAssertEqual(model.selectedRubricId, "server_rubric_a")
        model.setJudgeModels(["server_judge_1", "invented_judge", "server_judge_1"])
        XCTAssertEqual(model.selectedJudgeModels, ["server_judge_1"])

        await mock.setOptionsResult(ReviewOptions(rubricIds: ["server_rubric_a"], judgeModels: [], maxLanes: 3))
        await model.loadOptions()
        XCTAssertFalse(model.canRunReview)
        XCTAssertEqual(model.reviewBlockedReason, "平台无可用评审模型")
        await model.runReview()
        let callsAfterEmptyModels = await mock.runReviewCalls
        XCTAssertTrue(callsAfterEmptyModels.isEmpty)

        await mock.setOptionsError(.network("offline"))
        await model.loadOptions()
        XCTAssertNil(model.options)
        XCTAssertTrue(model.availableRubricIds.isEmpty)
        XCTAssertNotNil(model.optionsError)
    }

    func testReviewModelSubmitsTurnAgentsServerRubricAndJudgeModels() async {
        let mock = MockReviewSynthesisAPI()
        let expectedScope = scope(turn: 4, agents: ["pi", "dsh"])
        let result = ReviewResult(
            reviewId: "rev-1",
            sessionId: "session-a",
            turn: 4,
            rubricId: "server_rubric",
            lanes: [ReviewLane(lane: "pi", valid: 1, yes: 1, score: 1.0, oneLine: "通过")],
            headline: "Pi 通过"
        )
        await mock.setReviewRunResult(result)
        let model = ReviewModel(api: mock)
        model.updateScope(.ready(expectedScope))
        await model.loadOptions()
        model.setJudgeModels(["server_judge"])
        await model.runReview()

        let calls = await mock.runReviewCalls
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(calls.first?.0, "session-a")
        XCTAssertEqual(calls.first?.1.turn, 4, "提交的是服务端权威轮次")
        XCTAssertEqual(calls.first?.1.agents, ["pi", "dsh"])
        XCTAssertEqual(calls.first?.1.rubricId, "server_rubric")
        XCTAssertEqual(calls.first?.1.judgeModels, ["server_judge"])
        XCTAssertEqual(model.presentation?.reviewId, "rev-1")
    }

    func testReviewPresentationKeepsLaneCorrespondenceAndScoreIsNotWinProbability() {
        let result = ReviewResult(
            reviewId: "rev-2",
            sessionId: "session-a",
            turn: 2,
            rubricId: "rubric",
            lanes: [
                ReviewLane(lane: "pi", valid: 2, yes: 2, score: 1.0, oneLine: "要件齐全"),
                ReviewLane(lane: "dsh", valid: 0, yes: 0, score: nil, oneLine: "未产出有效判定"),
                ReviewLane(lane: "claude-agent", valid: 2, yes: 1, score: 0.5, oneLine: "有一处遗漏"),
            ],
            verdicts: [
                ReviewVerdict(rubricId: "r1", lane: "pi", criteriaMet: true),
                ReviewVerdict(rubricId: "r2", lane: "pi", criteriaMet: true),
                ReviewVerdict(rubricId: "r1", lane: "dsh", criteriaMet: nil, unscoredReason: "timeout"),
                ReviewVerdict(rubricId: "r1", lane: "claude-agent", criteriaMet: false, evidenceQuote: "原文"),
                ReviewVerdict(rubricId: "r2", lane: "claude-agent", criteriaMet: true),
            ],
            headline: "Pi 更完整"
        )

        let view = ReviewPresentation.make(from: result)
        XCTAssertEqual(view.lanes.map(\.lane), ["pi", "dsh", "claude-agent"])

        let pi = view.lanes.first { $0.lane == "pi" }
        XCTAssertEqual(pi?.verdicts.map(\.rubricId), ["r1", "r2"], "逐条判定必须归到各自栏")
        XCTAssertEqual(pi?.scoreText, "100%")
        XCTAssertEqual(pi?.scorePercent, 100)
        XCTAssertTrue(pi?.scoreDetail.contains("不是胜诉概率") == true)

        let dsh = view.lanes.first { $0.lane == "dsh" }
        XCTAssertNil(dsh?.score)
        XCTAssertNil(dsh?.scorePercent)
        XCTAssertEqual(dsh?.scoreText, "无有效判定")
        XCTAssertFalse(dsh?.scoreText.contains("0%") == true, "无有效判定不是 0 分")
        XCTAssertEqual(dsh?.verdicts.first?.statusText, "判不了 · judge 超时")
        XCTAssertEqual(dsh?.verdicts.first?.unscoredReasonText, "judge 超时")

        let claude = view.lanes.first { $0.lane == "claude-agent" }
        XCTAssertEqual(claude?.verdicts.map(\.met), [false, true])
        XCTAssertEqual(claude?.scoreText, "50%")

        XCTAssertTrue(view.scoreDisclaimer.contains("不是胜诉概率"))
        XCTAssertTrue(view.limitations.contains { $0.contains("不是胜诉概率") })
        XCTAssertTrue(view.limitations.contains { $0.contains("无有效判定（不是 0 分）") })
        XCTAssertTrue(view.limitations.contains { $0.contains("判不了") })
        XCTAssertTrue(view.stageNotice.contains("影子模式"))
        XCTAssertFalse(view.limitations.joined().contains("胜诉率"))
        XCTAssertFalse(view.lanes.map(\.scoreDetail).joined().contains("胜诉率"))
    }

    func testReviewPresentationDisagreementsExcludeUnscoredAndPreserveArrivalOrder() {
        let result = ReviewResult(
            reviewId: "rev-3",
            sessionId: "session-a",
            turn: 2,
            rubricId: "rubric",
            lanes: [
                ReviewLane(lane: "pi", valid: 2, yes: 2, score: 1.0, oneLine: "Pi"),
                ReviewLane(lane: "dsh", valid: 1, yes: 1, score: 1.0, oneLine: "DSH"),
                ReviewLane(lane: "claude-agent", valid: 1, yes: 0, score: 0, oneLine: "Claude"),
            ],
            verdicts: [
                ReviewVerdict(rubricId: "r1", lane: "claude-agent", criteriaMet: false, evidenceQuote: "Claude 原文"),
                ReviewVerdict(rubricId: "r2", lane: "pi", criteriaMet: true),
                ReviewVerdict(rubricId: "r1", lane: "pi", criteriaMet: true, evidenceQuote: "Pi 原文"),
                ReviewVerdict(rubricId: "r1", lane: "dsh", criteriaMet: nil, unscoredReason: "judge_error"),
                ReviewVerdict(rubricId: "r2", lane: "dsh", criteriaMet: true),
            ]
        )

        let view = ReviewPresentation.make(from: result)
        XCTAssertEqual(view.disagreements.count, 1)
        let pair = view.disagreements[0]
        XCTAssertEqual(pair.rubricId, "r1")
        XCTAssertEqual(pair.sides.map(\.lane), ["claude-agent", "pi"], "保留到达顺序")
        XCTAssertEqual(pair.sides.map(\.met), [false, true])
        XCTAssertEqual(pair.sides.map(\.metText), ["认为不成立", "认为成立"])
        XCTAssertEqual(pair.sides.map(\.evidenceQuote), ["Claude 原文", "Pi 原文"])
        XCTAssertFalse(pair.sides.contains { $0.lane == "dsh" }, "判不了不算立场，不进分歧两侧")

        let unscored = view.verdicts.first { $0.lane == "dsh" && $0.rubricId == "r1" }
        XCTAssertEqual(unscored?.statusText, "判不了 · judge 调用失败")
        XCTAssertTrue(view.limitations.contains { $0.contains("不算答错") })
    }

    func testReviewPresentationClustersTieNeverEmphasizesOrInventsRepresentative() {
        let tied = ReviewPresentation.make(from: ReviewResult(
            reviewId: "rev-4",
            sessionId: "session-a",
            turn: 2,
            rubricId: "rubric",
            lanes: [ReviewLane(lane: "pi", valid: 1, yes: 1, score: 1, oneLine: "")],
            clusters: [
                ReviewCluster(memberIds: ["pi"], representativeId: "pi", tie: true),
                ReviewCluster(memberIds: ["dsh", "claude-agent"], representativeId: "dsh", tie: true),
            ]
        ))
        XCTAssertTrue(tied.clusters.allSatisfy { $0.tie && !$0.emphasized })
        XCTAssertTrue(tied.clusters.allSatisfy { $0.representativeId.isEmpty && $0.representativeLabel == nil })
        XCTAssertNotNil(tied.clustersTieNotice)
        let claudeCluster = tied.clusters[1]
        XCTAssertEqual(claudeCluster.membersText, "DeepSeek Harness、Claude Agent")
        XCTAssertTrue(claudeCluster.isConsensus)
        XCTAssertEqual(claudeCluster.titleText, "共识")

        let decided = ReviewPresentation.make(from: ReviewResult(
            reviewId: "rev-5",
            sessionId: "session-a",
            turn: 2,
            rubricId: "rubric",
            lanes: [
                ReviewLane(lane: "pi", valid: 1, yes: 1, score: 1, oneLine: ""),
                ReviewLane(lane: "dsh", valid: 1, yes: 1, score: 1, oneLine: ""),
            ],
            clusters: [ReviewCluster(memberIds: ["pi", "dsh"], representativeId: "pi", tie: false)]
        ))
        XCTAssertEqual(decided.clusters[0].emphasized, true)
        XCTAssertEqual(decided.clusters[0].representativeId, "pi")
        XCTAssertEqual(decided.clusters[0].representativeLabel, "Pi")
        XCTAssertNil(decided.clustersTieNotice)

        let failed = ReviewPresentation.make(from: ReviewResult(
            reviewId: "rev-6",
            sessionId: "session-a",
            turn: 2,
            rubricId: "rubric",
            lanes: [ReviewLane(lane: "pi", valid: 1, yes: 1, score: 1, oneLine: "")],
            clustersError: "判等超时"
        ))
        XCTAssertEqual(failed.clustersErrorText, "未成团：判等超时（不是三份全异）")
        XCTAssertTrue(failed.limitations.contains { $0.contains("不是三份全异") })
        XCTAssertTrue(failed.clusters.isEmpty)
    }

    func testReviewModelLoadReviewNotFoundIsNormalAndMismatchedTurnIsRejected() async {
        let mock = MockReviewSynthesisAPI()
        let expectedScope = scope(turn: 2)
        let model = ReviewModel(api: mock)
        model.updateScope(.ready(expectedScope))

        await mock.setReviewFetchError(.http(status: 404, body: "{}"))
        await model.loadReview()
        XCTAssertNil(model.presentation)
        XCTAssertNil(model.errorMessage, "404 是正常态，不弹错")

        await mock.setReviewFetchError(nil)
        await mock.setReviewFetchResult(ReviewResult(
            reviewId: "rev-wrong",
            sessionId: "session-a",
            turn: 3,
            rubricId: "rubric",
            lanes: []
        ))
        await model.loadReview()
        XCTAssertNil(model.presentation)
        XCTAssertTrue(model.errorMessage?.contains("不一致") == true)

        let good = ReviewResult(
            reviewId: "rev-good",
            sessionId: "session-a",
            turn: 2,
            rubricId: "rubric",
            lanes: [ReviewLane(lane: "pi", valid: 1, yes: 1, score: 1, oneLine: "通过")]
        )
        await mock.setReviewFetchResult(good)
        await model.loadReview()
        XCTAssertEqual(model.presentation?.reviewId, "rev-good")
        XCTAssertEqual(model.result?.turn, 2)

        let fetchCalls = await mock.fetchReviewCalls
        XCTAssertEqual(fetchCalls.map(\.1), [2, 2, 2])
        XCTAssertEqual(fetchCalls.map(\.0), ["session-a", "session-a", "session-a"])
    }

    // MARK: 3. SynthesisJobModel

    func testSynthesisSubmitSendsExplicitReviewFlagAndFullConfigurationAndRegistersTaskCenter() async {
        let mock = MockReviewSynthesisAPI()
        let expectedScope = scope(turn: 4, agents: ["pi", "claude-agent"])
        await mock.setStartReceipt(job(
            jobId: "job-1",
            turn: 4,
            status: .queued,
            stage: "",
            review: false,
            created: true
        ))
        let model = SynthesisJobModel(
            api: mock,
            withReview: false,
            kind: "claude-agent",
            model: "server-model",
            credentialId: 9
        )
        var registrations: [SynthesisTaskCenterRegistration] = []
        model.onTaskCenterRegister = { registrations.append($0) }
        model.updateScope(.ready(expectedScope))
        await model.submit(track: false)

        let calls = await mock.startSynthesisCalls
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(calls[0].0, "session-a")
        XCTAssertEqual(calls[0].1.turn, 4)
        XCTAssertEqual(calls[0].1.agents, ["pi", "claude-agent"])
        XCTAssertEqual(calls[0].1.model, "server-model")
        XCTAssertEqual(calls[0].1.kind, "claude-agent")
        XCTAssertEqual(calls[0].1.review, false, "显式 review=false 必须随提交下发")
        XCTAssertEqual(calls[0].1.credentialId, 9)

        XCTAssertEqual(registrations.count, 1)
        XCTAssertEqual(registrations[0].sessionId, "session-a")
        XCTAssertEqual(registrations[0].turn, 4)
        XCTAssertEqual(registrations[0].jobId, "job-1")
        XCTAssertEqual(registrations[0].id, "synthesis|session-a|4|job-1")
        XCTAssertEqual(registrations[0].review, false)
        XCTAssertEqual(model.taskCenterRegistration?.jobId, "job-1")
        XCTAssertEqual(model.jobPresentation?.phase, .queued)
        XCTAssertEqual(model.jobPresentation?.progressText, "排队中…")
        XCTAssertTrue(registrations[0].title.contains("第 4 轮"))

        // 正对照：review=true 也显式下发。
        let mockTrue = MockReviewSynthesisAPI()
        await mockTrue.setStartReceipt(job(jobId: "job-2", turn: 4, status: .queued, review: true, created: true))
        let modelTrue = SynthesisJobModel(api: mockTrue, withReview: true, kind: "pi", model: "")
        modelTrue.updateScope(.ready(expectedScope))
        await modelTrue.submit(track: false)
        let trueCalls = await mockTrue.startSynthesisCalls
        XCTAssertEqual(trueCalls.first?.1.review, true)
    }

    func testSynthesisCreatedFalseReusesExistingJobWithoutSecondSubmit() async {
        let mock = MockReviewSynthesisAPI()
        await mock.setStartReceipt(job(
            jobId: "job-existing",
            status: .running,
            stage: "review",
            review: true,
            created: false
        ))
        let model = SynthesisJobModel(api: mock)
        model.updateScope(.ready(scope()))
        await model.submit(track: false)

        let startCalls = await mock.startSynthesisCalls
        XCTAssertEqual(startCalls.count, 1)
        XCTAssertTrue(model.submissionNotice?.contains("复用") == true)
        XCTAssertEqual(model.jobPresentation?.jobId, "job-existing")
        XCTAssertEqual(model.jobPresentation?.isReusedExisting, true)
        XCTAssertEqual(model.jobPresentation?.phase, .review)
        XCTAssertEqual(model.reusedExistingJobId, "job-existing")

        await mock.enqueueJobUpdate(job(
            jobId: "job-existing",
            status: .running,
            stage: "synthesis",
            review: true,
            created: false
        ))
        let stillActive = await model.refreshJob()
        XCTAssertTrue(stillActive)
        let fetchCalls = await mock.fetchJobCalls
        XCTAssertEqual(fetchCalls.count, 1)
        XCTAssertEqual(fetchCalls.first?.0, "session-a")
        XCTAssertEqual(fetchCalls.first?.1, "job-existing")
        let startCallsAfterPoll = await mock.startSynthesisCalls
        XCTAssertEqual(startCallsAfterPoll.count, 1, "轮询复用任务不能再提交")
        XCTAssertEqual(model.jobPresentation?.phase, .synthesis)
        XCTAssertEqual(model.jobPresentation?.isReusedExisting, true)
    }

    func testSynthesisPhaseDistinguishesQueuedReviewSynthesisVerifySavingAndFinished() {
        let queued = SynthesisJobPresentation.make(job: job(status: .queued))
        XCTAssertEqual(queued.phase, .queued)
        XCTAssertEqual(queued.progressText, "排队中…")
        XCTAssertTrue(queued.isActive)
        XCTAssertFalse(queued.isTerminal)

        let review = SynthesisJobPresentation.make(job: job(status: .running, stage: "review"))
        let synthesis = SynthesisJobPresentation.make(job: job(status: .running, stage: "synthesis"))
        let verify = SynthesisJobPresentation.make(job: job(status: .running, stage: "verify"))
        let saving = SynthesisJobPresentation.make(job: job(status: .running, stage: "saving"))
        XCTAssertEqual(review.phase, .review)
        XCTAssertEqual(review.progressText, "评审中…")
        XCTAssertEqual(synthesis.phase, .synthesis)
        XCTAssertEqual(synthesis.progressText, "综合中…")
        XCTAssertEqual(verify.phase, .verify)
        XCTAssertEqual(verify.progressText, "核验引用中…")
        XCTAssertEqual(saving.phase, .saving)
        XCTAssertEqual(saving.progressText, "保存中…")
        XCTAssertEqual(Set([queued.phase, review.phase, synthesis.phase, verify.phase, saving.phase]).count, 5)

        let succeeded = SynthesisJobPresentation.make(job: job(status: .succeeded))
        XCTAssertEqual(succeeded.phase, .finished)
        XCTAssertEqual(succeeded.progressText, "已完成")
        XCTAssertTrue(succeeded.isTerminal)
        XCTAssertFalse(succeeded.isActive)
        XCTAssertFalse(succeeded.isCancelled)

        let failed = SynthesisJobPresentation.make(job: job(status: .failed, error: "模型超时"))
        XCTAssertEqual(failed.phase, .finished)
        XCTAssertEqual(failed.progressText, "失败")
        XCTAssertEqual(failed.error, "模型超时")

        let cancelled = SynthesisJobPresentation.make(job: job(status: .cancelled))
        XCTAssertEqual(cancelled.phase, .finished)
        XCTAssertEqual(cancelled.progressText, "已取消")
        XCTAssertTrue(cancelled.isCancelled)

        let unknownRunning = SynthesisJobPresentation.make(job: job(status: .running, stage: ""))
        XCTAssertEqual(unknownRunning.phase, .unknown)
        XCTAssertEqual(unknownRunning.progressText, "生成中…")
    }

    func testSynthesisCancelRequestedIsNotCancelledUntilTerminalStatus() async {
        let mock = MockReviewSynthesisAPI()
        await mock.setStartReceipt(job(
            jobId: "job-1",
            status: .running,
            stage: "synthesis",
            cancelRequested: false
        ))
        await mock.setCancelReceipt(job(
            jobId: "job-1",
            status: .running,
            stage: "synthesis",
            cancelRequested: true
        ))
        let model = SynthesisJobModel(api: mock)
        model.updateScope(.ready(scope()))
        await model.submit(track: false)

        await model.cancel()
        let cancelCalls = await mock.cancelCalls
        XCTAssertEqual(cancelCalls.count, 1)
        XCTAssertEqual(cancelCalls.first?.0, "session-a")
        XCTAssertEqual(cancelCalls.first?.1, "job-1")
        XCTAssertEqual(model.jobPresentation?.cancelRequested, true)
        XCTAssertEqual(model.jobPresentation?.isCancelled, false, "cancel_requested 不是 cancelled")
        XCTAssertEqual(model.jobPresentation?.isActive, true)
        XCTAssertEqual(model.jobPresentation?.isTerminal, false)
        XCTAssertEqual(model.jobPresentation?.phase, .synthesis)
        XCTAssertEqual(model.jobPresentation?.progressText, "正在取消…")
        XCTAssertEqual(model.jobPresentation?.statusText, "正在取消…")
        XCTAssertEqual(model.jobPresentation?.canCancel, false)

        await mock.enqueueJobUpdate(job(
            jobId: "job-1",
            status: .cancelled,
            stage: "synthesis",
            cancelRequested: true
        ))
        let stillActive = await model.refreshJob()
        XCTAssertFalse(stillActive)
        XCTAssertEqual(model.jobPresentation?.isCancelled, true)
        XCTAssertEqual(model.jobPresentation?.isTerminal, true)
        XCTAssertEqual(model.jobPresentation?.isActive, false)
        XCTAssertEqual(model.jobPresentation?.phase, .finished)
        XCTAssertEqual(model.jobPresentation?.progressText, "已取消")
        XCTAssertEqual(model.jobPresentation?.statusText, "已取消")
    }

    func testSynthesisReceiptMismatchIsRejectedWithoutTaskCenterRegistration() async {
        let mock = MockReviewSynthesisAPI()
        await mock.setStartReceipt(job(jobId: "job-wrong-session", sessionId: "other-session", turn: 2))
        let model = SynthesisJobModel(api: mock)
        var registrations: [SynthesisTaskCenterRegistration] = []
        model.onTaskCenterRegister = { registrations.append($0) }
        model.updateScope(.ready(scope()))
        await model.submit(track: false)

        XCTAssertTrue(registrations.isEmpty)
        XCTAssertNil(model.jobPresentation)
        XCTAssertNil(model.taskCenterRegistration)
        XCTAssertTrue(model.errorMessage?.contains("不一致") == true)

        let mockWrongTurn = MockReviewSynthesisAPI()
        await mockWrongTurn.setStartReceipt(job(jobId: "job-wrong-turn", sessionId: "session-a", turn: 9))
        let modelWrongTurn = SynthesisJobModel(api: mockWrongTurn)
        var turnRegistrations: [SynthesisTaskCenterRegistration] = []
        modelWrongTurn.onTaskCenterRegister = { turnRegistrations.append($0) }
        modelWrongTurn.updateScope(.ready(scope()))
        await modelWrongTurn.submit(track: false)
        XCTAssertTrue(turnRegistrations.isEmpty)
        XCTAssertTrue(modelWrongTurn.errorMessage?.contains("不一致") == true)

        let mockEmptyId = MockReviewSynthesisAPI()
        await mockEmptyId.setStartReceipt(job(jobId: "   ", sessionId: "session-a", turn: 2))
        let modelEmptyId = SynthesisJobModel(api: mockEmptyId)
        var emptyRegistrations: [SynthesisTaskCenterRegistration] = []
        modelEmptyId.onTaskCenterRegister = { emptyRegistrations.append($0) }
        modelEmptyId.updateScope(.ready(scope()))
        await modelEmptyId.submit(track: false)
        XCTAssertTrue(emptyRegistrations.isEmpty)
        XCTAssertTrue(modelEmptyId.errorMessage?.contains("不一致") == true)
    }

    func testSynthesisLeaveDoesNotCancelAndRestoreUsesSessionJobEndpointWithoutResubmit() async {
        let mock = MockReviewSynthesisAPI()
        let running = job(
            jobId: "job-1",
            status: .running,
            stage: "review",
            updatedAt: "t1"
        )
        await mock.setStartReceipt(running)
        await mock.setSynthesisResult(synthesisResult(synthesisId: "syn-saved", text: "已保存结论"))
        let model = SynthesisJobModel(api: mock)
        var registrations: [SynthesisTaskCenterRegistration] = []
        model.onTaskCenterRegister = { registrations.append($0) }
        model.updateScope(.ready(scope()))
        await model.submit(track: false)
        XCTAssertEqual(registrations.count, 1)

        model.leave()
        XCTAssertNil(model.jobPresentation, "离开后不保留旧任务投影")
        XCTAssertNil(model.synthesis)
        let cancelAfterLeave = await mock.cancelCalls
        XCTAssertTrue(cancelAfterLeave.isEmpty, "离开不取消后台任务")

        let resumed = job(jobId: "job-1", status: .running, stage: "synthesis", updatedAt: "t2")
        await mock.setLatestJob(resumed)
        await model.restore(track: false)

        let startCalls = await mock.startSynthesisCalls
        XCTAssertEqual(startCalls.count, 1, "恢复不能重新提交综合任务")
        let latestCalls = await mock.latestJobCalls
        XCTAssertEqual(latestCalls.count, 1)
        XCTAssertEqual(latestCalls.first?.0, "session-a")
        XCTAssertEqual(latestCalls.first?.1, 2)
        let synthesisCalls = await mock.fetchSynthesisCalls
        XCTAssertEqual(synthesisCalls.map(\.1), [2])
        XCTAssertEqual(model.jobPresentation?.jobId, "job-1")
        XCTAssertEqual(model.jobPresentation?.phase, .synthesis)
        XCTAssertEqual(model.jobPresentation?.isActive, true)
        XCTAssertEqual(model.synthesis?.synthesisId, "syn-saved")
        XCTAssertEqual(registrations.last?.sessionId, "session-a")
        XCTAssertEqual(registrations.last?.turn, 2)
        XCTAssertEqual(registrations.last?.jobId, "job-1")
        let cancelAfterRestore = await mock.cancelCalls
        XCTAssertTrue(cancelAfterRestore.isEmpty)
    }

    func testSynthesisRestoreTerminalSuccessReloadsReviewWithoutResubmitting() async {
        let mock = MockReviewSynthesisAPI()
        let saved = synthesisResult(synthesisId: "syn-done", text: "最终结论")
        let finished = job(
            jobId: "job-done",
            turn: 3,
            status: .succeeded,
            stage: "",
            review: true,
            created: false,
            synthesis: saved
        )
        await mock.setLatestJob(finished)
        let model = SynthesisJobModel(api: mock)
        let expectedScope = scope(turn: 3)
        var reloaded: [ReviewScope] = []
        model.onReviewReloadRequested = { reloaded.append($0) }
        model.updateScope(.ready(expectedScope))
        await model.restore(track: false)

        let startCalls = await mock.startSynthesisCalls
        XCTAssertTrue(startCalls.isEmpty, "恢复终态也只读接口，不重提")
        XCTAssertEqual(reloaded, [expectedScope], "成功且 review=true 时回读评审")
        XCTAssertEqual(model.jobPresentation?.phase, .finished)
        XCTAssertEqual(model.jobPresentation?.progressText, "已完成")
        XCTAssertEqual(model.jobPresentation?.isCancelled, false)
        XCTAssertEqual(model.synthesis?.synthesisId, "syn-done")
        XCTAssertEqual(model.synthesis?.text, "最终结论")
        XCTAssertEqual(model.jobPresentation?.turn, 3)
    }

    func testSynthesisPresentationShowsUsedDroppedCitationsUnverifiedAndLaneIDs() {
        let result = SynthesisResult(
            synthesisId: "syn-2",
            sessionId: "session-a",
            turn: 2,
            text: "## 综合结论\n\n正文",
            model: "synth-model",
            lanesUsed: ["pi", "claude-agent"],
            dropped: [
                SynthesisDropped(lane: "dsh", reason: "failed"),
                SynthesisDropped(lane: "qoder", reason: "too_long"),
                SynthesisDropped(lane: "antigravity", reason: "empty"),
                SynthesisDropped(lane: "unknown-lane", reason: "future_reason"),
            ],
            citations: [SynthesisCitation(lane: "pi", quote: "《示例法》第一条")],
            unverified: ["《示例办法》第七条"],
            tokens: ["prompt": 200, "completion": 100, "total": 300]
        )
        let presentation = SynthesisPresentation.make(from: result)
        XCTAssertTrue(presentation.isRenderable)
        XCTAssertEqual(presentation.lanesUsed.map(\.lane), ["pi", "claude-agent"])
        XCTAssertEqual(presentation.lanesUsed.map(\.label), ["Pi", "Claude Agent"])
        XCTAssertEqual(presentation.dropped.map(\.lane), ["dsh", "qoder", "antigravity", "unknown-lane"])
        XCTAssertEqual(presentation.dropped.map(\.reasonText),
                       ["本轮失败", "超长被截", "本轮无正文", "future_reason"])
        XCTAssertEqual(presentation.citations.first?.lane, "pi")
        XCTAssertEqual(presentation.citations.first?.label, "Pi")
        XCTAssertEqual(presentation.citations.first?.quote, "《示例法》第一条")
        XCTAssertEqual(presentation.unverified, ["《示例办法》第七条"])
        XCTAssertTrue(SynthesisPresentation.citationsTitle.contains("不是核验结果"))
        XCTAssertTrue(SynthesisPresentation.unverifiedTitle.contains("不等于引用有误"))
        XCTAssertEqual(SynthesisPresentation.droppedTitle, "未参与合成")
        XCTAssertEqual(presentation.tokenSummaryText, "tokens 300（提示 200 / 完成 100）")

        let empty = SynthesisPresentation.make(from: synthesisResult(text: "   \n"))
        XCTAssertFalse(empty.isRenderable)
    }

    // MARK: 4. AdoptionModel

    func testAdoptionModelRecordsByReviewIDReadsBackAndOnlyClaimsRecordedPreference() async {
        let mock = MockReviewSynthesisAPI()
        await mock.setAdoptionEnvelope(
            AdoptionEnvelope(adoption: AdoptionRecord(
                reviewId: "rev-a",
                lane: " pi ",
                merged: false,
                note: " 更完整 ",
                adoptedAt: "2026-12-20T10:00:00+08:00"
            )),
            for: "rev-a"
        )
        await mock.setAdoptionReceipt(
            AdoptionRecord(
                reviewId: "rev-a",
                lane: "dsh",
                merged: false,
                note: "备选",
                adoptedAt: "2026-12-20T10:05:00+08:00"
            ),
            for: "rev-a"
        )

        let model = AdoptionModel(api: mock)
        await model.load(reviewId: "rev-a")
        XCTAssertEqual(model.record?.lane, "pi")
        XCTAssertEqual(model.presentation?.summaryText, "已记录取舍：采纳 Pi")
        XCTAssertTrue(model.presentation?.displayText.contains("已记录取舍") == true)
        XCTAssertTrue(model.presentation?.effectText.contains("不改原答") == true)
        XCTAssertTrue(model.presentation?.effectText.contains("不写文件") == true)
        XCTAssertTrue(model.presentation?.effectText.contains("不升格团队事实") == true)
        XCTAssertTrue(model.presentation?.displayText.contains("不改原答") == true)
        XCTAssertEqual(model.presentation?.adoptedAt, "2026-12-20T10:00:00+08:00")
        XCTAssertNil(model.errorMessage)

        await model.adopt(lane: "dsh", merged: false, note: "  备选  ")
        let adoptCalls = await mock.adoptCalls
        XCTAssertEqual(adoptCalls.count, 1)
        XCTAssertEqual(adoptCalls.first?.0, "rev-a")
        XCTAssertEqual(adoptCalls.first?.1.lane, "dsh")
        XCTAssertEqual(adoptCalls.first?.1.merged, false)
        XCTAssertEqual(adoptCalls.first?.1.note, "备选")
        XCTAssertEqual(model.presentation?.summaryText, "已记录取舍：采纳 DeepSeek Harness")
        XCTAssertEqual(model.record?.note, "备选")

        // 换 review_id：旧记录不能泄漏到新评审。
        await model.load(reviewId: "rev-b")
        XCTAssertNil(model.record)
        XCTAssertNil(model.presentation)
        let fetchCalls = await mock.fetchAdoptionCalls
        XCTAssertEqual(fetchCalls, ["rev-a", "rev-b"])

        await mock.setAdoptionEnvelope(
            AdoptionEnvelope(adoption: AdoptionRecord(
                reviewId: "rev-b",
                lane: nil,
                merged: true,
                note: "",
                adoptedAt: "2026-12-20T10:10:00+08:00"
            )),
            for: "rev-b"
        )
        await model.load(reviewId: "rev-b")
        XCTAssertEqual(model.presentation?.summaryText, "已记录取舍：标为合并采纳")
        XCTAssertFalse(model.presentation?.summaryText.contains("：采纳 ") == true)
    }

    func testAdoptionModelRejectsEmptyDecisionOversizedNoteAndMismatchedReceipts() async {
        let mock = MockReviewSynthesisAPI()
        let model = AdoptionModel(api: mock)

        await model.adopt(lane: "pi", merged: false, note: "")
        var adoptCalls = await mock.adoptCalls
        XCTAssertTrue(adoptCalls.isEmpty, "尚未加载评审时不能提交取舍")
        XCTAssertNotNil(model.errorMessage)

        await mock.setAdoptionEnvelope(AdoptionEnvelope(adoption: nil), for: "rev-a")
        await model.load(reviewId: "rev-a")
        XCTAssertNil(model.errorMessage)

        await model.adopt(lane: "   ", merged: false, note: "")
        adoptCalls = await mock.adoptCalls
        XCTAssertTrue(adoptCalls.isEmpty)
        XCTAssertNotNil(model.errorMessage)

        await model.adopt(lane: "pi", merged: false, note: String(repeating: "字", count: 501))
        adoptCalls = await mock.adoptCalls
        XCTAssertTrue(adoptCalls.isEmpty)
        XCTAssertNotNil(model.errorMessage)

        await mock.setAdoptionReceipt(
            AdoptionRecord(reviewId: "rev-other", lane: "pi", merged: false, note: "", adoptedAt: "t"),
            for: "rev-a"
        )
        await model.adopt(lane: "pi", merged: false, note: "")
        adoptCalls = await mock.adoptCalls
        XCTAssertEqual(adoptCalls.count, 1)
        XCTAssertNil(model.presentation)
        XCTAssertTrue(model.errorMessage?.contains("不一致") == true)

        // 404 与 adoption:null 同义：正常态，不弹错。
        await mock.setFetchAdoptionError(.http(status: 404, body: "{}"))
        await model.load(reviewId: "rev-404")
        XCTAssertNil(model.presentation)
        XCTAssertNil(model.record)
        XCTAssertNil(model.errorMessage)

        // lane=null && merged=false 不是有效裁决：按没有记录处理。
        await mock.setFetchAdoptionError(nil)
        await mock.setAdoptionEnvelope(
            AdoptionEnvelope(adoption: AdoptionRecord(
                reviewId: "rev-invalid", lane: nil, merged: false, note: "", adoptedAt: "t"
            )),
            for: "rev-invalid"
        )
        await model.load(reviewId: "rev-invalid")
        XCTAssertNil(model.presentation)
        XCTAssertNil(model.record)
    }

    // MARK: 5. 视图规则与线上编码

    func testReviewSynthesisViewRulesDisableActionsWithoutCallbacks() {
        let active = SynthesisJobPresentation.make(job: job(status: .running, stage: "synthesis"))
        let cancelling = SynthesisJobPresentation.make(job: job(
            status: .running, stage: "synthesis", cancelRequested: true
        ))
        let finished = SynthesisJobPresentation.make(job: job(status: .succeeded))

        XCTAssertTrue(ReviewSynthesisViewRules.submitDisabled(
            onSubmit: nil, isSubmitting: false, job: nil, scopeBlockedReason: nil, blockedReason: nil
        ))
        XCTAssertFalse(ReviewSynthesisViewRules.submitDisabled(
            onSubmit: {}, isSubmitting: false, job: nil, scopeBlockedReason: nil, blockedReason: nil
        ))
        XCTAssertTrue(ReviewSynthesisViewRules.submitDisabled(
            onSubmit: {}, isSubmitting: false, job: active, scopeBlockedReason: nil, blockedReason: nil
        ))
        XCTAssertTrue(ReviewSynthesisViewRules.submitDisabled(
            onSubmit: {}, isSubmitting: false, job: nil,
            scopeBlockedReason: .missingAuthoritativeTurnMapping, blockedReason: nil
        ))
        XCTAssertTrue(ReviewSynthesisViewRules.submitDisabled(
            onSubmit: {}, isSubmitting: false, job: nil, scopeBlockedReason: nil,
            blockedReason: "平台无可用评审模型"
        ))

        XCTAssertTrue(ReviewSynthesisViewRules.cancelDisabled(onCancel: nil, job: active, isCancelling: false))
        XCTAssertFalse(ReviewSynthesisViewRules.cancelDisabled(onCancel: {}, job: active, isCancelling: false))
        XCTAssertTrue(ReviewSynthesisViewRules.cancelDisabled(onCancel: {}, job: cancelling, isCancelling: false))
        XCTAssertTrue(ReviewSynthesisViewRules.cancelDisabled(onCancel: {}, job: finished, isCancelling: false))
        XCTAssertTrue(ReviewSynthesisViewRules.cancelDisabled(onCancel: {}, job: active, isCancelling: true))

        XCTAssertTrue(ReviewSynthesisViewRules.configurationDisabled(job: active, isSubmitting: false))
        XCTAssertTrue(ReviewSynthesisViewRules.configurationDisabled(job: nil, isSubmitting: true))
        XCTAssertFalse(ReviewSynthesisViewRules.configurationDisabled(job: finished, isSubmitting: false))

        XCTAssertTrue(ReviewSynthesisViewRules.laneJumpDisabled(onOpenLane: nil))
        XCTAssertFalse(ReviewSynthesisViewRules.laneJumpDisabled(onOpenLane: { _ in }))

        XCTAssertTrue(ReviewSynthesisViewRules.adoptDisabled(callback: nil, isSubmitting: false))
        XCTAssertFalse(ReviewSynthesisViewRules.adoptDisabled(callback: {}, isSubmitting: false))
        XCTAssertTrue(ReviewSynthesisViewRules.adoptDisabled(callback: {}, isSubmitting: true))

        XCTAssertTrue(ReviewSynthesisViewRules.noteDisabled(onChange: nil, isSubmitting: false))
        XCTAssertFalse(ReviewSynthesisViewRules.noteDisabled(onChange: { _ in }, isSubmitting: false))
        XCTAssertTrue(ReviewSynthesisViewRules.noteDisabled(onChange: { _ in }, isSubmitting: true))
    }

    func testReviewAndSynthesisWireDecodingAndExplicitReviewEncoding() throws {
        let optionsData = Data(#"{"rubric_ids":["r1"],"judge_models":["m1"],"max_lanes":5}"#.utf8)
        let options = try FachuanJSON.decoder().decode(ReviewOptions.self, from: optionsData)
        XCTAssertEqual(options, ReviewOptions(rubricIds: ["r1"], judgeModels: ["m1"], maxLanes: 5))

        let jobData = Data(#"""
        {"job_id":"job-9","session_id":"s1","turn":2,"status":"running","stage":"verify","error":"","cancel_requested":true,"review":true,"created":false,"created_at":"t1","updated_at":"t2","synthesis":null}
        """#.utf8)
        let decodedJob = try FachuanJSON.decoder().decode(SynthesisJob.self, from: jobData)
        XCTAssertEqual(decodedJob.jobId, "job-9")
        XCTAssertEqual(decodedJob.sessionId, "s1")
        XCTAssertEqual(decodedJob.turn, 2)
        XCTAssertEqual(decodedJob.status, .running)
        XCTAssertEqual(decodedJob.stage, "verify")
        XCTAssertEqual(decodedJob.cancelRequested, true)
        XCTAssertEqual(decodedJob.review, true)
        XCTAssertEqual(decodedJob.created, false)
        XCTAssertNil(decodedJob.synthesis)

        let request = SynthesisStartRequest(
            turn: 4, agents: ["pi"], model: "server-model", kind: "pi", review: false, credentialId: 7
        )
        let data = try FachuanJSON.encoder().encode(request)
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertEqual(object["turn"] as? Int, 4)
        XCTAssertEqual(object["agents"] as? [String], ["pi"])
        XCTAssertEqual(object["model"] as? String, "server-model")
        XCTAssertEqual(object["kind"] as? String, "pi")
        XCTAssertEqual(object["review"] as? Bool, false, "review=false 必须显式出现在报文里")
        XCTAssertEqual(object["credential_id"] as? Int, 7)

        let reviewRequest = ReviewRunRequest(turn: 4, agents: ["pi"], rubricId: "r1", judgeModels: ["m1"])
        let reviewData = try FachuanJSON.encoder().encode(reviewRequest)
        let reviewObject = try XCTUnwrap(JSONSerialization.jsonObject(with: reviewData) as? [String: Any])
        XCTAssertEqual(reviewObject["turn"] as? Int, 4)
        XCTAssertEqual(reviewObject["rubric_id"] as? String, "r1")
        XCTAssertEqual(reviewObject["judge_models"] as? [String], ["m1"])
    }
}

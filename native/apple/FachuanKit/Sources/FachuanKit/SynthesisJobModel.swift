import Foundation
import Observation

// MARK: - SynthesisJobModel

@MainActor
@Observable
public final class SynthesisJobModel {
    public private(set) var scope: ReviewScope?
    public private(set) var scopeBlockedReason: ReviewScopeBlockReason?
    /// 显式「先评审」开关：提交时永远作为 `review` 字段随请求下发。
    public var withReview: Bool
    public var kind: String
    public var model: String
    public var credentialId: Int?
    public private(set) var job: SynthesisJob?
    public private(set) var jobPresentation: SynthesisJobPresentation?
    public private(set) var synthesis: SynthesisPresentation?
    public private(set) var isSubmitting = false
    public private(set) var isCancelling = false
    public private(set) var isLoadingLatest = false
    public private(set) var errorMessage: String?
    public private(set) var submissionNotice: String?
    public private(set) var reusedExistingJobId: String?

    /// 回执（session_id + turn + job_id）登记任务中心的出口；每次任务状态更新都会回调。
    public var onTaskCenterRegister: ((SynthesisTaskCenterRegistration) -> Void)?
    /// 综合成功且本次先评审时，请外层回读评审卡。
    public var onReviewReloadRequested: ((ReviewScope) -> Void)?

    private let api: any ReviewSynthesisAPI
    private let clock: any ReviewSynthesisClock
    private let pollInterval: Duration
    private var pollTask: Task<Void, Never>?
    private var generation = UUID()
    private var reviewReloadDispatchedForJobId: String?

    public init(
        api: any ReviewSynthesisAPI,
        clock: any ReviewSynthesisClock = SystemReviewSynthesisClock(),
        pollInterval: Duration = .seconds(2),
        withReview: Bool = true,
        kind: String = "pi",
        model: String = "",
        credentialId: Int? = nil
    ) {
        self.api = api
        self.clock = clock
        self.pollInterval = pollInterval
        self.withReview = withReview
        self.kind = kind
        self.model = model
        self.credentialId = credentialId
    }

    public var taskCenterRegistration: SynthesisTaskCenterRegistration? {
        jobPresentation.map(SynthesisTaskCenterRegistration.init(job:))
    }

    public var blockedReason: String? {
        if let scopeBlockedReason { return scopeBlockedReason.displayText }
        guard scope != nil else { return "尚未确认综合范围与权威轮次" }
        return nil
    }

    public var canSubmit: Bool {
        blockedReason == nil && !isSubmitting && !(job?.status.isActive ?? false)
    }

    /// 接收权威解析结果；范围变化时只停本地轮询并清旧状态，绝不向后端发取消。
    public func updateScope(_ resolution: ReviewScopeResolution) {
        let nextScope = resolution.scope
        let nextBlocked = resolution.blockedReason
        guard nextScope != scope || nextBlocked != scopeBlockedReason else { return }
        stopLocalTracking()
        generation = UUID()
        scope = nextScope
        scopeBlockedReason = nextBlocked
        job = nil
        jobPresentation = nil
        synthesis = nil
        isSubmitting = false
        isCancelling = false
        isLoadingLatest = false
        errorMessage = nil
        submissionNotice = nil
        reusedExistingJobId = nil
        reviewReloadDispatchedForJobId = nil
    }

    /// 离开界面：只停止本地轮询与清空当前投影，不取消后台任务。
    public func leave() {
        stopLocalTracking()
        generation = UUID()
        job = nil
        jobPresentation = nil
        synthesis = nil
        isSubmitting = false
        isCancelling = false
        isLoadingLatest = false
        errorMessage = nil
        submissionNotice = nil
        reusedExistingJobId = nil
        reviewReloadDispatchedForJobId = nil
    }

    /// 提交综合任务（`POST .../synthesize`）。同一轮已有任务时服务端返回 `created=false`，直接复用。
    public func submit(track: Bool = true) async {
        guard let scope, scopeBlockedReason == nil, !isSubmitting else { return }
        if let job, job.status.isActive { return }
        let submitGeneration = generation
        isSubmitting = true
        errorMessage = nil
        submissionNotice = nil
        reusedExistingJobId = nil

        let normalizedKind = kind.trimmingCharacters(in: .whitespacesAndNewlines)
        let request = SynthesisStartRequest(
            turn: scope.turnValue,
            agents: scope.agents,
            model: model.trimmingCharacters(in: .whitespacesAndNewlines),
            kind: normalizedKind.isEmpty ? "pi" : normalizedKind,
            review: withReview,
            credentialId: credentialId
        )
        do {
            let receipt = try await api.startSynthesisJob(sessionId: scope.sessionId, request: request)
            isSubmitting = false
            guard submitGeneration == generation else { return }
            guard accept(receipt, for: scope, fromSubmit: true) else { return }
            if !receipt.created {
                submissionNotice = "这一轮已有进行中的综合任务，已复用现有任务，不重复提交"
            }
            if track, receipt.status.isActive {
                startTracking(jobId: receipt.jobId, generation: submitGeneration)
            }
        } catch {
            isSubmitting = false
            guard submitGeneration == generation else { return }
            errorMessage = ReviewSynthesisFailure.message(error)
        }
    }

    /// 回到某一轮：通过会话 job 接口恢复进度/结论，绝不重新提交。
    public func restore(track: Bool = true) async {
        guard let scope, scopeBlockedReason == nil else { return }
        stopLocalTracking()
        let restoreGeneration = generation
        isLoadingLatest = true
        errorMessage = nil
        submissionNotice = nil
        reusedExistingJobId = nil
        job = nil
        jobPresentation = nil
        synthesis = nil
        reviewReloadDispatchedForJobId = nil

        var latest: SynthesisJob?
        do {
            latest = try await api.fetchLatestSynthesisJob(sessionId: scope.sessionId, turn: scope.turnValue)
        } catch {
            if !ReviewSynthesisFailure.isNotFound(error) {
                errorMessage = ReviewSynthesisFailure.message(error)
            }
        }
        guard restoreGeneration == generation else { return }

        var saved: SynthesisResult?
        do {
            saved = try await api.fetchSynthesis(sessionId: scope.sessionId, turn: scope.turnValue)
        } catch {
            if !ReviewSynthesisFailure.isNotFound(error), errorMessage == nil {
                errorMessage = ReviewSynthesisFailure.message(error)
            }
        }
        guard restoreGeneration == generation else { return }
        isLoadingLatest = false

        if let saved {
            synthesis = SynthesisPresentation.make(from: saved)
        }
        if let latest {
            guard accept(latest, for: scope, fromSubmit: false) else { return }
            if latest.synthesis == nil, let saved {
                synthesis = SynthesisPresentation.make(from: saved)
            }
            if track, latest.status.isActive {
                startTracking(jobId: latest.jobId, generation: restoreGeneration)
            }
        }
    }

    /// 拉一次当前任务状态（供轮询使用）。返回任务是否仍在进行。
    @discardableResult
    public func refreshJob() async -> Bool {
        guard let scope, let current = job else { return false }
        let refreshGeneration = generation
        do {
            let receipt = try await api.fetchSynthesisJob(sessionId: scope.sessionId, jobId: current.jobId)
            guard refreshGeneration == generation else { return false }
            guard accept(receipt, for: scope, fromSubmit: false) else { return false }
            return receipt.status.isActive
        } catch {
            guard refreshGeneration == generation else { return false }
            errorMessage = ReviewSynthesisFailure.message(error)
            return false
        }
    }

    /// 请求取消：`cancel_requested` 只是等待后台停下，不等于 `cancelled`。
    public func cancel() async {
        guard let scope, let current = job, current.status.isActive, !isCancelling else { return }
        let cancelGeneration = generation
        isCancelling = true
        errorMessage = nil
        do {
            let receipt = try await api.cancelSynthesisJob(sessionId: scope.sessionId, jobId: current.jobId)
            isCancelling = false
            guard cancelGeneration == generation else { return }
            guard accept(receipt, for: scope, fromSubmit: false) else { return }
        } catch {
            isCancelling = false
            guard cancelGeneration == generation else { return }
            errorMessage = ReviewSynthesisFailure.message(error)
        }
    }

    public func reset() {
        stopLocalTracking()
        generation = UUID()
        scope = nil
        scopeBlockedReason = nil
        job = nil
        jobPresentation = nil
        synthesis = nil
        isSubmitting = false
        isCancelling = false
        isLoadingLatest = false
        errorMessage = nil
        submissionNotice = nil
        reusedExistingJobId = nil
        reviewReloadDispatchedForJobId = nil
    }

    // MARK: Private

    /// 校验回执与当前轮一致，更新投影并登记任务中心。任何缺字段/错轮次都不登记。
    @discardableResult
    private func accept(_ receipt: SynthesisJob, for scope: ReviewScope, fromSubmit: Bool) -> Bool {
        let jobId = receipt.jobId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !jobId.isEmpty, receipt.sessionId == scope.sessionId, receipt.turn == scope.turnValue else {
            errorMessage = "综合任务回执与当前会话轮次不一致，未登记任务中心"
            return false
        }
        if fromSubmit, !receipt.created {
            reusedExistingJobId = jobId
        }
        job = receipt
        let reused = reusedExistingJobId == jobId
        let presentation = SynthesisJobPresentation.make(job: receipt, reusedExisting: reused)
        jobPresentation = presentation
        if let result = receipt.synthesis {
            synthesis = SynthesisPresentation.make(from: result)
        }
        onTaskCenterRegister?(SynthesisTaskCenterRegistration(job: presentation))

        if receipt.status.isTerminal {
            stopLocalTracking()
            if receipt.status == .succeeded,
               receipt.review,
               reviewReloadDispatchedForJobId != jobId {
                reviewReloadDispatchedForJobId = jobId
                onReviewReloadRequested?(scope)
            }
        }
        return true
    }

    private func startTracking(jobId: String, generation trackingGeneration: UUID) {
        pollTask?.cancel()
        let interval = pollInterval
        let clock = self.clock
        pollTask = Task { [weak self] in
            while !Task.isCancelled {
                do {
                    try await clock.sleep(for: interval)
                } catch {
                    return
                }
                guard let self, self.generation == trackingGeneration else { return }
                let stillActive = await self.refreshJob()
                if !stillActive || self.job?.jobId != jobId { return }
            }
        }
    }

    private func stopLocalTracking() {
        pollTask?.cancel()
        pollTask = nil
    }
}

// MARK: - 采纳视图值 / AdoptionModel

public struct AdoptionPresentation: Equatable, Sendable {
    public let reviewId: String
    public let lane: String?
    public let merged: Bool
    public let note: String
    public let adoptedAt: String
    public let summaryText: String
    public let effectText: String
    public let displayText: String

    public static let effectText = "仅记录取舍，不改原答、不写文件、不升格团队事实"

    public static func make(record: AdoptionRecord?) -> AdoptionPresentation? {
        guard let record else { return nil }
        let reviewId = record.reviewId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !reviewId.isEmpty else { return nil }
        let rawLane = record.lane?.trimmingCharacters(in: .whitespacesAndNewlines)
        let lane = (rawLane?.isEmpty == false) ? rawLane : nil
        let merged = record.merged
        // `lane == nil && merged == false` 不是有效取舍，按没有记录处理。
        guard lane != nil || merged else { return nil }
        let note = record.note.trimmingCharacters(in: .whitespacesAndNewlines)
        let summary: String
        if let lane {
            summary = "已记录取舍：采纳 \(ReviewSynthesisAgentLabel.label(for: lane))"
        } else {
            summary = "已记录取舍：标为合并采纳"
        }
        var display = summary
        if !note.isEmpty { display += " · 理由：\(note)" }
        display += "（\(effectText)）"
        return AdoptionPresentation(
            reviewId: reviewId,
            lane: lane,
            merged: merged,
            note: note,
            adoptedAt: record.adoptedAt,
            summaryText: summary,
            effectText: effectText,
            displayText: display
        )
    }
}

@MainActor
@Observable
public final class AdoptionModel {
    public private(set) var reviewId: String?
    public private(set) var record: AdoptionRecord?
    public private(set) var presentation: AdoptionPresentation?
    public private(set) var isLoading = false
    public private(set) var isSubmitting = false
    public private(set) var errorMessage: String?

    private let api: any ReviewSynthesisAPI
    private var generation = UUID()

    public init(api: any ReviewSynthesisAPI) {
        self.api = api
    }

    /// 按 review_id 回读采纳记录；`adoption: null` / 404 都表示还没记录，是正常态。
    public func load(reviewId: String) async {
        let trimmed = reviewId.trimmingCharacters(in: .whitespacesAndNewlines)
        generation = UUID()
        let loadGeneration = generation
        self.reviewId = trimmed.isEmpty ? nil : trimmed
        record = nil
        presentation = nil
        errorMessage = nil
        isSubmitting = false
        guard !trimmed.isEmpty else {
            isLoading = false
            return
        }
        isLoading = true
        do {
            let envelope = try await api.fetchReviewAdoption(reviewId: trimmed)
            guard loadGeneration == generation else { return }
            isLoading = false
            guard let receipt = envelope.adoption else {
                record = nil
                presentation = nil
                return
            }
            guard receipt.reviewId == trimmed else {
                errorMessage = "采纳回执与当前评审不一致，未展示"
                return
            }
            let normalized = AdoptionPresentation.make(record: receipt)
            record = normalized.map {
                AdoptionRecord(
                    reviewId: $0.reviewId,
                    lane: $0.lane,
                    merged: $0.merged,
                    note: $0.note,
                    adoptedAt: $0.adoptedAt
                )
            }
            presentation = normalized
        } catch {
            guard loadGeneration == generation else { return }
            isLoading = false
            if ReviewSynthesisFailure.isNotFound(error) {
                record = nil
                presentation = nil
                return
            }
            errorMessage = ReviewSynthesisFailure.message(error)
        }
    }

    /// 记录取舍：只写采纳留痕，不改原答、不写文件、不升格团队事实。
    public func adopt(lane: String?, merged: Bool, note: String) async {
        guard let reviewId, !reviewId.isEmpty else {
            errorMessage = "尚无评审，不能记录取舍"
            return
        }
        let rawLane = lane?.trimmingCharacters(in: .whitespacesAndNewlines)
        let normalizedLane = (rawLane?.isEmpty == false) ? rawLane : nil
        guard normalizedLane != nil || merged else {
            errorMessage = "请选择采纳栏或标为合并采纳"
            return
        }
        let trimmedNote = note.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmedNote.count <= 500 else {
            errorMessage = "理由过长（最多 500 字）"
            return
        }
        guard !isSubmitting else { return }
        let adoptGeneration = generation
        isSubmitting = true
        errorMessage = nil
        let request = AdoptionRequest(lane: normalizedLane, merged: merged, note: trimmedNote)
        do {
            let receipt = try await api.adoptReview(reviewId: reviewId, request: request)
            isSubmitting = false
            guard adoptGeneration == generation else { return }
            guard receipt.reviewId == reviewId else {
                errorMessage = "采纳回执与当前评审不一致，未展示"
                return
            }
            guard let next = AdoptionPresentation.make(record: receipt) else {
                errorMessage = "服务端回执没有有效的取舍对象"
                return
            }
            record = AdoptionRecord(
                reviewId: next.reviewId,
                lane: next.lane,
                merged: next.merged,
                note: next.note,
                adoptedAt: next.adoptedAt
            )
            presentation = next
        } catch {
            isSubmitting = false
            guard adoptGeneration == generation else { return }
            errorMessage = ReviewSynthesisFailure.message(error)
        }
    }

    public func reset() {
        generation = UUID()
        reviewId = nil
        record = nil
        presentation = nil
        isLoading = false
        isSubmitting = false
        errorMessage = nil
    }
}

import Foundation

// MARK: - 综合视图值

public enum SynthesisJobPhase: Hashable, Sendable {
    case queued
    case review
    case synthesis
    case verify
    case saving
    case finished
    case unknown

    public var label: String {
        switch self {
        case .queued: return "排队中"
        case .review: return "评审中"
        case .synthesis: return "综合中"
        case .verify: return "核验引用中"
        case .saving: return "保存中"
        case .finished: return "最终"
        case .unknown: return "生成中"
        }
    }

    public static func make(status: SynthesisJobStatus, stage: String) -> SynthesisJobPhase {
        switch status {
        case .queued:
            return .queued
        case .running:
            switch stage.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
            case "review": return .review
            case "synthesis": return .synthesis
            case "verify": return .verify
            case "saving": return .saving
            default: return .unknown
            }
        case .succeeded, .failed, .cancelled:
            return .finished
        }
    }
}

public struct SynthesisJobPresentation: Equatable, Sendable, Identifiable {
    public let jobId: String
    public let sessionId: String
    public let turn: Int
    public let status: SynthesisJobStatus
    public let stage: String
    public let phase: SynthesisJobPhase
    public let phaseText: String
    public let statusText: String
    public let progressText: String
    public let error: String
    public let cancelRequested: Bool
    public let isActive: Bool
    public let isCancelled: Bool
    public let isTerminal: Bool
    public let canCancel: Bool
    public let reviewEnabled: Bool
    public let isReusedExisting: Bool
    public let updatedAt: String

    public var id: String { jobId }

    public static func make(job: SynthesisJob, reusedExisting: Bool = false) -> SynthesisJobPresentation {
        let phase = SynthesisJobPhase.make(status: job.status, stage: job.stage)
        let active = job.status.isActive
        let cancelled = job.status == .cancelled

        let progressText: String
        if active && job.cancelRequested {
            progressText = "正在取消…"
        } else if job.status == .queued {
            progressText = "排队中…"
        } else if job.status == .running {
            switch phase {
            case .review: progressText = "评审中…"
            case .synthesis: progressText = "综合中…"
            case .verify: progressText = "核验引用中…"
            case .saving: progressText = "保存中…"
            default: progressText = "生成中…"
            }
        } else {
            switch job.status {
            case .succeeded: progressText = "已完成"
            case .failed: progressText = "失败"
            case .cancelled: progressText = "已取消"
            default: progressText = "状态未知"
            }
        }

        let statusText: String
        if active {
            statusText = job.cancelRequested ? "正在取消…" : "进行中"
        } else {
            switch job.status {
            case .succeeded: statusText = "已完成"
            case .failed: statusText = "失败"
            case .cancelled: statusText = "已取消"
            default: statusText = "状态未知"
            }
        }

        return SynthesisJobPresentation(
            jobId: job.jobId,
            sessionId: job.sessionId,
            turn: job.turn,
            status: job.status,
            stage: job.stage,
            phase: phase,
            phaseText: phase == .finished ? statusText : progressText,
            statusText: statusText,
            progressText: progressText,
            error: job.error,
            cancelRequested: job.cancelRequested,
            isActive: active,
            isCancelled: cancelled,
            isTerminal: !active,
            canCancel: active && !job.cancelRequested,
            reviewEnabled: job.review,
            isReusedExisting: reusedExisting,
            updatedAt: job.updatedAt
        )
    }
}

public struct SynthesisLaneReference: Equatable, Sendable, Identifiable {
    public let lane: String
    public let label: String

    public var id: String { lane }
}

public struct SynthesisDroppedLane: Equatable, Sendable, Identifiable {
    public let lane: String
    public let label: String
    public let reason: String
    public let reasonText: String

    public var id: String { lane }
}

public struct SynthesisPresentationCitation: Equatable, Sendable, Identifiable {
    public let lane: String
    public let label: String
    public let quote: String

    public var id: String { "\(lane)|\(quote)" }
}

/// 综合结论卡的值：保留参与栏 / 未纳入栏 / 来源锚点 / 未核验，不丢少一栏的线索。
public struct SynthesisPresentation: Equatable, Sendable {
    public let synthesisId: String
    public let sessionId: String
    public let turn: Int
    public let text: String
    public let model: String
    public let lanesUsed: [SynthesisLaneReference]
    public let dropped: [SynthesisDroppedLane]
    public let citations: [SynthesisPresentationCitation]
    public let unverified: [String]
    public let tokens: [String: Int]

    public static let citationsTitle = "来源锚点（哪一栏引的，不是核验结果）"
    public static let unverifiedTitle = "未核验（本轮检索没兜住，不等于引用有误）"
    public static let lanesUsedTitle = "参与栏"
    public static let droppedTitle = "未参与合成"

    public var isRenderable: Bool {
        !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    public var tokenSummaryText: String? {
        let prompt = tokens["prompt"] ?? tokens["input"] ?? 0
        let completion = tokens["completion"] ?? tokens["output"] ?? 0
        let total = tokens["total"] ?? (prompt + completion)
        guard total > 0 else { return nil }
        return "tokens \(total)（提示 \(prompt) / 完成 \(completion)）"
    }

    public static func droppedReasonLabel(_ raw: String) -> String {
        switch raw.trimmingCharacters(in: .whitespacesAndNewlines) {
        case "empty": return "本轮无正文"
        case "failed": return "本轮失败"
        case "too_long": return "超长被截"
        default: return raw
        }
    }

    public static func make(from result: SynthesisResult) -> SynthesisPresentation {
        SynthesisPresentation(
            synthesisId: result.synthesisId,
            sessionId: result.sessionId,
            turn: result.turn,
            text: result.text,
            model: result.model,
            lanesUsed: result.lanesUsed.map {
                SynthesisLaneReference(lane: $0, label: ReviewSynthesisAgentLabel.label(for: $0))
            },
            dropped: result.dropped.map {
                SynthesisDroppedLane(
                    lane: $0.lane,
                    label: ReviewSynthesisAgentLabel.label(for: $0.lane),
                    reason: $0.reason,
                    reasonText: droppedReasonLabel($0.reason)
                )
            },
            citations: result.citations.map {
                SynthesisPresentationCitation(
                    lane: $0.lane,
                    label: ReviewSynthesisAgentLabel.label(for: $0.lane),
                    quote: $0.quote
                )
            },
            unverified: result.unverified,
            tokens: result.tokens
        )
    }
}

/// 登记到全局任务中心的综合任务值：必须带齐 session_id + turn + job_id。
public struct SynthesisTaskCenterRegistration: Equatable, Sendable, Identifiable {
    public let sessionId: String
    public let turn: Int
    public let jobId: String
    public let status: SynthesisJobStatus
    public let stage: String
    public let phase: SynthesisJobPhase
    public let progressText: String
    public let error: String
    public let cancelRequested: Bool
    public let review: Bool
    public let isActive: Bool
    public let isCancelled: Bool
    public let isReusedExisting: Bool
    public let updatedAt: String

    public var id: String { "synthesis|\(sessionId)|\(turn)|\(jobId)" }
    public var title: String { "综合结论 · 第 \(turn) 轮" }

    public init(job: SynthesisJobPresentation) {
        sessionId = job.sessionId
        turn = job.turn
        jobId = job.jobId
        status = job.status
        stage = job.stage
        phase = job.phase
        progressText = job.progressText
        error = job.error
        cancelRequested = job.cancelRequested
        review = job.reviewEnabled
        isActive = job.isActive
        isCancelled = job.isCancelled
        isReusedExisting = job.isReusedExisting
        updatedAt = job.updatedAt
    }
}

public protocol ReviewSynthesisClock: Sendable {
    func sleep(for duration: Duration) async throws
}

public struct SystemReviewSynthesisClock: ReviewSynthesisClock {
    public init() {}
    public func sleep(for duration: Duration) async throws {
        try await Task.sleep(for: duration)
    }
}

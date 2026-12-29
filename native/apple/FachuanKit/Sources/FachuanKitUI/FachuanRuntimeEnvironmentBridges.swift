import Foundation
import SwiftUI
import FachuanKit

// MARK: - 通知名扩展（避免拉长 SessionFilter.swift 超过 500 行棘轮）

public extension Notification.Name {
    static let fachuanOpenAudioTranscriber = Notification.Name("fachuanOpenAudioTranscriber")
    static let fachuanFindNavigate = Notification.Name("fachuanFindNavigate")
}

// MARK: - MAC-18 双屏质证投送环境桥

public struct FachuanPresenterPushHandler: Sendable {
    public let isPresenting: @MainActor @Sendable () -> Bool
    public let pushEvidence: @MainActor @Sendable (_ data: Data, _ page: Int, _ spotlight: CGRect?) -> Void
    public let pushTimeline: @MainActor @Sendable (_ lines: [String]) -> Void
    public let pushRelations: @MainActor @Sendable (_ lines: [String]) -> Void

    public init(
        isPresenting: @escaping @MainActor @Sendable () -> Bool,
        pushEvidence: @escaping @MainActor @Sendable (_ data: Data, _ page: Int, _ spotlight: CGRect?) -> Void,
        pushTimeline: @escaping @MainActor @Sendable (_ lines: [String]) -> Void,
        pushRelations: @escaping @MainActor @Sendable (_ lines: [String]) -> Void
    ) {
        self.isPresenting = isPresenting
        self.pushEvidence = pushEvidence
        self.pushTimeline = pushTimeline
        self.pushRelations = pushRelations
    }
}

private struct FachuanPresenterPushHandlerKey: EnvironmentKey {
    static let defaultValue: FachuanPresenterPushHandler? = nil
}

// MARK: - MAC-20 证据核验加密落库 & 质证表导出环境桥

public struct FachuanVerificationPersistenceBridge: Sendable {
    public let records: [String: [EvidenceVerificationRecord]]
    public let onRecord: @MainActor @Sendable (EvidenceVerificationRecord) -> Void
    public let onExportMarkdown: @MainActor @Sendable () -> Void
    public let onExportCSV: @MainActor @Sendable () -> Void

    public init(
        records: [String: [EvidenceVerificationRecord]],
        onRecord: @escaping @MainActor @Sendable (EvidenceVerificationRecord) -> Void,
        onExportMarkdown: @escaping @MainActor @Sendable () -> Void,
        onExportCSV: @escaping @MainActor @Sendable () -> Void
    ) {
        self.records = records
        self.onRecord = onRecord
        self.onExportMarkdown = onExportMarkdown
        self.onExportCSV = onExportCSV
    }
}

private struct FachuanVerificationBridgeKey: EnvironmentKey {
    static let defaultValue: FachuanVerificationPersistenceBridge? = nil
}

// MARK: - SSE 活动进展与结构化 WorkReport 环境桥

public struct FachuanActivityStatus: Equatable, Sendable {
    public let notice: String?
    public let workReport: WorkReport?

    public init(notice: String? = nil, workReport: WorkReport? = nil) {
        self.notice = notice
        self.workReport = workReport
    }
}

private struct FachuanActivityStatusKey: EnvironmentKey {
    static let defaultValue = FachuanActivityStatus()
}

// MARK: - MAC-32 离线录音转写入口环境桥

private struct FachuanOpenAudioTranscriberKey: EnvironmentKey {
    static let defaultValue: (@MainActor @Sendable () -> Void)? = nil
}

public extension EnvironmentValues {
    var fachuanPresenterPushHandler: FachuanPresenterPushHandler? {
        get { self[FachuanPresenterPushHandlerKey.self] }
        set { self[FachuanPresenterPushHandlerKey.self] = newValue }
    }

    var fachuanVerificationBridge: FachuanVerificationPersistenceBridge? {
        get { self[FachuanVerificationBridgeKey.self] }
        set { self[FachuanVerificationBridgeKey.self] = newValue }
    }

    var fachuanOpenAudioTranscriber: (@MainActor @Sendable () -> Void)? {
        get { self[FachuanOpenAudioTranscriberKey.self] }
        set { self[FachuanOpenAudioTranscriberKey.self] = newValue }
    }

    var fachuanActivityStatus: FachuanActivityStatus {
        get { self[FachuanActivityStatusKey.self] }
        set { self[FachuanActivityStatusKey.self] = newValue }
    }
}

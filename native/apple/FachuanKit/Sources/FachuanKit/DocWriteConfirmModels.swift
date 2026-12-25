import Foundation

// MARK: - 画布 ack 策略

public enum CanvasAckDenial: Equatable, Sendable {
    case noCanvasHolder
    case mirrorNotRequested
    case syncNotSucceeded
    case missingFileURL

    public var message: String {
        switch self {
        case .noCanvasHolder:
            return "未真实持有画布，不能登记画布已同步。"
        case .mirrorNotRequested:
            return "本次写回未请求画布重放，不需要 ack。"
        case .syncNotSucceeded:
            return "编辑器同步尚未成功，不能 ack。"
        case .missingFileURL:
            return "缺少文件地址，无法登记画布已同步。"
        }
    }
}

public struct CanvasAckRequest: Equatable, Sendable {
    public var holdsCanvas: Bool
    public var mirrorRequested: Bool
    public var syncSucceeded: Bool
    public var fileURL: String?

    public init(
        holdsCanvas: Bool,
        mirrorRequested: Bool = true,
        syncSucceeded: Bool,
        fileURL: String? = nil
    ) {
        self.holdsCanvas = holdsCanvas
        self.mirrorRequested = mirrorRequested
        self.syncSucceeded = syncSucceeded
        self.fileURL = fileURL
    }
}

public enum CanvasAckDecision: Equatable, Sendable {
    case ack(fileURL: String)
    case deny(CanvasAckDenial)

    public var shouldAck: Bool {
        if case .ack = self { return true }
        return false
    }

    public var fileURL: String? {
        if case .ack(let fileURL) = self { return fileURL }
        return nil
    }

    public var denial: CanvasAckDenial? {
        if case .deny(let denial) = self { return denial }
        return nil
    }

    public var message: String {
        switch self {
        case .ack: return "画布已同步，可以登记 ack。"
        case .deny(let denial): return denial.message
        }
    }
}

public enum CanvasAckPolicy {
    /// 只有「真实持有画布 + 本次需要重放 + 编辑器同步成功 + 有文件地址」四点全满足才可 ack；
    /// 落笔失败或只是收到 HTTP 200 都不满足。
    public static func decide(_ request: CanvasAckRequest) -> CanvasAckDecision {
        guard request.holdsCanvas else { return .deny(.noCanvasHolder) }
        guard request.mirrorRequested else { return .deny(.mirrorNotRequested) }
        guard request.syncSucceeded else { return .deny(.syncNotSucceeded) }
        let fileURL = (request.fileURL ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !fileURL.isEmpty else { return .deny(.missingFileURL) }
        return .ack(fileURL: fileURL)
    }

    public static func decide(
        holdsCanvas: Bool,
        mirrorRequested: Bool = true,
        syncSucceeded: Bool,
        fileURL: String?
    ) -> CanvasAckDecision {
        decide(CanvasAckRequest(
            holdsCanvas: holdsCanvas,
            mirrorRequested: mirrorRequested,
            syncSucceeded: syncSucceeded,
            fileURL: fileURL
        ))
    }

    public static func canAck(_ request: CanvasAckRequest) -> Bool {
        decide(request).shouldAck
    }
}

// MARK: - 写回确认展示模型（供 WriteConfirmView 值驱动渲染）

public struct WriteConfirmModel: Equatable, Sendable {
    public var preflight: WritePreflight
    public var settings: DocWriteSettings
    public var filename: String
    public var originalVersion: String
    public var diffSummary: String
    public var canRestore: Bool
    public var restoreNote: String?
    public var isSubmitting: Bool
    /// 最近一次提交的回执结论（如「已写入磁盘」「等待编辑器处理」或失败原因）；
    /// 非 `.written` 时不关闭确认面板，让律师看到真实结果再决定。
    public var outcomeNotice: String?
    /// 已提交过但未确认落盘，或结果未知：锁住确认键，避免对同一批修订盲重发。
    public var requiresReopen: Bool
    /// 最近一次提交的回执（只读展示；不参与门禁/成功判定）。
    public var receipt: WriteReceipt?
    /// true 表示这条回执由客户端补记（未收到服务端回执），不能当作服务端原文。
    public var receiptIsClientOnly: Bool

    public init(
        preflight: WritePreflight,
        settings: DocWriteSettings = .disabled,
        filename: String? = nil,
        originalVersion: String? = nil,
        diffSummary: String = "",
        canRestore: Bool = false,
        restoreNote: String? = nil,
        isSubmitting: Bool = false,
        outcomeNotice: String? = nil,
        requiresReopen: Bool = false,
        receipt: WriteReceipt? = nil,
        receiptIsClientOnly: Bool = false
    ) {
        self.preflight = preflight
        self.settings = settings
        self.filename = filename ?? preflight.filename
        self.originalVersion = originalVersion ?? Self.defaultOriginalVersion(preflight.baseMtime)
        self.diffSummary = diffSummary
        self.canRestore = canRestore
        self.restoreNote = restoreNote
        self.isSubmitting = isSubmitting
        self.outcomeNotice = outcomeNotice
        self.requiresReopen = requiresReopen
        self.receipt = receipt
        self.receiptIsClientOnly = receiptIsClientOnly
    }

    private static func defaultOriginalVersion(_ baseMtime: Double?) -> String {
        guard let baseMtime, baseMtime.isFinite else { return "原版本未提供" }
        return String(format: "基准 mtime %.3f", baseMtime)
    }

    public var decision: WriteGateDecision { preflight.evaluate(settings: settings) }
    public var isWriteBackEnabled: Bool { settings.writeBackEnabled }
    public var blockReasons: [WriteGateBlockReason] { decision.blockReasons }
    public var blockMessage: String? { decision.message }
    public var canConfirm: Bool { decision.isAllowed && !isSubmitting && !requiresReopen }

    public var gateStatusText: String {
        if !isWriteBackEnabled { return "写回关闭" }
        if requiresReopen { return isSubmitting ? "写回中…" : "需重新核对" }
        if decision.isAllowed { return isSubmitting ? "写回中…" : "门禁通过" }
        return "门禁阻断"
    }

    public var scopeText: String { preflight.scopeText }

    public var filenameText: String {
        let trimmed = filename.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "未选择文件" : trimmed
    }

    public var originalVersionText: String {
        let trimmed = originalVersion.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "原版本未提供" : trimmed
    }

    public var candidateVersionText: String {
        guard let version = preflight.candidateVersion, version > 0 else { return "候选稿版本缺失" }
        return "候选稿 v\(version)"
    }

    public var adoptionText: String {
        "已采纳 \(preflight.adoptedCount) 条 · 未采纳 \(preflight.unadoptedCount) 条"
    }

    public var diffSummaryText: String {
        let trimmed = diffSummary.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "未提供差异摘要" : trimmed
    }

    public var editorImpactText: String {
        switch (preflight.mirrorToCanvas, preflight.hasCanvasHolder) {
        case (true, true):
            return "会影响当前画布：写盘后等待编辑器重放并确认同步。"
        case (true, false):
            return "要求重放到画布但未真实持有画布，无法验证（已阻断）。"
        case (false, true):
            return "仅写盘：未请求画布重放，当前打开的编辑器不会同步。"
        case (false, false):
            return "仅写盘：当前未持有画布，不影响编辑器。"
        }
    }

    public var recoverabilityText: String {
        let trimmed = (restoreNote ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty { return trimmed }
        return canRestore
            ? "可恢复：恢复前会先留存当前稿，可用 previous_seq 再次恢复。"
            : "不可恢复：缺少并发保护或可恢复版本。"
    }

    /// 回执详情固定 7 行：缺失字段显示「未采集」；客户端补记不推断写盘结果。
    public var receiptDetailRows: [(label: String, value: String)] {
        guard let receipt else { return [] }
        if receiptIsClientOnly {
            return [
                (label: "结论", value: "未确认（未收到服务端回执）"),
                (label: "模式", value: "未确认"),
                (label: "写盘", value: "未确认"),
                (label: "画布镜像", value: "未确认"),
                (label: "上一版本", value: "未采集"),
                (label: "HTTP 状态", value: receipt.httpStatus.map { String($0) } ?? "未采集"),
                (label: "原因", value: Self.receiptReasonText(receipt.reason)),
            ]
        }
        return [
            (label: "结论", value: receipt.applied ? "是（applied=true）" : "否（applied=false）"),
            (label: "模式", value: Self.receiptModeText(receipt.mode)),
            (label: "写盘", value: receipt.wroteDisk ? "是（wroteDisk=true）" : "否（wroteDisk=false）"),
            (label: "画布镜像", value: receipt.mirrorToCanvas ? "是（mirrorToCanvas=true）" : "否（mirrorToCanvas=false）"),
            (label: "上一版本", value: receipt.previousSeq.map { String($0) } ?? "未采集"),
            (label: "HTTP 状态", value: receipt.httpStatus.map { String($0) } ?? "未采集"),
            (label: "原因", value: Self.receiptReasonText(receipt.reason)),
        ]
    }

    /// 复制回执只带固定字段，不带 scope / filename / subpath 等案件路径。
    public var receiptCopyText: String? {
        guard let receipt else { return nil }
        let header = receiptIsClientOnly
            ? "法穿写回回执（客户端记录，不作为成功判定）"
            : "法穿写回回执（只读展示，不作为成功判定）"
        let rows: [(key: String, value: String)]
        if receiptIsClientOnly {
            rows = [
                (key: "applied", value: "未确认"),
                (key: "mode", value: "未确认"),
                (key: "wroteDisk", value: "未确认"),
                (key: "mirrorToCanvas", value: "未确认"),
                (key: "previousSeq", value: "未采集"),
                (key: "httpStatus", value: receipt.httpStatus.map { String($0) } ?? "未采集"),
                (key: "reason", value: Self.receiptReasonText(receipt.reason)),
            ]
        } else {
            rows = [
                (key: "applied", value: receipt.applied ? "true" : "false"),
                (key: "mode", value: Self.receiptModeText(receipt.mode)),
                (key: "wroteDisk", value: receipt.wroteDisk ? "true" : "false"),
                (key: "mirrorToCanvas", value: receipt.mirrorToCanvas ? "true" : "false"),
                (key: "previousSeq", value: receipt.previousSeq.map { String($0) } ?? "未采集"),
                (key: "httpStatus", value: receipt.httpStatus.map { String($0) } ?? "未采集"),
                (key: "reason", value: Self.receiptReasonText(receipt.reason)),
            ]
        }
        return ([header] + rows.map { "\($0.key): \($0.value)" }).joined(separator: "\n")
    }

    private static func receiptModeText(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "—" : trimmed
    }

    /// 控制字符（含 `\n`/`\t`）先替换为空格再折叠空白，避免英文/中文词粘连。
    private static func receiptReasonText(_ raw: String) -> String {
        let cleaned = raw.components(separatedBy: .controlCharacters).joined(separator: " ")
        let collapsed = cleaned.split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
        guard !collapsed.isEmpty else { return "—" }
        if collapsed.count <= 200 { return collapsed }
        return String(collapsed.prefix(200)) + "…"
    }

    public var confirmButtonTitle: String {
        isSubmitting ? "写回中…" : "确认写回"
    }
}

// MARK: - 成果区结构化写回请求与服务端基准时间解析

public struct WorkspaceWriteBackRequest: Equatable, Sendable {
    public var ownerKind: String
    public var ownerID: Int
    public var subpath: String
    public var baseMtime: Double?
    public var candidateVersion: Int?
    public var adoptedCount: Int
    public var unadoptedCount: Int
    public var conflictCount: Int
    public var diffSummary: String
    public var patches: [DocApplyBatchRequest.Patch]
    public var draftText: String

    public init(
        ownerKind: String,
        ownerID: Int,
        subpath: String,
        baseMtime: Double? = nil,
        candidateVersion: Int? = nil,
        adoptedCount: Int = 0,
        unadoptedCount: Int = 0,
        conflictCount: Int = 0,
        diffSummary: String = "",
        patches: [DocApplyBatchRequest.Patch] = [],
        draftText: String = ""
    ) {
        self.ownerKind = ownerKind
        self.ownerID = ownerID
        self.subpath = subpath
        self.baseMtime = baseMtime
        self.candidateVersion = candidateVersion
        self.adoptedCount = adoptedCount
        self.unadoptedCount = unadoptedCount
        self.conflictCount = conflictCount
        self.diffSummary = diffSummary
        self.patches = patches
        self.draftText = draftText
    }

    public var isDocx: Bool {
        subpath.trimmingCharacters(in: .whitespacesAndNewlines).lowercased().hasSuffix(".docx")
    }
}

public enum DocWriteTimestampParser {
    /// 解析服务端 `FolderFileEntry.modifiedAt`（ISO-8601，可能无时区）或 `Last-Modified`（RFC-1123）为 Unix 秒；
    /// 无法可靠解析时返回 `nil`，绝不伪造当前时间或 `0`。
    public static func parseEpochSeconds(_ raw: String?) -> Double? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        if let numeric = Double(trimmed), numeric.isFinite, numeric > 0 {
            return numeric
        }
        let isoFractional = ISO8601DateFormatter()
        isoFractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = isoFractional.date(from: trimmed) {
            return date.timeIntervalSince1970
        }
        let isoPlain = ISO8601DateFormatter()
        isoPlain.formatOptions = [.withInternetDateTime]
        if let date = isoPlain.date(from: trimmed) {
            return date.timeIntervalSince1970
        }
        // 后端 `bound_folder_browse.list_entries` 目前返回无时区 ISO 串
        // （`datetime.fromtimestamp(mtime).isoformat(timespec="seconds")`）。
        // 与 Web 端 `new Date(modified_at)` 的口径一致：按本机本地时区解释。
        for format in ["yyyy-MM-dd'T'HH:mm:ss.SSSSSS", "yyyy-MM-dd'T'HH:mm:ss.SSS", "yyyy-MM-dd'T'HH:mm:ss"] {
            let naive = DateFormatter()
            naive.locale = Locale(identifier: "en_US_POSIX")
            naive.timeZone = .current
            naive.dateFormat = format
            if let date = naive.date(from: trimmed) {
                return date.timeIntervalSince1970
            }
        }
        let httpFormatter = DateFormatter()
        httpFormatter.locale = Locale(identifier: "en_US_POSIX")
        httpFormatter.timeZone = TimeZone(secondsFromGMT: 0)
        httpFormatter.dateFormat = "EEE, dd MMM yyyy HH:mm:ss zzz"
        if let date = httpFormatter.date(from: trimmed) {
            return date.timeIntervalSince1970
        }
        return nil
    }
}

import Foundation

// C5/C6 写回与恢复门禁：全部是不触网、不落盘的纯值模型。
// 壳层只在门禁通过且用户显式确认后发请求；这里的任何类型都不会自行调接口。

// MARK: - 写回默认关闭

/// 写回总开关。默认关闭；只有调用方显式打开才可能通过预检。
public struct DocWriteSettings: Equatable, Sendable {
    public var writeBackEnabled: Bool

    public init(writeBackEnabled: Bool = false) {
        self.writeBackEnabled = writeBackEnabled
    }

    public static let disabled = DocWriteSettings()
    public static let enabled = DocWriteSettings(writeBackEnabled: true)
}

// MARK: - 写回预检

public enum WriteGateBlockReason: String, Equatable, Sendable, CaseIterable {
    case writeBackDisabled
    case missingFileAnchor
    case missingBaseMtime
    case missingCandidateVersion
    case conflictsPresent
    case formatUnsupported
    case canvasMirrorUnverifiable

    public var message: String {
        switch self {
        case .writeBackDisabled:
            return "写回默认关闭，需显式开启后才能提交。"
        case .missingFileAnchor:
            return "缺少文件锚（ownerKind / ownerID / subpath），禁止写回。"
        case .missingBaseMtime:
            return "缺少 base_mtime（乐观锁锚），禁止写回。"
        case .missingCandidateVersion:
            return "缺少候选稿版本，禁止写回。"
        case .conflictsPresent:
            return "仍有未解决冲突，禁止写回。"
        case .formatUnsupported:
            return "当前文件格式不支持写回（仅支持 docx）。"
        case .canvasMirrorUnverifiable:
            return "要求画布重放但未真实持有画布，仅画布结果不可证明，禁止写回。"
        }
    }
}

public enum WriteGateDecision: Equatable, Sendable {
    case allowed
    case blocked([WriteGateBlockReason])

    public var isAllowed: Bool {
        if case .allowed = self { return true }
        return false
    }

    public var blockReasons: [WriteGateBlockReason] {
        if case .blocked(let reasons) = self { return reasons }
        return []
    }

    public var message: String? {
        let reasons = blockReasons
        guard !reasons.isEmpty else { return nil }
        return reasons.map(\.message).joined(separator: "\n")
    }
}

/// 写回前必须回答的问题：文件锚、原稿锁、候选稿版本、冲突、格式与画布回放是否都可证。
public struct WritePreflight: Equatable, Sendable {
    public var ownerKind: String
    public var ownerID: Int
    public var subpath: String
    public var baseMtime: Double?
    public var candidateVersion: Int?
    public var adoptedCount: Int
    public var unadoptedCount: Int
    public var conflictCount: Int
    public var mirrorToCanvas: Bool
    public var hasCanvasHolder: Bool
    public var formatSupported: Bool

    public init(
        ownerKind: String,
        ownerID: Int,
        subpath: String,
        baseMtime: Double? = nil,
        candidateVersion: Int? = nil,
        adoptedCount: Int = 0,
        unadoptedCount: Int = 0,
        conflictCount: Int = 0,
        mirrorToCanvas: Bool = false,
        hasCanvasHolder: Bool = false,
        formatSupported: Bool = true
    ) {
        self.ownerKind = ownerKind
        self.ownerID = ownerID
        self.subpath = subpath
        self.baseMtime = baseMtime
        self.candidateVersion = candidateVersion
        self.adoptedCount = adoptedCount
        self.unadoptedCount = unadoptedCount
        self.conflictCount = conflictCount
        self.mirrorToCanvas = mirrorToCanvas
        self.hasCanvasHolder = hasCanvasHolder
        self.formatSupported = formatSupported
    }

    private var normalizedOwnerKind: String {
        ownerKind.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    }

    public var ownerLabel: String {
        switch normalizedOwnerKind {
        case "case": return "案件"
        case "contract": return "合同"
        case "": return "未知范围"
        default: return ownerKind
        }
    }

    public var filename: String {
        let trimmed = subpath.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.split(whereSeparator: { $0 == "/" || $0 == "\\" }).last.map(String.init) ?? ""
    }

    public var scopeText: String {
        let id = ownerID > 0 ? "#\(ownerID)" : "#?"
        let path = subpath.trimmingCharacters(in: .whitespacesAndNewlines)
        return "\(ownerLabel) \(id) · \(path.isEmpty ? "未选择文件" : path)"
    }

    public var hasFileAnchor: Bool {
        guard normalizedOwnerKind == "case" || normalizedOwnerKind == "contract", ownerID > 0 else {
            return false
        }
        // 与 DocumentKey 共用同一套可信相对路径判定：反斜杠、绝对路径、控制字符、
        // 空段与 `..` 全部拒绝；不能只按 "/" 切分而放过 `..\\evil.docx`。
        // 必须按原始 subpath 校验：带前后空格或反斜杠的路径即使 trim 后像相对路径，
        // 也不能交给写回接口当作可信文件锚。
        guard let trusted = DocumentKey.trustedSubpath(subpath), trusted == subpath else { return false }
        return true
    }

    /// 写回默认关闭：不传 settings 时一定先被 `.writeBackDisabled` 阻断。
    public func evaluate(settings: DocWriteSettings = .disabled) -> WriteGateDecision {
        var reasons: [WriteGateBlockReason] = []
        if !settings.writeBackEnabled { reasons.append(.writeBackDisabled) }
        if !hasFileAnchor { reasons.append(.missingFileAnchor) }
        if baseMtime == nil || baseMtime?.isFinite == false || (baseMtime ?? 0) < 0 {
            reasons.append(.missingBaseMtime)
        }
        if candidateVersion == nil || (candidateVersion ?? 0) <= 0 {
            reasons.append(.missingCandidateVersion)
        }
        if conflictCount > 0 { reasons.append(.conflictsPresent) }
        if !formatSupported { reasons.append(.formatUnsupported) }
        // 服务端要求回放画布、本地却未真实持有画布：结果无法证明，禁止放行。
        if mirrorToCanvas && !hasCanvasHolder { reasons.append(.canvasMirrorUnverifiable) }
        return reasons.isEmpty ? .allowed : .blocked(reasons)
    }
}

// MARK: - 写回回执解释

/// 后端 `DocWriteResultOut`（以及回滚回执里同名的 `previous_seq`）的客户端值。
public struct WriteReceipt: Equatable, Sendable, Decodable {
    public var applied: Bool
    public var mode: String
    public var wroteDisk: Bool
    public var mirrorToCanvas: Bool
    public var previousSeq: Int?
    public var reason: String
    /// 仅作辅助信息，绝不作为成功依据：HTTP 200 也必须由回执字段自证。
    /// 由传输层从成功响应补传（`DocApplyHTTPResponse.httpStatus`）；响应体不含此字段。
    public var httpStatus: Int?

    public init(
        applied: Bool,
        mode: String = "disk",
        wroteDisk: Bool = true,
        mirrorToCanvas: Bool = false,
        previousSeq: Int? = nil,
        reason: String = "",
        httpStatus: Int? = nil
    ) {
        self.applied = applied
        self.mode = mode
        self.wroteDisk = wroteDisk
        self.mirrorToCanvas = mirrorToCanvas
        self.previousSeq = previousSeq
        self.reason = reason
        self.httpStatus = httpStatus
    }

    // 注意：FachuanJSON.decoder() 启用了 .convertFromSnakeCase，JSON 键在进入
    // container 前已被转成 camelCase（如 wrote_disk → wroteDisk）；CodingKeys 的
    // rawValue 必须与转换后的键一致，不能再写回 snake_case，否则字段会静默落空。
    private enum CodingKeys: String, CodingKey {
        case applied
        case mode
        case wroteDisk
        case mirrorToCanvas
        case previousSeq
        case reason
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        applied = try container.decodeIfPresent(Bool.self, forKey: .applied) ?? false
        mode = try container.decodeIfPresent(String.self, forKey: .mode) ?? "disk"
        wroteDisk = try container.decodeIfPresent(Bool.self, forKey: .wroteDisk) ?? true
        mirrorToCanvas = try container.decodeIfPresent(Bool.self, forKey: .mirrorToCanvas) ?? false
        previousSeq = try container.decodeIfPresent(Int.self, forKey: .previousSeq)
        reason = try container.decodeIfPresent(String.self, forKey: .reason) ?? ""
        // 响应体没有 http_status：状态码由传输层在构造回执时补传（见下方 extension）。
        httpStatus = nil
    }
}

public extension WriteReceipt {
    /// 从写回响应构造客户端回执：`httpStatus` 来自传输层（非响应体），
    /// 缺省字段沿用旧口径（mode=disk、wroteDisk ?? applied）。
    /// 注意：`previous_seq` 尚未由后端写回接口返回，`previousSeq` 保持 nil；
    /// 后端补字段后再在此透传 `response.previousSeq`。
    init(response: DocApplyResponse, httpStatus: Int? = nil) {
        self.init(
            applied: response.applied,
            mode: response.mode ?? "disk",
            wroteDisk: response.wroteDisk ?? response.applied,
            mirrorToCanvas: response.mirrorToCanvas ?? false,
            previousSeq: response.previousSeq,
            reason: response.reason ?? "",
            httpStatus: httpStatus
        )
    }
}

public enum WriteReceiptOutcome: Equatable, Sendable {
    case written
    case awaitingEditor
    case canvasOnly
    case needsVerification
    case failed(reason: String)

    public var title: String {
        switch self {
        case .written: return "已写入"
        case .awaitingEditor: return "等待编辑器处理"
        case .canvasOnly: return "仅画布"
        case .needsVerification: return "待核对"
        case .failed: return "失败"
        }
    }

    public var message: String {
        switch self {
        case .written:
            return "已写入磁盘。"
        case .awaitingEditor:
            return "已写入磁盘，等待编辑器重放并确认同步。"
        case .canvasOnly:
            return "仅下发画布，未写入磁盘；等待编辑器处理。"
        case .needsVerification:
            return "回执不完整或相互矛盾，需重新核对，不能当作成功。"
        case .failed(let reason):
            let trimmed = reason.trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty ? "写回失败。" : "写回失败：\(trimmed)"
        }
    }

    /// 只有磁盘已落盘并确认（无待处理镜像）才算最终确认写入。
    public var isConfirmedWrite: Bool {
        if case .written = self { return true }
        return false
    }

    public var isDiskWriteConfirmed: Bool {
        switch self {
        case .written, .awaitingEditor: return true
        default: return false
        }
    }
}

/// 只按回执字段自证，不用 HTTP 状态码或请求/回执参数是否相似来推断成功。
public enum WriteReceiptInterpreter {
    public static func interpret(_ receipt: WriteReceipt) -> WriteReceiptOutcome {
        let mode = receipt.mode.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let reason = receipt.reason.trimmingCharacters(in: .whitespacesAndNewlines)

        if let status = receipt.httpStatus, !(200..<300).contains(status) {
            if !receipt.applied && !reason.isEmpty { return .failed(reason: reason) }
            return .needsVerification
        }

        if !receipt.applied {
            if mode == "canvas" && !receipt.wroteDisk {
                if !reason.isEmpty { return .failed(reason: reason) }
                // 仅画布不产生磁盘快照；出现正数 previous_seq 属于矛盾回执。
                if let previousSeq = receipt.previousSeq, previousSeq != 0 { return .needsVerification }
                return .canvasOnly
            }
            if !reason.isEmpty { return .failed(reason: reason) }
            return .needsVerification
        }

        if let previousSeq = receipt.previousSeq, previousSeq < 0 {
            return .needsVerification
        }
        guard mode == "disk", receipt.wroteDisk else {
            return .needsVerification
        }
        return receipt.mirrorToCanvas ? .awaitingEditor : .written
    }
}

// MARK: - 快照与恢复

/// 时间线只保存元数据，不保存正文；正文按需另取。
public struct SnapshotMetadata: Identifiable, Equatable, Sendable, Decodable {
    public var id: Int { seq }
    public var seq: Int
    public var sha256: String
    public var size: Int
    public var reason: String
    public var actorKind: String
    public var actorID: Int?
    public var createdAt: String

    public init(
        seq: Int,
        sha256: String,
        size: Int = 0,
        reason: String = "",
        actorKind: String = "",
        actorID: Int? = nil,
        createdAt: String = ""
    ) {
        self.seq = seq
        self.sha256 = sha256
        self.size = size
        self.reason = reason
        self.actorKind = actorKind
        self.actorID = actorID
        self.createdAt = createdAt
    }

    // `.convertFromSnakeCase` 把 actor_id / created_at 等转成 actorId / createdAt；
    //  acronym 的尾段是小写开头的 Id（不是 ID），CodingKey rawValue 必须匹配它。
    private enum CodingKeys: String, CodingKey {
        case seq
        case sha256
        case size
        case reason
        case actorKind
        case actorID = "actorId"
        case createdAt
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        seq = try container.decode(Int.self, forKey: .seq)
        sha256 = try container.decodeIfPresent(String.self, forKey: .sha256) ?? ""
        size = try container.decodeIfPresent(Int.self, forKey: .size) ?? 0
        reason = try container.decodeIfPresent(String.self, forKey: .reason) ?? ""
        actorKind = try container.decodeIfPresent(String.self, forKey: .actorKind) ?? ""
        actorID = try container.decodeIfPresent(Int.self, forKey: .actorID)
        createdAt = try container.decodeIfPresent(String.self, forKey: .createdAt) ?? ""
    }

    public var isMetadataOnly: Bool { true }
    public var shortSHA: String { String(sha256.prefix(12)) }

    public var summaryText: String {
        var parts: [String] = ["v\(seq)"]
        if !reason.isEmpty { parts.append(reason) }
        if !actorKind.isEmpty {
            parts.append(actorID.map { "\(actorKind) #\($0)" } ?? actorKind)
        }
        if size > 0 { parts.append("\(size) 字节") }
        if !shortSHA.isEmpty { parts.append(shortSHA) }
        return parts.joined(separator: " · ")
    }
}

/// 与历史版本的对照只到段落级，不冒充全文 diff。
public struct SnapshotCompare: Equatable, Sendable, Decodable {
    public var found: Bool
    public var reason: String
    public var seq: Int
    public var totalParagraphs: Int
    public var changedParagraphs: Int
    public var unchanged: Bool
    public var changedIndices: [Int]
    public var oldSHA256: String

    public init(
        found: Bool,
        reason: String = "",
        seq: Int = 0,
        totalParagraphs: Int = 0,
        changedParagraphs: Int = 0,
        unchanged: Bool = true,
        changedIndices: [Int] = [],
        oldSHA256: String = ""
    ) {
        self.found = found
        self.reason = reason
        self.seq = seq
        self.totalParagraphs = totalParagraphs
        self.changedParagraphs = changedParagraphs
        self.unchanged = unchanged
        self.changedIndices = changedIndices
        self.oldSHA256 = oldSHA256
    }

    private enum CodingKeys: String, CodingKey {
        case found
        case reason
        case seq
        case totalParagraphs
        case changedParagraphs
        case unchanged
        case changedIndices
        case oldSHA256 = "oldSha256"
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        found = try container.decodeIfPresent(Bool.self, forKey: .found) ?? false
        reason = try container.decodeIfPresent(String.self, forKey: .reason) ?? ""
        seq = try container.decodeIfPresent(Int.self, forKey: .seq) ?? 0
        totalParagraphs = try container.decodeIfPresent(Int.self, forKey: .totalParagraphs) ?? 0
        changedParagraphs = try container.decodeIfPresent(Int.self, forKey: .changedParagraphs) ?? 0
        unchanged = try container.decodeIfPresent(Bool.self, forKey: .unchanged) ?? true
        changedIndices = try container.decodeIfPresent([Int].self, forKey: .changedIndices) ?? []
        oldSHA256 = try container.decodeIfPresent(String.self, forKey: .oldSHA256) ?? ""
    }

    public var isParagraphLevelOnly: Bool { true }

    public var summaryText: String {
        guard found else {
            let trimmed = reason.trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty ? "无法对照历史版本。" : "无法对照：\(trimmed)"
        }
        if unchanged || changedParagraphs == 0 {
            return "段落级对照：v\(seq) 共 \(totalParagraphs) 段，无段落改动。"
        }
        return "段落级对照：v\(seq) 共 \(totalParagraphs) 段，\(changedParagraphs) 段有改动。"
    }
}

public struct SnapshotRestoreReceipt: Equatable, Sendable, Decodable {
    public var restored: Bool
    public var reason: String
    public var seq: Int
    public var sha256: String
    /// 回滚前那一刻内容的快照号；再次恢复它即可撤销这次回滚。
    public var previousSeq: Int

    public init(
        restored: Bool,
        reason: String = "",
        seq: Int = 0,
        sha256: String = "",
        previousSeq: Int = 0
    ) {
        self.restored = restored
        self.reason = reason
        self.seq = seq
        self.sha256 = sha256
        self.previousSeq = previousSeq
    }

    private enum CodingKeys: String, CodingKey {
        case restored
        case reason
        case seq
        case sha256
        case previousSeq
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        restored = try container.decodeIfPresent(Bool.self, forKey: .restored) ?? false
        reason = try container.decodeIfPresent(String.self, forKey: .reason) ?? ""
        seq = try container.decodeIfPresent(Int.self, forKey: .seq) ?? 0
        sha256 = try container.decodeIfPresent(String.self, forKey: .sha256) ?? ""
        previousSeq = try container.decodeIfPresent(Int.self, forKey: .previousSeq) ?? 0
    }
}

public enum SnapshotRestorePlan: Equatable, Sendable {
    case ready(seq: Int)
    case readOnly(reason: String)
    case unavailable(reason: String)

    public var canRestore: Bool {
        if case .ready = self { return true }
        return false
    }

    public var seq: Int? {
        if case .ready(let seq) = self { return seq }
        return nil
    }

    public var message: String {
        switch self {
        case .ready(let seq): return "可恢复到 v\(seq)。"
        case .readOnly(let reason), .unavailable(let reason): return reason
        }
    }
}

public struct SnapshotTimelineModel: Equatable, Sendable {
    public private(set) var snapshots: [SnapshotMetadata]
    public private(set) var currentSeq: Int?
    /// 成功恢复后留下的 `previous_seq`，可直接作为下一次恢复目标。
    public private(set) var recoverySeq: Int?
    public private(set) var selectedSeq: Int?
    public private(set) var compare: SnapshotCompare?
    public private(set) var lastRestore: SnapshotRestoreReceipt?

    public init(
        snapshots: [SnapshotMetadata] = [],
        currentSeq: Int? = nil,
        recoverySeq: Int? = nil,
        selectedSeq: Int? = nil,
        compare: SnapshotCompare? = nil,
        lastRestore: SnapshotRestoreReceipt? = nil
    ) {
        let sorted = snapshots.sorted { $0.seq > $1.seq }
        self.snapshots = sorted
        self.currentSeq = currentSeq ?? sorted.map(\.seq).max()
        self.recoverySeq = recoverySeq
        self.selectedSeq = selectedSeq
        self.compare = compare
        self.lastRestore = lastRestore
    }

    public var isMetadataOnly: Bool { true }
    public var newestSeq: Int? { snapshots.map(\.seq).max() }

    /// 恢复只依赖版本是否存在与并发保护，不读取也不改变任何撤回/采纳决定。
    public var restoreDependsOnWithdrawDecision: Bool { false }

    public func snapshot(for seq: Int) -> SnapshotMetadata? {
        snapshots.first { $0.seq == seq }
    }

    public func isReadOnly(concurrencyProtected: Bool) -> Bool {
        !concurrencyProtected
    }

    public func restorePlan(for seq: Int, concurrencyProtected: Bool) -> SnapshotRestorePlan {
        guard concurrencyProtected else {
            return .readOnly(reason: "缺少并发保护：版本时间线保持只读，不能恢复。")
        }
        guard seq > 0 else {
            return .unavailable(reason: "版本号无效。")
        }
        let exists = snapshots.contains { $0.seq == seq } || recoverySeq == seq
        guard exists else {
            return .unavailable(reason: "找不到第 \(seq) 版快照。")
        }
        return .ready(seq: seq)
    }

    public func recoveryRestorePlan(concurrencyProtected: Bool) -> SnapshotRestorePlan {
        guard let recoverySeq, recoverySeq > 0 else {
            return .unavailable(reason: "没有可撤销恢复的 previous_seq。")
        }
        return restorePlan(for: recoverySeq, concurrencyProtected: concurrencyProtected)
    }

    public func selecting(_ seq: Int?) -> SnapshotTimelineModel {
        var next = self
        next.selectedSeq = seq.flatMap { snapshot(for: $0) }?.seq
        return next
    }

    public func applying(compare: SnapshotCompare) -> SnapshotTimelineModel {
        var next = self
        next.compare = compare
        return next
    }

    /// 恢复失败时原稿与时间线保持不动；成功时 currentSeq 指向目标版本，
    /// `previous_seq` 成为可再次恢复的版本。
    public func applyingRestoreReceipt(_ receipt: SnapshotRestoreReceipt) -> SnapshotTimelineModel {
        var next = self
        next.lastRestore = receipt
        guard receipt.restored, receipt.seq > 0 else {
            return next
        }
        next.currentSeq = receipt.seq
        next.recoverySeq = receipt.previousSeq > 0 ? receipt.previousSeq : nil
        return next
    }

    /// 刷新时间线后的状态合并（写回/手动刷新共用）：
    /// 1) 只有「此前在跟最新版」（currentSeq == 旧最新）且服务端出现更大 seq 时才把 currentSeq 推进到新最新；
    ///    恢复回执把 currentSeq 指向旧版（≠ max）时绝不推进——留底版不是当前版。
    /// 2) 用户没手选旧版本（selectedSeq 为 nil 或正指向旧 current）时，选中跟到新的当前版；
    ///    手选了别的旧版就保留用户的选择。
    /// 3) 选中项已不在新列表 → 清空；选中项发生变化 → 丢弃旧对照，避免摘要错配。
    public func applyingReload(_ items: [SnapshotMetadata]) -> SnapshotTimelineModel {
        let oldNewest = newestSeq
        let oldCurrent = currentSeq
        let oldSelected = selectedSeq
        guard !items.isEmpty else {
            return SnapshotTimelineModel(snapshots: [], recoverySeq: recoverySeq, lastRestore: lastRestore)
        }
        var next = SnapshotTimelineModel(
            snapshots: items,
            currentSeq: oldCurrent,
            recoverySeq: recoverySeq,
            selectedSeq: oldSelected,
            compare: compare,
            lastRestore: lastRestore
        )
        if let oldNewest, oldCurrent == oldNewest, let newNewest = next.newestSeq, newNewest > oldNewest {
            next.currentSeq = newNewest
            if oldSelected == nil || oldSelected == oldNewest {
                next.selectedSeq = newNewest
            }
        }
        if let selected = next.selectedSeq, next.snapshot(for: selected) == nil {
            next.selectedSeq = nil
        }
        if next.selectedSeq != oldSelected {
            next.compare = nil
        }
        return next
    }
}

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

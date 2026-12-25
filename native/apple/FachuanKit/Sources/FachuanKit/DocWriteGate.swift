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

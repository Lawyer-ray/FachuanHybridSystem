import Foundation

// MARK: - 预览分层

/// 当前看到的「原件」到底来自哪一层。每一层都自带不误导的说明：
/// 引用快照不是原件全文，文件夹文件不等于已核验版本，核验版本页才可映射物理页。
public enum VerificationLayer: String, Codable, Equatable, Hashable, Sendable, CaseIterable {
    /// 回答生成时随文保存的引用节选。
    case citationSnapshot
    /// 当前有权访问的文件夹文件（版本未核验）。
    case authorizedFolderFile
    /// 按核验记录匹配到同一版本的原件页面。
    case verifiedVersionPage
    /// 当前没有可访问或可核验的原件。
    case unavailable

    public var label: String {
        switch self {
        case .citationSnapshot: return "引用快照"
        case .authorizedFolderFile: return "文件夹原件"
        case .verifiedVersionPage: return "已核验版本页"
        case .unavailable: return "原件不可用"
        }
    }

    /// 展示在分层徽标下方的说明文案；不得把节选或未核验文件说成已核对原件。
    public var detail: String {
        switch self {
        case .citationSnapshot:
            return "仅显示回答当时保存的引用节选，不是原件全文，也不证明当前文件版本。"
        case .authorizedFolderFile:
            return "来自你有权访问的文件夹；这是当前文件，尚未核验与回答所引版本一致。"
        case .verifiedVersionPage:
            return "已按核验记录匹配到同一版本，可定位到该版本的物理页。"
        case .unavailable:
            return "当前没有可访问或可核验的原件；引用节选不能替代对原件的核对。"
        }
    }

    /// 该层是否展示原件文件本身（引用快照和不可用层不是）。
    public var isOriginalFile: Bool {
        switch self {
        case .authorizedFolderFile, .verifiedVersionPage: return true
        case .citationSnapshot, .unavailable: return false
        }
    }

    /// 只有已核验版本页代表经过版本与页映射确认的原件。
    public var isVerifiedVersion: Bool {
        self == .verifiedVersionPage
    }
}

// MARK: - 预览状态

/// 预览时遇到的降级/阻断状态。正常已核验版本无此状态（调用方传 `nil`）。
public enum EvidencePreviewState: String, Codable, Equatable, Hashable, Sendable, CaseIterable {
    case noExcerpt
    case excerptOnly
    case currentFileUnverifiedVersion
    case versionChanged
    case noPermission
    case offline
    case corrupt

    public var title: String {
        switch self {
        case .noExcerpt: return "没有可展示的节选"
        case .excerptOnly: return "仅显示引用节选"
        case .currentFileUnverifiedVersion: return "当前文件版本未核验"
        case .versionChanged: return "原件版本已变化"
        case .noPermission: return "无权访问原件"
        case .offline: return "当前离线"
        case .corrupt: return "原件已损坏"
        }
    }

    public var message: String {
        switch self {
        case .noExcerpt:
            return "这条回答没有保存引用节选，目前也没有可打开的原件。"
        case .excerptOnly:
            return "未打开原件，当前只能查看回答时保存的节选，不能当作原件全文或当前版本。"
        case .currentFileUnverifiedVersion:
            return "已打开文件夹中的当前文件，但尚未确认它与回答所引版本一致，请核对后再记录。"
        case .versionChanged:
            return "原件版本已变化，之前的核验记录不能沿用到当前版本，需要重新核对。"
        case .noPermission:
            return "无权访问该原件，或访问权限已被撤回；仍可查看回答中保存的节选。"
        case .offline:
            return "当前处于离线状态，无法读取原件；联网后可重新打开核对。"
        case .corrupt:
            return "原件文件损坏或格式异常，无法预览；请向材料提供方索取可读副本。"
        }
    }
}

// MARK: - 核验记录

public enum VerificationDecision: String, Codable, Equatable, Hashable, Sendable, CaseIterable {
    case support
    case oppose
    case needsMore

    public var label: String {
        switch self {
        case .support: return "支持"
        case .oppose: return "反对"
        case .needsMore: return "需补充"
        }
    }
}

/// 一条针对具体来源与版本的核验决定。默认是本机记录（`isLocalOnly = true`），
/// 只有确认同步到服务端后才由调用方置为 `false`。
public struct EvidenceVerificationRecord: Codable, Equatable, Sendable {
    public var layer: VerificationLayer
    public var sourceKey: String
    public var version: String
    public var scope: String
    public var time: Date
    public var user: String
    public var decision: VerificationDecision
    public var note: String
    public var isLocalOnly: Bool

    public init(
        layer: VerificationLayer,
        sourceKey: String,
        version: String,
        scope: String,
        time: Date,
        user: String,
        decision: VerificationDecision,
        note: String = "",
        isLocalOnly: Bool = true
    ) {
        self.layer = layer
        self.sourceKey = sourceKey
        self.version = version
        self.scope = scope
        self.time = time
        self.user = user
        self.decision = decision
        self.note = note
        self.isLocalOnly = isLocalOnly
    }

    /// 仅本机、未同步的记录必须带着这个标记展示。
    public var localOnlyLabel: String? {
        isLocalOnly ? "仅本机 · 未同步" : nil
    }
}

// MARK: - 事实分类

public enum FactClaimKind: String, Codable, Equatable, Hashable, Sendable, CaseIterable {
    case materialFact
    case legalBasis
    case aiAnalysis
    case needsVerification

    public var label: String {
        switch self {
        case .materialFact: return "材料事实"
        case .legalBasis: return "法律依据"
        case .aiAnalysis: return "AI 分析"
        case .needsVerification: return "待核实"
        }
    }
}

// MARK: - 预览门禁

public enum EvidencePreviewFileKind: String, Codable, Equatable, Hashable, Sendable {
    case pdf
    case image
    case plainText

    public var label: String {
        switch self {
        case .pdf: return "PDF"
        case .image: return "图片"
        case .plainText: return "纯文本"
        }
    }
}

public enum EvidencePreviewRejection: Equatable, Sendable {
    case emptyFile
    case tooLarge(limitBytes: Int)
    case missingType
    case unsupportedType(String)
    case embeddedWebPage
    case typeMismatch(fileExtension: String, mimeType: String)

    public var message: String {
        switch self {
        case .emptyFile:
            return "文件为空，无法预览。"
        case .tooLarge(let limitBytes):
            if limitBytes > 0, limitBytes % (1024 * 1024) == 0 {
                return "文件超过预览上限（\(limitBytes / (1024 * 1024)) MB），请下载后查看。"
            }
            return "文件超过预览上限（\(limitBytes) 字节），请下载后查看。"
        case .missingType:
            return "无法识别文件类型，已拒绝预览。"
        case .unsupportedType(let type):
            return "不支持预览该类型（\(type)），请下载后查看。"
        case .embeddedWebPage:
            return "不内嵌网页或可执行文档，请打开原件或下载查看。"
        case .typeMismatch(let fileExtension, let mimeType):
            return "文件扩展名（\(fileExtension)）与类型（\(mimeType)）不一致，已拒绝预览。"
        }
    }
}

public enum EvidencePreviewGateResult: Equatable, Sendable {
    case allowed(EvidencePreviewFileKind)
    case rejected(EvidencePreviewRejection)

    public var isAllowed: Bool {
        if case .allowed = self { return true }
        return false
    }

    public var allowedKind: EvidencePreviewFileKind? {
        if case .allowed(let kind) = self { return kind }
        return nil
    }

    public var rejection: EvidencePreviewRejection? {
        if case .rejected(let rejection) = self { return rejection }
        return nil
    }

    public var message: String {
        switch self {
        case .allowed(let kind): return "允许预览（\(kind.label)）"
        case .rejected(let rejection): return rejection.message
        }
    }
}

// MARK: - 定位锚点

/// 引用在原件里的定位方式。非 statute/judgment 的页码只是解析分段，不映射物理页。
public enum EvidencePageAnchor: Equatable, Sendable {
    /// 仅 statute/judgment 且引用版本与已核验版本页映射一致时成立。
    case physicalPage(Int)
    /// 退回按引用节选在原件中查找。
    case findInExcerpt(String)
    /// 同一节选在原件中命中多处，必须人工确认位置。
    case multipleMatches(String, count: Int)
    /// 既不能映射物理页，也没有可用于查找的节选。
    case unavailable

    public var label: String {
        switch self {
        case .physicalPage(let page):
            return "原件第 \(page) 页"
        case .findInExcerpt:
            return "按节选在原件中查找"
        case .multipleMatches(_, let count):
            return "节选命中 \(count) 处，请人工确认"
        case .unavailable:
            return "无法定位原件位置"
        }
    }

    public var physicalPageNumber: Int? {
        if case .physicalPage(let page) = self { return page }
        return nil
    }

    /// 是否具备可在原件里执行的定位目标（正页码或非空节选）。
    public var isLocatable: Bool {
        switch self {
        case .physicalPage(let page):
            return page > 0
        case .findInExcerpt(let text), .multipleMatches(let text, _):
            return !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        case .unavailable:
            return false
        }
    }

    /// 用于在原件内查找的节选文本；物理页与不可用锚点返回 nil。
    public var excerptText: String? {
        switch self {
        case .findInExcerpt(let text), .multipleMatches(let text, _):
            let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty ? nil : trimmed
        case .physicalPage, .unavailable:
            return nil
        }
    }

    /// 把 1 基物理页转成 PDFKit 的 0 基页索引；越界返回 nil。
    public func pageIndex(pageCount: Int) -> Int? {
        guard case .physicalPage(let page) = self, page >= 1, page <= pageCount else { return nil }
        return page - 1
    }
}

// MARK: - 错误状态

/// 原件读取失败的细分种类；相同展示状态也要保留可区分的排查说明。
public enum EvidencePreviewFailure: String, Codable, Equatable, Hashable, Sendable, CaseIterable {
    case forbidden
    case notFound
    case permissionRevoked
    case offline
    case corrupt

    public var detail: String {
        switch self {
        case .forbidden: return "HTTP 403：没有权限访问该原件。"
        case .notFound: return "HTTP 404：原件不存在或已被移动。"
        case .permissionRevoked: return "访问权限已被撤回，无法继续读取原件。"
        case .offline: return "当前处于离线状态，无法连接原件存储。"
        case .corrupt: return "原件文件已损坏或无法解析。"
        }
    }
}

// MARK: - 纯函数校验器

public enum EvidenceVerifier {
    /// 单份原件的预览大小上限（50 MB）。
    public static let defaultPreviewByteLimit = 50 * 1024 * 1024

    /// 允许内嵌预览的扩展名白名单；HTML/SVG 等可执行网页类型不在其中。
    public static let previewExtensionWhitelist: Set<String> = [
        "pdf", "png", "jpg", "jpeg", "heic", "heif", "webp", "txt",
    ]

    /// 允许内嵌预览的 MIME 白名单。
    public static let previewMIMETypeWhitelist: Set<String> = [
        "application/pdf",
        "image/png", "image/jpeg", "image/heic", "image/heif", "image/webp",
        "text/plain",
    ]

    // MARK: 事实分类

    /// 将一句答复/主张归入材料事实、法律依据、AI 分析或待核实。
    ///
    /// 规则是保守的文本线索判定：明确的建议/推断优先归 AI 分析；有法律名称或
    /// 法规标题的归法律依据；指向合同、发票、笔录等材料的归材料事实；其余（包括
    /// 带「可能/听说」等模糊限定而没有具体材料锚点的句子）一律视为待核实。
    public static func classifyFactClaim(_ text: String) -> FactClaimKind {
        let normalized = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !normalized.isEmpty else { return .needsVerification }
        let lowered = normalized.lowercased()

        if containsAny(lowered, in: aiAnalysisCues) {
            return .aiAnalysis
        }
        if containsLegalBasisCue(lowered) {
            return .legalBasis
        }
        if containsAny(lowered, in: materialFactCues) {
            let hedged = containsAny(lowered, in: uncertaintyCues)
            if !hedged || containsConcreteAnchor(lowered) {
                return .materialFact
            }
        }
        return .needsVerification
    }

    // MARK: 版本复用

    /// 只有同一来源、同一非空版本、且（如指定）同一分层时才可沿用旧核验。
    /// 版本变化、版本缺失或来源不一致都不得沿用。
    public static func canReuseVerification(
        _ record: EvidenceVerificationRecord,
        sourceKey: String,
        version: String,
        layer: VerificationLayer? = nil
    ) -> Bool {
        let recordSource = record.sourceKey.trimmingCharacters(in: .whitespacesAndNewlines)
        let currentSource = sourceKey.trimmingCharacters(in: .whitespacesAndNewlines)
        let recordVersion = record.version.trimmingCharacters(in: .whitespacesAndNewlines)
        let currentVersion = version.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !recordSource.isEmpty, recordSource == currentSource,
              !recordVersion.isEmpty, recordVersion == currentVersion else {
            return false
        }
        if let layer, record.layer != layer {
            return false
        }
        return record.layer != .unavailable
    }

    // MARK: 预览门禁

    /// 类型白名单 + 大小上限；网页、可执行文档和类型不一致一律拒绝，绝不内嵌任意网页。
    public static func previewGate(
        fileName: String? = nil,
        mimeType: String? = nil,
        byteCount: Int,
        maxBytes: Int = defaultPreviewByteLimit
    ) -> EvidencePreviewGateResult {
        let trimmedName = (fileName ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let loweredName = trimmedName.lowercased()
        if ["http://", "https://", "data:", "javascript:"].contains(where: { loweredName.hasPrefix($0) }) {
            return .rejected(.embeddedWebPage)
        }

        let fileExtension = ((trimmedName as NSString).pathExtension).lowercased()
        let normalizedMIME = normalizedMIMEType(mimeType)
        let hasSpecificMIME = !normalizedMIME.isEmpty && normalizedMIME != "application/octet-stream"

        if isWebExtension(fileExtension) || (hasSpecificMIME && isWebMIME(normalizedMIME)) {
            return .rejected(.embeddedWebPage)
        }

        let extensionKind = previewKind(forExtension: fileExtension)
        let mimeKind = hasSpecificMIME ? previewKind(forMIMEType: normalizedMIME) : nil

        let kind: EvidencePreviewFileKind
        if !fileExtension.isEmpty {
            guard let extensionKind else {
                return .rejected(.unsupportedType(fileExtension))
            }
            if hasSpecificMIME {
                guard let mimeKind else {
                    return .rejected(.unsupportedType(normalizedMIME))
                }
                guard extensionKind == mimeKind else {
                    return .rejected(.typeMismatch(fileExtension: fileExtension, mimeType: normalizedMIME))
                }
            }
            kind = extensionKind
        } else if hasSpecificMIME {
            guard let mimeKind else {
                return .rejected(.unsupportedType(normalizedMIME))
            }
            kind = mimeKind
        } else {
            return .rejected(.missingType)
        }

        guard byteCount > 0 else { return .rejected(.emptyFile) }
        let limit = max(0, maxBytes)
        guard byteCount <= limit else { return .rejected(.tooLarge(limitBytes: limit)) }
        return .allowed(kind)
    }

    // MARK: 定位锚点

    /// 物理页只给 statute/judgment，且必须页映射一致、引用版本与已核验版本相同。
    /// 其余情况退回节选查找：唯一命中用 `findInExcerpt`，多处命中用 `multipleMatches`。
    public static func pageAnchor(
        kind: String,
        page: Int?,
        excerpt: String?,
        citationVersion: String? = nil,
        verifiedVersion: String? = nil,
        pageMappingMatches: Bool = false,
        excerptMatchCount: Int? = nil,
        originalText: String? = nil
    ) -> EvidencePageAnchor {
        let normalizedKind = kind.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let trimmedExcerpt = excerpt?.trimmingCharacters(in: .whitespacesAndNewlines)
        let excerptText = (trimmedExcerpt?.isEmpty == false) ? trimmedExcerpt : nil

        let citation = citationVersion?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let verified = verifiedVersion?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let physicalKind = normalizedKind == "statute" || normalizedKind == "judgment"
        if physicalKind,
           pageMappingMatches,
           let page, page > 0,
           !citation.isEmpty,
           citation == verified {
            return .physicalPage(page)
        }

        guard let excerptText else { return .unavailable }
        let matches: Int
        if let excerptMatchCount {
            matches = max(0, excerptMatchCount)
        } else if let originalText {
            matches = occurrenceCount(of: excerptText, in: originalText)
        } else {
            matches = 1
        }
        switch matches {
        case 0:
            return .unavailable
        case 1:
            return .findInExcerpt(excerptText)
        default:
            return .multipleMatches(excerptText, count: matches)
        }
    }

    /// `Citation` 字段到 `pageAnchor` 的便捷重载。
    public static func pageAnchor(
        citation: Citation,
        citationVersion: String?,
        verifiedVersion: String?,
        pageMappingMatches: Bool,
        excerptMatchCount: Int? = nil,
        originalText: String? = nil
    ) -> EvidencePageAnchor {
        pageAnchor(
            kind: citation.kind,
            page: citation.page,
            excerpt: citation.text,
            citationVersion: citationVersion,
            verifiedVersion: verifiedVersion,
            pageMappingMatches: pageMappingMatches,
            excerptMatchCount: excerptMatchCount,
            originalText: originalText
        )
    }

    // MARK: 错误 → 状态

    /// 403 / 撤权 → 无权访问；404 → 有节选则仅节选，否则无可展示节选；
    /// 离线、损坏各自保留独立状态，不混成同一个失败。
    public static func statusForError(
        _ failure: EvidencePreviewFailure,
        hasExcerpt: Bool = false
    ) -> EvidencePreviewState {
        switch failure {
        case .forbidden, .permissionRevoked:
            return .noPermission
        case .notFound:
            return hasExcerpt ? .excerptOnly : .noExcerpt
        case .offline:
            return .offline
        case .corrupt:
            return .corrupt
        }
    }

    /// 按 HTTP 状态码 / 业务错误码 / 显式标记归类错误状态。
    public static func statusForError(
        statusCode: Int? = nil,
        failureCode: String? = nil,
        isOffline: Bool = false,
        isCorrupt: Bool = false,
        hasExcerpt: Bool = false
    ) -> EvidencePreviewState {
        if isOffline { return .offline }
        if isCorrupt { return .corrupt }

        let code = (failureCode ?? "").uppercased()
        if code.contains("REVOK") || code.contains("FORBIDDEN") || code.contains("PERMISSION_DENIED")
            || code.contains("ACCESS_DENIED") || code.contains("INACCESSIBLE") {
            return .noPermission
        }
        if statusCode == 403 { return .noPermission }
        if code.contains("CORRUPT") || code.contains("INVALID_FILE") || code.contains("DECODE") {
            return .corrupt
        }
        if code.contains("OFFLINE") || code.contains("TIMEOUT") || code.contains("NO_NETWORK")
            || code.contains("NETWORK_ERROR") {
            return .offline
        }
        if statusCode == 404 || code.contains("NOT_FOUND") || code.contains("MISSING") {
            return hasExcerpt ? .excerptOnly : .noExcerpt
        }
        return hasExcerpt ? .excerptOnly : .noExcerpt
    }

    /// 直接映射现有 API 错误；解码/响应异常按「仅可回退节选」处理，不冒充原件损坏。
    public static func statusForError(
        _ error: FachuanAPIError,
        hasExcerpt: Bool = false
    ) -> EvidencePreviewState {
        switch error {
        case .unauthorized, .accessVerificationRequired:
            return .noPermission
        case .http(let status, _):
            return statusForError(statusCode: status, hasExcerpt: hasExcerpt)
        case .network:
            return .offline
        case .invalidResponse, .decoding, .cancelled:
            return hasExcerpt ? .excerptOnly : .noExcerpt
        }
    }

    // MARK: - 私有线索表与辅助

    private static let aiAnalysisCues: [String] = [
        "综合来看", "总体来看", "整体来看", "由此可见", "初步判断", "据此判断", "可以判断",
        "建议", "倾向于", "大概率", "胜诉概率", "败诉风险", "风险较高", "风险较大", "风险可控",
        "可以考虑", "诉讼策略", "应对策略", "分析意见", "分析认为", "评估认为", "从法律角度",
        "笔者", "我们认为", "本所认为", "推测", "预判", "预计", "更有利", "最优", "首选", "应优先",
    ]

    private static let statuteNames: [String] = [
        "民法典", "刑法", "合同法", "民事诉讼法", "刑事诉讼法", "行政诉讼法", "劳动法",
        "劳动合同法", "公司法", "证券法", "保险法", "著作权法", "商标法", "专利法",
        "反不正当竞争法", "反垄断法", "消费者权益保护法", "环境保护法", "税收征收管理法",
        "土地管理法", "城市房地产管理法", "建筑法", "招标投标法", "政府采购法", "仲裁法",
        "人民调解法", "宪法", "司法解释",
    ]

    private static let legalPhrases: [String] = [
        "法律规定", "司法解释", "行政法规", "地方性法规", "法条", "法释〔", "法释[",
    ]

    private static let materialFactCues: [String] = [
        "合同", "协议", "条款", "约定", "发票", "收据", "收条", "转账", "银行流水", "流水",
        "验收单", "验收", "签收", "送货单", "对账单", "对账", "笔录", "证言", "鉴定",
        "判决书", "判决", "裁定书", "裁定", "调解书", "仲裁", "证据", "材料", "附件",
        "原件", "复印件", "扫描件", "邮件", "电子邮件", "微信", "短信", "录音", "借条",
        "欠条", "承诺函", "函件", "会议纪要", "起诉状", "答辩状", "卷宗", "报告", "清单",
        "台账", "回执", "凭证", "保单", "委托书", "授权书", "确认书", "通知书", "证明",
    ]

    private static let uncertaintyCues: [String] = [
        "可能", "也许", "大概", "似乎", "疑似", "估计", "听说", "据说", "不确定",
        "尚需", "有待", "猜测", "是否", "不太确定",
    ]

    private static let concreteAnchorCues: [String] = [
        "编号", "签署", "签字", "盖章", "出具", "载明", "显示",
    ]

    private static let legalTitleRegex = try! NSRegularExpression(pattern: #"《([^》]{1,60})》"#)

    private static func containsAny(_ text: String, in cues: [String]) -> Bool {
        cues.contains { text.contains($0) }
    }

    private static func containsLegalBasisCue(_ text: String) -> Bool {
        if containsAny(text, in: statuteNames) || containsAny(text, in: legalPhrases) {
            return true
        }
        let ns = text as NSString
        for match in legalTitleRegex.matches(in: text, range: NSRange(location: 0, length: ns.length)) {
            guard match.numberOfRanges > 1 else { continue }
            let title = ns.substring(with: match.range(at: 1))
            if title.contains("法")
                || title.hasSuffix("条例")
                || title.hasSuffix("规定")
                || title.hasSuffix("解释")
                || title.hasSuffix("办法")
                || title.hasSuffix("法典")
                || title.hasSuffix("规则") {
                return true
            }
        }
        return false
    }

    private static func containsConcreteAnchor(_ text: String) -> Bool {
        if text.rangeOfCharacter(from: .decimalDigits) != nil { return true }
        return containsAny(text, in: concreteAnchorCues)
    }

    private static func normalizedMIMEType(_ raw: String?) -> String {
        let trimmed = (raw ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return trimmed.split(separator: ";", maxSplits: 1, omittingEmptySubsequences: true)
            .first
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) } ?? ""
    }

    private static let webExtensions: Set<String> = ["html", "htm", "xhtml", "svg"]
    private static let webMIMETypes: Set<String> = [
        "text/html", "application/xhtml+xml", "image/svg+xml",
        "application/javascript", "text/javascript",
    ]

    private static func isWebExtension(_ fileExtension: String) -> Bool {
        webExtensions.contains(fileExtension)
    }

    private static func isWebMIME(_ mimeType: String) -> Bool {
        webMIMETypes.contains(mimeType)
    }

    private static let extensionKinds: [String: EvidencePreviewFileKind] = [
        "pdf": .pdf,
        "png": .image, "jpg": .image, "jpeg": .image, "heic": .image, "heif": .image, "webp": .image,
        "txt": .plainText,
    ]

    private static let mimeKinds: [String: EvidencePreviewFileKind] = [
        "application/pdf": .pdf,
        "image/png": .image, "image/jpeg": .image, "image/heic": .image,
        "image/heif": .image, "image/webp": .image,
        "text/plain": .plainText,
    ]

    private static func previewKind(forExtension fileExtension: String) -> EvidencePreviewFileKind? {
        extensionKinds[fileExtension]
    }

    private static func previewKind(forMIMEType mimeType: String) -> EvidencePreviewFileKind? {
        mimeKinds[mimeType]
    }

    private static func occurrenceCount(of needle: String, in haystack: String) -> Int {
        guard !needle.isEmpty, !haystack.isEmpty else { return 0 }
        let ns = haystack as NSString
        var count = 0
        var searchStart = 0
        while searchStart < ns.length {
            let found = ns.range(
                of: needle,
                options: [.caseInsensitive],
                range: NSRange(location: searchStart, length: ns.length - searchStart)
            )
            guard found.location != NSNotFound, found.length > 0 else { break }
            count += 1
            searchStart = found.location + found.length
        }
        return count
    }
}

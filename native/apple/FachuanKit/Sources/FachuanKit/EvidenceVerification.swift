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

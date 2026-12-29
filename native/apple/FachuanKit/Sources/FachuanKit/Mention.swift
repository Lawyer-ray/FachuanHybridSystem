import Foundation

/// `@` / `/` 引用 token 的识别、替换与出站引用块构建（纯函数）。
///
/// 对齐 `frontend/src/features/copilot/domain/mention.ts`。
public struct MentionCandidate: Codable, Equatable, Sendable {
    /// `"case"` / `"contract"` / `"document"` / `"folder"`
    public var kind: String
    public var refId: Int?
    public var label: String
    public var sublabel: String?
    public var subpath: String?
    /// `"case"` / `"contract"`：决定出站块里的 id 键名
    public var ownerKind: String
    public var ownerId: Int

    public init(
        kind: String,
        refId: Int? = nil,
        label: String,
        sublabel: String? = nil,
        subpath: String? = nil,
        ownerKind: String,
        ownerId: Int
    ) {
        self.kind = kind
        self.refId = refId
        self.label = label
        self.sublabel = sublabel
        self.subpath = subpath
        self.ownerKind = ownerKind
        self.ownerId = ownerId
    }
}

/// 光标前识别出的触发 token（`start`/`end` 是 UTF-16 offset，`end` 恒等于 caret）。
public struct MentionToken: Equatable, Sendable {
    public var trigger: String
    public var query: String
    public var start: Int
    public var end: Int

    public init(trigger: String, query: String, start: Int, end: Int) {
        self.trigger = trigger
        self.query = query
        self.start = start
        self.end = end
    }
}

/// `@` 查询的异步结果标识：query、caret 与草稿代次任一变化都必须丢弃旧响应。
public struct MentionQueryTicket: Equatable, Sendable {
    public let generation: UInt64
    public let query: String
    public let caretUTF16: Int
    public let draftGeneration: String?

    public init(generation: UInt64, query: String, caretUTF16: Int, draftGeneration: String?) {
        self.generation = generation
        self.query = query
        self.caretUTF16 = caretUTF16
        self.draftGeneration = draftGeneration
    }
}

/// 去抖/竞态闸门（纯值类型）：每次重新查询换代，迟到的旧结果不能覆盖当前菜单。
public struct MentionQueryGate: Equatable, Sendable {
    public private(set) var generation: UInt64 = 0

    public init() {}

    @discardableResult
    public mutating func begin(query: String, caretUTF16: Int, draftGeneration: String?) -> MentionQueryTicket {
        generation &+= 1
        return MentionQueryTicket(generation: generation, query: query, caretUTF16: caretUTF16, draftGeneration: draftGeneration)
    }

    public func accepts(_ ticket: MentionQueryTicket, query: String, caretUTF16: Int, draftGeneration: String?) -> Bool {
        ticket.generation == generation
            && ticket.query == query
            && ticket.caretUTF16 == caretUTF16
            && ticket.draftGeneration == draftGeneration
    }

    /// 关闭/切稿时作废在途结果，不依赖 Task 取消的调度时机。
    public mutating func invalidate() {
        generation &+= 1
    }
}

/// `@` 菜单的展示态；空结果、无权限、离线分别给不同提示。
public enum MentionMenuStatus: Equatable, Sendable {
    case idle
    case loading(query: String)
    case results([MentionCandidate])
    case empty(query: String)
    case forbidden(query: String)
    case offline(query: String)
    case unreachable(query: String)

    public var notice: String? {
        switch self {
        case .idle, .results:
            return nil
        case .loading:
            return "正在搜索案件、合同与本案材料…"
        case .empty:
            return "没有匹配的引用对象 · 试试案件名或文件名"
        case .forbidden:
            return "没有权限查看这些材料，请确认登录状态与业务范围"
        case .offline:
            return "当前离线，无法搜索案件/合同；已选材料仍可发送"
        case .unreachable:
            return "服务器暂时无法连接，无法搜索案件/合同；已选材料仍可发送"
        }
    }
}

public enum Mention {
    /// `@`/`/` 只在词首开火：草稿开头、空白后、标点后。
    private static let boundaryBefore: Set<unichar> = [
        0x20, // 空格
        0x09, // tab
        0x0A, // 换行
        0xFF0C, // ，
        0x3002, // 。
        0x3001, // 、
        0xFF1B, // ；
        0xFF1A, // ：
        0xFF08, // （
        0x0028, // (
        0x0022, // "
        0x0027, // '
        0x002F, // /
    ]
    private static let atSign: unichar = 0x40
    private static let slashSign: unichar = 0x2F
    private static let colonSign: unichar = 0x3A

    /// 输入去抖窗口（毫秒）。替换候选、移动光标或切换草稿都会取消旧请求。
    public static let queryDebounceMilliseconds = 150
    public static let queryDebounceNanoseconds: UInt64 = 150_000_000

    /// 把查询结果归类为菜单状态；离线/无权限优先于「空结果」。
    public static func menuStatus(
        candidates: [MentionCandidate],
        isOffline: Bool,
        transportFailure: TransportFailureKind? = nil,
        errorText: String?,
        query: String
    ) -> MentionMenuStatus {
        if !candidates.isEmpty { return .results(candidates) }
        let error = (errorText ?? "").lowercased()
        let forbiddenHints = ["401", "403", "unauthorized", "forbidden", "登录已过期", "无权", "权限"]
        if forbiddenHints.contains(where: { error.contains($0) }) { return .forbidden(query: query) }
        // 只用结构化分类判离线；timeout / 连接失败不算离线（设备在线，服务未响应）。
        if isOffline || transportFailure == .offline { return .offline(query: query) }
        if transportFailure != nil { return .unreachable(query: query) }
        return .empty(query: query)
    }

    /// 长段中文常没有空格。按块逆向读取 UTF-16，避免逐字跨 NSString 桥接。
    /// 只匹配 ASCII 分隔符，跨块的代理对留到原文截取查询词时一起处理。
    private static func triggerIndex(in text: NSString, before caret: Int) -> Int? {
        var buffer = [unichar](repeating: 0, count: min(caret, 1024))
        var end = caret
        while end > 0 {
            let start = max(0, end - buffer.count)
            text.getCharacters(&buffer, range: NSRange(location: start, length: end - start))
            for offset in (0..<(end - start)).reversed() {
                switch buffer[offset] {
                case 0x20, 0x09, 0x0A: return nil
                case atSign, slashSign: return start + offset
                default: continue
                }
            }
            end = start
        }
        return nil
    }

    /// 识别光标前的触发 token；遇空白放弃，`//` 与 `:/` 不算触发。
    public static func detectToken(text: String, caretUTF16: Int) -> MentionToken? {
        let ns = text as NSString
        guard caretUTF16 > 0, caretUTF16 <= ns.length,
              let index = triggerIndex(in: ns, before: caretUTF16) else { return nil }
        let ch = ns.character(at: index)
        let before: unichar? = index == 0 ? nil : ns.character(at: index - 1)
        if let before, !boundaryBefore.contains(before) { return nil }
        if ch == slashSign && (before == slashSign || before == colonSign) { return nil }
        let query = ns.substring(with: NSRange(location: index + 1, length: caretUTF16 - index - 1))
        return MentionToken(trigger: ch == atSign ? "@" : "/", query: query, start: index, end: caretUTF16)
    }

    /// 把 token 替换成插入文本，并给出新光标位置。
    public static func insert(
        text: String,
        token: MentionToken,
        insertText: String
    ) -> (text: String, caretUTF16: Int) {
        let ns = text as NSString
        guard token.start >= 0, token.start <= token.end, token.end <= ns.length else {
            return (text, token.end)
        }
        let next = ns.substring(to: token.start)
            + insertText
            + ns.substring(from: token.end)
        return (next, token.start + (insertText as NSString).length)
    }

    /// 出站引用块里的归属检查（仅供界面提前标出失效引用，最终仍以 `OutgoingBuilder.validate` 为准）。
    public static func validationIssue(_ candidate: MentionCandidate, scope: SessionScope?) -> String? {
        guard let scope else { return nil }
        if scope.kind == .chat { return "通用对话不能引用业务材料，请移除" }
        let ownerKind = scope.kind == .caseGroup ? "case" : "contract"
        guard candidate.ownerKind == ownerKind, candidate.ownerId == scope.refId else {
            return "来自其他案件或合同的引用，请移除后重新选择"
        }
        let root = candidate.kind == "case" || candidate.kind == "contract"
        if root {
            guard candidate.kind == candidate.ownerKind, candidate.refId == candidate.ownerId else {
                return "引用缺少有效来源，请重新选择"
            }
            return nil
        }
        guard candidate.kind == "document" || candidate.kind == "folder",
              let path = candidate.subpath, !path.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              !path.hasPrefix("/"), !path.split(separator: "/").contains("..") else {
            return "引用缺少有效路径，请重新选择"
        }
        return nil
    }

    /// 当前案件/合同的材料排在候选最前；其余保持输入顺序。
    public static func prioritize(_ candidates: [MentionCandidate], scope: SessionScope?) -> [MentionCandidate] {
        guard let scope, scope.kind != .chat, let refId = scope.refId else { return candidates }
        let ownerKind = scope.kind == .caseGroup ? "case" : "contract"
        var materials: [MentionCandidate] = []
        var roots: [MentionCandidate] = []
        var others: [MentionCandidate] = []
        for candidate in candidates where candidate.ownerKind == ownerKind && candidate.ownerId == refId {
            if candidate.kind == "document" || candidate.kind == "folder" {
                materials.append(candidate)
            } else {
                roots.append(candidate)
            }
        }
        for candidate in candidates where !(candidate.ownerKind == ownerKind && candidate.ownerId == refId) {
            others.append(candidate)
        }
        return materials + roots + others
    }

    /// 出站引用块的唯一构造点：与 `Transcript.splitRefBlocks` 严格互逆。
    public static func refBlock(_ candidate: MentionCandidate, attachmentId: String? = nil) -> String {
        let name = candidate.label
            .replacingOccurrences(of: #"[\r\n\[\]]+"#, with: " ", options: .regularExpression)
            .replacingOccurrences(of: #"\s+"#, with: " ", options: .regularExpression)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if name.isEmpty { return "" }
        let subpath = (candidate.subpath ?? "")
            .replacingOccurrences(of: #"[\r\n\[\]]+"#, with: " ", options: .regularExpression)
            .replacingOccurrences(of: "\"", with: "'")
        let idKey = candidate.ownerKind == "case" ? "case_id" : "contract_id"
        let head = attachmentId.map { "attachment_id=\($0), " } ?? ""
        let folderLike: Set<String> = ["case", "contract", "folder"]
        let unit = folderLike.contains(candidate.kind) ? "已引用目录" : "已引用文件"
        return "[\(unit)：\(name) (\(head)\(idKey)=\(candidate.ownerId), subpath=\"\(subpath)\")]"
    }
}

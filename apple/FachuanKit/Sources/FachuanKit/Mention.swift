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

    /// 识别光标前的触发 token；遇空白放弃，`//` 与 `:/` 不算触发。
    public static func detectToken(text: String, caretUTF16: Int) -> MentionToken? {
        let ns = text as NSString
        guard caretUTF16 >= 0, caretUTF16 <= ns.length else { return nil }
        var index = caretUTF16 - 1
        while index >= 0 {
            let ch = ns.character(at: index)
            if ch == 0x20 || ch == 0x09 || ch == 0x0A { return nil }
            if ch != atSign && ch != slashSign {
                index -= 1
                continue
            }
            let before: unichar? = index == 0 ? nil : ns.character(at: index - 1)
            if let before, !boundaryBefore.contains(before) { return nil }
            if ch == slashSign && (before == slashSign || before == colonSign) { return nil }
            let query = ns.substring(with: NSRange(location: index + 1, length: caretUTF16 - index - 1))
            return MentionToken(
                trigger: ch == atSign ? "@" : "/",
                query: query,
                start: index,
                end: caretUTF16
            )
        }
        return nil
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

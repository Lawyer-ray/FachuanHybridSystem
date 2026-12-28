import Foundation

/// 标准中国法律文书引注与摘录格式器（MAC-01）：
/// 供 `[Kn]` 引用胶囊、PDF 选区右键与来源弹层共用，只做纯字符串格式化。
///
/// 引注口径：`见证据3《购销合同》第4页第12.2条`
/// - 页锚（`.physicalPage(n)`，n > 0）优先于引用自身页码；
/// - 无页锚时：条款优先；仅 statute / judgment 的引用页码是打印页（第 N 页），
///   其余 kind 的页码是解析分段（第 N 段，与 `EvidenceModel.locationKind` 同口径）；
/// - 无任何可信定位时降级为只列证据编号与名称，不伪造页码。
public enum LegalCitationFormatter {
    /// 摘录正文最大长度（超出以省略号截断）。
    public static let maxExcerptLength = 120
    /// 引用名称最大长度（超出以省略号截断）。
    public static let maxNameLength = 80

    // MARK: - 引注

    public static func format(citation: Citation, pageAnchor: EvidencePageAnchor? = nil) -> String {
        format(
            citeNo: citation.citeNo,
            kind: citation.kind,
            name: citation.name,
            page: citation.page,
            clause: citation.clause,
            pageAnchor: pageAnchor,
            conflict: false
        )
    }

    public static func format(evidence: EvidenceItem, pageAnchor: EvidencePageAnchor? = nil) -> String {
        format(
            citeNo: evidence.citeNo,
            kind: evidence.kind,
            name: evidence.name,
            page: evidence.page,
            clause: evidence.clause,
            pageAnchor: pageAnchor,
            conflict: evidence.conflict
        )
    }

    private static func format(
        citeNo: Int,
        kind: String,
        name: String,
        page: Int?,
        clause: String?,
        pageAnchor: EvidencePageAnchor?,
        conflict: Bool
    ) -> String {
        let number = max(citeNo, 0)
        if conflict {
            return number > 0 ? "证据\(number)（来源编号冲突）" : "证据（来源编号冲突）"
        }
        let prefix = number > 0 ? "见证据\(number)" : "见证据"
        let titled = sanitizedInline(name, maxLength: maxNameLength).map { "《\($0)》" } ?? ""
        let location = locationText(kind: kind, page: page, clause: clause, pageAnchor: pageAnchor)
        return prefix + titled + location
    }

    private static func locationText(
        kind: String,
        page: Int?,
        clause: String?,
        pageAnchor: EvidencePageAnchor?
    ) -> String {
        let anchorPage = pageAnchor?.physicalPageNumber.flatMap { $0 > 0 ? $0 : nil }
        let citationPage = page.flatMap { $0 > 0 ? $0 : nil }
        let clausePart = sanitizedInline(clause ?? "", maxLength: 24).map(clauseText)
        if let anchorPage {
            return "第\(anchorPage)页" + (clausePart ?? "")
        }
        if let clausePart {
            return clausePart
        }
        guard let citationPage else { return "" }
        return isPrintedPageKind(kind) ? "第\(citationPage)页" : "第\(citationPage)段"
    }

    private static func isPrintedPageKind(_ kind: String) -> Bool {
        let normalized = kind.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return normalized == "statute" || normalized == "judgment"
    }

    private static func clauseText(_ cleaned: String) -> String {
        if cleaned.hasPrefix("第") { return cleaned }
        if cleaned.hasSuffix("条") { return "第\(cleaned)" }
        return "第\(cleaned)条"
    }

    // MARK: - 摘录

    /// PDF 选区「复制标准法律摘录（含文件名与第 N 页）」；空选区返回 nil，负页/零页按无页码降级。
    public static func formatPDFSelection(text: String, fileName: String? = nil, pageNumber: Int? = nil) -> String? {
        guard let excerpt = sanitizedInline(text, maxLength: maxExcerptLength) else { return nil }
        let cleanName = sanitizedInline(fileName ?? "", maxLength: maxNameLength)
        let cleanPage = pageNumber.flatMap { $0 > 0 ? $0 : nil }
        var parts: [String] = []
        if let cleanName { parts.append("《\(cleanName)》") }
        if let cleanPage { parts.append("第\(cleanPage)页") }
        guard !parts.isEmpty else { return excerpt }
        return parts.joined() + "：" + excerpt
    }

    /// 单行化清洗 + 控制字符过滤 + 超长截断（含省略号，总长不超过 `maxLength`）。
    public static func sanitizedInline(_ raw: String, maxLength: Int = maxExcerptLength) -> String? {
        let collapsed = raw
            .components(separatedBy: .whitespacesAndNewlines)
            .filter { !$0.isEmpty }
            .joined(separator: " ")
        let cleaned = collapsed.unicodeScalars
            .filter { !CharacterSet.controlCharacters.contains($0) }
            .map(String.init)
            .joined()
        guard !cleaned.isEmpty else { return nil }
        let limit = max(maxLength, 1)
        guard cleaned.count > limit else { return cleaned }
        if limit == 1 { return "…" }
        return String(cleaned.prefix(limit - 1)) + "…"
    }
}

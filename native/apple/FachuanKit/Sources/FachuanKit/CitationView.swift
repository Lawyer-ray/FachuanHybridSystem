import Foundation

/// 入站引用的展示纯函数：种类标签、定位措辞、`[Kn]` 角标切分、关键词高亮。
///
/// 对齐 `frontend/src/features/copilot/domain/knowledge.ts` 与 `page-span.ts`。
public enum CitationView {
    /// 引用种类 → 中文标签；未知种类原样返回（空串回落「材料」）。
    public static func kindLabel(kind: String) -> String {
        switch kind {
        case "case": return "案件"
        case "contract": return "合同"
        case "statute": return "法条"
        case "judgment": return "裁判文书"
        case "file": return "材料"
        default: return kind.isEmpty ? "材料" : kind
        }
    }

    /// 定位措辞：条款优先，其次页码。非 statute/judgment 的页码是解析分段，不是打印页。
    public static func locationNote(page: Int?, clause: String?, kind: String) -> String {
        if let clause = clause?.trimmingCharacters(in: .whitespacesAndNewlines), !clause.isEmpty {
            return "第 \(clause) 条"
        }
        if let page {
            if kind == "statute" || kind == "judgment" {
                return "第 \(page) 页"
            }
            return "第 \(page) 段（按解析分段）"
        }
        return "未标注定位"
    }

    /// 正文按 `[K<数字>]` 切成「文字 / 角标」片段；只认 `known` 里的编号。
    public static func splitCiteSegments(
        _ text: String,
        known: Set<Int>
    ) -> [(isCite: Bool, text: String, citeNo: Int?)] {
        guard !text.isEmpty else { return [] }
        let ns = text as NSString
        var marks: [(citeNo: Int, start: Int, end: Int)] = []
        for match in citePattern.matches(in: text, range: NSRange(location: 0, length: ns.length)) {
            guard let numberRange = Range(match.range(at: 1), in: text),
                  let citeNo = Int(text[numberRange]),
                  citeNo > 0,
                  known.contains(citeNo) else { continue }
            marks.append((citeNo, match.range.location, match.range.location + match.range.length))
        }
        if marks.isEmpty { return [(false, text, nil)] }
        var segments: [(isCite: Bool, text: String, citeNo: Int?)] = []
        var cursor = 0
        for mark in marks {
            if mark.start > cursor {
                let chunk = ns.substring(with: NSRange(location: cursor, length: mark.start - cursor))
                segments.append((false, chunk, nil))
            }
            let marker = ns.substring(with: NSRange(location: mark.start, length: mark.end - mark.start))
            segments.append((true, marker, mark.citeNo))
            cursor = mark.end
        }
        if cursor < ns.length {
            segments.append((false, ns.substring(from: cursor), nil))
        }
        return segments
    }

    /// 关键词命中区间：大小写不敏感、跳过空串、按出现顺序且不重叠。
    public static func highlightNSRanges(_ text: String, keywords: [String]) -> [NSRange] {
        let ns = text as NSString
        guard ns.length > 0, !keywords.isEmpty else { return [] }
        var hits: [NSRange] = []
        for keyword in keywords where !keyword.isEmpty {
            var searchStart = 0
            while searchStart < ns.length {
                let found = ns.range(
                    of: keyword,
                    options: [.caseInsensitive],
                    range: NSRange(location: searchStart, length: ns.length - searchStart)
                )
                guard found.location != NSNotFound, found.length > 0 else { break }
                hits.append(found)
                searchStart = found.location + found.length
            }
        }
        hits.sort { left, right in
            if left.location != right.location { return left.location < right.location }
            return left.length < right.length
        }
        var result: [NSRange] = []
        var lastEnd = 0
        for hit in hits where hit.location >= lastEnd {
            result.append(hit)
            lastEnd = hit.location + hit.length
        }
        return result
    }

    /// 行内角标使用的内部链接 scheme；只用于触发行内来源弹层，不打开系统浏览器或执行动作。
    public static let citationScheme = "fachuan-citation"

    public static func citationURL(citeNo: Int) -> URL? {
        guard citeNo > 0 else { return nil }
        return URL(string: "\(citationScheme)://cite/\(citeNo)")
    }

    /// 只接受本应用生成的 citation URL 且编号在已知引用里；其它链接/未知编号返回 nil。
    public static func citeNo(from url: URL, known: Set<Int>) -> Int? {
        guard url.scheme?.lowercased() == citationScheme, url.host?.lowercased() == "cite",
              url.query == nil, url.fragment == nil else { return nil }
        let components = url.pathComponents.filter { $0 != "/" }
        guard components.count == 1, let number = Int(components[0]), number > 0, known.contains(number) else { return nil }
        return number
    }

    private static let citePattern = try! NSRegularExpression(pattern: #"\[K(\d{1,3})\]"#)
}

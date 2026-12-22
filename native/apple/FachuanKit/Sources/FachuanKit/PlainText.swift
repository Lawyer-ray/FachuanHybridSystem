import Foundation

/// Markdown → 纯文本（复制纯文本 / 导出用；对齐 Web `domain/plain-text.ts`）。
public enum MarkdownPlainText {
    public static func render(_ markdown: String) -> String {
        var text = markdown
        // 代码围栏去掉标记行，保留内容
        text = text.replacingOccurrences(of: #"(?m)^\s*```.*$"#, with: "", options: .regularExpression)
        // 图片 ![alt](url) → alt
        text = text.replacingOccurrences(of: #"!\[([^\]]*)\]\([^)]*\)"#, with: "$1", options: .regularExpression)
        // 链接 [text](url) → text
        text = text.replacingOccurrences(of: #"\[([^\]]+)\]\([^)]*\)"#, with: "$1", options: .regularExpression)
        // 表格分隔行
        text = text.replacingOccurrences(of: #"(?m)^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$"#, with: "", options: .regularExpression)
        // 表格竖线 → 空格
        text = text.replacingOccurrences(of: "|", with: " ")
        // 标题 / 引用 / 列表标记
        text = text.replacingOccurrences(of: #"(?m)^\s{0,3}#{1,6}\s+"#, with: "", options: .regularExpression)
        text = text.replacingOccurrences(of: #"(?m)^\s{0,3}>\s?"#, with: "", options: .regularExpression)
        text = text.replacingOccurrences(of: #"(?m)^\s{0,3}[-*+]\s+"#, with: "• ", options: .regularExpression)
        // 行内加粗/斜体/删除线/行内代码标记
        text = text.replacingOccurrences(of: #"\*\*(.+?)\*\*"#, with: "$1", options: .regularExpression)
        text = text.replacingOccurrences(of: #"__(.+?)__"#, with: "$1", options: .regularExpression)
        text = text.replacingOccurrences(of: #"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)"#, with: "$1", options: .regularExpression)
        text = text.replacingOccurrences(of: #"~~(.+?)~~"#, with: "$1", options: .regularExpression)
        text = text.replacingOccurrences(of: "`", with: "")
        // 连续空行压成一个
        text = text.replacingOccurrences(of: #"\n{3,}"#, with: "\n\n", options: .regularExpression)
        return text.trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

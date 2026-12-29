import Foundation

/// 表格纯值工具（P0-4）：GFM Markdown 还原、宽表可变行高估算、大表分片计数。
/// 无 UI 依赖、全部纯函数；常量通过 `HeightMetrics` 注入，便于单测与跨端复用。
public enum MarkdownTableText {
    /// 行高估算参数（默认值对齐 `LegalTableView` 的 12pt 小字与 40pt 最小行高）。
    public struct HeightMetrics: Sendable, Equatable {
        /// 每行文本高度（pt），默认 18（12pt 字号 + 2pt 行距留余量）。
        public var lineHeight: CGFloat
        /// 最小行高（pt）。
        public var minHeight: CGFloat
        /// 最大行数；`nil` 表示不封顶（全屏查看器使用）。
        public var maxLines: Int?
        /// 单元格左右内边距合计（pt），计算可用文字宽度时扣除。
        public var horizontalPadding: CGFloat
        /// 每个 ASCII 宽度单位对应的字符宽（pt）；CJK 记 2 单位。
        public var characterWidth: CGFloat
        /// 行上下额外留白（pt）。
        public var verticalPadding: CGFloat

        public init(
            lineHeight: CGFloat = 18,
            minHeight: CGFloat = 40,
            maxLines: Int? = 6,
            horizontalPadding: CGFloat = 16,
            characterWidth: CGFloat = 7.2,
            verticalPadding: CGFloat = 12
        ) {
            self.lineHeight = lineHeight
            self.minHeight = minHeight
            self.maxLines = maxLines
            self.horizontalPadding = horizontalPadding
            self.characterWidth = characterWidth
            self.verticalPadding = verticalPadding
        }
    }

    // MARK: - GFM Markdown 还原

    /// 把表还原为 GFM Markdown 文本：转义 `|` 与 `\`，单元格内换行转 `<br>`，空单元格保留，补齐对齐行。
    public static func markdown(header: [String], rows: [[String]]) -> String {
        let columnCount = max(header.count, rows.map(\.count).max() ?? 0)
        guard columnCount > 0 else { return "" }
        let headerLine = markdownRow(header, columnCount: columnCount)
        let separator = "| " + Array(repeating: "---", count: columnCount).joined(separator: " | ") + " |"
        let body = rows.map { markdownRow($0, columnCount: columnCount) }
        return ([headerLine, separator] + body).joined(separator: "\n")
    }

    /// 单元格转义：`\` → `\\`，`|` → `\|`，CRLF/LF/CR → `<br>`；空串保留为空单元格。
    public static func escapeCell(_ value: String) -> String {
        value
            .replacingOccurrences(of: "\\", with: "\\\\")
            .replacingOccurrences(of: "\r\n", with: "<br>")
            .replacingOccurrences(of: "\n", with: "<br>")
            .replacingOccurrences(of: "\r", with: "<br>")
            .replacingOccurrences(of: "|", with: "\\|")
    }

    private static func markdownRow(_ cells: [String], columnCount: Int) -> String {
        let padded = (0..<columnCount).map { column in
            column < cells.count ? escapeCell(cells[column]) : ""
        }
        return "| " + padded.joined(separator: " | ") + " |"
    }

    // MARK: - 可变行高估算

    /// 估算每一数据行的换行高度（与 `rows` 一一对应；表头固定高度不计入）。
    /// 短行 = `minHeight`（默认 40）；按 CJK 宽 2 / 其余宽 1 的字符宽 ÷ 列宽推得行数；
    /// 默认最多按 6 行封顶，`maxLines: nil` 时不封顶。
    public static func rowHeights(
        header: [String],
        rows: [[String]],
        widths: [CGFloat],
        lineHeight: CGFloat = 18,
        minHeight: CGFloat = 40,
        maxLines: Int? = 6,
        horizontalPadding: CGFloat = 16,
        characterWidth: CGFloat = 7.2,
        verticalPadding: CGFloat = 12
    ) -> [CGFloat] {
        rowHeights(
            header: header,
            rows: rows,
            widths: widths,
            metrics: HeightMetrics(
                lineHeight: lineHeight,
                minHeight: minHeight,
                maxLines: maxLines,
                horizontalPadding: horizontalPadding,
                characterWidth: characterWidth,
                verticalPadding: verticalPadding
            )
        )
    }

    /// 使用可注入常量估算每一数据行高度。
    public static func rowHeights(
        header: [String],
        rows: [[String]],
        widths: [CGFloat],
        metrics: HeightMetrics
    ) -> [CGFloat] {
        let columnCount = max(header.count, rows.map(\.count).max() ?? 0)
        guard columnCount > 0 else { return rows.map { _ in metrics.minHeight } }
        return rows.map { row in
            var lines = 1
            for column in 0..<columnCount {
                let value = column < row.count ? row[column] : ""
                let width = column < widths.count ? widths[column] : 96
                lines = max(lines, lineCount(for: value, columnWidth: width, metrics: metrics))
            }
            let clamped = metrics.maxLines.map { min(lines, max($0, 1)) } ?? lines
            let raw = CGFloat(clamped) * metrics.lineHeight + metrics.verticalPadding
            return max(metrics.minHeight, raw)
        }
    }

    /// 单单元格在给定列宽下的估算行数：CJK 记 2 个宽度单位、其余记 1 个单位，显式换行按行累加。
    public static func lineCount(for value: String, columnWidth: CGFloat, metrics: HeightMetrics) -> Int {
        let usable = max(columnWidth - metrics.horizontalPadding, 1)
        let capacity = max(usable / max(metrics.characterWidth, 0.1), 1)
        let normalized = value
            .replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\r", with: "\n")
        let paragraphs = normalized.split(separator: "\n", omittingEmptySubsequences: false)
        let total = paragraphs.reduce(0) { partial, paragraph in
            let units = Double(displayLength(String(paragraph)))
            let lines = max(Int((units / Double(capacity)).rounded(.up)), 1)
            return partial + lines
        }
        return max(total, 1)
    }

    /// 字符显示宽度：CJK 记 2，其余记 1（与 `LegalTableParsing.displayLength` 同口径）。
    public static func displayLength(_ text: String) -> Int {
        text.unicodeScalars.reduce(0) { partial, scalar in
            partial + (isWide(scalar) ? 2 : 1)
        }
    }

    private static func isWide(_ scalar: Unicode.Scalar) -> Bool {
        let value = scalar.value
        return (0x1100...0x115F).contains(value) || (0x2E80...0xA4CF).contains(value)
            || (0xAC00...0xD7A3).contains(value) || (0xF900...0xFAFF).contains(value)
            || (0xFE30...0xFE4F).contains(value) || (0xFF00...0xFF60).contains(value)
            || (0xFFE0...0xFFE6).contains(value)
    }

    // MARK: - 大表分片

    /// 大表分片数：按每片 `rowsPerPiece` 行分批懒加载（0 行返回 0）。
    public static func pieceCount(rowCount: Int, rowsPerPiece: Int = 20) -> Int {
        guard rowCount > 0, rowsPerPiece > 0 else { return 0 }
        return (rowCount + rowsPerPiece - 1) / rowsPerPiece
    }

    /// 大表分片范围，供 `LazyVStack` 按片懒加载。
    public static func pieceRanges(rowCount: Int, rowsPerPiece: Int = 20) -> [Range<Int>] {
        guard rowCount > 0, rowsPerPiece > 0 else { return [] }
        return stride(from: 0, to: rowCount, by: rowsPerPiece).map { start in
            start..<min(start + rowsPerPiece, rowCount)
        }
    }
}

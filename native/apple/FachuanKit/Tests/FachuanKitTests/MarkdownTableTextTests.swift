import XCTest
@testable import FachuanKit

/// P0-4 纯值单测：`MarkdownTableText` 的 GFM 还原、可变行高估算与大表分片（不依赖 UI）。
/// 全部使用虚构表数据（示例公司 / 示例条款）。
final class MarkdownTableTextTests: XCTestCase {
    // MARK: - GFM Markdown 还原

    func testMarkdownRestoresGFMHeaderSeparatorAndBodyRows() {
        let markdown = MarkdownTableText.markdown(
            header: ["项目", "金额（元）", "占比"],
            rows: [["本金", "100,000.00", "50%"], ["利息", "2,345.67", "25%"]]
        )
        XCTAssertEqual(
            markdown,
            [
                "| 项目 | 金额（元） | 占比 |",
                "| --- | --- | --- |",
                "| 本金 | 100,000.00 | 50% |",
                "| 利息 | 2,345.67 | 25% |",
            ].joined(separator: "\n")
        )
    }

    func testMarkdownEscapesPipeBackslashAndNewlines() {
        let markdown = MarkdownTableText.markdown(
            header: ["条款", "说明"],
            rows: [["示例公司", "含|竖线\\与\n换行"]]
        )
        XCTAssertEqual(
            markdown,
            "| 条款 | 说明 |\n| --- | --- |\n| 示例公司 | 含\\|竖线\\\\与<br>换行 |"
        )
        XCTAssertEqual(MarkdownTableText.escapeCell("a|b"), "a\\|b")
        XCTAssertEqual(MarkdownTableText.escapeCell("a\\b"), "a\\\\b")
        XCTAssertEqual(MarkdownTableText.escapeCell("a\r\nb"), "a<br>b")
    }

    func testMarkdownKeepsEmptyCellsAndPadsMissingColumns() {
        let markdown = MarkdownTableText.markdown(
            header: ["甲", "乙", "丙"],
            rows: [["仅第一列"], ["", "", ""], ["一", "", "三"]]
        )
        XCTAssertEqual(
            markdown,
            [
                "| 甲 | 乙 | 丙 |",
                "| --- | --- | --- |",
                "| 仅第一列 |  |  |",
                "|  |  |  |",
                "| 一 |  | 三 |",
            ].joined(separator: "\n")
        )
    }

    func testMarkdownEmptyTableReturnsEmptyString() {
        XCTAssertEqual(MarkdownTableText.markdown(header: [], rows: []), "")
        XCTAssertEqual(MarkdownTableText.markdown(header: [], rows: [[], []]), "")
    }

    func testMarkdownHeaderOnlyStillWritesAlignmentRow() {
        XCTAssertEqual(
            MarkdownTableText.markdown(header: ["项目", "备注"], rows: []),
            "| 项目 | 备注 |\n| --- | --- |"
        )
    }

    // MARK: - 可变行高估算

    func testRowHeightsShortRowEqualsMinHeight40() {
        let heights = MarkdownTableText.rowHeights(
            header: ["项目", "金额", "占比"],
            rows: [["本金", "100.00", "50%"], ["示例公司", "200", "50%"]],
            widths: [120, 120, 100],
            lineHeight: 18
        )
        XCTAssertEqual(heights, [40, 40])
    }

    func testRowHeightsLongChineseRowGrows() {
        let longChinese = String(repeating: "甲", count: 40)
        let heights = MarkdownTableText.rowHeights(
            header: ["条款", "说明"],
            rows: [["示例公司", "短"], ["示例公司", longChinese]],
            widths: [120, 120],
            lineHeight: 18
        )
        XCTAssertEqual(heights.count, 2)
        XCTAssertEqual(heights[0], 40)
        XCTAssertGreaterThan(heights[1], 40)
    }

    func testRowHeightsClampsAtSixLines() {
        let huge = String(repeating: "乙", count: 2_000)
        let heights = MarkdownTableText.rowHeights(
            header: ["条款", "说明"],
            rows: [[huge, huge], [huge, "短"]],
            widths: [100, 100],
            lineHeight: 18
        )
        // 默认 maxLines = 6，上下留白 12：6 * 18 + 12 = 120。
        XCTAssertEqual(heights[0], 120)
        XCTAssertEqual(heights[1], 120)
    }

    func testRowHeightsUnboundedWhenMaxLinesNil() {
        let huge = String(repeating: "丙", count: 400)
        let capped = MarkdownTableText.rowHeights(
            header: ["说明"],
            rows: [[huge]],
            widths: [120],
            lineHeight: 18
        )
        let unbounded = MarkdownTableText.rowHeights(
            header: ["说明"],
            rows: [[huge]],
            widths: [120],
            metrics: MarkdownTableText.HeightMetrics(lineHeight: 18, maxLines: nil)
        )
        XCTAssertEqual(capped, [120])
        XCTAssertGreaterThan(unbounded[0], capped[0], "全屏查看器 maxLines: nil 时行高不被 6 行截断")
    }

    func testRowHeightsUsesWidestColumnAndExplicitNewlines() {
        let heights = MarkdownTableText.rowHeights(
            header: ["项目", "说明"],
            rows: [
                ["短", "第一行\n第二行\n第三行"],
                ["短", "没有换行"],
            ],
            widths: [240, 120],
            lineHeight: 18
        )
        // 3 行文本 → 3 * 18 + 12 = 66，高于最小 40。
        XCTAssertEqual(heights[0], 66)
        XCTAssertEqual(heights[1], 40)
    }

    func testRowHeightsInjectedMetricsAndMissingWidthsFallback() {
        let metrics = MarkdownTableText.HeightMetrics(
            lineHeight: 20,
            minHeight: 48,
            maxLines: 3,
            horizontalPadding: 8,
            characterWidth: 10,
            verticalPadding: 8
        )
        let short = MarkdownTableText.rowHeights(
            header: ["项目", "说明"],
            rows: [["示例公司", "丁"]],
            widths: [120, 96],
            metrics: metrics
        )
        XCTAssertEqual(short, [48], "短行 = 注入的最小行高")
        let tall = MarkdownTableText.rowHeights(
            header: ["项目", "说明"],
            rows: [["示例公司", String(repeating: "丁", count: 100)]],
            widths: [120], // 第二列缺宽度 → 使用默认 96pt 估算
            metrics: metrics
        )
        XCTAssertEqual(tall, [CGFloat(3 * 20 + 8)], "长行按 maxLines=3 封顶：3 * lineHeight + verticalPadding")
    }

    func testRowHeightsEmptyRowsAndZeroColumns() {
        XCTAssertEqual(
            MarkdownTableText.rowHeights(header: ["项目"], rows: [], widths: [120]),
            []
        )
        XCTAssertEqual(
            MarkdownTableText.rowHeights(header: [], rows: [[], []], widths: []),
            [40, 40]
        )
    }

    // MARK: - 字符宽度 / 分片计数

    func testDisplayLengthCountsCJKAsTwo() {
        XCTAssertEqual(MarkdownTableText.displayLength("abc"), 3)
        XCTAssertEqual(MarkdownTableText.displayLength("示例公司"), 8)
        XCTAssertEqual(MarkdownTableText.displayLength("示例abc"), 7)
    }

    func testPieceCountAndRanges() {
        XCTAssertEqual(MarkdownTableText.pieceCount(rowCount: 0, rowsPerPiece: 20), 0)
        XCTAssertEqual(MarkdownTableText.pieceCount(rowCount: 40, rowsPerPiece: 20), 2)
        XCTAssertEqual(MarkdownTableText.pieceCount(rowCount: 41, rowsPerPiece: 20), 3)
        XCTAssertEqual(MarkdownTableText.pieceCount(rowCount: 5, rowsPerPiece: 0), 0)
        XCTAssertEqual(MarkdownTableText.pieceRanges(rowCount: 41, rowsPerPiece: 20), [0..<20, 20..<40, 40..<41])
        XCTAssertEqual(MarkdownTableText.pieceRanges(rowCount: 0, rowsPerPiece: 20), [])
    }
}

// 专业法律宽表（MAC-08）：列数 ≥ 4 或宽度超容器时横向滚动 + 表头吸顶 + 首列冻结；
// 金额/百分比列自动等宽数字（`.monospacedDigit()`）右对齐；列类型推断为纯值可单测。
import SwiftUI
import FachuanKit
#if os(macOS)
import AppKit
#elseif os(iOS)
import UIKit
#endif

// MARK: - 列类型推断（纯值，可单测）

public enum LegalTableParsing {
    public enum ColumnKind: String, Equatable, Sendable {
        case text
        case number
        case currency
        case percent

        /// 金额/纯数字/百分比：右对齐 + 等宽数字。
        public var isNumeric: Bool { self != .text }
        public var isTrailingAligned: Bool { isNumeric }
    }

    /// 逐列推断列类型；复用 `XLSXTableParsing` 的金额/百分号识别，保证表格渲染与 .xlsx 导出同口径。
    public static func columnKinds(header: [String], rows: [[String]], columnCount: Int? = nil) -> [ColumnKind] {
        let count = columnCount ?? max(header.count, rows.map(\.count).max() ?? 0)
        guard count > 0 else { return [] }
        var kinds: [ColumnKind] = XLSXTableParsing.inferColumns(header: header, rows: rows).map { info in
            switch info.kind {
            case .text: return .text
            case .number: return .number
            case .currency: return .currency
            case .percent: return .percent
            }
        }
        if kinds.count < count {
            kinds.append(contentsOf: [ColumnKind](repeating: .text, count: count - kinds.count))
        }
        return Array(kinds.prefix(count))
    }

    /// 估算列宽（CJK 记 2 个字符宽，clamp 到 76–240pt），供宽表横向滚动与首列冻结使用。
    public static func columnWidths(header: [String], rows: [[String]], columnCount: Int? = nil) -> [CGFloat] {
        let count = columnCount ?? max(header.count, rows.map(\.count).max() ?? 0)
        guard count > 0 else { return [] }
        return (0..<count).map { column in
            var widest = column < header.count ? displayLength(header[column]) : 0
            for row in rows where column < row.count {
                widest = max(widest, displayLength(row[column]))
            }
            let estimated = CGFloat(widest) * 7.2 + 24
            return min(max(estimated, 76), 240)
        }
    }

    /// 宽表填满容器：估算总宽小于可用宽度时按比例拉伸列宽，避免右侧留白。
    public static func stretch(_ widths: [CGFloat], toFill availableWidth: CGFloat) -> [CGFloat] {
        let total = widths.reduce(0, +)
        guard total > 0, availableWidth > total else { return widths }
        let factor = availableWidth / total
        return widths.map { (($0 * factor) * 100).rounded() / 100 }
    }

    /// 列数 ≥ 4 或估算总宽超过容器宽时启用横向滚动（首帧宽度未知时只按列数判断）。
    public static func needsHorizontalScroll(columnCount: Int, estimatedWidth: CGFloat, availableWidth: CGFloat) -> Bool {
        if columnCount >= 4 { return true }
        guard availableWidth > 0 else { return false }
        return estimatedWidth > availableWidth
    }

    static func displayLength(_ text: String) -> Int {
        text.unicodeScalars.reduce(0) { partial, scalar in
            let value = scalar.value
            let wide = (0x1100...0x115F).contains(value) || (0x2E80...0xA4CF).contains(value)
                || (0xAC00...0xD7A3).contains(value) || (0xF900...0xFAFF).contains(value)
                || (0xFE30...0xFE4F).contains(value) || (0xFF00...0xFF60).contains(value)
                || (0xFFE0...0xFFE6).contains(value)
            return partial + (wide ? 2 : 1)
        }
    }
}

// MARK: - 二进制导出落盘（macOS NSSavePanel / iOS 系统分享）

/// 导出二进制文件（`.xlsx` / PDF / PNG）：macOS 走 `NSSavePanel`；iOS 写临时文件后调系统分享并清理。
@MainActor
@discardableResult
public func fachuanSaveData(_ data: Data, suggestedName: String) -> String? {
    #if os(macOS)
    let panel = NSSavePanel()
    panel.nameFieldStringValue = suggestedName
    panel.canCreateDirectories = true
    guard panel.runModal() == .OK, let url = panel.url else { return nil }
    do {
        try data.write(to: url, options: .atomic)
        return url.lastPathComponent
    } catch {
        return nil
    }
    #elseif os(iOS)
    var url = FileManager.default.temporaryDirectory.appendingPathComponent(suggestedName)
    guard (try? data.write(to: url, options: .atomic)) != nil else { return nil }
    var values = URLResourceValues()
    values.isExcludedFromBackup = true
    try? url.setResourceValues(values)
    let activity = UIActivityViewController(activityItems: [url], applicationActivities: nil)
    activity.completionWithItemsHandler = { _, _, _, _ in
        try? FileManager.default.removeItem(at: url)
    }
    if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first,
       let root = scene.windows.first?.rootViewController {
        root.present(activity, animated: true)
    }
    return suggestedName
    #else
    _ = data
    _ = suggestedName
    return nil
    #endif
}

// MARK: - 宽表视图

public struct LegalTableView: View {
    public let header: [String]
    public let rows: [[String]]
    public let streaming: Bool
    private let inline: (String) -> AttributedString
    private let onExportXLSX: (() -> Void)?

    @State private var measuredWidth: CGFloat = 0
    @State private var contentOrigin: CGPoint = .zero
    @State private var showFullscreen = false
    @Environment(\.fachuanPrivacyShielded) private var environmentPrivacyShielded

    private enum Metrics {
        static let headerHeight: CGFloat = 34
        static let rowHeight: CGFloat = 40
        static let maxTableHeight: CGFloat = 360
        static let scrollSpace = "fachuan.legalTable.scroll"
    }

    public init(
        header: [String],
        rows: [[String]],
        streaming: Bool = false,
        inline: @escaping (String) -> AttributedString = { AttributedString($0) },
        onExportXLSX: (() -> Void)? = nil
    ) {
        self.header = header
        self.rows = rows
        self.streaming = streaming
        self.inline = inline
        self.onExportXLSX = onExportXLSX
    }

    public var body: some View {
        let columnCount = max(header.count, rows.map(\.count).max() ?? 0)
        let kinds = LegalTableParsing.columnKinds(header: header, rows: rows, columnCount: columnCount)
        let estimatedWidths = LegalTableParsing.columnWidths(header: header, rows: rows, columnCount: columnCount)
        let estimatedWidth = estimatedWidths.reduce(0, +)
        let isWide = LegalTableParsing.needsHorizontalScroll(
            columnCount: columnCount, estimatedWidth: estimatedWidth, availableWidth: measuredWidth
        )
        let widths = isWide && measuredWidth > estimatedWidth
            ? LegalTableParsing.stretch(estimatedWidths, toFill: measuredWidth)
            : estimatedWidths
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            toolbar(columnCount: columnCount, isWide: isWide)
            if columnCount > 0 {
                if isWide {
                    wideTable(columnCount: columnCount, kinds: kinds, widths: widths)
                } else {
                    compactTable(columnCount: columnCount, kinds: kinds)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(GeometryReader { proxy in
            Color.clear
                .onAppear { measuredWidth = proxy.size.width }
                .onChange(of: proxy.size.width) { _, width in measuredWidth = width }
        })
        .legalTableFullscreen(header: header, rows: rows, inline: inline, isPresented: $showFullscreen)
    }

    // MARK: 顶部工具条

    @MainActor
    private func toolbar(columnCount: Int, isWide: Bool) -> some View {
        HStack(spacing: FachuanSpacing.sm) {
            if isWide {
                Text("宽表：可横向滚动，表头吸顶、首列冻结")
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            Spacer(minLength: 0)
            if columnCount > 0 {
                Button("复制表格") {
                    fachuanCopy(MarkdownExport.tableTSV(header: header, rows: rows))
                }
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .buttonStyle(.plain)
                .accessibilityLabel("复制表格 TSV")
            }
            LegalTableToolbarActions(header: header, rows: rows,
                privacyBlocked: environmentPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded(),
                showFullscreen: $showFullscreen)
            if let onExportXLSX, columnCount > 0 {
                Button("导出 .xlsx") { onExportXLSX() }
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.statusBlueFg)
                    .buttonStyle(.plain)
                    .accessibilityLabel("导出为 Excel 工作簿")
            }
        }
    }

    // MARK: 窄表（≤ 3 列且不超宽）：自适应列宽换行

    private func compactTable(columnCount: Int, kinds: [LegalTableParsing.ColumnKind]) -> some View {
        VStack(spacing: 0) {
            compactRow(header, columnCount: columnCount, kinds: kinds, isHeader: true)
            ForEach(Array(rows.enumerated()), id: \.offset) { index, row in
                Rectangle()
                    .fill(FachuanColor.border)
                    .frame(height: 1)
                compactRow(row, columnCount: columnCount, kinds: kinds, isHeader: false)
                    .background(index % 2 == 1 ? FachuanColor.muted : Color.clear)
            }
        }
        .background(FachuanColor.card)
        .clipShape(RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
    }

    private func compactRow(
        _ cells: [String],
        columnCount: Int,
        kinds: [LegalTableParsing.ColumnKind],
        isHeader: Bool
    ) -> some View {
        HStack(alignment: .top, spacing: 0) {
            ForEach(0..<columnCount, id: \.self) { column in
                let value = column < cells.count ? cells[column] : ""
                let kind = column < kinds.count ? kinds[column] : .text
                let alignment: Alignment = kind.isTrailingAligned ? .trailing : .leading
                cellText(value, kind: kind, isHeader: isHeader, lineLimit: nil)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, FachuanSpacing.sm)
                    .padding(.vertical, FachuanSpacing.sm)
                    .frame(maxWidth: .infinity, alignment: alignment)
                    .contentShape(Rectangle())
                    .modifier(cellContextMenuModifier(cellValue: value, rowCells: cells))
                if column < columnCount - 1 {
                    Rectangle()
                        .fill(FachuanColor.border)
                        .frame(width: 1)
                }
            }
        }
        .background(isHeader ? FachuanColor.muted : Color.clear)
    }

    // MARK: 宽表（≥ 4 列或超容器）：横向滚动 + 表头吸顶 + 首列冻结

    private func wideTable(
        columnCount: Int,
        kinds: [LegalTableParsing.ColumnKind],
        widths: [CGFloat]
    ) -> some View {
        let totalWidth = widths.reduce(0, +)
        let heights = MarkdownTableText.rowHeights(header: header, rows: rows, widths: widths)
        let contentHeight = Metrics.headerHeight + heights.reduce(0, +)
        let tableHeight = min(max(contentHeight, Metrics.headerHeight), Metrics.maxTableHeight)
        let headerRow = wideRow(header, columnCount: columnCount, kinds: kinds, widths: widths,
                                rowHeight: Metrics.headerHeight, isHeader: true, background: FachuanColor.muted)
        return ZStack(alignment: .topLeading) {
            ScrollView([.horizontal, .vertical], showsIndicators: true) {
                VStack(alignment: .leading, spacing: 0) {
                    headerRow
                    ForEach(Array(rows.enumerated()), id: \.offset) { index, row in
                        wideRow(row, columnCount: columnCount, kinds: kinds, widths: widths,
                                rowHeight: heights.indices.contains(index) ? heights[index] : Metrics.rowHeight,
                                isHeader: false, background: index % 2 == 1 ? FachuanColor.muted : FachuanColor.card)
                    }
                }
                .frame(width: totalWidth, alignment: .topLeading)
                .background(
                    GeometryReader { proxy in
                        Color.clear
                            .onAppear { contentOrigin = proxy.frame(in: .named(Metrics.scrollSpace)).origin }
                            .onChange(of: proxy.frame(in: .named(Metrics.scrollSpace)).origin) { _, origin in
                                if origin != contentOrigin { contentOrigin = origin }
                            }
                    }
                )
            }
            .coordinateSpace(name: Metrics.scrollSpace)

            // 表头吸顶：副本按内容横向位移与滚动正文对齐。
            headerRow
                .frame(width: totalWidth, alignment: .topLeading)
                .offset(x: contentOrigin.x)

            // 首列冻结：固定覆盖在可视区最左侧，正文行按纵向位移对齐滚动。
            frozenColumn(kinds: kinds, widths: widths, heights: heights, tableHeight: tableHeight)
        }
        .frame(height: tableHeight)
        .frame(maxWidth: .infinity, alignment: .topLeading)
        .background(FachuanColor.card)
        .clipShape(RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
        .accessibilityIdentifier("legal.table.wide")
    }

    private func wideRow(
        _ cells: [String],
        columnCount: Int,
        kinds: [LegalTableParsing.ColumnKind],
        widths: [CGFloat],
        rowHeight: CGFloat,
        isHeader: Bool,
        background: Color
    ) -> some View {
        HStack(spacing: 0) {
            ForEach(0..<columnCount, id: \.self) { column in
                let value = column < cells.count ? cells[column] : ""
                let kind = column < kinds.count ? kinds[column] : .text
                let width = column < widths.count ? widths[column] : 96
                wideCell(value, rowCells: cells, kind: kind, width: width, height: rowHeight,
                         isHeader: isHeader, background: background)
            }
        }
        .frame(width: widths.reduce(0, +), height: rowHeight, alignment: .leading)
        .background(background)
    }

    private func wideCell(
        _ value: String,
        rowCells: [String],
        kind: LegalTableParsing.ColumnKind,
        width: CGFloat,
        height: CGFloat,
        isHeader: Bool,
        background: Color
    ) -> some View {
        let trailing = kind.isTrailingAligned
        return HStack(spacing: 0) {
            cellText(value, kind: kind, isHeader: isHeader, lineLimit: nil)
                .padding(.horizontal, FachuanSpacing.sm)
                .frame(width: max(width - 1, 1),
                       height: height,
                       alignment: trailing ? .trailing : .leading)
            Rectangle()
                .fill(FachuanColor.border)
                .frame(width: 1)
        }
        .background(background)
        .contentShape(Rectangle())
        .modifier(cellContextMenuModifier(cellValue: value, rowCells: rowCells))
    }

    private func frozenColumn(
        kinds: [LegalTableParsing.ColumnKind],
        widths: [CGFloat],
        heights: [CGFloat],
        tableHeight: CGFloat
    ) -> some View {
        let frozenWidth = widths.first ?? 96
        let kind = kinds.first ?? .text
        let bodyRows = VStack(spacing: 0) {
            ForEach(Array(rows.enumerated()), id: \.offset) { index, row in
                wideCell(row.first ?? "", rowCells: row, kind: kind, width: frozenWidth,
                         height: heights.indices.contains(index) ? heights[index] : Metrics.rowHeight,
                         isHeader: false,
                         background: index % 2 == 1 ? FachuanColor.muted : FachuanColor.card)
            }
        }
        let viewportHeight = max(tableHeight - Metrics.headerHeight, 0)
        return VStack(spacing: 0) {
            wideCell(header.first ?? "", rowCells: header, kind: kind, width: frozenWidth,
                     height: Metrics.headerHeight, isHeader: true,
                     background: FachuanColor.muted)
            Color.clear
                .frame(width: frozenWidth, height: viewportHeight)
                .overlay(alignment: .top) {
                    bodyRows.offset(y: contentOrigin.y)
                }
                .clipped()
        }
        .frame(width: frozenWidth, height: tableHeight, alignment: .topLeading)
    }

    // MARK: 单元格级右键菜单（MAC-01 / MAC-08）

    @MainActor
    private func cellContextMenuModifier(cellValue: String, rowCells: [String]) -> LegalTableCellContextMenuModifier {
        let privacyBlocked = environmentPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
        let rowText = rowCells.joined(separator: "\t")
        let tsvText = MarkdownExport.tableTSV(header: header, rows: rows)
        return LegalTableCellContextMenuModifier(
            cellText: cellValue,
            rowText: rowText,
            tsvText: tsvText,
            streaming: streaming,
            privacyBlocked: privacyBlocked,
            onExportXLSX: privacyBlocked ? nil : onExportXLSX
        )
    }

    // MARK: 单元格文本

    private func cellText(
        _ value: String,
        kind: LegalTableParsing.ColumnKind,
        isHeader: Bool,
        lineLimit: Int?
    ) -> some View {
        Text(inline(value))
            .fachuanFont(.small, weight: isHeader ? .semibold : nil)
            .foregroundStyle(FachuanColor.foreground)
            .lineSpacing(2)
            .multilineTextAlignment(kind.isTrailingAligned ? .trailing : .leading)
            .modifier(LegalNumericDigitModifier(enabled: kind.isNumeric))
            .modifier(LegalTableSelectionModifier(enabled: !streaming))
            .lineLimit(lineLimit)
    }
}

private struct LegalNumericDigitModifier: ViewModifier {
    let enabled: Bool

    @ViewBuilder
    func body(content: Content) -> some View {
        if enabled {
            content.monospacedDigit()
        } else {
            content
        }
    }
}

private struct LegalTableSelectionModifier: ViewModifier {
    let enabled: Bool

    @ViewBuilder
    func body(content: Content) -> some View {
        if enabled {
            content.textSelection(.enabled)
        } else {
            content
        }
    }
}

private struct LegalTableCellContextMenuModifier: ViewModifier {
    let cellText: String
    let rowText: String
    let tsvText: String
    let streaming: Bool
    let privacyBlocked: Bool
    let onExportXLSX: (() -> Void)?

    func body(content: Content) -> some View {
        let capabilities = ContextMenuCapabilities(
            isLoggedIn: true,
            isStreaming: streaming,
            isPrivacyShielded: privacyBlocked
        )
        return content.fachuanTableContextMenu(
            cellText: cellText,
            rowText: rowText,
            tsvText: tsvText,
            canExportXLSX: !privacyBlocked && onExportXLSX != nil,
            capabilities: capabilities
        ) { action in
            guard !privacyBlocked else { return }
            switch action {
            case "table.copyCell": fachuanCopy(cellText)
            case "table.copyRow": fachuanCopy(rowText)
            case "table.copyTSV": fachuanCopy(tsvText)
            case "table.exportXLSX": onExportXLSX?()
            default: break
            }
        }
    }
}

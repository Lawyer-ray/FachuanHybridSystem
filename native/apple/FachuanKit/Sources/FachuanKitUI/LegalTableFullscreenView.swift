// 宽表全屏查看器（P0-4）：顶栏「列 × 行」+ Copy Markdown / Copy TSV + Close；
// 表体 LazyVStack 网格（吸顶表头、可变行高、不截断），macOS 用 sheet、iOS 用 fullScreenCover。
// 隐私遮罩（`fachuanPrivacyShielded` / `FachuanFilePreviewAccess.isPrivacyShielded()`）激活时阻断复制。
import SwiftUI
import FachuanKit

// MARK: - 全屏查看器

public struct LegalTableFullscreenView: View {
    public let header: [String]
    public let rows: [[String]]
    private let inline: (String) -> AttributedString

    @Environment(\.dismiss) private var dismiss
    @Environment(\.fachuanPrivacyShielded) private var environmentPrivacyShielded
    @State private var copiedKind: CopyKind?
    @State private var copyResetTask: Task<Void, Never>?

    private enum CopyKind: Equatable {
        case markdown
        case tsv
    }

    private enum Metrics {
        static let headerHeight: CGFloat = 36
        static let rowHeight: CGFloat = 40
        static let minimumColumnWidth: CGFloat = 96
        static let maximumColumnWidth: CGFloat = 360
    }

    public init(
        header: [String],
        rows: [[String]],
        inline: @escaping (String) -> AttributedString = { AttributedString($0) }
    ) {
        self.header = header
        self.rows = rows
        self.inline = inline
    }

    @MainActor
    private var privacyBlocked: Bool {
        environmentPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
    }

    private var columnCount: Int {
        max(header.count, rows.map(\.count).max() ?? 0)
    }

    public var body: some View {
        content
            #if os(macOS)
            .frame(minWidth: 780, idealWidth: 980, minHeight: 540, idealHeight: 680)
            #endif
            .background(FachuanColor.background)
            .onDisappear {
                copyResetTask?.cancel()
                copyResetTask = nil
            }
    }

    @MainActor
    private var content: some View {
        VStack(spacing: 0) {
            topBar
            Rectangle()
                .fill(FachuanColor.border)
                .frame(height: 1)
            if privacyBlocked {
                privacyNotice
            }
            grid
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    // MARK: 顶栏

    @MainActor
    private var topBar: some View {
        HStack(spacing: FachuanSpacing.sm) {
            Text("表格")
                .fachuanFont(.small, weight: .semibold)
                .foregroundStyle(FachuanColor.foreground)
            Text("\(columnCount) × \(rows.count)")
                .fachuanFont(.micro)
                .monospacedDigit()
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityLabel("\(columnCount) 列 × \(rows.count) 行（不含表头）")
                .accessibilityIdentifier("legal.table.fullscreen.count")
            Spacer(minLength: 0)
            Button(copiedKind == .markdown ? "已复制 Markdown" : "Copy Markdown") {
                copyMarkdown()
            }
            .fachuanFont(.micro)
            .foregroundStyle(FachuanColor.mutedForeground)
            .buttonStyle(.plain)
            .disabled(privacyBlocked)
            .accessibilityLabel("复制 Markdown 表格")
            .accessibilityIdentifier("legal.table.fullscreen.copyMarkdown")
            Button(copiedKind == .tsv ? "已复制 TSV" : "Copy TSV") {
                copyTSV()
            }
            .fachuanFont(.micro)
            .foregroundStyle(FachuanColor.mutedForeground)
            .buttonStyle(.plain)
            .disabled(privacyBlocked)
            .accessibilityLabel("复制 TSV 表格")
            .accessibilityIdentifier("legal.table.fullscreen.copyTSV")
            Button("关闭") { dismiss() }
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.statusBlueFg)
                .buttonStyle(.plain)
                .accessibilityLabel("关闭全屏表格")
                .accessibilityIdentifier("legal.table.fullscreen.close")
        }
        .padding(.horizontal, FachuanSpacing.md)
        .padding(.vertical, FachuanSpacing.sm)
        .background(FachuanColor.card)
    }

    private var privacyNotice: some View {
        Text("隐私遮罩已开启：可查看表格，复制与导出已禁用")
            .fachuanFont(.micro)
            .foregroundStyle(FachuanColor.mutedForeground)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, FachuanSpacing.md)
            .padding(.vertical, FachuanSpacing.xs)
            .background(FachuanColor.muted)
            .accessibilityIdentifier("legal.table.fullscreen.privacyNotice")
    }

    // MARK: 网格（LazyVStack + 吸顶表头 + 可变行高）

    @MainActor
    private var grid: some View {
        let kinds = LegalTableParsing.columnKinds(header: header, rows: rows, columnCount: columnCount)
        let estimated = LegalTableParsing.columnWidths(header: header, rows: rows, columnCount: columnCount)
        let widths = estimated.map { min(max($0, Metrics.minimumColumnWidth), Metrics.maximumColumnWidth) }
        let heights = MarkdownTableText.rowHeights(
            header: header,
            rows: rows,
            widths: widths,
            metrics: MarkdownTableText.HeightMetrics(maxLines: nil)
        )
        let totalWidth = max(widths.reduce(0, +), CGFloat(columnCount) * Metrics.minimumColumnWidth)
        return ScrollView([.horizontal, .vertical], showsIndicators: true) {
            LazyVStack(alignment: .leading, spacing: 0, pinnedViews: [.sectionHeaders]) {
                Section {
                    ForEach(Array(rows.enumerated()), id: \.offset) { index, row in
                        rowView(
                            row,
                            kinds: kinds,
                            widths: widths,
                            height: index < heights.count ? heights[index] : Metrics.rowHeight,
                            isHeader: false,
                            background: index % 2 == 1 ? FachuanColor.muted : FachuanColor.card
                        )
                    }
                } header: {
                    rowView(
                        header,
                        kinds: kinds,
                        widths: widths,
                        height: Metrics.headerHeight,
                        isHeader: true,
                        background: FachuanColor.muted
                    )
                }
            }
            .frame(width: totalWidth, alignment: .topLeading)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .accessibilityIdentifier("legal.table.fullscreen.grid")
    }

    private func rowView(
        _ cells: [String],
        kinds: [LegalTableParsing.ColumnKind],
        widths: [CGFloat],
        height: CGFloat,
        isHeader: Bool,
        background: Color
    ) -> some View {
        HStack(spacing: 0) {
            ForEach(0..<columnCount, id: \.self) { column in
                let value = column < cells.count ? cells[column] : ""
                let kind = column < kinds.count ? kinds[column] : .text
                let width = column < widths.count ? widths[column] : Metrics.minimumColumnWidth
                cell(value, kind: kind, width: width, height: height, isHeader: isHeader)
            }
        }
        .frame(width: widths.reduce(0, +), height: height, alignment: .leading)
        .background(background)
    }

    private func cell(
        _ value: String,
        kind: LegalTableParsing.ColumnKind,
        width: CGFloat,
        height: CGFloat,
        isHeader: Bool
    ) -> some View {
        let alignment: Alignment = kind.isTrailingAligned ? .topTrailing : .topLeading
        return HStack(spacing: 0) {
            Text(inline(value))
                .fachuanFont(.small, weight: isHeader ? .semibold : nil)
                .foregroundStyle(FachuanColor.foreground)
                .lineSpacing(2)
                .multilineTextAlignment(kind.isTrailingAligned ? .trailing : .leading)
                .monospacedDigitIf(kind.isNumeric)
                .lineLimit(nil)
                .textSelection(.enabled)
                .padding(.horizontal, FachuanSpacing.sm)
                .padding(.vertical, 6)
                .frame(width: max(width - 1, 1), height: height, alignment: alignment)
            Rectangle()
                .fill(FachuanColor.border)
                .frame(width: 1)
        }
    }

    // MARK: 复制（隐私遮罩阻断）

    @MainActor
    private func copyMarkdown() {
        guard !privacyBlocked else { return }
        fachuanCopy(MarkdownTableText.markdown(header: header, rows: rows))
        markCopied(.markdown)
    }

    @MainActor
    private func copyTSV() {
        guard !privacyBlocked else { return }
        fachuanCopy(MarkdownExport.tableTSV(header: header, rows: rows))
        markCopied(.tsv)
    }

    @MainActor
    private func markCopied(_ kind: CopyKind) {
        copiedKind = kind
        copyResetTask?.cancel()
        copyResetTask = Task { @MainActor in
            try? await Task.sleep(for: .seconds(1.5))
            guard !Task.isCancelled else { return }
            copiedKind = nil
        }
    }
}

private extension View {
    @ViewBuilder
    func monospacedDigitIf(_ enabled: Bool) -> some View {
        if enabled {
            monospacedDigit()
        } else {
            self
        }
    }
}

// MARK: - 宽表工具条附加按钮（复制 Markdown / 全屏）

struct LegalTableToolbarActions: View {
    let header: [String]
    let rows: [[String]]
    let privacyBlocked: Bool
    @Binding var showFullscreen: Bool
    @State private var copiedMarkdown = false
    @State private var copyResetTask: Task<Void, Never>?

    var body: some View {
        if !header.isEmpty || !rows.isEmpty {
            actions
        }
    }

    private var actions: some View {
        HStack(spacing: FachuanSpacing.sm) {
            Button(copiedMarkdown ? "已复制 Markdown" : "复制 Markdown") {
                guard !privacyBlocked else { return }
                fachuanCopy(MarkdownTableText.markdown(header: header, rows: rows))
                copiedMarkdown = true
                copyResetTask?.cancel()
                copyResetTask = Task { @MainActor in
                    try? await Task.sleep(for: .seconds(1.5))
                    guard !Task.isCancelled else { return }
                    copiedMarkdown = false
                }
            }
            .fachuanFont(.micro)
            .foregroundStyle(FachuanColor.mutedForeground)
            .buttonStyle(.plain)
            .disabled(privacyBlocked)
            .accessibilityLabel("复制 Markdown 表格")
            .accessibilityIdentifier("legal.table.copyMarkdown")
            Button("全屏") { showFullscreen = true }
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.statusBlueFg)
                .buttonStyle(.plain)
                .accessibilityLabel("全屏查看表格")
                .accessibilityIdentifier("legal.table.fullscreen")
        }
        .onDisappear {
            copyResetTask?.cancel()
            copyResetTask = nil
        }
    }
}

// MARK: - 呈现方式（macOS sheet / iOS fullScreenCover）

private struct LegalTableFullscreenPresentationModifier: ViewModifier {
    let header: [String]
    let rows: [[String]]
    let inline: (String) -> AttributedString
    @Binding var isPresented: Bool

    func body(content: Content) -> some View {
        #if os(macOS)
        content.sheet(isPresented: $isPresented) {
            LegalTableFullscreenView(header: header, rows: rows, inline: inline)
        }
        #else
        content.fullScreenCover(isPresented: $isPresented) {
            LegalTableFullscreenView(header: header, rows: rows, inline: inline)
        }
        #endif
    }
}

extension View {
    /// 绑定全屏表格查看器：macOS 用 sheet，iOS 用 fullScreenCover。
    func legalTableFullscreen(
        header: [String],
        rows: [[String]],
        inline: @escaping (String) -> AttributedString,
        isPresented: Binding<Bool>
    ) -> some View {
        modifier(
            LegalTableFullscreenPresentationModifier(
                header: header,
                rows: rows,
                inline: inline,
                isPresented: isPresented
            )
        )
    }
}

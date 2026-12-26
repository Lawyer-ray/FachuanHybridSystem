// 原生 Markdown 块级渲染：段落 / 标题 / 代码块 / 表格 / 列表 / 引用 / 分割线。
//
// 为什么不用 SwiftUI 自带 `AttributedString(markdown:)`：它只认「行内」语法，
// 表格会原样吐成 `| a | b |` 竖线文本，代码块也不等宽——正是 Web 版 TableBlock /
// CodeBlock 要解决的问题。这里按块切分后逐块渲染，行内语法仍走 AttributedString。
import Foundation
import SwiftUI
import FachuanKit

public struct MarkdownContentView: View {
    public let text: String
    public let citations: [Citation]
    public let streaming: Bool
    /// 消息稳定 ID：接入 `MarkdownRenderCache`，流式追加时复用已闭合块。
    public let stableID: String?
    public let onCitationTap: ((Int) -> Void)?
    /// 跨段落划词右键/菜单「引用选段到输入框」回调（流式完成后启用统一 TextKit 文本视图）。
    public let onQuoteSelection: ((String) -> Void)?

    @Environment(\.markdownRenderCache) private var renderCache
    @Environment(\.fachuanTextScale) private var textScale

    public init(text: String, citations: [Citation] = [], streaming: Bool = false,
                stableID: String? = nil, onCitationTap: ((Int) -> Void)? = nil,
                onQuoteSelection: ((String) -> Void)? = nil) {
        self.text = text
        self.citations = citations
        self.streaming = streaming
        self.stableID = stableID
        self.onCitationTap = onCitationTap
        self.onQuoteSelection = onQuoteSelection
    }

    private var knownCitations: Set<Int> {
        Set(citations.filter { $0.citeNo > 0 }.map(\.citeNo))
    }

    public var body: some View {
        let snapshot = renderCache.snapshot(for: stableID, text: text, streaming: streaming)
        let blocks = snapshot.blocks
        let cacheKey = stableID ?? "anon-\(snapshot.version)"
        VStack(alignment: .leading, spacing: FachuanSpacing.md) {
            if !streaming, onQuoteSelection != nil {
                let segments = Self.groupedSegments(blocks)
                ForEach(segments.indices, id: \.self) { offset in
                    switch segments[offset] {
                    case .prose(let slice):
                        SelectableMarkdownView(
                            attributedText: renderCache.document(
                                for: cacheKey,
                                version: snapshot.version,
                                knownCitations: knownCitations,
                                sliceIndex: offset,
                                textScale: textScale
                            ) {
                                UnifiedMarkdownDocumentBuilder.build(
                                    blocks: slice,
                                    knownCitations: knownCitations,
                                    textScale: textScale
                                )
                            },
                            knownCitations: knownCitations,
                            onCitationTap: onCitationTap,
                            onQuoteSelection: onQuoteSelection
                        )
                    case .card(let parsed, let index):
                        EquatableMarkdownBlockView(
                            block: parsed.block,
                            contentHash: parsed.contentHash,
                            blockIndex: index,
                            knownCitations: knownCitations,
                            streaming: false,
                            renderCache: renderCache,
                            textScale: textScale
                        )
                        .equatable()
                    }
                }
            } else {
                ForEach(blocks.indices, id: \.self) { index in
                    let parsed = blocks[index]
                    EquatableMarkdownBlockView(
                        block: parsed.block,
                        contentHash: parsed.contentHash,
                        blockIndex: index,
                        knownCitations: knownCitations,
                        streaming: streaming,
                        renderCache: renderCache,
                        textScale: textScale
                    )
                    .equatable()
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .environment(\.openURL, OpenURLAction { url in
            if let citeNo = CitationView.citeNo(from: url, known: knownCitations), let onCitationTap {
                onCitationTap(citeNo)
                return .handled
            }
            if url.scheme?.lowercased() == CitationView.citationScheme { return .discarded }
            // 非 citation 链接保持系统行为；伪造的自定义 scheme 一律丢弃，不执行。
            if let scheme = url.scheme?.lowercased(), ["http", "https"].contains(scheme) { return .systemAction }
            return .discarded
        })
    }

    private enum RenderSegment {
        case prose([MarkdownBlock])
        case card(MarkdownParsedBlock, Int)
    }

    /// 把连续的段落/标题/列表/引用/公式合为统一可跨段拖选段，保留代码卡与表格卡的独立交互。
    private static func groupedSegments(_ blocks: [MarkdownParsedBlock]) -> [RenderSegment] {
        var result: [RenderSegment] = []
        var buffer: [MarkdownBlock] = []
        for (idx, parsed) in blocks.enumerated() {
            switch parsed.block {
            case .code, .table:
                if !buffer.isEmpty {
                    result.append(.prose(buffer))
                    buffer.removeAll(keepingCapacity: true)
                }
                result.append(.card(parsed, idx))
            default:
                buffer.append(parsed.block)
            }
        }
        if !buffer.isEmpty {
            result.append(.prose(buffer))
        }
        return result
    }
}

/// 块级 `Equatable` 隔离视图：
/// 流式期间前 N-1 个已闭合块完全跳过 `body`、`inlineAttributed` 查表与 SwiftUI diff；
/// 同时在 `streaming == true` 时延后挂载 `.textSelection(.enabled)`（流式一结束即切入 `SelectableMarkdownView` 支持跨段划词）。
/// `==` 用解析阶段算好的 `contentHash` O(1) 比较，不再对 `.code/.table` 的 String 关联值做全量深比。
struct EquatableMarkdownBlockView: View, Equatable {
    let block: MarkdownBlock
    let contentHash: UInt64
    let blockIndex: Int
    let knownCitations: Set<Int>
    let streaming: Bool
    let renderCache: MarkdownRenderCache
    /// 界面字号倍率纳入判等边界：1.0→1.6 切换时必须重算 body，不能沿用 Equatable 缓存。
    var textScale: CGFloat = FachuanTextScale.defaultValue

    nonisolated static func == (lhs: Self, rhs: Self) -> Bool {
        lhs.blockIndex == rhs.blockIndex
            && lhs.streaming == rhs.streaming
            && lhs.knownCitations == rhs.knownCitations
            && lhs.contentHash == rhs.contentHash
            && lhs.textScale == rhs.textScale
    }

    var body: some View {
        switch block {
        case .heading(let level, let content):
            Text(inline(content))
                .fachuanFont(Self.headingStyle(level), weight: Self.headingWeight(level))
                .foregroundStyle(FachuanColor.foreground)
                .modifier(SettledTextSelectionModifier(enabled: !streaming))
                .padding(.top, level <= 2 ? FachuanSpacing.xs : 0)
                .id(MarkdownOutline.anchorID(blockIndex: blockIndex))

        case .paragraph(let content):
            Text(inline(content))
                .fachuanFont(.body)
                .foregroundStyle(FachuanColor.foreground)
                .lineSpacing(4)
                .modifier(SettledTextSelectionModifier(enabled: !streaming))
                .fixedSize(horizontal: false, vertical: true)

        case .code(let language, let content):
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                HStack(spacing: FachuanSpacing.sm) {
                    if !language.isEmpty {
                        Text(language)
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    Spacer(minLength: 0)
                    Button("复制") {
                        fachuanCopy(MarkdownExport.codeCopyText(from: block) ?? content)
                    }
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .buttonStyle(.plain)
                    .accessibilityLabel("复制代码")
                }
                ScrollView(.horizontal, showsIndicators: false) {
                    Text(renderCache.highlightedCode(content, language: language, textScale: textScale))
                        .modifier(SettledTextSelectionModifier(enabled: !streaming))
                        .fixedSize(horizontal: true, vertical: false)
                }
            }
            .padding(FachuanSpacing.md)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.card))

        case .table(let header, let rows):
            tableBlock(header: header, rows: rows)

        case .bullet(let items):
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                ForEach(Array(items.enumerated()), id: \.offset) { _, rawItem in
                    EquatableMarkdownListItemView(
                        rawItem: rawItem,
                        ordinal: nil,
                        knownCitations: knownCitations,
                        streaming: streaming,
                        renderCache: renderCache,
                        textScale: textScale
                    )
                    .equatable()
                }
            }

        case .numbered(let items):
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                ForEach(Array(items.enumerated()), id: \.offset) { index, item in
                    EquatableMarkdownListItemView(
                        rawItem: item,
                        ordinal: index + 1,
                        knownCitations: knownCitations,
                        streaming: streaming,
                        renderCache: renderCache,
                        textScale: textScale
                    )
                    .equatable()
                }
            }

        case .quote(let content):
            HStack(alignment: .top, spacing: FachuanSpacing.sm) {
                RoundedRectangle(cornerRadius: 1)
                    .fill(FachuanColor.border)
                    .frame(width: 2)
                Text(inline(content))
                    .fachuanFont(.body)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineSpacing(4)
                    .modifier(SettledTextSelectionModifier(enabled: !streaming))
                    .fixedSize(horizontal: false, vertical: true)
            }

        case .math(let formula):
            ScrollView(.horizontal, showsIndicators: false) {
                Text(formula)
                    .font(.system(size: FachuanType.scaledSize(baseSize: 12.5, textScale: textScale), design: .monospaced))
                    .foregroundStyle(FachuanColor.foreground)
                    .modifier(SettledTextSelectionModifier(enabled: !streaming))
            }
            .padding(FachuanSpacing.md)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(FachuanColor.muted.opacity(0.6), in: RoundedRectangle(cornerRadius: FachuanRadius.card))

        case .divider:
            Rectangle()
                .fill(FachuanColor.border)
                .frame(height: 1)
        }
    }

    @ViewBuilder
    private func tableBlock(header: [String], rows: [[String]]) -> some View {
        let columnCount = max(header.count, rows.map(\.count).max() ?? 0)
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            HStack {
                Spacer(minLength: 0)
                Button("复制表格") {
                    fachuanCopy(MarkdownExport.tableTSV(header: header, rows: rows))
                }
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .buttonStyle(.plain)
                .accessibilityLabel("复制表格 TSV")
            }
            ScrollView(.horizontal, showsIndicators: false) {
                VStack(alignment: .leading, spacing: 0) {
                    tableRow(header, columnCount: columnCount, isHeader: true)
                    ForEach(Array(rows.enumerated()), id: \.offset) { index, row in
                        Rectangle()
                            .fill(FachuanColor.border)
                            .frame(height: 1)
                        tableRow(row, columnCount: columnCount, isHeader: false)
                            .background(index % 2 == 1 ? FachuanColor.muted.opacity(0.4) : Color.clear)
                    }
                }
                .background(FachuanColor.card)
                .clipShape(RoundedRectangle(cornerRadius: FachuanRadius.card))
                .overlay(
                    RoundedRectangle(cornerRadius: FachuanRadius.card)
                        .stroke(FachuanColor.border, lineWidth: 1)
                )
            }
        }
    }

    private func tableRow(_ cells: [String], columnCount: Int, isHeader: Bool) -> some View {
        HStack(alignment: .top, spacing: 0) {
            ForEach(0..<columnCount, id: \.self) { column in
                let value = column < cells.count ? cells[column] : ""
                Text(inline(value))
                    .fachuanFont(.small, weight: isHeader ? .semibold : nil)
                    .foregroundStyle(isHeader ? FachuanColor.foreground : FachuanColor.foreground.opacity(0.92))
                    .lineSpacing(2)
                    .modifier(SettledTextSelectionModifier(enabled: !streaming))
                    .padding(.horizontal, FachuanSpacing.md)
                    .padding(.vertical, FachuanSpacing.sm)
                    .frame(maxWidth: .infinity, alignment: .leading)
                if column < columnCount - 1 {
                    Rectangle()
                        .fill(FachuanColor.border.opacity(0.6))
                        .frame(width: 1)
                }
            }
        }
        .background(isHeader ? FachuanColor.muted : Color.clear)
    }

    private static func headingStyle(_ level: Int) -> FachuanTypeStyle {
        switch level {
        case 1: return .title
        case 2: return .lead
        default: return .body
        }
    }

    private static func headingWeight(_ level: Int) -> Font.Weight? {
        // `.lead` 自带 medium；H3+ 原为 `body + semibold`。
        level <= 2 ? nil : .semibold
    }

    private func inline(_ source: String) -> AttributedString {
        renderCache.inlineAttributed(source, knownCitations: knownCitations)
    }
}

/// 长列表（如 50 条编号/无序列表）的单行 `Equatable` 隔离：流式追加末尾项时前 N-1 项零重算。
private struct EquatableMarkdownListItemView: View, Equatable {
    let rawItem: String
    let ordinal: Int?
    let knownCitations: Set<Int>
    let streaming: Bool
    let renderCache: MarkdownRenderCache
    var textScale: CGFloat = FachuanTextScale.defaultValue

    nonisolated static func == (lhs: Self, rhs: Self) -> Bool {
        lhs.ordinal == rhs.ordinal
            && lhs.streaming == rhs.streaming
            && lhs.knownCitations == rhs.knownCitations
            && lhs.rawItem == rhs.rawItem
            && lhs.textScale == rhs.textScale
    }

    var body: some View {
        if let ordinal {
            HStack(alignment: .firstTextBaseline, spacing: FachuanSpacing.sm) {
                Text("\(ordinal).")
                    .fachuanFont(.body).monospacedDigit()
                    .foregroundStyle(FachuanColor.mutedForeground)
                Text(renderCache.inlineAttributed(rawItem, knownCitations: knownCitations))
                    .fachuanFont(.body)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineSpacing(4)
                    .modifier(SettledTextSelectionModifier(enabled: !streaming))
                    .fixedSize(horizontal: false, vertical: true)
            }
        } else {
            let parsed = ParsedListItem.parse(rawItem)
            HStack(alignment: .firstTextBaseline, spacing: FachuanSpacing.sm) {
                if let checked = parsed.taskChecked {
                    Image(systemName: checked ? "checkmark.square.fill" : "square")
                        .font(.system(size: FachuanType.scaledSize(baseSize: 12, textScale: textScale)))
                        .foregroundStyle(checked ? FachuanColor.statusGreenFg : FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                } else {
                    Text(parsed.indentLevel == 0 ? "•" : "◦")
                        .fachuanFont(.body)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
                Text(renderCache.inlineAttributed(parsed.text, knownCitations: knownCitations))
                    .fachuanFont(.body)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineSpacing(4)
                    .modifier(SettledTextSelectionModifier(enabled: !streaming))
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(.leading, CGFloat(parsed.indentLevel) * 14)
        }
    }
}

private struct SettledTextSelectionModifier: ViewModifier {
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

/// 行内 `[Kn]` → 内部 citation 链接（仅 known 编号，跳过行内代码与已有链接）。
/// 纯转换，可独立单测；无 citations 时返回原 AttributedString。
enum MarkdownCitationLinker {
    static func linkCitations(in source: AttributedString, known: Set<Int>) -> AttributedString {
        guard !known.isEmpty else { return source }
        var output = AttributedString()
        for run in source.runs {
            let text = String(source[run.range].characters)
            let intent = run.inlinePresentationIntent
            let hasLink = run.link != nil
            let isCode = intent?.contains(.code) == true
            if hasLink || isCode || !text.contains("[K") {
                var piece = AttributedString(text)
                piece.mergeAttributes(run.attributes)
                output += piece
                continue
            }
            let segments = CitationView.splitCiteSegments(text, known: known)
            for segment in segments {
                var piece = AttributedString(segment.text)
                piece.mergeAttributes(run.attributes)
                if segment.isCite, let citeNo = segment.citeNo, let url = CitationView.citationURL(citeNo: citeNo) {
                    piece.link = url
                    piece.foregroundColor = FachuanColor.statusBlueFg
                }
                output += piece
            }
        }
        return output
    }
}

// MARK: - Parser

enum MarkdownBlock: Equatable {
    case heading(level: Int, text: String)
    case paragraph(String)
    case code(language: String, text: String)
    case table(header: [String], rows: [[String]])
    case bullet([String])
    case numbered([String])
    case quote(String)
    case math(String)
    case divider
}

/// 块 + 源行范围（半开 `[startLine, endLine)`），供流式缓存只重算尾部窗口。
/// `contentHash` 在解析产出块时一次性计算（FNV-1a 64），供渲染层 Equatable 边界 O(1) 判重；
/// 增量解析复用的块直接携带旧 hash，只有尾部重算窗口付一次 O(block 内容) 成本。
struct MarkdownParsedBlock: Equatable {
    let block: MarkdownBlock
    let startLine: Int
    let endLine: Int
    /// 仅代码块有意义：输入内是否读到了闭合围栏。
    let closedFence: Bool
    let contentHash: UInt64

    init(block: MarkdownBlock, startLine: Int, endLine: Int, closedFence: Bool = true) {
        self.block = block
        self.startLine = startLine
        self.endLine = endLine
        self.closedFence = closedFence
        self.contentHash = Self.hash(block)
    }

    /// 规范化内容 hash：含块类型判别码 + 所有语义字段（字段间带长度/0xFF 边界防拼接歧义）。
    static func hash(_ block: MarkdownBlock) -> UInt64 {
        var state = MarkdownStableHash.State()
        switch block {
        case .heading(let level, let text):
            state.mixInt(1)
            state.mixInt(level)
            state.mixString(text)
        case .paragraph(let text):
            state.mixInt(2)
            state.mixString(text)
        case .code(let language, let text):
            state.mixInt(3)
            state.mixString(language)
            state.mixString(text)
        case .table(let header, let rows):
            state.mixInt(4)
            state.mixStrings(header)
            state.mixRows(rows)
        case .bullet(let items):
            state.mixInt(5)
            state.mixStrings(items)
        case .numbered(let items):
            state.mixInt(6)
            state.mixStrings(items)
        case .quote(let text):
            state.mixInt(7)
            state.mixString(text)
        case .math(let text):
            state.mixInt(8)
            state.mixString(text)
        case .divider:
            state.mixInt(9)
        }
        return state.value
    }
}

enum MarkdownParser {
    static func parse(_ text: String, streaming: Bool = false) -> [MarkdownBlock] {
        parseWithRanges(text, streaming: streaming).map(\.block)
    }

    static func parseWithRanges(_ text: String, streaming: Bool = false) -> [MarkdownParsedBlock] {
        parseLines(normalizedLines(text), streaming: streaming, lineOffset: 0)
    }

    static func normalizedLines(_ text: String) -> [String] {
        text.replacingOccurrences(of: "\r\n", with: "\n").components(separatedBy: "\n")
    }

    static func parseLines(_ lines: [String], streaming: Bool, lineOffset: Int) -> [MarkdownParsedBlock] {
        var blocks: [MarkdownParsedBlock] = []
        var index = 0

        func isFence(_ line: String) -> (marker: String, language: String)? {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            guard trimmed.hasPrefix("```") || trimmed.hasPrefix("~~~") else { return nil }
            let marker = String(trimmed.prefix(3))
            let rest = String(trimmed.dropFirst(3)).trimmingCharacters(in: .whitespaces)
            if rest.contains("`") || rest.contains("~") { return nil }
            return (marker, rest)
        }

        func isTableSeparator(_ line: String) -> Bool {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            guard trimmed.contains("-") else { return false }
            let withoutPipes = trimmed.replacingOccurrences(of: "|", with: "").replacingOccurrences(of: " ", with: "")
            return !withoutPipes.isEmpty && withoutPipes.allSatisfy { $0 == "-" || $0 == ":" }
        }

        func splitRow(_ line: String) -> [String] {
            var value = line.trimmingCharacters(in: .whitespaces)
            if value.hasPrefix("|") { value.removeFirst() }
            if value.hasSuffix("|") { value.removeLast() }
            return value.components(separatedBy: "|").map { $0.trimmingCharacters(in: .whitespaces) }
        }

        // 流式未闭合表格（PIT-009）：尾部的管道行还等不到分隔行时也先按表格排版，
        // 收尾 streaming=false 时再按一次性语义全量校正。
        func isStreamingTableTail(at start: Int) -> Bool {
            guard streaming, start < lines.count else { return false }
            let first = lines[start].trimmingCharacters(in: .whitespaces)
            guard first.hasPrefix("|"), first.count >= 2 else { return false }
            var cursor = start
            while cursor < lines.count {
                let candidate = lines[cursor].trimmingCharacters(in: .whitespaces)
                if candidate.isEmpty {
                    // 末尾换行产生的空行可以留在尾部；中间空行说明这一块已经结束。
                    return lines[(cursor + 1)...].allSatisfy { $0.trimmingCharacters(in: .whitespaces).isEmpty }
                }
                if !candidate.contains("|") { return false }
                cursor += 1
            }
            return true
        }

        while index < lines.count {
            let line = lines[index]
            let trimmed = line.trimmingCharacters(in: .whitespaces)

            if trimmed.isEmpty {
                index += 1
                continue
            }

            // 围栏代码块
            if let fence = isFence(line) {
                let start = index
                var code: [String] = []
                var closed = false
                index += 1
                while index < lines.count {
                    let candidate = lines[index]
                    let candidateTrimmed = candidate.trimmingCharacters(in: .whitespaces)
                    if candidateTrimmed.hasPrefix(fence.marker) {
                        let rest = candidateTrimmed.dropFirst(3).trimmingCharacters(in: .whitespaces)
                        if rest.isEmpty { index += 1; closed = true; break }
                    }
                    code.append(candidate)
                    index += 1
                }
                blocks.append(MarkdownParsedBlock(
                    block: .code(language: fence.language, text: code.joined(separator: "\n")),
                    startLine: lineOffset + start,
                    endLine: lineOffset + index,
                    closedFence: closed
                ))
                continue
            }

            // 表格：当前行含 |，下一行是分隔行
            if trimmed.contains("|"), index + 1 < lines.count, isTableSeparator(lines[index + 1]) {
                let start = index
                let header = splitRow(line)
                var rows: [[String]] = []
                index += 2
                while index < lines.count {
                    let rowLine = lines[index]
                    let rowTrimmed = rowLine.trimmingCharacters(in: .whitespaces)
                    guard rowTrimmed.contains("|"), !rowTrimmed.isEmpty else { break }
                    rows.append(splitRow(rowLine))
                    index += 1
                }
                blocks.append(MarkdownParsedBlock(
                    block: .table(header: header, rows: rows),
                    startLine: lineOffset + start,
                    endLine: lineOffset + index
                ))
                continue
            }

            // 流式表格：缺分隔行时尾部管道行先按表格排（PIT-009）
            if isStreamingTableTail(at: index) {
                let start = index
                let header = splitRow(line)
                var rows: [[String]] = []
                index += 1
                while index < lines.count {
                    let rowTrimmed = lines[index].trimmingCharacters(in: .whitespaces)
                    if rowTrimmed.isEmpty { break }
                    rows.append(splitRow(lines[index]))
                    index += 1
                }
                blocks.append(MarkdownParsedBlock(
                    block: .table(header: header, rows: rows),
                    startLine: lineOffset + start,
                    endLine: lineOffset + index
                ))
                continue
            }

            // 标题
            if trimmed.hasPrefix("#") {
                let hashes = trimmed.prefix(while: { $0 == "#" }).count
                if hashes >= 1, hashes <= 6 {
                    let rest = trimmed.dropFirst(hashes)
                    if rest.first == " " || rest.isEmpty {
                        blocks.append(MarkdownParsedBlock(
                            block: .heading(level: hashes, text: rest.trimmingCharacters(in: .whitespaces)),
                            startLine: lineOffset + index,
                            endLine: lineOffset + index + 1
                        ))
                        index += 1
                        continue
                    }
                }
            }

            // 分割线
            if trimmed == "---" || trimmed == "***" || trimmed == "___" {
                blocks.append(MarkdownParsedBlock(
                    block: .divider,
                    startLine: lineOffset + index,
                    endLine: lineOffset + index + 1
                ))
                index += 1
                continue
            }

            // 引用
            if trimmed.hasPrefix(">") {
                let start = index
                var quote: [String] = []
                while index < lines.count {
                    let candidate = lines[index].trimmingCharacters(in: .whitespaces)
                    guard candidate.hasPrefix(">") else { break }
                    quote.append(String(candidate.dropFirst()).trimmingCharacters(in: .whitespaces))
                    index += 1
                }
                blocks.append(MarkdownParsedBlock(
                    block: .quote(quote.joined(separator: "\n")),
                    startLine: lineOffset + start,
                    endLine: lineOffset + index
                ))
                continue
            }

            // 块级公式 $$ ... $$
            if trimmed.hasPrefix("$$") {
                let start = index
                if trimmed.count > 4, trimmed.hasSuffix("$$") {
                    let inner = String(trimmed.dropFirst(2).dropLast(2)).trimmingCharacters(in: .whitespaces)
                    blocks.append(MarkdownParsedBlock(
                        block: .math(inner),
                        startLine: lineOffset + start,
                        endLine: lineOffset + index + 1
                    ))
                    index += 1
                    continue
                }
                var body: [String] = []
                let rest = String(trimmed.dropFirst(2)).trimmingCharacters(in: .whitespaces)
                if !rest.isEmpty { body.append(rest) }
                index += 1
                var closed = false
                while index < lines.count {
                    let candidateTrimmed = lines[index].trimmingCharacters(in: .whitespaces)
                    if candidateTrimmed.hasSuffix("$$") {
                        let before = String(candidateTrimmed.dropLast(2)).trimmingCharacters(in: .whitespaces)
                        if !before.isEmpty { body.append(before) }
                        index += 1
                        closed = true
                        break
                    }
                    body.append(lines[index])
                    index += 1
                }
                blocks.append(MarkdownParsedBlock(
                    block: .math(body.joined(separator: "\n")),
                    startLine: lineOffset + start,
                    endLine: lineOffset + index,
                    closedFence: closed
                ))
                continue
            }

            // 无序列表（保留缩进深度以支持嵌套列表与 GFM 任务复选框）
            if trimmed.hasPrefix("- ") || trimmed.hasPrefix("* ") || trimmed.hasPrefix("+ ") {
                let start = index
                var items: [String] = []
                while index < lines.count {
                    let rawLine = lines[index]
                    let leadingSpaces = rawLine.prefix(while: { $0 == " " || $0 == "\t" })
                    let candidate = rawLine.dropFirst(leadingSpaces.count)
                    guard candidate.hasPrefix("- ") || candidate.hasPrefix("* ") || candidate.hasPrefix("+ ") else { break }
                    items.append(String(leadingSpaces) + String(candidate.dropFirst(2)))
                    index += 1
                }
                blocks.append(MarkdownParsedBlock(
                    block: .bullet(items),
                    startLine: lineOffset + start,
                    endLine: lineOffset + index
                ))
                continue
            }

            // 有序列表
            if let match = trimmed.firstIndex(where: { $0 == "." || $0 == ")" }),
               trimmed[..<match].allSatisfy(\.isNumber),
               !trimmed[..<match].isEmpty,
               trimmed.index(after: match) < trimmed.endIndex,
               trimmed[trimmed.index(after: match)] == " " {
                let start = index
                var items: [String] = []
                while index < lines.count {
                    let candidate = lines[index].trimmingCharacters(in: .whitespaces)
                    guard let dot = candidate.firstIndex(where: { $0 == "." || $0 == ")" }),
                          candidate[..<dot].allSatisfy(\.isNumber),
                          !candidate[..<dot].isEmpty,
                          candidate.index(after: dot) < candidate.endIndex,
                          candidate[candidate.index(after: dot)] == " " else { break }
                    items.append(String(candidate[candidate.index(dot, offsetBy: 2)...]))
                    index += 1
                }
                blocks.append(MarkdownParsedBlock(
                    block: .numbered(items),
                    startLine: lineOffset + start,
                    endLine: lineOffset + index
                ))
                continue
            }

            // 普通段落：一直收集到空行或下一个块级开头
            let start = index
            var paragraph: [String] = []
            while index < lines.count {
                let candidate = lines[index]
                let candidateTrimmed = candidate.trimmingCharacters(in: .whitespaces)
                if candidateTrimmed.isEmpty { break }
                if isFence(candidate) != nil { break }
                if candidateTrimmed.hasPrefix("#") { break }
                if candidateTrimmed.hasPrefix(">") { break }
                if candidateTrimmed.hasPrefix("- ") || candidateTrimmed.hasPrefix("* ") || candidateTrimmed.hasPrefix("+ ") { break }
                if candidateTrimmed.contains("|"), index + 1 < lines.count, isTableSeparator(lines[index + 1]) { break }
                if isStreamingTableTail(at: index) { break }
                paragraph.append(candidate)
                index += 1
            }
            if !paragraph.isEmpty {
                blocks.append(MarkdownParsedBlock(
                    block: .paragraph(paragraph.joined(separator: "\n")),
                    startLine: lineOffset + start,
                    endLine: lineOffset + index
                ))
            } else {
                index += 1
            }
        }
        return blocks
    }
}

#Preview("Markdown blocks") {
    ScrollView {
        MarkdownContentView(text: """
        ## 这份委托 (contract_id=456)

        | 项 | 情况 |
        |---|---|
        | 名称 | 示例委托合同 |
        | 状态 | 在办、已建档 |
        | 收费 | 半风险：前期 5 万 + 回款 8% |

        两个值得留意的地方：

        - **第一**：违约金比例
        - 第二：履行期限

        1. 先核对台账
        2. 再发催告函

        ```swift
        let value = 42
        print(value)
        ```

        > 注意：以上仅为示例。
        """)
        .padding()
    }
    .background(FachuanColor.background)
}

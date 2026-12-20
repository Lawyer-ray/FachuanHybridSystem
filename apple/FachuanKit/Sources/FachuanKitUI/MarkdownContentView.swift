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
    public let onCitationTap: ((Int) -> Void)?

    public init(text: String, citations: [Citation] = [], streaming: Bool = false,
                onCitationTap: ((Int) -> Void)? = nil) {
        self.text = text
        self.citations = citations
        self.streaming = streaming
        self.onCitationTap = onCitationTap
    }

    private var knownCitations: Set<Int> {
        Set(citations.filter { $0.citeNo > 0 }.map(\.citeNo))
    }

    public var body: some View {
        let blocks = MarkdownParser.parse(text)
        VStack(alignment: .leading, spacing: FachuanSpacing.md) {
            ForEach(Array(blocks.enumerated()), id: \.offset) { _, block in
                blockView(block)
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

    @ViewBuilder
    private func blockView(_ block: MarkdownBlock) -> some View {
        switch block {
        case .heading(let level, let content):
            Text(inline(content))
                .font(headingFont(level))
                .foregroundStyle(FachuanColor.foreground)
                .textSelection(.enabled)
                .padding(.top, level <= 2 ? FachuanSpacing.xs : 0)

        case .paragraph(let content):
            Text(inline(content))
                .font(FachuanType.body)
                .foregroundStyle(FachuanColor.foreground)
                .lineSpacing(4)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)

        case .code(let language, let content):
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                if !language.isEmpty {
                    Text(language)
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
                ScrollView(.horizontal, showsIndicators: false) {
                    Text(content)
                        .font(.system(size: 12, design: .monospaced))
                        .foregroundStyle(FachuanColor.foreground)
                        .textSelection(.enabled)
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
                ForEach(Array(items.enumerated()), id: \.offset) { _, item in
                    HStack(alignment: .firstTextBaseline, spacing: FachuanSpacing.sm) {
                        Text("•")
                            .font(FachuanType.body)
                            .foregroundStyle(FachuanColor.mutedForeground)
                        Text(inline(item))
                            .font(FachuanType.body)
                            .foregroundStyle(FachuanColor.foreground)
                            .lineSpacing(4)
                            .textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }

        case .numbered(let items):
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                ForEach(Array(items.enumerated()), id: \.offset) { index, item in
                    HStack(alignment: .firstTextBaseline, spacing: FachuanSpacing.sm) {
                        Text("\(index + 1).")
                            .font(FachuanType.body.monospacedDigit())
                            .foregroundStyle(FachuanColor.mutedForeground)
                        Text(inline(item))
                            .font(FachuanType.body)
                            .foregroundStyle(FachuanColor.foreground)
                            .lineSpacing(4)
                            .textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }

        case .quote(let content):
            HStack(alignment: .top, spacing: FachuanSpacing.sm) {
                RoundedRectangle(cornerRadius: 1)
                    .fill(FachuanColor.border)
                    .frame(width: 2)
                Text(inline(content))
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineSpacing(4)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
            }

        case .divider:
            Rectangle()
                .fill(FachuanColor.border)
                .frame(height: 1)
        }
    }

    @ViewBuilder
    private func tableBlock(header: [String], rows: [[String]]) -> some View {
        let columnCount = max(header.count, rows.map(\.count).max() ?? 0)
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

    private func tableRow(_ cells: [String], columnCount: Int, isHeader: Bool) -> some View {
        HStack(alignment: .top, spacing: 0) {
            ForEach(0..<columnCount, id: \.self) { column in
                let value = column < cells.count ? cells[column] : ""
                Text(inline(value))
                    .font(isHeader ? FachuanType.small.weight(.semibold) : FachuanType.small)
                    .foregroundStyle(isHeader ? FachuanColor.foreground : FachuanColor.foreground.opacity(0.92))
                    .lineSpacing(2)
                    .textSelection(.enabled)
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

    private func headingFont(_ level: Int) -> Font {
        switch level {
        case 1: return FachuanType.title
        case 2: return FachuanType.lead
        default: return FachuanType.body.weight(.semibold)
        }
    }

    private func inline(_ source: String) -> AttributedString {
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        let parsed = (try? AttributedString(markdown: source, options: options)) ?? AttributedString(source)
        return MarkdownCitationLinker.linkCitations(in: parsed, known: knownCitations)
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
    case divider
}

enum MarkdownParser {
    static func parse(_ text: String) -> [MarkdownBlock] {
        let lines = text.replacingOccurrences(of: "\r\n", with: "\n").components(separatedBy: "\n")
        var blocks: [MarkdownBlock] = []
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

        while index < lines.count {
            let line = lines[index]
            let trimmed = line.trimmingCharacters(in: .whitespaces)

            if trimmed.isEmpty {
                index += 1
                continue
            }

            // 围栏代码块
            if let fence = isFence(line) {
                var code: [String] = []
                index += 1
                while index < lines.count {
                    let candidate = lines[index]
                    let candidateTrimmed = candidate.trimmingCharacters(in: .whitespaces)
                    if candidateTrimmed.hasPrefix(fence.marker) {
                        let rest = candidateTrimmed.dropFirst(3).trimmingCharacters(in: .whitespaces)
                        if rest.isEmpty { index += 1; break }
                    }
                    code.append(candidate)
                    index += 1
                }
                blocks.append(.code(language: fence.language, text: code.joined(separator: "\n")))
                continue
            }

            // 表格：当前行含 |，下一行是分隔行
            if trimmed.contains("|"), index + 1 < lines.count, isTableSeparator(lines[index + 1]) {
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
                blocks.append(.table(header: header, rows: rows))
                continue
            }

            // 标题
            if trimmed.hasPrefix("#") {
                let hashes = trimmed.prefix(while: { $0 == "#" }).count
                if hashes >= 1, hashes <= 6 {
                    let rest = trimmed.dropFirst(hashes)
                    if rest.first == " " || rest.isEmpty {
                        blocks.append(.heading(level: hashes, text: rest.trimmingCharacters(in: .whitespaces)))
                        index += 1
                        continue
                    }
                }
            }

            // 分割线
            if trimmed == "---" || trimmed == "***" || trimmed == "___" {
                blocks.append(.divider)
                index += 1
                continue
            }

            // 引用
            if trimmed.hasPrefix(">") {
                var quote: [String] = []
                while index < lines.count {
                    let candidate = lines[index].trimmingCharacters(in: .whitespaces)
                    guard candidate.hasPrefix(">") else { break }
                    quote.append(String(candidate.dropFirst()).trimmingCharacters(in: .whitespaces))
                    index += 1
                }
                blocks.append(.quote(quote.joined(separator: "\n")))
                continue
            }

            // 无序列表
            if trimmed.hasPrefix("- ") || trimmed.hasPrefix("* ") || trimmed.hasPrefix("+ ") {
                var items: [String] = []
                while index < lines.count {
                    let candidate = lines[index].trimmingCharacters(in: .whitespaces)
                    guard candidate.hasPrefix("- ") || candidate.hasPrefix("* ") || candidate.hasPrefix("+ ") else { break }
                    items.append(String(candidate.dropFirst(2)))
                    index += 1
                }
                blocks.append(.bullet(items))
                continue
            }

            // 有序列表
            if let match = trimmed.firstIndex(where: { $0 == "." || $0 == ")" }),
               trimmed[..<match].allSatisfy(\.isNumber),
               !trimmed[..<match].isEmpty,
               trimmed.index(after: match) < trimmed.endIndex,
               trimmed[trimmed.index(after: match)] == " " {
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
                blocks.append(.numbered(items))
                continue
            }

            // 普通段落：一直收集到空行或下一个块级开头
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
                paragraph.append(candidate)
                index += 1
            }
            if !paragraph.isEmpty {
                blocks.append(.paragraph(paragraph.joined(separator: "\n")))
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

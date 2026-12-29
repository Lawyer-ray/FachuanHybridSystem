import Foundation
import SwiftUI
import FachuanKit

/// 代码块渲染器：接收已高亮/已分片的 `[AttributedString]`，按片竖排（防单 Text 超纹理），
/// 按 `wraps` 决定换行或横向滚动；长代码默认折叠（仅显示前 12 行 + 「展开全部 N 行」）。
struct LongCodeBlockView: View {
    let pieces: [AttributedString]
    let lineCount: Int
    let wraps: Bool
    let streaming: Bool
    let collapsible: Bool
    @State private var expanded = false

    /// 折叠态最多预览的行数。
    static let collapsedPreviewLines = 12

    init(
        pieces: [AttributedString],
        lineCount: Int,
        wraps: Bool,
        streaming: Bool,
        collapsible: Bool
    ) {
        self.pieces = pieces
        self.lineCount = lineCount
        self.wraps = wraps
        self.streaming = streaming
        self.collapsible = collapsible
    }

    private var isCollapsed: Bool { collapsible && !expanded }

    private var visiblePieces: [AttributedString] {
        guard isCollapsed else { return pieces }
        return Self.preview(pieces, maxLines: Self.collapsedPreviewLines)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            codeBody
            if collapsible {
                Button(isCollapsed ? "展开全部 \(lineCount) 行" : "收起") {
                    expanded.toggle()
                }
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .buttonStyle(.plain)
                .accessibilityLabel(isCollapsed ? "展开全部 \(lineCount) 行代码" : "收起代码")
            }
        }
    }

    @ViewBuilder
    private var codeBody: some View {
        if wraps {
            stack(visiblePieces)
                .frame(maxWidth: .infinity, alignment: .leading)
        } else {
            ScrollView(.horizontal, showsIndicators: false) {
                stack(visiblePieces)
            }
        }
    }

    private func stack(_ items: [AttributedString]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(items.indices, id: \.self) { index in
                Text(items[index])
                    .modifier(LongCodeTextSelectionModifier(enabled: !streaming))
                    .fixedSize(horizontal: !wraps, vertical: wraps)
            }
        }
    }

    /// 将高亮串按 `MarkdownCodeLayout.pieces` 的字符边界切成多片（跳过片间被 `pieces` 吃掉的换行，
    /// 属性 run 原样保留）；无法一一对应时退化为整串一片，不破坏内容。
    static func pieces(of highlighted: AttributedString, code: String) -> [AttributedString] {
        let strings = MarkdownCodeLayout.pieces(code)
        guard strings.count > 1 else { return [highlighted] }
        guard highlighted.characters.count == code.count else { return [highlighted] }
        var result: [AttributedString] = []
        var attributedIndex = highlighted.startIndex
        var sourceIndex = code.startIndex
        for piece in strings {
            guard code[sourceIndex...].hasPrefix(piece) else { return [highlighted] }
            let end = highlighted.characters.index(attributedIndex, offsetBy: piece.count)
            result.append(AttributedString(highlighted[attributedIndex..<end]))
            attributedIndex = end
            sourceIndex = code.index(sourceIndex, offsetBy: piece.count)
            if sourceIndex < code.endIndex, code[sourceIndex] == "\n" {
                sourceIndex = code.index(after: sourceIndex)
                if attributedIndex < highlighted.endIndex {
                    attributedIndex = highlighted.characters.index(after: attributedIndex)
                }
            }
        }
        return result
    }

    /// 折叠态只保留第一片的前 `maxLines` 行，属性 run 原样保留。
    private static func preview(_ pieces: [AttributedString], maxLines: Int) -> [AttributedString] {
        guard maxLines > 0, let first = pieces.first else { return [] }
        var end = first.startIndex
        var newlines = 0
        while end < first.endIndex {
            let character = first.characters[end]
            if character == "\n" {
                newlines += 1
                if newlines >= maxLines { break }
            }
            end = first.characters.index(after: end)
        }
        return [AttributedString(first[..<end])]
    }
}

/// 只在非流式时开启文本选择。
private struct LongCodeTextSelectionModifier: ViewModifier {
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

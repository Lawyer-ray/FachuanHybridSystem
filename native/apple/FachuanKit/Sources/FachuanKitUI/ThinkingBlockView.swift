// 思考过程折叠块、局部悬停透明度隔离与 Markdown Equatable 容器：
// - `RowHoverBox` / `RowHoverOpacityModifier`：把 macOS 行悬停态收敛到叶子透明度，悬停不触发整行重绘，且滚动中零触发；
// - `EquatableMarkdownBody`：防止外层刷新重算已落定正文与 `NSTextView`；
// - `ThinkingTextChunker` / `ThinkingBlockView`：超长思考按稳定前缀块分片，流式每 33ms 仅重排末尾块。
import Foundation
import Observation
import SwiftUI
import FachuanKit

/// 行悬停态隔离盒：父视图在 `.onHover` 只写入 `isHovered` 而不读取，
/// 仅需要渐显的叶子（如助手底栏、用户时间戳）订阅它，避免滑过消息行时重算整行正文与思考块。
@MainActor
@Observable
final class RowHoverBox {
    var isHovered = false
}

struct RowHoverOpacityModifier: ViewModifier {
    let hoverBox: RowHoverBox
    let alwaysVisible: Bool
    let restingOpacity: Double

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    func body(content: Content) -> some View {
        #if os(macOS)
        let active = alwaysVisible || hoverBox.isHovered
        content
            .opacity(active ? 1.0 : restingOpacity)
            .animation(FachuanMotion.animation(.easeOut(duration: 0.14), reduceMotion: reduceMotion), value: active)
        #else
        content
        #endif
    }
}

/// 把 `MarkdownContentView` 隔在 `Equatable` 边界内：
/// 鼠标悬停在消息行、点击复制反馈、或外层其他消息流式更新时，已落定消息的正文和 `NSTextView` 不再重算。
struct EquatableMarkdownBody: View, Equatable {
    let text: String
    let citations: [Citation]
    let streaming: Bool
    let stableID: String
    let hasQuoteSelection: Bool
    let onCitationTap: (Int) -> Void
    let onQuoteSelection: ((String) -> Void)?
    /// 界面字号倍率纳入判等边界：否则外层 Equatable 短路会让 1.0→1.6 切换不重排正文。
    var textScale: CGFloat = FachuanTextScale.defaultValue

    nonisolated static func == (lhs: Self, rhs: Self) -> Bool {
        lhs.stableID == rhs.stableID
            && lhs.streaming == rhs.streaming
            && lhs.text == rhs.text
            && lhs.citations == rhs.citations
            && lhs.hasQuoteSelection == rhs.hasQuoteSelection
            && lhs.textScale == rhs.textScale
    }

    var body: some View {
        MarkdownContentView(
            text: text,
            citations: citations,
            streaming: streaming,
            stableID: stableID,
            onCitationTap: onCitationTap,
            onQuoteSelection: onQuoteSelection
        )
    }
}

/// 将长思考文本按固定行数/字符数切成稳定前缀块：
/// 流式追加时前面已闭合块内容不变，SwiftUI 复用旧 `Text` 布局，避免每 33ms 对整段数千字重跑 CoreText 排版。
enum ThinkingTextChunker {
    static func chunks(
        from text: String,
        maxLinesPerChunk: Int = 12,
        maxCharsPerChunk: Int = 900
    ) -> [String] {
        guard !text.isEmpty else { return [] }
        let lineLimit = max(1, maxLinesPerChunk)
        let charLimit = max(64, maxCharsPerChunk)
        let lines = text.split(separator: "\n", omittingEmptySubsequences: false)
        var result: [String] = []
        var buffer: [Substring] = []
        var bufferChars = 0

        func flush() {
            guard !buffer.isEmpty else { return }
            result.append(buffer.joined(separator: "\n"))
            buffer.removeAll(keepingCapacity: true)
            bufferChars = 0
        }

        for line in lines {
            let lineLen = line.count
            if !buffer.isEmpty && (buffer.count >= lineLimit || bufferChars + lineLen + 1 > charLimit) {
                flush()
            }
            buffer.append(line)
            bufferChars += lineLen + 1
        }
        flush()
        return result
    }
}

private struct ThinkingChunkRow: View, Equatable {
    let text: String
    let selectable: Bool
    /// 界面字号倍率纳入判等边界：字号切换必须重渲染已展开的思考分片。
    var textScale: CGFloat = FachuanTextScale.defaultValue

    nonisolated static func == (lhs: Self, rhs: Self) -> Bool {
        lhs.text == rhs.text && lhs.selectable == rhs.selectable && lhs.textScale == rhs.textScale
    }

    var body: some View {
        if selectable {
            Text(text)
                .fachuanFont(.small)
                .foregroundStyle(FachuanColor.mutedForeground)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .fixedSize(horizontal: false, vertical: true)
        } else {
            Text(text)
                .fachuanFont(.small)
                .foregroundStyle(FachuanColor.mutedForeground)
                .frame(maxWidth: .infinity, alignment: .leading)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

/// 思考过程折叠视图：独立持有展开与悬停态，避免影响同行的正文渲染；
/// 实现 `Equatable`，思考结束后正文流式期间完全跳过重算；
/// 流式期间按稳定块增量渲染并延后启用文本选择，结束后自动折叠，手动展开时恢复可复制。
struct ThinkingBlockView: View, Equatable {
    let thinking: String
    let thinkingDone: Bool
    let isScrolling: (() -> Bool)?
    /// 由 `MessageRow` 从环境 `\.fachuanTextScale` 传入并纳入 Equatable 边界。
    var textScale: CGFloat = FachuanTextScale.defaultValue

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var expanded: Bool
    #if os(macOS)
    @State private var isHovered = false
    #endif

    init(
        thinking: String,
        thinkingDone: Bool,
        isScrolling: (() -> Bool)? = nil,
        textScale: CGFloat = FachuanTextScale.defaultValue
    ) {
        self.thinking = thinking
        self.thinkingDone = thinkingDone
        self.isScrolling = isScrolling
        self.textScale = textScale
        _expanded = State(initialValue: !thinkingDone)
    }

    nonisolated static func == (lhs: Self, rhs: Self) -> Bool {
        lhs.thinking == rhs.thinking && lhs.thinkingDone == rhs.thinkingDone && lhs.textScale == rhs.textScale
    }

    var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            Button {
                FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.16)) {
                    expanded.toggle()
                }
            } label: {
                HStack(spacing: 5) {
                    if !thinkingDone {
                        StreamingDots()
                    } else {
                        Image(systemName: "sparkles")
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .accessibilityHidden(true)
                    }
                    Text(thinkingDone ? "思考过程" : "正在思考…")
                        .fachuanFont(.meta, weight: .medium)
                        .foregroundStyle(FachuanColor.mutedForeground)
                    Image(systemName: expanded ? "chevron.down" : "chevron.right")
                        .font(.system(size: 9, weight: .semibold))
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 4)
                .background(pillBackground, in: Capsule())
                .overlay(Capsule().strokeBorder(FachuanColor.border.opacity(0.6), lineWidth: 0.5))
                .contentShape(Capsule())
            }
            .buttonStyle(.plain)
            #if os(macOS)
            .onHover { hovered in
                if hovered && (isScrolling?() == true) { return }
                if isHovered != hovered { isHovered = hovered }
            }
            .animation(FachuanMotion.animation(.easeOut(duration: 0.12), reduceMotion: reduceMotion), value: isHovered)
            #endif
            .fachuanChromeScale()
            .accessibilityLabel(thinkingDone ? "思考过程" : "正在思考")
            .accessibilityValue(expanded ? "已展开" : "已收起")
            .accessibilityHint(expanded ? "收起思考过程" : "展开查看思考过程")

            if expanded {
                let chunks = ThinkingTextChunker.chunks(from: thinking)
                HStack(alignment: .top, spacing: FachuanSpacing.sm) {
                    RoundedRectangle(cornerRadius: 1, style: .continuous)
                        .fill(FachuanColor.border)
                        .frame(width: 2)
                        .padding(.vertical, 2)
                    VStack(alignment: .leading, spacing: 0) {
                        ForEach(Array(chunks.enumerated()), id: \.offset) { _, chunk in
                            ThinkingChunkRow(text: chunk, selectable: thinkingDone, textScale: textScale)
                                .equatable()
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .padding(.leading, FachuanSpacing.xs)
                .padding(.top, 2)
                .fachuanContentScale()
            }
        }
        .onChange(of: thinkingDone) { _, done in
            FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.16)) {
                expanded = !done
            }
        }
    }

    private var pillBackground: Color {
        #if os(macOS)
        isHovered ? FachuanColor.sidebarHover : FachuanColor.muted
        #else
        FachuanColor.muted
        #endif
    }
}

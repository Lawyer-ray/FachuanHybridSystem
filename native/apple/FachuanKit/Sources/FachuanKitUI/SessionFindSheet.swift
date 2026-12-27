// 会话内查找（⌘F）：只查当前已加载消息并明确标注范围，不冒充服务端全文搜索。
import Foundation
import SwiftUI
import FachuanKit

/// 查找命中索引的纯步进逻辑：边界钳制，空列表恒为 0（按钮与 ⌘G / ⇧⌘G 共用）。
public enum SessionFindNavigation {
    public static func stepped(index: Int, delta: Int, count: Int) -> Int {
        guard count > 0 else { return 0 }
        return min(max(index + delta, 0), count - 1)
    }
}

/// 查找弹窗的版式策略（纯值，macOS 与 iOS 共用；单测直接钉住几何与文案）。
public enum SessionFindLayout {
    /// macOS 弹窗固定宽度区间：紧凑搜索面板而非大空白盒。
    public static let macWidth: CGFloat = 520
    public static let macMinWidth: CGFloat = 480
    public static let macMaxWidth: CGFloat = 560
    /// 结果区单行高度（两行 snippet + 上下内边距）。
    public static let rowHeight: CGFloat = 34
    /// 空态提示区高度：只占一小块，不退化成 220+ 空壳。
    public static let emptyStateHeight: CGFloat = 64
    /// 结果列表最高高度，超过后内部滚动。
    public static let resultsMaxHeight: CGFloat = 360

    /// 结果列表视口高度：随结果行数增长，最多夹到 `resultsMaxHeight`。
    public static func resultsHeight(hitCount: Int) -> CGFloat {
        guard hitCount > 0 else { return 0 }
        return min(CGFloat(hitCount) * rowHeight, resultsMaxHeight)
    }

    /// 搜索范围说明文案（弱化显示在输入框下方第二行）。
    public static func scopeText(loadedCount: Int) -> String {
        "已加载 \(max(0, loadedCount)) 条 · 仅当前会话"
    }

    /// 命中数文案。
    public static func hitCountText(_ count: Int) -> String {
        "找到 \(max(0, count)) 处"
    }

    /// 空态提示：未输入关键词 / 输入了但无匹配。
    public static func emptyHint(hasKeyword: Bool) -> String {
        hasKeyword ? "当前已加载内容中没有找到匹配" : "输入关键词开始查找"
    }
}

public struct SessionFindSheet: View {
    public let messages: [CopilotMessage]
    @Binding public var query: String
    @Binding public var index: Int
    public let onJumpToMessage: ((String) -> Void)?
    @Environment(\.dismiss) private var dismiss
    @FocusState private var queryFocused: Bool

    public init(
        messages: [CopilotMessage],
        query: Binding<String>,
        index: Binding<Int>,
        onJumpToMessage: ((String) -> Void)? = nil
    ) {
        self.messages = messages
        self._query = query
        self._index = index
        self.onJumpToMessage = onJumpToMessage
    }

    private var trimmedQuery: String {
        query.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var hits: [(id: String, snippet: String)] {
        let keyword = trimmedQuery
        guard !keyword.isEmpty else { return [] }
        var out: [(id: String, snippet: String)] = []
        for message in messages {
            let body = message.content
            guard let range = body.range(of: keyword, options: [.caseInsensitive]) else { continue }
            let start = body.index(range.lowerBound, offsetBy: -24, limitedBy: body.startIndex) ?? body.startIndex
            let end = body.index(range.upperBound, offsetBy: 36, limitedBy: body.endIndex) ?? body.endIndex
            out.append((message.id, String(body[start..<end]).replacingOccurrences(of: "\n", with: " ")))
        }
        return out
    }

    public var body: some View {
        let list = hits
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            searchField
            scopeRow
            if list.isEmpty {
                emptyHintRow
            } else {
                resultsHeader(list)
                resultsList(list)
            }
            footerRow
        }
        .padding(FachuanSpacing.lg)
        #if os(macOS)
        .frame(minWidth: SessionFindLayout.macMinWidth,
               idealWidth: SessionFindLayout.macWidth,
               maxWidth: SessionFindLayout.macMaxWidth)
        .fixedSize(horizontal: false, vertical: true)
        #else
        .presentationDetents([.medium])
        #endif
        .onChange(of: query) { _, _ in index = 0 }
        .onAppear {
            // sheet 首帧可能尚未挂好第一响应者，延后一个 runloop 再置焦点。
            Task { @MainActor in queryFocused = true }
        }
        #if os(macOS)
        .onExitCommand { dismiss() }
        #endif
    }

    // MARK: - Search Rows

    private var searchField: some View {
        HStack(spacing: FachuanSpacing.sm) {
            Image(systemName: "magnifyingglass")
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityHidden(true)
            TextField("在当前会话已加载消息中查找", text: $query)
                .textFieldStyle(.plain)
                .font(FachuanType.body)
                .focused($queryFocused)
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .frame(height: 32)
        .background(
            FachuanColor.muted.opacity(0.55),
            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                .strokeBorder(FachuanColor.border.opacity(0.6), lineWidth: 0.5)
        )
        .accessibilityElement(children: .contain)
    }

    /// 搜索范围说明单独一行、弱化排版，不再和输入框挤一行把输入框压窄。
    private var scopeRow: some View {
        Text(SessionFindLayout.scopeText(loadedCount: messages.count))
            .font(FachuanType.micro)
            .foregroundStyle(FachuanColor.mutedForeground)
            .lineLimit(1)
            .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var emptyHintRow: some View {
        Text(SessionFindLayout.emptyHint(hasKeyword: !trimmedQuery.isEmpty))
            .font(FachuanType.small)
            .foregroundStyle(FachuanColor.mutedForeground)
            .frame(maxWidth: .infinity, minHeight: SessionFindLayout.emptyStateHeight, alignment: .center)
            .multilineTextAlignment(.center)
    }

    private func resultsHeader(_ list: [(id: String, snippet: String)]) -> some View {
        HStack(spacing: FachuanSpacing.sm) {
            Text(SessionFindLayout.hitCountText(list.count))
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
            Spacer(minLength: 0)
            Button("上一个") {
                index = SessionFindNavigation.stepped(index: index, delta: -1, count: list.count)
                if list.indices.contains(index) { onJumpToMessage?(list[index].id) }
            }
            .keyboardShortcut("g", modifiers: [.command, .shift])
            .disabled(index <= 0)
            Button("下一个") {
                index = SessionFindNavigation.stepped(index: index, delta: 1, count: list.count)
                if list.indices.contains(index) { onJumpToMessage?(list[index].id) }
            }
            .keyboardShortcut("g", modifiers: .command)
            .disabled(index >= list.count - 1)
        }
        .controlSize(.small)
    }

    private func resultsList(_ list: [(id: String, snippet: String)]) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                ForEach(Array(list.enumerated()), id: \.offset) { offset, hit in
                    Button {
                        index = offset
                        onJumpToMessage?(hit.id)
                        dismiss()
                    } label: {
                        Text((offset == index ? "▸ " : "  ") + hit.snippet)
                            .font(FachuanType.meta)
                            .foregroundStyle(offset == index ? FachuanColor.foreground : FachuanColor.mutedForeground)
                            .lineLimit(2)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(.horizontal, FachuanSpacing.sm)
                            .padding(.vertical, 4)
                            .background(offset == index ? FachuanColor.muted : Color.clear,
                                        in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }
        }
        .frame(maxHeight: SessionFindLayout.resultsHeight(hitCount: list.count))
    }

    private var footerRow: some View {
        HStack(spacing: 0) {
            Spacer(minLength: 0)
            Button("关闭") { dismiss() }
                .keyboardShortcut(.cancelAction)
        }
        .padding(.top, FachuanSpacing.xs)
    }
}

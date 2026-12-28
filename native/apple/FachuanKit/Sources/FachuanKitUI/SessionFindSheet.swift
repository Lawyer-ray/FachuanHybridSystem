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

/// 单条查找命中（消息 id + 上下文 snippet + 是否用户消息）。
struct SessionFindHit: Equatable {
    let id: String
    let snippet: String
    let isUser: Bool
}

/// 查找命中的高亮分段（保留原文大小写）。
public struct SessionFindHighlightSegment: Equatable, Sendable {
    public let text: String
    public let isMatch: Bool

    public init(text: String, isMatch: Bool) {
        self.text = text
        self.isMatch = isMatch
    }
}

/// 查找弹窗的版式策略（纯值，macOS 与 iOS 共用；单测直接钉住几何与文案）。
public enum SessionFindLayout {
    /// macOS 弹窗固定宽度区间：紧凑搜索面板而非大空白盒。
    public static let macWidth: CGFloat = 540
    public static let macMinWidth: CGFloat = 480
    public static let macMaxWidth: CGFloat = 560
    /// 顶部搜索框高度。
    public static let searchBarHeight: CGFloat = 38
    /// 信息条行高（范围 + 命中序号 + 上下按钮）。
    public static let infoRowHeight: CGFloat = 24
    /// 结果区单行高度（序号 + 角色 + 最多两行 snippet + 上下内边距）。
    public static let rowHeight: CGFloat = 44
    /// 结果行间（含分隔线呼吸）间距。
    public static let rowSpacing: CGFloat = 3
    /// 空态提示区高度：只占一小块，不退化成 220+ 空壳。
    public static let emptyStateHeight: CGFloat = 56
    /// 结果列表最高高度，超过后内部滚动。
    public static let resultsMaxHeight: CGFloat = 360
    /// 底部快捷键提示 + 关闭按钮行高。
    public static let footerHeight: CGFloat = 28
    /// 面板内边距与分段间距。
    public static let panelPadding: CGFloat = 12
    public static let sectionSpacing: CGFloat = 6
    /// 上/下一个圆形图标按钮直径。
    public static let navButtonSize: CGFloat = 26
    /// 命中高亮的上下文窗口（命中词前后字符数）。
    public static let contextLeading: Int = 24
    public static let contextTrailing: Int = 36

    /// 结果列表视口高度：随结果行数增长（含行距），最多夹到 `resultsMaxHeight`。
    public static func resultsHeight(hitCount: Int) -> CGFloat {
        guard hitCount > 0 else { return 0 }
        let raw = CGFloat(hitCount) * rowHeight + CGFloat(hitCount - 1) * rowSpacing
        return min(raw, resultsMaxHeight)
    }

    /// 整张 sheet 的精确高度（消除系统撑大后的空白）：搜索栏 + 信息条 + 内容 + footer + padding。
    /// - 未输入：搜索栏 + 信息条 + 紧凑空态 + footer + padding；
    /// - 有结果：搜索栏 + 信息条 + min(rows*44, 360) + footer + padding；
    /// - 有词无结果：同未输入（空态文案不同）。
    public static func sheetHeight(hitCount: Int, textScale: CGFloat = 1) -> CGFloat {
        let pad = FachuanGeometryScale.scaled(panelPadding, textScale: textScale)
        let search = FachuanGeometryScale.scaled(searchBarHeight, textScale: textScale)
        let info = FachuanGeometryScale.scaled(infoRowHeight, textScale: textScale)
        let footer = FachuanGeometryScale.scaled(footerHeight, textScale: textScale)
        let spacing = FachuanGeometryScale.scaled(sectionSpacing, textScale: textScale)
        let bodyHeight = hitCount > 0
            ? resultsHeight(hitCount: hitCount)
            : FachuanGeometryScale.scaled(emptyStateHeight, textScale: textScale)
        return pad * 2 + search + spacing + info + spacing + bodyHeight + spacing + footer
    }

    /// 搜索范围说明文案（信息条左侧）。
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

    /// 未输入时的副提示（说明搜索范围与快捷键）。
    public static func emptyHintDetail(loadedCount: Int) -> String {
        "在当前已加载的 \(max(0, loadedCount)) 条消息中查找"
    }

    /// 命中序号文案（1 起）：「3 / 8」；无结果时 nil。
    public static func indexBadgeText(index: Int, count: Int) -> String? {
        guard count > 0 else { return nil }
        let clamped = min(max(index, 0), count - 1)
        return "\(clamped + 1) / \(count)"
    }

    /// 无匹配时的信息条右侧文案。
    public static func noMatchText() -> String { "无匹配" }

    /// 在整段正文中截取命中词前后上下文（保留原文大小写，换行折成空格）。
    public static func snippet(
        in body: String,
        keyword: String,
        leading: Int = contextLeading,
        trailing: Int = contextTrailing
    ) -> String? {
        let trimmed = keyword.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, let range = body.range(of: trimmed, options: [.caseInsensitive]) else {
            return nil
        }
        let start = body.index(range.lowerBound, offsetBy: -leading, limitedBy: body.startIndex) ?? body.startIndex
        let end = body.index(range.upperBound, offsetBy: trailing, limitedBy: body.endIndex) ?? body.endIndex
        return String(body[start..<end]).replacingOccurrences(of: "\n", with: " ")
    }

    /// 把 snippet 拆成普通/命中交替的高亮分段（大小写不敏感匹配，保留原文大小写）。
    public static func highlightedSegments(snippet: String, keyword: String) -> [SessionFindHighlightSegment] {
        let trimmed = keyword.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, !snippet.isEmpty else {
            return snippet.isEmpty ? [] : [SessionFindHighlightSegment(text: snippet, isMatch: false)]
        }
        var segments: [SessionFindHighlightSegment] = []
        var cursor = snippet.startIndex
        while cursor < snippet.endIndex,
              let range = snippet.range(of: trimmed, options: [.caseInsensitive], range: cursor..<snippet.endIndex) {
            if cursor < range.lowerBound {
                segments.append(SessionFindHighlightSegment(
                    text: String(snippet[cursor..<range.lowerBound]), isMatch: false
                ))
            }
            segments.append(SessionFindHighlightSegment(
                text: String(snippet[range.lowerBound..<range.upperBound]), isMatch: true
            ))
            cursor = range.upperBound
        }
        if cursor < snippet.endIndex {
            segments.append(SessionFindHighlightSegment(text: String(snippet[cursor...]), isMatch: false))
        }
        return segments
    }
}

public struct SessionFindSheet: View {
    public let messages: [CopilotMessage]
    @Binding public var query: String
    @Binding public var index: Int
    public let onJumpToMessage: ((String) -> Void)?
    @Environment(\.dismiss) private var dismiss
    @Environment(\.fachuanTextScale) private var textScale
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

    private var hits: [SessionFindHit] {
        let keyword = trimmedQuery
        guard !keyword.isEmpty else { return [] }
        var out: [SessionFindHit] = []
        for message in messages {
            guard let snippet = SessionFindLayout.snippet(in: message.content, keyword: keyword) else { continue }
            out.append(SessionFindHit(id: message.id, snippet: snippet, isUser: message.role == .user))
        }
        return out
    }

    public var body: some View {
        let list = hits
        let hasKeyword = !trimmedQuery.isEmpty
        VStack(alignment: .leading, spacing: FachuanGeometryScale.scaled(SessionFindLayout.sectionSpacing, textScale: textScale)) {
            searchBar
            infoRow(list: list, hasKeyword: hasKeyword)
            if list.isEmpty {
                emptyState(hasKeyword: hasKeyword)
            } else {
                resultsList(list)
            }
            footerRow
        }
        .padding(FachuanGeometryScale.scaled(SessionFindLayout.panelPadding, textScale: textScale))
        #if os(macOS)
        .frame(
            minWidth: SessionFindLayout.macMinWidth,
            idealWidth: SessionFindLayout.macWidth,
            maxWidth: SessionFindLayout.macMaxWidth
        )
        .frame(height: SessionFindLayout.sheetHeight(hitCount: list.count, textScale: textScale), alignment: .top)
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

    // MARK: - 搜索栏

    private var searchBar: some View {
        HStack(spacing: 8) {
            Image(systemName: "magnifyingglass")
                .fachuanFont(.body)
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityHidden(true)
            TextField("在当前会话中查找…", text: $query)
                .textFieldStyle(.plain)
                .fachuanFont(.body)
                .focused($queryFocused)
            if !query.isEmpty {
                Button {
                    query = ""
                    index = 0
                    queryFocused = true
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .fachuanFont(.small)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .contentShape(Rectangle())
                        .accessibilityHidden(true)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("清空搜索")
                .help("清空搜索")
            }
            Text("⌘F")
                .fachuanFont(.micro, weight: .medium)
                .foregroundStyle(FachuanColor.mutedForeground)
                .padding(.horizontal, 5)
                .padding(.vertical, 2)
                .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.tag, style: .continuous))
                .accessibilityHidden(true)
        }
        .padding(.horizontal, 10)
        .frame(height: FachuanGeometryScale.scaled(SessionFindLayout.searchBarHeight, textScale: textScale))
        .background(
            FachuanColor.card,
            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl + 2, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.ctl + 2, style: .continuous)
                .strokeBorder(
                    queryFocused ? FachuanColor.borderStrong.opacity(0.75) : FachuanColor.border.opacity(0.7),
                    lineWidth: queryFocused ? 1 : 0.75
                )
        )
        .accessibilityElement(children: .contain)
    }

    // MARK: - 范围 + 命中信息条（单行）

    private func infoRow(list: [SessionFindHit], hasKeyword: Bool) -> some View {
        HStack(spacing: 8) {
            Image(systemName: "doc.text")
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityHidden(true)
            Text(SessionFindLayout.scopeText(loadedCount: messages.count))
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(1)
            Spacer(minLength: 8)
            if list.isEmpty {
                if hasKeyword {
                    Text(SessionFindLayout.noMatchText())
                        .fachuanFont(.micro, weight: .medium)
                        .foregroundStyle(FachuanColor.statusYellowFg)
                        .lineLimit(1)
                }
            } else {
                Text(SessionFindLayout.hitCountText(list.count))
                    .fachuanFont(.micro, weight: .medium)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .monospacedDigit()
                    .lineLimit(1)
                if let badge = SessionFindLayout.indexBadgeText(index: index, count: list.count) {
                    Text(badge)
                        .fachuanFont(.small, weight: .semibold)
                        .foregroundStyle(FachuanColor.foreground)
                        .monospacedDigit()
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                }
                navButton(systemName: "chevron.up", label: "上一个", disabled: index <= 0) {
                    index = SessionFindNavigation.stepped(index: index, delta: -1, count: list.count)
                    if list.indices.contains(index) { onJumpToMessage?(list[index].id) }
                }
                .keyboardShortcut("g", modifiers: [.command, .shift])
                navButton(systemName: "chevron.down", label: "下一个", disabled: index >= list.count - 1) {
                    index = SessionFindNavigation.stepped(index: index, delta: 1, count: list.count)
                    if list.indices.contains(index) { onJumpToMessage?(list[index].id) }
                }
                .keyboardShortcut("g", modifiers: .command)
            }
        }
        .frame(height: FachuanGeometryScale.scaled(SessionFindLayout.infoRowHeight, textScale: textScale))
    }

    private func navButton(
        systemName: String,
        label: String,
        disabled: Bool,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            Image(systemName: systemName)
                .fachuanFont(.small, weight: .semibold)
                .foregroundStyle(disabled ? FachuanColor.mutedForeground : FachuanColor.foreground)
                .frame(
                    width: SessionFindLayout.navButtonSize,
                    height: SessionFindLayout.navButtonSize
                )
                .background(FachuanColor.muted.opacity(disabled ? 0.3 : 0.75), in: Circle())
                .contentShape(Circle())
                .accessibilityHidden(true)
        }
        .buttonStyle(.plain)
        .disabled(disabled)
        .opacity(disabled ? 0.5 : 1)
        .accessibilityLabel(label)
        .help("\(label)（\(systemName == "chevron.up" ? "⇧⌘G" : "⌘G")）")
    }

    // MARK: - 紧凑空态

    private func emptyState(hasKeyword: Bool) -> some View {
        VStack(spacing: 6) {
            Image(systemName: hasKeyword ? "magnifyingglass" : "command")
                .fachuanFont(.body)
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityHidden(true)
            Text(SessionFindLayout.emptyHint(hasKeyword: hasKeyword))
                .fachuanFont(.small, weight: .medium)
                .foregroundStyle(FachuanColor.foreground)
            Text(hasKeyword
                 ? SessionFindLayout.emptyHintDetail(loadedCount: messages.count)
                 : SessionFindLayout.emptyHintDetail(loadedCount: messages.count) + "：试试合同、证据、期限等关键词")
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .multilineTextAlignment(.center)
                .lineLimit(2)
        }
        .frame(
            maxWidth: .infinity,
            minHeight: FachuanGeometryScale.scaled(SessionFindLayout.emptyStateHeight, textScale: textScale),
            alignment: .center
        )
    }

    // MARK: - 结果列表

    private func resultsList(_ list: [SessionFindHit]) -> some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: SessionFindLayout.rowSpacing) {
                ForEach(Array(list.enumerated()), id: \.offset) { offset, hit in
                    resultRow(offset: offset, hit: hit)
                    if offset < list.count - 1 {
                        Rectangle()
                            .fill(FachuanColor.border.opacity(0.35))
                            .frame(height: 0.5)
                            .padding(.leading, 38)
                    }
                }
            }
        }
        .frame(height: SessionFindLayout.resultsHeight(hitCount: list.count))
    }

    private func resultRow(offset: Int, hit: SessionFindHit) -> some View {
        SessionFindResultRow(
            ordinal: offset + 1,
            hit: hit,
            keyword: trimmedQuery,
            isActive: offset == index,
            textScale: textScale
        ) {
            index = offset
            onJumpToMessage?(hit.id)
            dismiss()
        }
    }

    // MARK: - 底部快捷键提示 + 关闭

    private var footerRow: some View {
        HStack(spacing: 8) {
            Text("⌘G / ⇧⌘G 上下一个 · ↵ 跳转 · Esc 关闭")
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(1)
            Spacer(minLength: 8)
            Button("关闭") { dismiss() }
                .controlSize(.small)
                .keyboardShortcut(.cancelAction)
        }
        .frame(height: FachuanGeometryScale.scaled(SessionFindLayout.footerHeight, textScale: textScale))
    }
}

/// 单条查找结果：序号 badge + 角色图标 + 关键词高亮的两行 snippet；选中行柔和填充 + 左侧强调条。
private struct SessionFindResultRow: View {
    let ordinal: Int
    let hit: SessionFindHit
    let keyword: String
    let isActive: Bool
    let textScale: CGFloat
    let onTap: () -> Void

    @State private var isHovered = false

    private var highlighted: AttributedString {
        var out = AttributedString()
        for segment in SessionFindLayout.highlightedSegments(snippet: hit.snippet, keyword: keyword) {
            var piece = AttributedString(segment.text)
            if segment.isMatch {
                piece.font = .system(size: FachuanType.scaledSize(.small, textScale: textScale), weight: .semibold)
                piece.foregroundColor = FachuanColor.foreground
                piece.backgroundColor = FachuanColor.statusYellowBg
            } else {
                piece.foregroundColor = isActive ? FachuanColor.foreground : FachuanColor.mutedForeground
            }
            out.append(piece)
        }
        return out
    }

    var body: some View {
        Button(action: onTap) {
            HStack(alignment: .top, spacing: 8) {
                Text("\(ordinal)")
                    .fachuanFont(.micro, weight: .medium)
                    .foregroundStyle(isActive ? FachuanColor.accentPillFg : FachuanColor.mutedForeground)
                    .monospacedDigit()
                    .frame(width: 22, height: 20)
                    .background(
                        isActive ? FachuanColor.accentPillBg : FachuanColor.muted.opacity(0.65),
                        in: RoundedRectangle(cornerRadius: FachuanRadius.tag + 2, style: .continuous)
                    )
                Image(systemName: hit.isUser ? "person" : "sparkles")
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(width: 14, height: 20)
                    .accessibilityHidden(true)
                Text(highlighted)
                    .fachuanFont(.small)
                    .lineLimit(2)
                    .multilineTextAlignment(.leading)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 5)
            .frame(maxWidth: .infinity, minHeight: SessionFindLayout.rowHeight, alignment: .topLeading)
            .background(
                isActive
                    ? FachuanColor.secondary
                    : (isHovered ? FachuanColor.secondary.opacity(0.55) : Color.clear),
                in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
            )
            .overlay(alignment: .leading) {
                if isActive {
                    Capsule()
                        .fill(FachuanColor.accentPillFg)
                        .frame(width: 3)
                        .padding(.vertical, 7)
                }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { isHovered = $0 }
        .accessibilityLabel("第 \(ordinal) 条，\(hit.isUser ? "用户消息" : "助手回复")，\(hit.snippet)")
        .accessibilityAddTraits(isActive ? [.isSelected] : [])
    }
}

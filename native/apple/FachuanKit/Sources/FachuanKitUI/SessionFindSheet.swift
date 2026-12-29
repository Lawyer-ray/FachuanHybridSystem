// 会话内查找（⌘F）：只查当前已加载消息并明确标注范围，不冒充服务端全文搜索。
// macOS 通过窗口级浮层呈现（支持点击灰色遮罩/Esc 关闭与 ↑↓/↵ 键盘导航），iOS 保持半屏 sheet。
import Foundation
import SwiftUI
import FachuanKit

/// 查找命中索引的纯步进逻辑：边界钳制，空列表恒为 0（按钮、↑↓ 与 ⌘G / ⇧⌘G 共用）。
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

/// 查找浮层的版式策略（纯值，macOS 与 iOS 共用；单测直接钉住几何与文案）。
public enum SessionFindLayout {
    /// macOS 浮层固定宽度区间：与命令面板同规格的紧凑搜索卡片。
    public static let macWidth: CGFloat = 540
    public static let macMinWidth: CGFloat = 480
    public static let macMaxWidth: CGFloat = 560
    /// 顶部无框通栏搜索区高度。
    public static let searchBarHeight: CGFloat = 44
    /// 信息条行高（范围 + 命中序号 + 26pt 上下导航圆钮，上下各留 3pt 呼吸）。
    public static let infoRowHeight: CGFloat = 32
    /// 结果区单行高度（单行精准垂直居中，两行自然贴合）。
    public static let rowHeight: CGFloat = 42
    /// 结果行间距。
    public static let rowSpacing: CGFloat = 3
    /// 紧凑空态高度：避免大块空白壳。
    public static let emptyStateHeight: CGFloat = 64
    /// 结果列表最高高度，超过后内部滚动。
    public static let resultsMaxHeight: CGFloat = 340
    /// 底部快捷键提示 + 关闭按钮行高。
    public static let footerHeight: CGFloat = 32
    /// 内容区上下呼吸留白（乘 2 计入总高）。
    public static let panelPadding: CGFloat = 4
    /// 分区发丝分隔线高度（3 道分隔线计入总高）。
    public static let sectionSpacing: CGFloat = 1
    /// 上/下一个圆形图标按钮直径。
    public static let navButtonSize: CGFloat = 26
    /// 命中高亮的上下文窗口（命中词前后字符数）。
    public static let contextLeading: Int = 24
    public static let contextTrailing: Int = 36
    /// 未输入时的常用检索词建议（仅作为输入快捷填词，不伪造业务数据）。
    public static let suggestedKeywords: [String] = ["合同", "证据", "期限"]

    /// 结果列表视口高度：随结果行数增长（含行距），最多夹到 `resultsMaxHeight`。
    public static func resultsHeight(hitCount: Int) -> CGFloat {
        guard hitCount > 0 else { return 0 }
        let raw = CGFloat(hitCount) * rowHeight + CGFloat(hitCount - 1) * rowSpacing
        return min(raw, resultsMaxHeight)
    }

    /// 整张浮层的精确高度：搜索头 + 信息条 + 内容（含上下呼吸）+ 底栏 + 3 道分隔线。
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

    /// 未输入时的副提示（说明搜索范围）。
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
    /// 可选显式关闭回调（用于 macOS 窗口浮层遮罩模式；nil 时走系统 `dismiss`）。
    public let onDismiss: (() -> Void)?

    @Environment(\.dismiss) private var dismiss
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.fachuanTextScale) private var textScale
    @FocusState private var queryFocused: Bool
    @State private var isCloseHovered = false

    public init(
        messages: [CopilotMessage],
        query: Binding<String>,
        index: Binding<Int>,
        onJumpToMessage: ((String) -> Void)? = nil,
        onDismiss: (() -> Void)? = nil
    ) {
        self.messages = messages
        self._query = query
        self._index = index
        self.onJumpToMessage = onJumpToMessage
        self.onDismiss = onDismiss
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

    private func closeFind() {
        if let onDismiss {
            onDismiss()
        } else {
            dismiss()
        }
    }

    private func stepSelection(delta: Int, in list: [SessionFindHit]) {
        guard !list.isEmpty else { return }
        index = SessionFindNavigation.stepped(index: index, delta: delta, count: list.count)
        if list.indices.contains(index) {
            onJumpToMessage?(list[index].id)
        }
    }

    private func jumpToActiveAndClose(_ list: [SessionFindHit]) {
        guard !list.isEmpty else { return }
        let clamped = SessionFindNavigation.stepped(index: index, delta: 0, count: list.count)
        index = clamped
        onJumpToMessage?(list[clamped].id)
        closeFind()
    }

    public var body: some View {
        let list = hits
        let hasKeyword = !trimmedQuery.isEmpty
        let dividerHeight = FachuanGeometryScale.scaled(SessionFindLayout.sectionSpacing, textScale: textScale)
        let contentPad = FachuanGeometryScale.scaled(SessionFindLayout.panelPadding, textScale: textScale)

        VStack(alignment: .leading, spacing: 0) {
            searchBar(list: list)
            hairlineDivider(height: dividerHeight)
            infoRow(list: list, hasKeyword: hasKeyword)
            hairlineDivider(height: dividerHeight)
            Group {
                if list.isEmpty {
                    emptyState(hasKeyword: hasKeyword)
                } else {
                    resultsList(list)
                }
            }
            .padding(.vertical, contentPad)
            hairlineDivider(height: dividerHeight)
            footerRow
        }
        .background(FachuanColor.card)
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
        .onAppear { Task { @MainActor in queryFocused = true } }
        #if os(macOS)
        .onExitCommand { closeFind() }
        .onReceive(NotificationCenter.default.publisher(for: .fachuanFindNavigate)) { note in
            let delta = (note.userInfo?["direction"] as? Int) ?? 1
            stepSelection(delta: delta, in: list)
        }
        #endif
    }

    private func hairlineDivider(height: CGFloat) -> some View {
        Rectangle().fill(FachuanColor.borderLight).frame(height: height)
    }

    // MARK: - 无框通栏搜索头（Spotlight / CommandPalette 统一工艺）

    private func searchBar(list: [SessionFindHit]) -> some View {
        HStack(spacing: 10) {
            Image(systemName: "magnifyingglass")
                .fachuanFont(.body, weight: .medium)
                .foregroundStyle(trimmedQuery.isEmpty ? FachuanColor.mutedForeground : FachuanColor.foreground)
                .accessibilityHidden(true)
            TextField("在当前会话中查找…", text: $query)
                .textFieldStyle(.plain)
                .fachuanFont(.body)
                .foregroundStyle(FachuanColor.foreground)
                .focused($queryFocused)
                .onSubmit {
                    jumpToActiveAndClose(list)
                }
                #if os(macOS)
                .onKeyPress(keys: [.upArrow, .downArrow, .escape]) { keyPress in
                    switch keyPress.key {
                    case .upArrow:
                        stepSelection(delta: -1, in: list)
                        return .handled
                    case .downArrow:
                        stepSelection(delta: 1, in: list)
                        return .handled
                    case .escape:
                        closeFind()
                        return .handled
                    default:
                        return .ignored
                    }
                }
                #endif
            if !query.isEmpty {
                Button {
                    query = ""
                    index = 0
                    queryFocused = true
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .fachuanFont(.small)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .frame(width: 22, height: 22)
                        .contentShape(Rectangle())
                        .accessibilityHidden(true)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("清空搜索")
                .help("清空搜索")
            }
            SessionFindKeycap("⌘F")
        }
        .padding(.horizontal, 14)
        .frame(height: FachuanGeometryScale.scaled(SessionFindLayout.searchBarHeight, textScale: textScale))
        .accessibilityElement(children: .contain)
    }

    // MARK: - 范围 + 命中信息条（单行柔和底带）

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
                        .padding(.horizontal, 7)
                        .padding(.vertical, 2)
                        .background(FachuanColor.statusYellowBg, in: Capsule())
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
                HStack(spacing: 4) {
                    navButton(systemName: "chevron.up", label: "上一个", disabled: index <= 0) {
                        stepSelection(delta: -1, in: list)
                    }
                    .keyboardShortcut("g", modifiers: [.command, .shift])
                    navButton(systemName: "chevron.down", label: "下一个", disabled: index >= list.count - 1) {
                        stepSelection(delta: 1, in: list)
                    }
                    .keyboardShortcut("g", modifiers: .command)
                }
            }
        }
        .padding(.horizontal, 14)
        .frame(height: FachuanGeometryScale.scaled(SessionFindLayout.infoRowHeight, textScale: textScale))
        .background(FachuanColor.muted.opacity(colorScheme == .dark ? 0.30 : 0.45))
    }

    private func navButton(
        systemName: String,
        label: String,
        disabled: Bool,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            Image(systemName: systemName)
                .fachuanFont(.micro, weight: .semibold)
                .foregroundStyle(disabled ? FachuanColor.mutedForeground : FachuanColor.foreground)
                .frame(
                    width: SessionFindLayout.navButtonSize,
                    height: SessionFindLayout.navButtonSize
                )
                .background(FachuanColor.card.opacity(disabled ? 0.4 : 0.9), in: Circle())
                .overlay(
                    Circle()
                        .strokeBorder(FachuanColor.border.opacity(disabled ? 0.35 : 0.7), lineWidth: 0.75)
                )
                .contentShape(Circle())
                .accessibilityHidden(true)
        }
        .buttonStyle(.plain)
        .disabled(disabled)
        .opacity(disabled ? 0.48 : 1)
        .accessibilityLabel(label)
        .help("\(label)（\(systemName == "chevron.up" ? "⇧⌘G" : "⌘G")）")
    }

    // MARK: - 紧凑空态（无违和图标，提供高频法务关键词一键点选）

    private func emptyState(hasKeyword: Bool) -> some View {
        VStack(spacing: 8) {
            HStack(spacing: 6) {
                Image(systemName: hasKeyword ? "doc.text.magnifyingglass" : "text.magnifyingglass")
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
                Text(SessionFindLayout.emptyHint(hasKeyword: hasKeyword))
                    .fachuanFont(.small, weight: .medium)
                    .foregroundStyle(FachuanColor.foreground)
                if hasKeyword {
                    Button("清空") {
                        query = ""
                        index = 0
                        queryFocused = true
                    }
                    .buttonStyle(.plain)
                    .fachuanFont(.micro, weight: .medium)
                    .foregroundStyle(FachuanColor.statusBlueFg)
                    .padding(.leading, 2)
                }
            }

            if !hasKeyword {
                if messages.isEmpty {
                    Text(SessionFindLayout.emptyHintDetail(loadedCount: 0))
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                } else {
                    HStack(spacing: 6) {
                        Text("试试")
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                        ForEach(SessionFindLayout.suggestedKeywords, id: \.self) { term in
                            SessionFindSuggestionChip(term: term) {
                                query = term
                                index = 0
                                queryFocused = true
                            }
                        }
                    }
                }
            }
        }
        .padding(.horizontal, 14)
        .frame(
            maxWidth: .infinity,
            minHeight: FachuanGeometryScale.scaled(SessionFindLayout.emptyStateHeight, textScale: textScale),
            alignment: .center
        )
    }

    // MARK: - 结果列表（跟随键盘高亮自动滚动）

    private func resultsList(_ list: [SessionFindHit]) -> some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: SessionFindLayout.rowSpacing) {
                    ForEach(Array(list.enumerated()), id: \.offset) { offset, hit in
                        resultRow(offset: offset, hit: hit)
                            .id(offset)
                    }
                }
                .padding(.horizontal, 6)
            }
            .scrollIndicators(.never)
            .frame(height: SessionFindLayout.resultsHeight(hitCount: list.count))
            .onChange(of: index) { _, target in
                guard list.indices.contains(target) else { return }
                FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeInOut(duration: 0.12)) {
                    proxy.scrollTo(target, anchor: .center)
                }
            }
        }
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
            closeFind()
        }
    }

    // MARK: - 精致键帽底栏 + 低调关闭

    private var footerRow: some View {
        HStack(spacing: 10) {
            HStack(spacing: 4) {
                SessionFindKeycap("↑↓")
                Text("切换")
            }
            HStack(spacing: 4) {
                SessionFindKeycap("⌘G")
                Text("下一个")
            }
            HStack(spacing: 4) {
                SessionFindKeycap("↵")
                Text("跳转")
            }
            HStack(spacing: 4) {
                SessionFindKeycap("Esc")
                Text("关闭")
            }
            Spacer(minLength: 8)
            Button {
                closeFind()
            } label: {
                Text("关闭")
                    .fachuanFont(.micro, weight: .medium)
                    .foregroundStyle(isCloseHovered ? FachuanColor.foreground : FachuanColor.mutedForeground)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(
                        isCloseHovered ? FachuanColor.secondary : Color.clear,
                        in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                    )
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .keyboardShortcut(.cancelAction)
            #if os(macOS)
            .onHover { isCloseHovered = $0 }
            #endif
        }
        .fachuanFont(.micro)
        .foregroundStyle(FachuanColor.mutedForeground)
        .padding(.horizontal, 14)
        .frame(height: FachuanGeometryScale.scaled(SessionFindLayout.footerHeight, textScale: textScale))
        .background(FachuanColor.muted.opacity(colorScheme == .dark ? 0.22 : 0.30))
    }
}

/// 精致键帽微标签（与快捷键说明形成清晰层次）。
private struct SessionFindKeycap: View {
    let label: String

    init(_ label: String) {
        self.label = label
    }

    var body: some View {
        Text(label)
            .fachuanFont(.micro, weight: .medium)
            .foregroundStyle(FachuanColor.mutedForeground)
            .padding(.horizontal, 5)
            .padding(.vertical, 1.5)
            .background(
                FachuanColor.card,
                in: RoundedRectangle(cornerRadius: FachuanRadius.tag, style: .continuous)
            )
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.tag, style: .continuous)
                    .strokeBorder(FachuanColor.border.opacity(0.75), lineWidth: 0.75)
            )
            .accessibilityHidden(true)
    }
}

/// 空态常用检索词微胶囊：一键填入搜索词。
private struct SessionFindSuggestionChip: View {
    let term: String
    let onTap: () -> Void
    @State private var isHovered = false

    var body: some View {
        Button(action: onTap) {
            Text(term)
                .fachuanFont(.micro, weight: isHovered ? .medium : .regular)
                .foregroundStyle(isHovered ? FachuanColor.foreground : FachuanColor.mutedForeground)
                .padding(.horizontal, 9)
                .padding(.vertical, 3)
                .background(
                    isHovered ? FachuanColor.secondary : FachuanColor.muted.opacity(0.65),
                    in: Capsule()
                )
                .overlay(
                    Capsule()
                        .strokeBorder(
                            isHovered ? FachuanColor.borderStrong.opacity(0.5) : FachuanColor.border.opacity(0.6),
                            lineWidth: 0.75
                        )
                )
                .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        #if os(macOS)
        .onHover { isHovered = $0 }
        #endif
        .accessibilityLabel("查找\(term)")
    }
}

/// 单条查找结果：序号 badge + 角色图标 + 关键词高亮的两行 snippet + 选中态回车指示。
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
            HStack(alignment: .center, spacing: 8) {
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
                if isActive {
                    Image(systemName: "return")
                        .fachuanFont(.micro, weight: .medium)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            .frame(maxWidth: .infinity, minHeight: SessionFindLayout.rowHeight, alignment: .leading)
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
                        .padding(.vertical, 8)
                }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        #if os(macOS)
        .onHover { isHovered = $0 }
        #endif
        .accessibilityLabel("第 \(ordinal) 条，\(hit.isUser ? "用户消息" : "助手回复")，\(hit.snippet)")
        .accessibilityAddTraits(isActive ? [.isSelected] : [])
    }
}

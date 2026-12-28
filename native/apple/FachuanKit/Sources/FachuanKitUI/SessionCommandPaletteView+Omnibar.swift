// MAC-04：全局 Omnibar（⌘K）——6 大分组纯值模型 + 拼音排序 + 纯值 SwiftUI 视图。
// 纯值视图不依赖任何业务状态仓库：宿主只负责组装 `OmnibarSnapshot`，并在 `onPick` 里分派真实动作；
// 审批 / 删除 / 写回等破坏性动作不在此视图内执行。
import Foundation
import SwiftUI
import FachuanKit

// MARK: - 分组与条目（纯值）

/// Omnibar 的 6 大固定分组；`allCases` 顺序即展示顺序。
public enum OmnibarGroupKind: String, CaseIterable, Identifiable, Sendable {
    case quickActions
    case scopeSwitch
    case sessionSearch
    case caseFiles
    case agentOptions
    case skills
    public var id: String { rawValue }
    public var title: String {
        switch self {
        case .quickActions: return "快捷动作与页签跳转"
        case .scopeSwitch: return "活跃案件与合同切换"
        case .sessionSearch: return "会话检索"
        case .caseFiles: return "当前案卷文件直开"
        case .agentOptions: return "切换 Agent / 模型 / 思考强度"
        case .skills: return "执行 / 技能"
        }
    }
    public var systemImage: String {
        switch self {
        case .quickActions: return "bolt"
        case .scopeSwitch: return "folder"
        case .sessionSearch: return "bubble.left.and.bubble.right"
        case .caseFiles: return "doc"
        case .agentOptions: return "cpu"
        case .skills: return "wand.and.stars"
        }
    }
    public var sortOrder: Int {
        Self.allCases.firstIndex(of: self) ?? 0
    }
}

public struct OmnibarItem: Identifiable, Equatable, Sendable {
    public var id: String
    public var title: String
    public var subtitle: String
    public var group: OmnibarGroupKind
    public var systemImage: String
    public var shortcutHint: String
    /// 额外拼音/英文检索词（如 `sms` / `claude`），只参与匹配、不直接展示。
    public var keywords: [String]
    public init(id: String, title: String, subtitle: String = "", group: OmnibarGroupKind,
                systemImage: String = "circle", shortcutHint: String = "", keywords: [String] = []) {
        self.id = id; self.title = title; self.subtitle = subtitle; self.group = group
        self.systemImage = systemImage; self.shortcutHint = shortcutHint; self.keywords = keywords
    }
    public var pinyinCandidate: PinyinMatchCandidate {
        PinyinMatchCandidate(id: id, title: title, subtitle: subtitle, keywords: keywords)
    }
}

public struct OmnibarSection: Identifiable, Equatable, Sendable {
    public var group: OmnibarGroupKind
    public var items: [OmnibarItem]
    public var id: String { group.rawValue }
    public init(group: OmnibarGroupKind, items: [OmnibarItem]) {
        self.group = group
        self.items = items
    }
}

/// 一次性聚合的纯值快照：按 `OmnibarGroupKind.allCases` 固定顺序分组并剔除空组。
public struct OmnibarSnapshot: Equatable, Sendable {
    public var sections: [OmnibarSection]
    public init(sections: [OmnibarSection]) {
        var grouped: [OmnibarGroupKind: [OmnibarItem]] = [:]
        for section in sections where !section.items.isEmpty {
            grouped[section.group, default: []].append(contentsOf: section.items)
        }
        self.sections = Self.ordered(grouped)
    }
    public init(items: [OmnibarItem]) {
        var grouped: [OmnibarGroupKind: [OmnibarItem]] = [:]
        for item in items { grouped[item.group, default: []].append(item) }
        self.sections = Self.ordered(grouped)
    }
    private static func ordered(_ grouped: [OmnibarGroupKind: [OmnibarItem]]) -> [OmnibarSection] {
        OmnibarGroupKind.allCases.compactMap { group in
            guard let items = grouped[group], !items.isEmpty else { return nil }
            return OmnibarSection(group: group, items: items)
        }
    }
    public static let empty = OmnibarSnapshot(sections: [])
    public var items: [OmnibarItem] { sections.flatMap(\.items) }
    public var isEmpty: Bool { sections.isEmpty }
    public var totalCount: Int { sections.reduce(0) { $0 + $1.items.count } }
    public func items(in group: OmnibarGroupKind) -> [OmnibarItem] {
        for section in sections where section.group == group {
            return section.items
        }
        return []
    }
}

// MARK: - 排序与高亮（纯值）

public enum OmnibarRanker {
    public static let defaultLimitPerGroup = 8
    /// 空 query：按固定 6 组顺序返回全部条目（每组截断到 `limitPerGroup`）。
    /// 非空 query：用 `PinyinMatcher`（全拼 / 首字母 / 子序列 / 关键词）全局打分，
    /// 组内按得分降序、组间保持固定顺序；只返回有命中的分组。
    public static func rank(
        items: [OmnibarItem],
        query: String,
        limitPerGroup: Int = defaultLimitPerGroup
    ) -> [OmnibarSection] {
        rank(snapshot: OmnibarSnapshot(items: items), query: query, limitPerGroup: limitPerGroup)
    }
    public static func rank(
        snapshot: OmnibarSnapshot,
        query: String,
        limitPerGroup: Int = defaultLimitPerGroup
    ) -> [OmnibarSection] {
        guard limitPerGroup > 0 else { return [] }
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty {
            var sections: [OmnibarSection] = []
            for section in snapshot.sections {
                let items = Array(section.items.prefix(limitPerGroup))
                if !items.isEmpty {
                    sections.append(OmnibarSection(group: section.group, items: items))
                }
            }
            return sections
        }
        var seen: Set<String> = []
        var ordered: [OmnibarItem] = []
        var byID: [String: OmnibarItem] = [:]
        for item in snapshot.items where seen.insert(item.id).inserted {
            ordered.append(item)
            byID[item.id] = item
        }
        guard !ordered.isEmpty else { return [] }
        let matcher = PinyinMatcher(index: ordered.map(\.pinyinCandidate))
        let results = matcher.search(trimmed, limit: ordered.count)
        var grouped: [OmnibarGroupKind: [OmnibarItem]] = [:]
        for result in results {
            guard let item = byID[result.id] else { continue }
            if grouped[item.group, default: []].count >= limitPerGroup { continue }
            grouped[item.group, default: []].append(item)
        }
        var sections: [OmnibarSection] = []
        for group in OmnibarGroupKind.allCases {
            if let items = grouped[group], !items.isEmpty {
                sections.append(OmnibarSection(group: group, items: items))
            }
        }
        return sections
    }
    /// 直接文本子串高亮（中文 / 英文）；拼音首字母命中不做字符级高亮。返回有序且不重叠的区间。
    public static func highlightRanges(in title: String, query: String) -> [Range<String.Index>] {
        let tokens = query.split(whereSeparator: { $0.isWhitespace }).map(String.init).filter { !$0.isEmpty }
        guard !tokens.isEmpty, !title.isEmpty else { return [] }
        var ranges: [Range<String.Index>] = []
        for token in tokens {
            var searchStart = title.startIndex
            while searchStart < title.endIndex,
                  let range = title.range(of: token, options: [.caseInsensitive], range: searchStart..<title.endIndex) {
                ranges.append(range)
                searchStart = range.upperBound
            }
        }
        guard !ranges.isEmpty else { return [] }
        ranges.sort { $0.lowerBound < $1.lowerBound }
        var merged: [Range<String.Index>] = []
        for range in ranges {
            if let last = merged.last, range.lowerBound < last.upperBound {
                if range.upperBound > last.upperBound {
                    merged[merged.count - 1] = last.lowerBound..<range.upperBound
                }
            } else {
                merged.append(range)
            }
        }
        return merged
    }
}

// MARK: - 视图（纯值 + 闭包回调）

/// 全局 Omnibar 面板：6 分组列表、↑↓ 键盘选择、回车打开、Esc 关闭、命中文本高亮。
/// 所有依赖由 `snapshot` / `onPick` 注入，不触碰业务状态仓库。
public struct OmnibarPaletteView: View {
    public let snapshot: OmnibarSnapshot
    public let onPick: (OmnibarItem) -> Void
    public let onDismiss: (() -> Void)?
    public let placeholder: String
    @Environment(\.dismiss) private var dismiss
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var query = ""
    @State private var selectedIndex = 0
    @State private var cachedSections: [OmnibarSection] = []
    @State private var cachedItems: [OmnibarItem] = []
    @State private var indexByID: [String: Int] = [:]
    @FocusState private var searchFocused: Bool
    public init(snapshot: OmnibarSnapshot, placeholder: String = "搜索动作、案件、会话、文件、Agent 或技能（支持拼音首字母）",
                onPick: @escaping (OmnibarItem) -> Void, onDismiss: (() -> Void)? = nil) {
        self.snapshot = snapshot; self.placeholder = placeholder; self.onPick = onPick; self.onDismiss = onDismiss
    }
    private var trimmedQuery: String { query.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var highlightedIndex: Int {
        guard !cachedItems.isEmpty else { return -1 }
        return min(max(selectedIndex, 0), cachedItems.count - 1)
    }
    private func closePalette() {
        if let onDismiss { onDismiss() } else { dismiss() }
    }
    private func rebuild() {
        let built = OmnibarRanker.rank(snapshot: snapshot, query: query)
        var flat: [OmnibarItem] = []
        for section in built { flat.append(contentsOf: section.items) }
        var map: [String: Int] = [:]
        map.reserveCapacity(flat.count)
        for (index, item) in flat.enumerated() { map[item.id] = index }
        cachedSections = built; cachedItems = flat; indexByID = map
    }
    public var body: some View {
        let activeIndex = highlightedIndex
        VStack(spacing: 0) {
            searchField
            Rectangle()
                .fill(FachuanColor.borderLight)
                .frame(height: 0.75)
            if cachedItems.isEmpty {
                emptyState
            } else {
                resultList(activeIndex: activeIndex)
            }
            Rectangle()
                .fill(FachuanColor.borderLight)
                .frame(height: 0.75)
            footer
        }
        .frame(minWidth: 360, idealWidth: 600, maxWidth: 660, minHeight: 360, idealHeight: 460, maxHeight: 560)
        .background(FachuanColor.card)
        .onAppear { rebuild(); searchFocused = true }
        .onChange(of: query) { _, _ in selectedIndex = 0; rebuild() }
        .onChange(of: snapshot) { _, _ in selectedIndex = 0; rebuild() }
        #if os(macOS)
        .onExitCommand { closePalette() }
        #endif
    }
    private var searchField: some View {
        HStack(spacing: FachuanSpacing.sm) {
            Image(systemName: "magnifyingglass")
                .fachuanFont(.small, weight: .medium)
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityHidden(true)
            TextField(placeholder, text: $query)
                .textFieldStyle(.plain)
                .fachuanFont(.body)
                .foregroundStyle(FachuanColor.foreground)
                .focused($searchFocused)
                .onKeyPress { keyPress in
                    handleKeyPress(keyPress)
                }
                .accessibilityLabel("Omnibar 搜索")
                .accessibilityIdentifier("omnibar.search")
            if !query.isEmpty {
                Button { query = ""; searchFocused = true } label: {
                    Image(systemName: "xmark.circle.fill")
                        .fachuanFont(.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("清空 Omnibar 搜索")
            }
        }
        .padding(.horizontal, FachuanSpacing.md)
        .frame(height: 46)
    }
    private var emptyState: some View {
        VStack(spacing: FachuanSpacing.sm) {
            Spacer()
            Text("没有匹配的命令、案件、会话、文件或技能")
                .fachuanFont(.meta, weight: .medium)
                .foregroundStyle(FachuanColor.foreground)
                .multilineTextAlignment(.center)
            if trimmedQuery.isEmpty {
                Text("试试「cg」找采购合同，或「fydx」找法院短信工作台；按 Esc 关闭")
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                Text("没有找到「\(trimmedQuery)」；可试案件名、会话标题、文件名或拼音首字母")
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
                Button("清空搜索") {
                    query = ""
                    searchFocused = true
                }
                .buttonStyle(.plain)
                .fachuanFont(.meta, weight: .medium)
                .foregroundStyle(FachuanColor.primary)
                .help("清空 Omnibar 搜索（Esc 关闭面板）")
                .accessibilityLabel("清空 Omnibar 搜索")
            }
            Spacer()
        }
        .padding(.horizontal, FachuanSpacing.lg)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
    private func resultList(activeIndex: Int) -> some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 2) {
                    ForEach(cachedSections) { section in
                        sectionHeader(section)
                        ForEach(section.items) { item in
                            let index = indexByID[item.id] ?? 0
                            row(item, index: index, selected: index == activeIndex)
                                .id(item.id)
                        }
                    }
                }
                .padding(.horizontal, FachuanSpacing.sm)
                .padding(.vertical, FachuanSpacing.xs)
            }
            .scrollIndicators(.never)
            .onChange(of: activeIndex) { _, index in
                guard index >= 0, index < cachedItems.count else { return }
                FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeInOut(duration: 0.1)) {
                    proxy.scrollTo(cachedItems[index].id, anchor: .center)
                }
            }
        }
    }
    private func sectionHeader(_ section: OmnibarSection) -> some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: section.group.systemImage)
                .fachuanFont(.micro, weight: .medium)
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityHidden(true)
            Text(section.group.title)
                .fachuanFont(.micro, weight: .medium)
                .foregroundStyle(FachuanColor.mutedForeground)
            Text("\(section.items.count)")
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.top, FachuanSpacing.sm)
        .padding(.bottom, 3)
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(section.group.title)，\(section.items.count) 项")
    }
    private func row(_ item: OmnibarItem, index: Int, selected: Bool) -> some View {
        Button {
            activate(item)
        } label: {
            HStack(spacing: FachuanSpacing.sm) {
                Image(systemName: item.systemImage)
                    .fachuanFont(.small, weight: .medium)
                    .foregroundStyle(selected ? FachuanColor.foreground : FachuanColor.mutedForeground)
                    .frame(width: 18)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 1) {
                    highlightedTitle(item.title, selected: selected)
                        .lineLimit(1)
                    if !item.subtitle.isEmpty {
                        Text(item.subtitle)
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .lineLimit(1)
                    }
                }
                Spacer(minLength: 0)
                if !item.shortcutHint.isEmpty {
                    Text(item.shortcutHint)
                        .fachuanFont(.micro, weight: .medium, design: .monospaced)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(1)
                }
                if selected {
                    Image(systemName: "return")
                        .fachuanFont(.micro, weight: .medium)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                }
            }
            .padding(.horizontal, FachuanSpacing.sm)
            .padding(.vertical, 6)
        }
        .buttonStyle(FachuanRowButtonStyle(isSelected: selected, cornerRadius: FachuanRadius.card))
        .onHover { hovering in
            if hovering && selectedIndex != index { selectedIndex = index }
        }
        .accessibilityLabel(accessibilityText(for: item))
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
    private func highlightedTitle(_ title: String, selected: Bool) -> some View {
        let ranges = OmnibarRanker.highlightRanges(in: title, query: query)
        let baseWeight: Font.Weight = selected ? .semibold : .regular
        return Group {
            if ranges.isEmpty {
                Text(title)
                    .foregroundStyle(FachuanColor.foreground)
            } else {
                highlightedText(title, ranges: ranges)
            }
        }
        .fachuanFont(.small, weight: baseWeight)
    }
    private func highlightedText(_ title: String, ranges: [Range<String.Index>]) -> Text {
        var output = Text("")
        var cursor = title.startIndex
        for range in ranges {
            if cursor < range.lowerBound {
                output = output + Text(String(title[cursor..<range.lowerBound]))
                    .foregroundStyle(FachuanColor.foreground)
            }
            output = output + Text(String(title[range]))
                .foregroundStyle(FachuanColor.primary)
                .bold()
            cursor = range.upperBound
        }
        if cursor < title.endIndex {
            output = output + Text(String(title[cursor...]))
                .foregroundStyle(FachuanColor.foreground)
        }
        return output
    }
    private var footer: some View {
        HStack(spacing: FachuanSpacing.sm) {
            Text("↑↓ 选择")
            Text("↵ 打开")
            Text("Esc 关闭")
            Spacer(minLength: 0)
            Text("审批 / 删除等破坏性操作仍需二次确认")
                .foregroundStyle(FachuanColor.mutedForeground)
        }
        .fachuanFont(.micro)
        .foregroundStyle(FachuanColor.mutedForeground)
        .padding(.horizontal, FachuanSpacing.md)
        .frame(height: 30)
    }
    private func accessibilityText(for item: OmnibarItem) -> String {
        var parts = [item.title]
        if !item.subtitle.isEmpty { parts.append(item.subtitle) }
        parts.append(item.group.title)
        if !item.shortcutHint.isEmpty { parts.append("快捷键 \(item.shortcutHint)") }
        return parts.joined(separator: "，")
    }
    private func handleKeyPress(_ keyPress: KeyPress) -> KeyPress.Result {
        switch keyPress.key {
        case .upArrow:
            moveSelection(-1)
            return .handled
        case .downArrow:
            moveSelection(1)
            return .handled
        case .return:
            guard keyPress.modifiers.isEmpty, highlightedIndex >= 0, highlightedIndex < cachedItems.count else {
                return .ignored
            }
            activate(cachedItems[highlightedIndex])
            return .handled
        case .escape:
            closePalette()
            return .handled
        default:
            return .ignored
        }
    }
    private func moveSelection(_ delta: Int) {
        guard !cachedItems.isEmpty else { return }
        let current = highlightedIndex
        selectedIndex = min(max(current + delta, 0), cachedItems.count - 1)
    }
    private func activate(_ item: OmnibarItem) {
        closePalette()
        onPick(item)
    }
}

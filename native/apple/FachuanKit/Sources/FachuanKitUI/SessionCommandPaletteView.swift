// 当前窗口的命令面板（⌘K）：中文分词过滤、上下键移动、回车选中、Esc 返回原焦点（从 SessionListView 拆出）。
import SwiftUI
import FachuanKit

/// 当前窗口的命令面板（⌘K）：中文分词过滤、上下键移动、回车选中、Esc 返回原焦点。
/// 结果分组：最近会话 / 案件与合同 / 待处理 / 动作；动作只做新建/导航，不直接审批、删除或写回。
public struct SessionCommandPaletteView: View {
    public let sessions: [AgentSession]
    public let scopeOptions: [ScopeOption]
    public let selectedScope: SessionScope
    public let pendingSessionIds: Set<String>
    public let runningSessionIds: Set<String>
    public let archivedIDs: Set<String>
    public let includeOpenMaterials: Bool
    public let onPickSession: (String) -> Void
    public let onPickScope: (ScopeOption) -> Void
    public let onAction: (SessionCommandAction) -> Void

    @Environment(\.dismiss) private var dismiss
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var query = ""
    @State private var selectedIndex = 0
    @FocusState private var searchFocused: Bool

    public init(
        sessions: [AgentSession],
        scopeOptions: [ScopeOption],
        selectedScope: SessionScope,
        pendingSessionIds: Set<String>,
        runningSessionIds: Set<String>,
        archivedIDs: Set<String>,
        includeOpenMaterials: Bool,
        onPickSession: @escaping (String) -> Void,
        onPickScope: @escaping (ScopeOption) -> Void,
        onAction: @escaping (SessionCommandAction) -> Void
    ) {
        self.sessions = sessions
        self.scopeOptions = scopeOptions
        self.selectedScope = selectedScope
        self.pendingSessionIds = pendingSessionIds
        self.runningSessionIds = runningSessionIds
        self.archivedIDs = archivedIDs
        self.includeOpenMaterials = includeOpenMaterials
        self.onPickSession = onPickSession
        self.onPickScope = onPickScope
        self.onAction = onAction
    }

    private var sections: [SessionCommandSection] {
        SessionFilter.commandSections(
            sessions: sessions,
            scopeOptions: scopeOptions,
            selectedScope: selectedScope,
            pendingSessionIds: pendingSessionIds,
            runningSessionIds: runningSessionIds,
            archivedIDs: archivedIDs,
            query: query,
            includeOpenMaterials: includeOpenMaterials
        )
    }

    private var items: [SessionCommandItem] { sections.flatMap(\.items) }

    private var paletteQueryTrimmed: String {
        query.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var highlightedIndex: Int {
        guard !items.isEmpty else { return -1 }
        return min(max(selectedIndex, 0), items.count - 1)
    }

    public var body: some View {
        VStack(spacing: 0) {
            paletteSearchField
            Divider().overlay(FachuanColor.border.opacity(0.6))
            if items.isEmpty {
                VStack(spacing: 6) {
                    Spacer()
                    Text("没有匹配的会话、案件或动作")
                        .fachuanFont(.meta, weight: .medium)
                        .foregroundStyle(FachuanColor.foreground.opacity(0.85))
                        .multilineTextAlignment(.center)
                    if paletteQueryTrimmed.isEmpty {
                        Text("试试案件名、会话标题或动作；按 Esc 返回")
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .multilineTextAlignment(.center)
                    } else {
                        Text("没有找到「\(paletteQueryTrimmed)」；试试案件名、会话标题或动作，按 Esc 返回")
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
                        .padding(.top, 2)
                        .help("清空命令搜索（Esc 关闭面板）")
                        .accessibilityLabel("清空命令搜索")
                    }
                    Spacer()
                }
                .padding(.horizontal, FachuanSpacing.lg)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollViewReader { proxy in
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 2) {
                            ForEach(sections) { section in
                                sectionHeader(section.group.title)
                                ForEach(Array(section.items.enumerated()), id: \.element.id) { offset, item in
                                    let index = indexOffset(of: section) + offset
                                    paletteRow(item, index: index)
                                        .id(item.id)
                                }
                            }
                        }
                        .padding(.horizontal, FachuanSpacing.sm)
                        .padding(.vertical, FachuanSpacing.xs)
                    }
                    .onChange(of: highlightedIndex) { _, index in
                        guard index >= 0, index < items.count else { return }
                        FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeInOut(duration: 0.1)) {
                            proxy.scrollTo(items[index].id, anchor: .center)
                        }
                    }
                }
            }
            Divider().overlay(FachuanColor.border.opacity(0.6))
            paletteFooter
        }
        .frame(
            minWidth: 320,
            idealWidth: 540,
            maxWidth: 580,
            minHeight: 340,
            idealHeight: 420,
            maxHeight: 480
        )
        .background(FachuanColor.background)
        .onAppear { searchFocused = true }
        .onChange(of: query) { _, _ in selectedIndex = 0 }
    }

    private var paletteSearchField: some View {
        HStack(spacing: 8) {
            Image(systemName: "magnifyingglass")
                .font(.system(size: 13, weight: .medium))
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityHidden(true)
            TextField("搜索会话、案件、合同或动作", text: $query)
                .textFieldStyle(.plain)
                .fachuanFont(.body)
                .foregroundStyle(FachuanColor.foreground)
                .focused($searchFocused)
                .onKeyPress { keyPress in
                    handleKeyPress(keyPress)
                }
            if !query.isEmpty {
                Button {
                    query = ""
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .fachuanFont(.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("清空命令搜索")
            }
        }
        .padding(.horizontal, FachuanSpacing.md)
        .frame(height: 44)
    }

    private var paletteFooter: some View {
        HStack(spacing: FachuanSpacing.sm) {
            Text("↑↓ 选择")
            Text("↵ 打开")
            Text("Esc 返回")
            Spacer(minLength: 0)
            Text("不直接执行审批 / 删除 / 写回")
                .foregroundStyle(FachuanColor.mutedForeground)
        }
        .fachuanFont(.micro)
        .foregroundStyle(FachuanColor.mutedForeground)
        .padding(.horizontal, FachuanSpacing.md)
        .frame(height: 30)
    }

    private func sectionHeader(_ title: String) -> some View {
        Text(title)
            .fachuanFont(.micro, weight: .medium)
            .foregroundStyle(FachuanColor.mutedForeground)
            .padding(.horizontal, FachuanSpacing.sm)
            .padding(.top, FachuanSpacing.sm)
            .padding(.bottom, 3)
    }

    private func paletteRow(_ item: SessionCommandItem, index: Int) -> some View {
        let selected = index == highlightedIndex
        return Button {
            activate(item)
        } label: {
            HStack(spacing: FachuanSpacing.sm) {
                Image(systemName: item.systemImage)
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(selected ? FachuanColor.foreground : FachuanColor.mutedForeground)
                    .frame(width: 18)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 1) {
                    Text(item.title)
                        .fachuanFont(.small, weight: selected ? .semibold : .regular)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                    if !item.subtitle.isEmpty {
                        Text(item.subtitle)
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .lineLimit(1)
                    }
                }
                Spacer(minLength: 0)
                if selected {
                    Image(systemName: "return")
                        .font(.system(size: 10, weight: .medium))
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                }
            }
            .padding(.horizontal, FachuanSpacing.sm)
            .padding(.vertical, 6)
        }
        .buttonStyle(FachuanRowButtonStyle(isSelected: selected, cornerRadius: FachuanRadius.card))
        .onHover { hovering in
            if hovering { selectedIndex = index }
        }
        .accessibilityLabel("\(item.title)，\(item.subtitle)")
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    private func indexOffset(of section: SessionCommandSection) -> Int {
        sections.prefix { $0.id != section.id }.reduce(0) { $0 + $1.items.count }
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
            guard keyPress.modifiers.isEmpty, highlightedIndex >= 0, highlightedIndex < items.count else {
                return .ignored
            }
            activate(items[highlightedIndex])
            return .handled
        case .escape:
            dismiss()
            return .handled
        default:
            return .ignored
        }
    }

    private func moveSelection(_ delta: Int) {
        guard !items.isEmpty else { return }
        let current = highlightedIndex
        selectedIndex = min(max(current + delta, 0), items.count - 1)
    }

    private func activate(_ item: SessionCommandItem) {
        dismiss()
        switch item.target {
        case .session(let sessionId):
            onPickSession(sessionId)
        case .scope(let option):
            onPickScope(option)
        case .action(let action):
            onAction(action)
        }
    }
}

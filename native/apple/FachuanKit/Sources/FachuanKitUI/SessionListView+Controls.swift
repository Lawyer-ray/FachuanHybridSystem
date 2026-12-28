// SessionListView 顶栏分组/筛选控件、命令面板动作、材料目录与空态视图。
import SwiftUI
import FachuanKit

extension SessionListView {
    // MARK: - 历史对话 Header + 分组模式切换 + 筛选菜单

    func historySectionHeader(activeNonArchivedCount: Int) -> some View {
        HStack(spacing: 6) {
            Text("历史对话")
                .fachuanFont(.meta, weight: .medium)
                .foregroundStyle(FachuanColor.mutedForeground)
            if activeNonArchivedCount > 0 {
                Text("\(activeNonArchivedCount)")
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .monospacedDigit()
                    .padding(.horizontal, 5)
                    .padding(.vertical, 1)
                    .background(FachuanColor.muted, in: Capsule())
            }
            Spacer(minLength: 4)
            SessionGroupingModeToggle(mode: groupingMode, onToggle: toggleGroupingMode)
            quickFilterMenu
        }
        .padding(.horizontal, 12)
        .padding(.top, 10)
        .padding(.bottom, 4)
    }

    private var quickFilterMenu: some View {
        Menu {
            ForEach(SessionQuickFilter.allCases) { filter in
                let count = quickFilterCounts[filter] ?? 0
                let selected = quickFilter == filter
                Button {
                    quickFilter = filter
                } label: {
                    let baseTitle = filter != .recent && count > 0
                        ? "\(filter.title)（\(count)）"
                        : filter.title
                    Label(selected ? "✓ \(baseTitle)" : baseTitle, systemImage: filter.systemImage)
                }
            }
        } label: {
            ZStack(alignment: .topTrailing) {
                Image(systemName: "line.3.horizontal.decrease.circle")
                    .accessibilityHidden(true)
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(
                        quickFilter != .recent ? FachuanColor.foreground : FachuanColor.mutedForeground
                    )
                    .frame(width: 22, height: 22)
                    .contentShape(Rectangle())
                if quickFilter != .recent {
                    Circle()
                        .fill(FachuanColor.statusBlueFg)
                        .frame(width: 5, height: 5)
                        .offset(x: -1, y: 2)
                }
            }
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .fixedSize()
        .help("筛选会话：最近 / 置顶 / 待处理 / 运行中")
        .accessibilityLabel(quickFilter == .recent ? "筛选会话" : "筛选会话，当前：\(quickFilter.title)")
    }

    /// 仅当激活非「最近」筛选时显示紧凑可移除 chip，替代常驻横向筛选栏。
    var activeFilterChipBar: some View {
        let count = quickFilterCounts[quickFilter] ?? 0
        return HStack(spacing: 6) {
            HStack(spacing: 4) {
                Image(systemName: quickFilter.systemImage)
                    .font(.system(size: 9, weight: .semibold))
                    .accessibilityHidden(true)
                Text(quickFilter.title)
                    .fachuanFont(.micro, weight: .medium)
                if count > 0 {
                    Text("\(count)")
                        .fachuanFont(.micro)
                        .monospacedDigit()
                }
                Button {
                    quickFilter = .recent
                } label: {
                    Image(systemName: "xmark")
                        .font(.system(size: 8, weight: .bold))
                        .padding(2)
                        .contentShape(Circle())
                        .accessibilityHidden(true)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("清除「\(quickFilter.title)」筛选")
            }
            .foregroundStyle(FachuanColor.accentPillFg)
            .padding(.horizontal, 8)
            .padding(.vertical, 3)
            .background(FachuanColor.accentPillBg, in: Capsule())
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 12)
        .padding(.bottom, 6)
    }

    // MARK: - 命令面板 / 材料

    func openCommandPalette() {
        if let onOpenCommandPaletteHost {
            onOpenCommandPaletteHost()
            return
        }
        paletteReturnSearchFocus = searchFocused
        openMaterialsAfterPalette = false
        showCommandPalette = true
    }

    func paletteDismissed() {
        if paletteReturnSearchFocus {
            paletteReturnSearchFocus = false
            Task { @MainActor in searchFocused = true }
        }
        if openMaterialsAfterPalette {
            openMaterialsAfterPalette = false
            showMaterialsSheet = true
        }
    }

    func markReadSessionIfPresent(_ sessionId: String) {
        guard let session = sessions.first(where: { $0.sessionId == sessionId }) else { return }
        markRead(session)
    }

    func performPaletteAction(_ action: SessionCommandAction) {
        switch action {
        case .newSessionInScope:
            onNewSession(selectedScope)
        case .openTaskCenter:
            if let token = effectiveWindowToken {
                SessionWindowNotification.post(.fachuanOpenTaskCenter, windowToken: token)
            }
            effectiveOnOpenTaskCenter?()
        case .openMaterials:
            guard effectiveOnLoadFolder != nil, selectedScope.refId != nil else { return }
            openMaterialsAfterPalette = true
        }
    }

    @ViewBuilder
    var materialsSheet: some View {
        if let loader = effectiveOnLoadFolder, let refId = selectedScope.refId {
            FolderTreeSheet(
                title: selectedScope.kind == .caseGroup ? "案件材料" : "合同材料",
                ownerKind: selectedScope.kind == .caseGroup ? "case" : "contract",
                ownerId: refId,
                loadEntries: { subpath in await loader(selectedScope, subpath) },
                onPick: { _ in showMaterialsSheet = false }
            )
        } else {
            Text("当前没有可打开的材料目录")
                .fachuanFont(.small)
                .foregroundStyle(FachuanColor.mutedForeground)
                .padding(FachuanSpacing.lg)
        }
    }

    // MARK: - Empty State

    var emptyState: some View {
        VStack(spacing: 6) {
            Spacer()
            Image(systemName: emptyStateIcon)
                .accessibilityHidden(true)
                .font(.system(size: 18, weight: .regular))
                // a11y-allow-nontext-alpha: 空态装饰图标（SC 1.4.11 非文本 3:1，已过）
                .foregroundStyle(FachuanColor.mutedForeground.opacity(0.7))
            Text(emptyStateTitle)
                .fachuanFont(.meta, weight: .medium)
                .foregroundStyle(FachuanColor.foreground.opacity(0.85))
                .multilineTextAlignment(.center)
            // 空态三件套：图标 + 原因句（为什么空、去哪） + 唯一主操作。
            Text(emptyStateMessage)
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
            if let action = emptyStateAction {
                Button(action: action.run) {
                    Label(action.title, systemImage: action.icon)
                        .fachuanFont(.meta, weight: .medium)
                        .foregroundStyle(FachuanColor.primaryForeground)
                        .padding(.horizontal, FachuanSpacing.md)
                        .frame(height: 26)
                        .background(
                            FachuanColor.primary,
                            in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                        )
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .padding(.top, 4)
                .help(action.help)
                .accessibilityLabel(action.title)
            }
            Spacer()
        }
        .padding(.horizontal, FachuanSpacing.lg)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    /// 空态唯一主操作：搜索无结果清空搜索、筛选无结果回到全部、真无会话才新建。
    private var emptyStateAction: (title: String, icon: String, help: String, run: () -> Void)? {
        if isSearching {
            return ("清空搜索", "xmark.circle", "清空搜索并查看全部会话", {
                query = ""
                searchFocused = true
            })
        }
        if sessions.isEmpty {
            return ("新对话", "square.and.pencil", "在「\(scopeChipTitle)」新建会话", {
                onNewSession(selectedScope)
            })
        }
        if quickFilter != .recent {
            return ("查看全部会话", "list.bullet", "回到「最近」筛选", {
                quickFilter = .recent
            })
        }
        return nil
    }

    private var emptyStateIcon: String {
        if isSearching { return "magnifyingglass" }
        switch quickFilter {
        case .recent: return "bubble.left.and.bubble.right"
        case .pinned: return "pin.fill"
        case .pending: return "tray"
        case .running: return "play.circle"
        }
    }

    private var emptyStateTitle: String {
        SessionSidebarSearch.emptyStateTitle(
            query: query,
            debouncedQuery: debouncedQuery,
            quickFilter: quickFilter
        )
    }

    /// 原因句：解释「为什么是空的」以及下一步去哪，搜索态带出真实查询词。
    private var emptyStateMessage: String {
        if isSearching {
            return "没有找到「\(query.trimmingCharacters(in: .whitespacesAndNewlines))」；搜索范围为会话标题与分组/项目名。"
        }
        if sessions.isEmpty {
            return "「\(scopeChipTitle)」下还没有会话；点「新对话」开始第一次对话。"
        }
        switch quickFilter {
        case .recent: return "当前筛选下没有会话；可切换筛选，或点上方「新建对话」开始新会话。"
        case .pinned: return "还没有置顶会话；在会话行的「…」菜单里可置顶。"
        case .pending: return "没有等待你处理的会话；需要审批或确认的会话会自动出现在这里。"
        case .running: return "没有正在运行的会话；回答进行中或后台任务运行时会出现在这里。"
        }
    }
}

// MARK: - 分组模式切换（hover 态自持，不写父 @State）

private struct SessionGroupingModeToggle: View {
    let mode: SessionGroupingMode
    let onToggle: () -> Void
    @State private var isHovered = false
    @Environment(\.fachuanTextScale) private var textScale

    var body: some View {
        Button(action: onToggle) {
            HStack(spacing: 3) {
                Image(systemName: mode.systemImage)
                    .font(.system(size: 10, weight: .medium))
                    .accessibilityHidden(true)
                Text(mode.title)
                    .fachuanFont(.micro, weight: .medium)
                    .lineLimit(1)
            }
            .foregroundStyle(
                isHovered ? FachuanColor.foreground : FachuanColor.mutedForeground
            )
            .padding(.horizontal, 6)
            .frame(height: FachuanGeometryScale.scaled(24, textScale: textScale))
            .contentShape(Rectangle())
        }
        .buttonStyle(FachuanRowButtonStyle(
            isHovered: isHovered,
            cornerRadius: FachuanRadius.ctl
        ))
        .onHover { isHovered = $0 }
        .help(
            mode == .byProject
                ? "当前按项目分组，点击切换为按时间分组"
                : "当前按时间分组，点击切换为按项目分组"
        )
        .accessibilityLabel("切换分组方式，当前：\(mode.title)")
    }
}

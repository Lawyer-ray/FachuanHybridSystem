// 新建会话归属选择弹窗与弹性高度度量（从 SessionListView 拆出）。
import SwiftUI
import FachuanKit

/// 归属选择器的弹性尺寸：列表随可见行数伸缩，长列表封顶滚动，矮窗口/小屏再按可用高度压低。
/// `rowHeight` 与 `scopeRow` 的显式行高共用，避免度量与布局各改一个数后错位。
public enum ScopePickerMetrics {
    public static let width: CGFloat = 340
    public static let rowHeight: CGFloat = 30
    public static let sectionHeight: CGFloat = 30   // sectionTitle 实际约 28pt，向上取整防裁切
    public static let itemSpacing: CGFloat = 1
    public static let bottomPadding: CGFloat = FachuanSpacing.lg
    public static let chromeHeight: CGFloat = 92    // 标题栏 45 + Divider 1 + 搜索区 44 + 2 余量
    public static let preferredMaxHeight: CGFloat = 420
    public static let minimumListHeight: CGFloat = 60
    public static let verticalMargin: CGFloat = 140 // chip 距窗口顶 ~70 + 箭头/窗口边距
    /// W32-05 空匹配提示（三行文案 + 清空按钮 + 上下 padding）的估算高度；合并进视口，避免被裁切在 46pt 里。
    public static let emptyHintHeight: CGFloat = 96

    /// `rowCount` 由调用方把 `scopeEmptyHint` 也计入 1 行（见 `ScopePickerSheet.rowCount`）；
    /// 这里把该行从 30pt 行高补足到 `emptyHintHeight`（96pt），并参与 itemSpacing 计算。
    public static func listContentHeight(
        rowCount: Int,
        sectionCount: Int,
        hasEmptyHint: Bool = false
    ) -> CGFloat {
        let totalSlots = rowCount + sectionCount
        let spacing = CGFloat(max(totalSlots - 1, 0)) * itemSpacing
        let hintExtra = hasEmptyHint ? max(emptyHintHeight - rowHeight, 0) : 0
        return CGFloat(rowCount) * rowHeight
            + CGFloat(sectionCount) * sectionHeight
            + hintExtra
            + spacing
            + bottomPadding
    }

    /// `availableHeight` 是宿主窗口内容高与屏幕可见高里的较矮者；nil 时只用 420pt 上限。
    public static func listViewportHeight(
        rowCount: Int,
        sectionCount: Int,
        hasEmptyHint: Bool = false,
        availableHeight: CGFloat?
    ) -> CGFloat {
        let natural = listContentHeight(
            rowCount: rowCount,
            sectionCount: sectionCount,
            hasEmptyHint: hasEmptyHint
        )
        let maxTotal: CGFloat
        if let availableHeight {
            maxTotal = min(preferredMaxHeight, max(chromeHeight + minimumListHeight, availableHeight - verticalMargin))
        } else {
            maxTotal = preferredMaxHeight
        }
        let maxList = max(minimumListHeight, maxTotal - chromeHeight)
        return min(natural, maxList)
    }
}

/// 新建会话归属选择：通用 / 项目（合同）/ 子项目（案件，按所属项目分组展示）。
/// macOS 以 popover 从归属 chip 弹出，iOS 用 sheet。
public struct ScopePickerSheet: View {
    public let projectOptions: [ScopeOption]
    public let caseOptions: [ScopeOption]
    public let selected: SessionScope
    public let onPick: (SessionScope) -> Void
    public var onCancel: (() -> Void)?
    /// 宿主窗口/屏幕可用高度（macOS 在点击 chip 时采样）；nil 表示不按屏幕夹紧。
    public var availableHeight: CGFloat?
    /// 弹窗主标题（聊天区空稿为「加载项目 / 案件」，已有会话为「切换项目（开启新对话）」）。
    public var headerTitle: String
    /// 可选辅助说明。
    public var headerSubtitle: String?

    @State private var search = ""
    @State private var hoveredRowID: String?
    @Environment(\.dismiss) private var dismiss

    public init(
        projectOptions: [ScopeOption],
        caseOptions: [ScopeOption],
        selected: SessionScope,
        onPick: @escaping (SessionScope) -> Void,
        onCancel: (() -> Void)? = nil,
        availableHeight: CGFloat? = nil,
        headerTitle: String = "加载项目 / 案件",
        headerSubtitle: String? = nil
    ) {
        self.projectOptions = projectOptions
        self.caseOptions = caseOptions
        self.selected = selected
        self.onPick = onPick
        self.onCancel = onCancel
        self.availableHeight = availableHeight
        self.headerTitle = headerTitle
        self.headerSubtitle = headerSubtitle
    }

    private var trimmedSearch: String {
        search.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var filteredProjects: [ScopeOption] {
        guard !trimmedSearch.isEmpty else { return projectOptions }
        return projectOptions.filter { $0.name.localizedCaseInsensitiveContains(trimmedSearch) }
    }

    private var filteredCases: [ScopeOption] {
        guard !trimmedSearch.isEmpty else { return caseOptions }
        return caseOptions.filter { $0.name.localizedCaseInsensitiveContains(trimmedSearch) }
    }

    /// 搜索词非空但项目、子项目都无匹配：给出明确空态（保留「通用对话」入口）。
    private var hasNoScopeMatches: Bool {
        !trimmedSearch.isEmpty && filteredProjects.isEmpty && filteredCases.isEmpty
    }

    /// 与列表实际渲染的行一一对应：「通用对话」固定 1 行 + 可解析 id 的项目/案件行，
    /// 外加 W32-05 无匹配空态 `scopeEmptyHint`（计入 1 行，实际高度由 `emptyHintHeight` 补足）。
    private var rowCount: Int {
        let projects = filteredProjects.filter { $0.contractId != nil }.count
        let cases = filteredCases.filter { Int($0.id.split(separator: ":").last ?? "") != nil }.count
        return 1 + projects + cases + (hasNoScopeMatches ? 1 : 0)
    }

    private var sectionCount: Int {
        (filteredProjects.isEmpty ? 0 : 1) + (filteredCases.isEmpty ? 0 : 1)
    }

    private var listViewportHeight: CGFloat {
        ScopePickerMetrics.listViewportHeight(
            rowCount: rowCount,
            sectionCount: sectionCount,
            hasEmptyHint: hasNoScopeMatches,
            availableHeight: availableHeight
        )
    }

    #if os(iOS)
    private var sheetHeight: CGFloat {
        ScopePickerMetrics.chromeHeight + listViewportHeight
    }
    #endif

    public var body: some View {
        VStack(spacing: 0) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(headerTitle)
                        .fachuanFont(.lead, weight: .semibold)
                        .foregroundStyle(FachuanColor.foreground)
                    if let headerSubtitle, !headerSubtitle.isEmpty {
                        Text(headerSubtitle)
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                Spacer()
                Button("取消") {
                    if let onCancel { onCancel() } else { dismiss() }
                }
                .buttonStyle(.plain)
                .fachuanFont(.small)
                .foregroundStyle(FachuanColor.mutedForeground)
            }
            .padding(.horizontal, FachuanSpacing.md)
            .padding(.vertical, 12)
            Divider().overlay(FachuanColor.border.opacity(0.6))
            HStack(spacing: 6) {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
                TextField("搜索项目 / 子项目", text: $search)
                    .textFieldStyle(.plain)
                    .fachuanFont(.small)
                if !search.isEmpty {
                    Button {
                        search = ""
                    } label: {
                        Image(systemName: "xmark.circle.fill")
                            .fachuanFont(.meta)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .accessibilityHidden(true)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("清空归属搜索")
                }
            }
            .padding(.horizontal, FachuanSpacing.sm)
            .frame(height: 28)
            .background(FachuanColor.sidebarHover.opacity(0.8), in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
            .padding(.horizontal, FachuanSpacing.md)
            .padding(.vertical, FachuanSpacing.sm)
            ScrollView {
                LazyVStack(alignment: .leading, spacing: ScopePickerMetrics.itemSpacing) {
                    scopeRow(
                        id: "chat",
                        scope: SessionScope.chat,
                        icon: "bubble.left",
                        subtitle: "通用对话",
                        detail: "不绑定任何项目"
                    )
                    if hasNoScopeMatches {
                        scopeEmptyHint
                    }
                    if !filteredProjects.isEmpty {
                        sectionTitle("项目（合同）")
                        ForEach(filteredProjects) { option in
                            if let id = option.contractId {
                                scopeRow(
                                    id: "contract:\(id)",
                                    scope: SessionScope(kind: .contract, refId: id, title: option.name),
                                    icon: "folder",
                                    subtitle: option.name,
                                    detail: "合同 #\(id)"
                                )
                            }
                        }
                    }
                    if !filteredCases.isEmpty {
                        sectionTitle("子项目（案件）")
                        ForEach(filteredCases) { option in
                            if let id = Int(option.id.split(separator: ":").last ?? "") {
                                scopeRow(
                                    id: "case:\(id)",
                                    scope: SessionScope(kind: .caseGroup, refId: id, title: option.name),
                                    icon: "folder.fill",
                                    subtitle: option.name,
                                    detail: "案件 #\(id)"
                                )
                            }
                        }
                    }
                }
                .padding(.horizontal, FachuanSpacing.sm)
                .padding(.bottom, ScopePickerMetrics.bottomPadding)
            }
            .frame(height: listViewportHeight)
        }
        .frame(width: ScopePickerMetrics.width)
        .background(FachuanColor.background)
        #if os(iOS)
        .presentationDetents([.height(sheetHeight)])
        #endif
    }

    /// 空匹配提示：回显搜索词 + 一条可执行出路（清空搜索），不是只有一行灰字。
    private var scopeEmptyHint: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("没有匹配的项目或子项目")
                .fachuanFont(.small, weight: .medium)
                .foregroundStyle(FachuanColor.foreground)
            Text("没有找到「\(trimmedSearch)」；试试更短的关键词，或清空搜索查看全部。")
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .fixedSize(horizontal: false, vertical: true)
            Button("清空搜索") {
                search = ""
            }
            .buttonStyle(.plain)
            .fachuanFont(.meta, weight: .medium)
            .foregroundStyle(FachuanColor.primary)
            .padding(.top, 2)
            .help("清空归属搜索并显示全部项目 / 子项目")
            .accessibilityLabel("清空归属搜索")
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.vertical, FachuanSpacing.sm)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func sectionTitle(_ text: String) -> some View {
        Text(text)
            .fachuanFont(.micro, weight: .medium)
            .foregroundStyle(FachuanColor.mutedForeground)
            .padding(.horizontal, FachuanSpacing.sm)
            .padding(.top, FachuanSpacing.md)
            .padding(.bottom, FachuanSpacing.xs)
    }

    private func scopeRow(
        id: String,
        scope: SessionScope,
        icon: String,
        subtitle: String,
        detail: String
    ) -> some View {
        let isCurrent = selected.kind == scope.kind && selected.refId == scope.refId
        return Button {
            onPick(scope)
            dismiss()
        } label: {
            HStack(spacing: FachuanSpacing.sm) {
                Image(systemName: icon)
                    .font(.system(size: 12, weight: .regular))
                    .foregroundStyle(isCurrent ? FachuanColor.foreground : FachuanColor.mutedForeground)
                    .frame(width: 18)
                    .accessibilityHidden(true)
                Text(subtitle)
                    .fachuanFont(.small, weight: isCurrent ? .medium : .regular)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Text(detail)
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
                Spacer(minLength: 0)
                if isCurrent {
                    Image(systemName: "checkmark")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(FachuanColor.primary)
                        .accessibilityHidden(true)
                }
            }
            .padding(.horizontal, FachuanSpacing.sm)
            .frame(height: ScopePickerMetrics.rowHeight)
            .contentShape(Rectangle())
        }
        .buttonStyle(FachuanRowButtonStyle(
            isSelected: isCurrent,
            isHovered: hoveredRowID == id,
            cornerRadius: FachuanRadius.card
        ))
        .onHover { hovering in
            if hovering { hoveredRowID = id }
            else if hoveredRowID == id { hoveredRowID = nil }
        }
        .accessibilityAddTraits(isCurrent ? .isSelected : [])
    }
}

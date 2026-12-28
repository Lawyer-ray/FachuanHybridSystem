// 侧栏顶部品牌标题（含搜索/任务图标按钮）、极简主导航列表（新建对话 / 任务中心 / 技能中心）与按需展开的嵌入式搜索栏。
import SwiftUI
import FachuanKit

/// 侧栏主导航激活态（macOS 在右侧画布直接切换「对话 / 任务中心 / 技能」）。
public enum SessionSidebarSection: Equatable, Sendable {
    case chat
    case taskCenter
    case skills
}

struct SessionSidebarNav: View {
    let selectedScope: SessionScope
    let scopeChipTitle: String
    let projectOptions: [ScopeOption]
    let caseOptions: [ScopeOption]
    let pendingCount: Int
    let runningCount: Int
    var intakeCount: Int = 0
    let skillsCount: Int
    var activeSection: SessionSidebarSection = .chat
    let isDebouncingQuery: Bool
    @Binding var query: String
    var searchFocused: FocusState<Bool>.Binding

    let onNewSession: (SessionScope) -> Void
    let onSelectScope: (SessionScope) -> Void
    let onOpenCommandPalette: () -> Void
    let onOpenTaskCenter: (() -> Void)?
    let onOpenSkills: (() -> Void)?

    private enum NavItem: Hashable {
        case newChat
        case taskCenter
        case skills
    }

    @State private var hoveredNav: NavItem?
    @State private var showInlineSearch = false
    @State private var hoveredSearchIcon = false
    @State private var hoveredPaletteIcon = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.fachuanTextScale) private var textScale

    /// 主导航行高：100% 34pt，160% 按几何曲线小步放大（不超过 42.5）。
    private var navRowHeight: CGFloat {
        FachuanGeometryScale.scaled(34, textScale: textScale)
    }

    private var navIconSize: CGFloat {
        FachuanGeometryScale.scaled(15, textScale: textScale)
    }

    private var inlineSearchVisible: Bool {
        showInlineSearch || !query.isEmpty || searchFocused.wrappedValue
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            brandHeader
            primaryNavList
            if inlineSearchVisible {
                recessedSearchField
            }
        }
        .padding(.bottom, inlineSearchVisible ? 2 : 6)
    }

    // MARK: - Brand Header（对齐 Codex / Antigravity：品牌名左 + 极简搜索图标右）

    private var brandHeader: some View {
        HStack(spacing: 8) {
            SquirrelPet(size: 18)
            Text("法穿")
                .fachuanFont(.lead, weight: .semibold)
                .foregroundStyle(FachuanColor.foreground)
            Spacer(minLength: 0)

            Button {
                if inlineSearchVisible && query.isEmpty {
                    FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.14)) {
                        showInlineSearch = false
                        searchFocused.wrappedValue = false
                    }
                } else {
                    FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.14)) {
                        showInlineSearch = true
                    }
                    searchFocused.wrappedValue = true
                }
            } label: {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 12.5, weight: .medium))
                    .foregroundStyle(inlineSearchVisible ? FachuanColor.foreground : FachuanColor.mutedForeground)
                    .frame(width: 26, height: 26)
                    .background(
                        (hoveredSearchIcon || inlineSearchVisible) ? FachuanColor.sidebarHover : Color.clear,
                        in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                    )
                    .contentShape(Rectangle())
                    .accessibilityHidden(true)
            }
            .buttonStyle(.plain)
            .fachuanInteractivePointer()
            .onHover { hoveredSearchIcon = $0 }
            .accessibilityLabel("搜索会话")
            .help("筛选侧栏会话（⌥⌘F）")

            Button(action: onOpenCommandPalette) {
                Image(systemName: "command")
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(width: 26, height: 26)
                    .background(
                        hoveredPaletteIcon ? FachuanColor.sidebarHover : Color.clear,
                        in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                    )
                    .contentShape(Rectangle())
                    .accessibilityHidden(true)
            }
            .buttonStyle(.plain)
            .fachuanInteractivePointer()
            .onHover { hoveredPaletteIcon = $0 }
            .accessibilityLabel("快速跳转命令面板")
            .help("命令面板与全局快速跳转（⌘K）")
        }
        .padding(.horizontal, 12)
        .padding(.top, 10)
        .padding(.bottom, 6)
    }

    /// 按需显示「任务中心」：仅在存在待处理、运行中任务、微信来件，或当前正停留在任务中心视图时呈现。
    static func shouldShowTaskCenterRow(
        pendingCount: Int,
        runningCount: Int,
        intakeCount: Int,
        activeSection: SessionSidebarSection
    ) -> Bool {
        pendingCount > 0 || runningCount > 0 || intakeCount > 0 || activeSection == .taskCenter
    }

    // MARK: - Primary Nav List（极简高频入口：新建对话 / 技能；任务中心按需浮现）

    private var primaryNavList: some View {
        VStack(spacing: 2) {
            newChatNavRow
            if let onOpenTaskCenter,
               Self.shouldShowTaskCenterRow(
                   pendingCount: pendingCount,
                   runningCount: runningCount,
                   intakeCount: intakeCount,
                   activeSection: activeSection
               ) {
                taskCenterNavRow(action: onOpenTaskCenter)
            }
            if let onOpenSkills {
                skillsNavRow(action: onOpenSkills)
            }
        }
        .padding(.horizontal, 8)
    }

    private var newChatNavRow: some View {
        Button {
            onNewSession(.chat)
        } label: {
            HStack(spacing: 8) {
                Image(systemName: "square.and.pencil")
                    .font(.system(size: navIconSize, weight: .medium))
                    .foregroundStyle(FachuanColor.foreground)
                    .frame(width: 18)
                    .accessibilityHidden(true)
                Text("新建对话")
                    .fachuanFont(.small, weight: .medium)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Spacer(minLength: 0)
                #if os(macOS)
                Text("⌘N")
                    .fachuanFont(.micro, weight: .medium)
                    .foregroundStyle(FachuanColor.mutedForeground)
                #endif
            }
            .padding(.horizontal, 8)
            .frame(height: navRowHeight)
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(FachuanRowButtonStyle(
            isHovered: hoveredNav == .newChat,
            cornerRadius: FachuanRadius.card
        ))
        .onHover { hovering in
            if hovering { hoveredNav = .newChat }
            else if hoveredNav == .newChat { hoveredNav = nil }
        }
        .help("新建对话（⌘N）；可在聊天输入栏随时关联项目或案件")
        .accessibilityLabel("新对话")
    }

    private func taskCenterNavRow(action: @escaping () -> Void) -> some View {
        let totalActive = pendingCount + runningCount
        let isSelected = activeSection == .taskCenter
        return Button(action: action) {
            HStack(spacing: 8) {
                Image(systemName: "tray")
                    .font(.system(size: navIconSize, weight: .medium))
                    .foregroundStyle(isSelected ? FachuanColor.foreground : FachuanColor.mutedForeground)
                    .frame(width: 18)
                    .accessibilityHidden(true)
                Text("任务中心")
                    .fachuanFont(.small, weight: isSelected ? .medium : .regular)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Spacer(minLength: 0)
                if totalActive > 0 {
                    let isPending = pendingCount > 0
                    Text("\(totalActive)")
                        .fachuanFont(.micro, weight: .semibold)
                        .foregroundStyle(isPending ? FachuanColor.statusYellowFg : FachuanColor.statusBlueFg)
                        .monospacedDigit()
                        .padding(.horizontal, 6)
                        .padding(.vertical, 1)
                        .background(
                            isPending ? FachuanColor.statusYellowBg : FachuanColor.statusBlueBg,
                            in: Capsule()
                        )
                }
            }
            .padding(.horizontal, 8)
            .frame(height: navRowHeight)
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(FachuanRowButtonStyle(
            isSelected: isSelected,
            isHovered: hoveredNav == .taskCenter,
            cornerRadius: FachuanRadius.card
        ))
        .onHover { hovering in
            if hovering { hoveredNav = .taskCenter }
            else if hoveredNav == .taskCenter { hoveredNav = nil }
        }
        .help("打开任务中心（⇧⌘T）")
        .accessibilityLabel(totalActive > 0 ? "任务中心，\(totalActive) 项待处理或运行中" : "任务中心")
    }

    private func skillsNavRow(action: @escaping () -> Void) -> some View {
        let isSelected = activeSection == .skills
        return Button(action: action) {
            HStack(spacing: 8) {
                Image(systemName: "sparkles")
                    .font(.system(size: navIconSize, weight: .medium))
                    .foregroundStyle(isSelected ? FachuanColor.foreground : FachuanColor.mutedForeground)
                    .frame(width: 18)
                    .accessibilityHidden(true)
                Text("技能与 MCP")
                    .fachuanFont(.small, weight: isSelected ? .medium : .regular)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Spacer(minLength: 0)
                if skillsCount > 0 {
                    Text("\(skillsCount)")
                        .fachuanFont(.micro, weight: .medium)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .monospacedDigit()
                }
            }
            .padding(.horizontal, 8)
            .frame(height: navRowHeight)
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(FachuanRowButtonStyle(
            isSelected: isSelected,
            isHovered: hoveredNav == .skills,
            cornerRadius: FachuanRadius.card
        ))
        .onHover { hovering in
            if hovering { hoveredNav = .skills }
            else if hoveredNav == .skills { hoveredNav = nil }
        }
        .help("管理已启用的法律技能")
        .accessibilityLabel(skillsCount > 0 ? "技能，已启用 \(skillsCount) 项" : "技能")
    }

    // MARK: - 按需展开的嵌入式搜索框（仅点 🔍 或按 ⌥⌘F 时出现）

    private var recessedSearchField: some View {
        let isFocused = searchFocused.wrappedValue
        let shape = RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)

        return HStack(spacing: 6) {
            Image(systemName: "magnifyingglass")
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityHidden(true)
            TextField("搜索会话", text: $query)
                .textFieldStyle(.plain)
                .fachuanFont(.small)
                .foregroundStyle(FachuanColor.foreground)
                .focused(searchFocused)
            if isDebouncingQuery {
                ProgressView()
                    .controlSize(.mini)
                    .accessibilityLabel("搜索中")
            }
            Button {
                query = ""
                FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.14)) {
                    showInlineSearch = false
                    searchFocused.wrappedValue = false
                }
            } label: {
                Image(systemName: "xmark.circle.fill")
                    .fachuanFont(.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("清空搜索")
        }
        .padding(.horizontal, 8)
        .frame(height: FachuanGeometryScale.scaled(30, textScale: textScale))
        .background(FachuanColor.sidebarHover.opacity(0.8), in: shape)
        .overlay(
            shape.strokeBorder(
                isFocused ? FachuanColor.borderStrong.opacity(0.65) : FachuanColor.border.opacity(0.4),
                lineWidth: isFocused ? 1 : 0.5
            )
        )
        .padding(.horizontal, 8)
        .padding(.top, 6)
        .padding(.bottom, 4)
    }
}

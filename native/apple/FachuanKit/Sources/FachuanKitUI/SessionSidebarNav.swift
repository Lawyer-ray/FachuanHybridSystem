// 侧栏顶部品牌标题、结构化主导航列表（新建对话 / 搜索对话 / 任务中心 / 技能中心）与嵌入式搜索栏。
import SwiftUI
import FachuanKit
#if os(macOS)
import AppKit
#endif

struct SessionSidebarNav: View {
    let selectedScope: SessionScope
    let scopeChipTitle: String
    let projectOptions: [ScopeOption]
    let caseOptions: [ScopeOption]
    let pendingCount: Int
    let runningCount: Int
    let skillsCount: Int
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
        case scopeChip
        case searchPalette
        case taskCenter
        case skills
    }

    @State private var hoveredNav: NavItem?
    @State private var showScopePicker = false
    @State private var scopePickerAvailableHeight: CGFloat?

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            brandHeader
            primaryNavList
            recessedSearchField
        }
    }

    // MARK: - Brand Header

    private var brandHeader: some View {
        HStack(spacing: 8) {
            SquirrelPet(size: 20)
            HStack(alignment: .firstTextBaseline, spacing: 5) {
                Text("法穿")
                    .fachuanFont(.lead, weight: .semibold)
                    .foregroundStyle(FachuanColor.foreground)
                Text("AI 助手")
                    .fachuanFont(.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 12)
        .padding(.top, 10)
        .padding(.bottom, 6)
    }

    // MARK: - Primary Nav List

    private var primaryNavList: some View {
        VStack(spacing: 2) {
            newChatNavRow
            searchPaletteNavRow
            if let onOpenTaskCenter {
                taskCenterNavRow(action: onOpenTaskCenter)
            }
            if let onOpenSkills {
                skillsNavRow(action: onOpenSkills)
            }
        }
        .padding(.horizontal, 8)
    }

    private var newChatNavRow: some View {
        HStack(spacing: 4) {
            Button {
                onNewSession(selectedScope)
            } label: {
                HStack(spacing: 8) {
                    Image(systemName: "square.and.pencil")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(FachuanColor.foreground)
                        .frame(width: 18)
                        .accessibilityHidden(true)
                    Text("新建对话")
                        .fachuanFont(.small, weight: .medium)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                    Spacer(minLength: 0)
                }
                .padding(.horizontal, 8)
                .frame(height: 30)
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
            .help("在「\(scopeChipTitle)」新建会话")
            .accessibilityLabel("新对话")

            scopeChip
        }
    }

    private var scopeChip: some View {
        Button {
            // 在弹窗打开前记录宿主窗口/屏幕可用高度，避免 popover 自身成为 keyWindow 后量到自己。
            #if os(macOS)
            let window = NSApp.keyWindow ?? NSApp.mainWindow
            let windowHeight = window?.contentLayoutRect.height
            let screenHeight = (window?.screen ?? NSScreen.main)?.visibleFrame.height
            scopePickerAvailableHeight = [windowHeight, screenHeight].compactMap { $0 }.min()
            #endif
            showScopePicker = true
        } label: {
            HStack(spacing: 3) {
                Image(systemName: scopeIcon(selectedScope.kind))
                    .font(.system(size: 10, weight: .medium))
                    .accessibilityHidden(true)
                Text(scopeChipTitle)
                    .fachuanFont(.micro, weight: .medium)
                    .lineLimit(1)
                Image(systemName: "chevron.down")
                    .font(.system(size: 8, weight: .semibold))
                    .accessibilityHidden(true)
            }
            .foregroundStyle(
                hoveredNav == .scopeChip ? FachuanColor.foreground : FachuanColor.mutedForeground
            )
            .padding(.horizontal, 8)
            .frame(height: 24)
            .frame(maxWidth: 112)
            .background(
                hoveredNav == .scopeChip ? FachuanColor.sidebarActive : FachuanColor.sidebarHover.opacity(0.85),
                in: Capsule()
            )
            .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .onHover { hovering in
            if hovering { hoveredNav = .scopeChip }
            else if hoveredNav == .scopeChip { hoveredNav = nil }
        }
        .accessibilityLabel("新会话归属：\(scopeChipTitle)")
        .help("新会话归属：\(scopeChipTitle)。点击切换 通用 / 项目 / 子项目")
        #if os(macOS)
        .popover(isPresented: $showScopePicker, arrowEdge: .top) { scopePickerSheet }
        #else
        .sheet(isPresented: $showScopePicker) { scopePickerSheet }
        #endif
    }

    private var scopePickerSheet: some View {
        ScopePickerSheet(
            projectOptions: projectOptions,
            caseOptions: caseOptions,
            selected: selectedScope,
            onPick: { scope in
                showScopePicker = false
                onSelectScope(scope)
            },
            onCancel: { showScopePicker = false },
            availableHeight: scopePickerAvailableHeight
        )
    }

    private var searchPaletteNavRow: some View {
        Button {
            onOpenCommandPalette()
        } label: {
            HStack(spacing: 8) {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(width: 18)
                    .accessibilityHidden(true)
                Text("搜索对话")
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Spacer(minLength: 0)
                #if os(macOS)
                Text("⌘K")
                    .fachuanFont(.micro, weight: .medium)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(.horizontal, 5)
                    .padding(.vertical, 2)
                    .background(
                        FachuanColor.muted,
                        in: RoundedRectangle(cornerRadius: FachuanRadius.tag, style: .continuous)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: FachuanRadius.tag, style: .continuous)
                            .strokeBorder(FachuanColor.border.opacity(0.65), lineWidth: 0.5)
                    )
                #endif
            }
            .padding(.horizontal, 8)
            .frame(height: 30)
            .contentShape(Rectangle())
        }
        .buttonStyle(FachuanRowButtonStyle(
            isHovered: hoveredNav == .searchPalette,
            cornerRadius: FachuanRadius.card
        ))
        .onHover { hovering in
            if hovering { hoveredNav = .searchPalette }
            else if hoveredNav == .searchPalette { hoveredNav = nil }
        }
        .help("快速搜索会话、案件、合同与动作（⌘K）")
        .accessibilityLabel("搜索对话")
    }

    private func taskCenterNavRow(action: @escaping () -> Void) -> some View {
        let activeCount = pendingCount + runningCount
        let badgeBg = pendingCount > 0 ? FachuanColor.statusYellowBg : FachuanColor.statusBlueBg
        let badgeFg = pendingCount > 0 ? FachuanColor.statusYellowFg : FachuanColor.statusBlueFg

        return Button(action: action) {
            HStack(spacing: 8) {
                Image(systemName: "tray.full")
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(width: 18)
                    .accessibilityHidden(true)
                Text("任务中心")
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Spacer(minLength: 0)
                if activeCount > 0 {
                    Text("\(activeCount)")
                        .fachuanFont(.micro, weight: .semibold)
                        .foregroundStyle(badgeFg)
                        .monospacedDigit()
                        .padding(.horizontal, 6)
                        .padding(.vertical, 1)
                        .background(badgeBg, in: Capsule())
                }
            }
            .padding(.horizontal, 8)
            .frame(height: 30)
            .contentShape(Rectangle())
        }
        .buttonStyle(FachuanRowButtonStyle(
            isHovered: hoveredNav == .taskCenter,
            cornerRadius: FachuanRadius.card
        ))
        .onHover { hovering in
            if hovering { hoveredNav = .taskCenter }
            else if hoveredNav == .taskCenter { hoveredNav = nil }
        }
        .help("打开任务中心：查看待处理审批与后台运行任务")
        .accessibilityLabel(activeCount > 0 ? "任务中心，\(activeCount) 项进行中或待处理" : "任务中心")
    }

    private func skillsNavRow(action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 8) {
                Image(systemName: "sparkles")
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(width: 18)
                    .accessibilityHidden(true)
                Text("技能中心")
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Spacer(minLength: 0)
                if skillsCount > 0 {
                    Text("\(skillsCount)")
                        .fachuanFont(.micro, weight: .semibold)
                        .foregroundStyle(FachuanColor.accentPillFg)
                        .monospacedDigit()
                        .padding(.horizontal, 6)
                        .padding(.vertical, 1)
                        .background(FachuanColor.accentPillBg, in: Capsule())
                }
            }
            .padding(.horizontal, 8)
            .frame(height: 30)
            .contentShape(Rectangle())
        }
        .buttonStyle(FachuanRowButtonStyle(
            isHovered: hoveredNav == .skills,
            cornerRadius: FachuanRadius.card
        ))
        .onHover { hovering in
            if hovering { hoveredNav = .skills }
            else if hoveredNav == .skills { hoveredNav = nil }
        }
        .help("浏览与管理 AI 技能")
        .accessibilityLabel(skillsCount > 0 ? "技能中心，\(skillsCount) 项技能" : "技能中心")
    }

    // MARK: - Sleek Recessed Inline Search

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
            if query.isEmpty {
                #if os(macOS)
                Text("⌥⌘F")
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                #endif
            } else {
                if isDebouncingQuery {
                    ProgressView()
                        .controlSize(.mini)
                        .accessibilityLabel("搜索中")
                }
                Button {
                    query = ""
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .fachuanFont(.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("清空搜索")
            }
        }
        .padding(.horizontal, 8)
        .frame(height: 28)
        .background(FachuanColor.sidebarHover.opacity(0.8), in: shape)
        .overlay(
            shape.strokeBorder(
                isFocused ? FachuanColor.borderStrong.opacity(0.65) : FachuanColor.border.opacity(0.4),
                lineWidth: isFocused ? 1 : 0.5
            )
        )
        .padding(.horizontal, 8)
        .padding(.top, 6)
        .padding(.bottom, 8)
    }

    private func scopeIcon(_ kind: SessionScope.Kind) -> String {
        switch kind {
        case .chat: return "bubble.left"
        case .contract: return "folder"
        case .caseGroup: return "folder.fill.badge.person.crop"
        }
    }
}

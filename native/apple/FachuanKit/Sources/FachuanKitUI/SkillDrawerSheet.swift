// 技能与 MCP 统一管理工作区（静谧编辑风）：
// - 顶部干净分段切换「技能 ｜ MCP 服务」，在一个主画布内统一管理个人/团队/所内技能与本地/外部 MCP 服务；
// - 本地法穿 MCP 默认自动懒加载、只读透明呈现；外部 MCP 支持远程 HTTP/SSE 配置、测活、工具预览与「默认审批 ↔ 放开全部权限」一键切换。
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit
#if os(macOS)
import AppKit
#endif

/// 统一「技能与 MCP」页面的子页标签。
public enum CapabilitiesTab: String, CaseIterable, Equatable, Sendable {
    case skills
    case mcp
}

public struct SkillDrawerSheet: View {
    public let skills: [SkillOut]
    /// 是否作为 macOS 右侧主画布内嵌视图展示（false 时保留 iOS NavigationStack 抽屉壳）。
    public let isEmbedded: Bool
    /// 内嵌模式下「返回对话」回调。
    public let onClose: (() -> Void)?
    /// 开关回调：(技能 key, 新的启用态)。用 `key` 而不是 `name`——同名条目分属不同层。
    public let onToggle: (String, Bool) -> Void
    /// 新建/安装自定义技能回调（POST /api/v1/agent/skills）。
    public let onCreateSkill: ((SkillCreateRequest) async throws -> SkillOut)?
    /// 删除个人技能回调（DELETE /api/v1/agent/skills/{key}）。
    public let onDeleteSkill: ((String) async throws -> Void)?
    /// 统一工作区的 MCP 服务状态与操作切片（缺省为空切片，向后兼容旧构造）。
    public let mcp: BotMcpSlice

    @Environment(\.dismiss) var dismiss
    @Environment(\.accessibilityReduceMotion) var reduceMotion
    @Environment(\.colorScheme) var colorScheme

    @State var activeTab: CapabilitiesTab = .skills
    @State var searchText = ""
    @State var selectedScope: String = "all"
    @State var hoveredKey: String?
    @State var isBackHovered = false
    @State var showBuiltinSkills = false
    @State var isBuiltinToggleHovered = false

    // 技能安装 / 新建 / 删除交互态
    @State var showEditorSheet = false
    @State var editorDraft = ParsedSkillDraft(name: "", title: "", description: "", body: "")
    @State var importErrorMessage: String?
    @State var installBannerMessage: String?
    @State var deletingSkill: SkillOut?
    @State var showIOSFileImporter = false

    // MCP 添加 / 编辑 / 测活 / 删除交互态
    @State var showMcpEditor = false
    @State var editingMcpServer: ExternalMcpServerOut?
    @State var deletingMcpServer: ExternalMcpServerOut?
    @State var probingMcpIDs: Set<String> = []
    @State var updatingMcpApprovalIDs: Set<String> = []
    @State var isUpdatingGlobalApproval = false
    @State var isRefreshingMcp = false

    public init(
        skills: [SkillOut],
        isEmbedded: Bool = false,
        onClose: (() -> Void)? = nil,
        onToggle: @escaping (String, Bool) -> Void,
        onCreateSkill: ((SkillCreateRequest) async throws -> SkillOut)? = nil,
        onDeleteSkill: ((String) async throws -> Void)? = nil,
        mcp: BotMcpSlice = BotMcpSlice()
    ) {
        self.skills = skills
        self.isEmbedded = isEmbedded
        self.onClose = onClose
        self.onToggle = onToggle
        self.onCreateSkill = onCreateSkill
        self.onDeleteSkill = onDeleteSkill
        self.mcp = mcp
    }

    /// 作用域 → 中文标签（与后端 `constants.SCOPE_LABELS` / Web `SKILL_SCOPE_LABELS` 同口径）。
    public static func scopeLabel(_ scope: String) -> String {
        switch scope {
        case "builtin": return "系统"
        case "lawyer": return "我的"
        case "team": return "团队"
        case "law_firm": return "所内"
        default: return scope
        }
    }

    /// 为纯英文内置 slug 提供直观的中文法律能力标题；已有自定义中文标题时原样保留。
    public static func displayTitle(for skill: SkillOut) -> String {
        let rawTitle = skill.title.trimmingCharacters(in: .whitespacesAndNewlines)
        let rawName = skill.name.trimmingCharacters(in: .whitespacesAndNewlines)
        if !rawTitle.isEmpty && rawTitle != rawName {
            return rawTitle
        }
        switch rawName.lowercased() {
        case "deadline-queries": return "期限与排期查询"
        case "list-projection": return "台账汇总与统计"
        case "materials-parsing": return "案卷材料解析"
        case "web-research": return "法规与公开检索"
        case "contract-review": return "合同条款审查"
        case "case-brief": return "案情摘要整理"
        default:
            return rawTitle.isEmpty ? rawName : rawTitle
        }
    }

    /// 按技能语义映射克制的单色 SF Symbol。
    public static func displayIcon(for skill: SkillOut) -> String {
        switch skill.name.lowercased() {
        case "deadline-queries": return "calendar.badge.clock"
        case "list-projection": return "tablecells"
        case "materials-parsing": return "doc.text.magnifyingglass"
        case "web-research": return "globe"
        case "contract-review": return "doc.badge.gearshape"
        case "case-brief": return "text.document"
        default: return "sparkles"
        }
    }

    var customSkills: [SkillOut] {
        skills.filter { $0.scope != "builtin" }
    }

    var builtinSkills: [SkillOut] {
        skills.filter { $0.scope == "builtin" }
    }

    var availableCustomScopes: [String] {
        let order = ["lawyer", "team", "law_firm"]
        let present = Set(customSkills.map(\.scope))
        let ordered = order.filter { present.contains($0) }
        let extras = present.subtracting(order).sorted()
        return ordered + extras
    }

    var enabledCustomCount: Int {
        customSkills.filter { $0.enabled && $0.effective }.count
    }

    var enabledExternalMcpCount: Int {
        mcp.overview.externalServers.filter(\.enabled).count
    }

    func matchesSearch(_ skill: SkillOut) -> Bool {
        let query = searchText.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !query.isEmpty else { return true }
        let title = Self.displayTitle(for: skill).lowercased()
        return title.contains(query)
            || skill.name.lowercased().contains(query)
            || skill.description.lowercased().contains(query)
            || Self.scopeLabel(skill.scope).lowercased().contains(query)
    }

    var filteredCustomSkills: [SkillOut] {
        customSkills.filter { skill in
            if selectedScope != "all", skill.scope != selectedScope {
                return false
            }
            return matchesSearch(skill)
        }
    }

    var filteredBuiltinSkills: [SkillOut] {
        builtinSkills.filter { matchesSearch($0) }
    }

    var isSearching: Bool {
        !searchText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    public var body: some View {
        Group {
            if isEmbedded {
                mainCanvas
            } else {
                NavigationStack {
                    mainCanvas
                        .navigationTitle("技能与 MCP")
                        #if os(iOS)
                        .navigationBarTitleDisplayMode(.inline)
                        #endif
                        .toolbar {
                            ToolbarItem(placement: .confirmationAction) {
                                Button("完成") { dismiss() }
                            }
                        }
                }
            }
        }
        .sheet(isPresented: $showEditorSheet) {
            SkillInstallSheet(
                initialDraft: editorDraft,
                onPickAnotherFile: onCreateSkill != nil ? { pickLocalSkillFile() } : nil,
                onInstall: { request in
                    guard let onCreateSkill else {
                        throw FachuanAPIError.network("当前环境不支持安装技能")
                    }
                    let created = try await onCreateSkill(request)
                    installBannerMessage = "已安装技能「\(Self.displayTitle(for: created))」，输入 /skill:\(created.name) 即可调用"
                }
            )
        }
        #if os(iOS)
        .sheet(isPresented: $showMcpEditor) {
            McpServerEditorSheet(
                existing: editingMcpServer,
                canManageFirm: mcp.overview.canManageFirm,
                onSave: { submission in
                    try await saveMcpSubmission(submission)
                }
            )
        }
        #else
        .overlay {
            if showMcpEditor {
                ZStack {
                    Color.black.opacity(colorScheme == .dark ? 0.36 : 0.16)
                        .ignoresSafeArea()
                        .contentShape(Rectangle())
                        .onTapGesture {
                            showMcpEditor = false
                        }
                        .accessibilityLabel("关闭编辑器")
                        .accessibilityAddTraits(.isButton)

                    McpServerEditorSheet(
                        existing: editingMcpServer,
                        canManageFirm: mcp.overview.canManageFirm,
                        onSave: { submission in
                            try await saveMcpSubmission(submission)
                        },
                        onDismiss: {
                            showMcpEditor = false
                        }
                    )
                    .background {
                        Color.clear
                            .contentShape(Rectangle())
                            .onTapGesture {}
                    }
                    .fachuanFloatingCard(cornerRadius: FachuanRadius.panel)
                    .padding(24)
                }
                .transition(.opacity)
                .zIndex(60)
            }
        }
        #endif
        #if os(iOS)
        .fileImporter(
            isPresented: $showIOSFileImporter,
            allowedContentTypes: [.plainText, .folder],
            allowsMultipleSelection: false
        ) { result in
            switch result {
            case .success(let urls):
                if let url = urls.first {
                    loadSkillURL(url)
                }
            case .failure(let error):
                importErrorMessage = error.localizedDescription
            }
        }
        #endif
        .alert("删除该技能？", isPresented: Binding(
            get: { deletingSkill != nil },
            set: { if !$0 { deletingSkill = nil } }
        ), presenting: deletingSkill) { skill in
            Button("删除", role: .destructive) {
                let key = skill.key
                let title = Self.displayTitle(for: skill)
                deletingSkill = nil
                Task {
                    do {
                        try await onDeleteSkill?(key)
                        installBannerMessage = "已移除技能「\(title)」"
                    } catch {
                        importErrorMessage = error.localizedDescription
                    }
                }
            }
            Button("取消", role: .cancel) {}
        } message: { skill in
            Text("将永久删除你的个人技能「\(Self.displayTitle(for: skill))」（/skill:\(skill.name)），不可恢复。")
        }
        .alert("删除该外部 MCP 服务？", isPresented: Binding(
            get: { deletingMcpServer != nil },
            set: { if !$0 { deletingMcpServer = nil } }
        ), presenting: deletingMcpServer) { server in
            Button("删除", role: .destructive) {
                let id = server.id
                let title = server.title
                deletingMcpServer = nil
                Task {
                    do {
                        try await mcp.onDelete?(id)
                        installBannerMessage = "已移除外部 MCP「\(title)」"
                    } catch {
                        importErrorMessage = error.localizedDescription
                    }
                }
            }
            Button("取消", role: .cancel) {}
        } message: { server in
            Text("将永久移除外部 MCP「\(server.title)」（\(server.url)）及其加密保存的鉴权密钥，不可恢复。")
        }
        .task {
            if mcp.overview.builtinServers.isEmpty, let refresh = mcp.onRefresh {
                await refresh()
            }
        }
    }

    private var mainCanvas: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                headerBlock
                if let importErrorMessage {
                    statusNoticeBanner(text: importErrorMessage, isError: true) {
                        self.importErrorMessage = nil
                    }
                } else if let installBannerMessage {
                    statusNoticeBanner(text: installBannerMessage, isError: false) {
                        self.installBannerMessage = nil
                    }
                }

                switch activeTab {
                case .skills:
                    skillsTabContent
                case .mcp:
                    McpServersSectionView(
                        overview: mcp.overview,
                        globalApprovalMode: mcp.globalApprovalMode,
                        isUpdatingGlobalApproval: isUpdatingGlobalApproval,
                        canSetGlobalApproval: mcp.onSetGlobalApprovalMode != nil,
                        canCreate: mcp.onCreate != nil,
                        canUpdate: mcp.onUpdate != nil,
                        canToggle: mcp.onToggle != nil,
                        canProbe: mcp.onProbe != nil,
                        canDelete: mcp.onDelete != nil,
                        onSetGlobalApprovalMode: { mode in handleSetGlobalApprovalMode(mode) },
                        onAddNew: { openMcpEditor(for: nil) },
                        onEdit: { openMcpEditor(for: $0) },
                        onToggle: { server, enabled in handleToggleMcp(server, enabled: enabled) },
                        onChangeApprovalMode: { server, mode in handleChangeMcpApproval(server, mode: mode) },
                        onProbe: { server in handleProbeMcp(server) },
                        onDelete: { server in deletingMcpServer = server },
                        probingIDs: probingMcpIDs,
                        updatingApprovalIDs: updatingMcpApprovalIDs
                    )
                }
            }
            .frame(maxWidth: 740, alignment: .leading)
            .padding(.horizontal, isEmbedded ? 44 : FachuanSpacing.lg)
            .padding(.top, isEmbedded ? 32 : FachuanSpacing.lg)
            .padding(.bottom, 52)
            .frame(maxWidth: .infinity, alignment: .center)
        }
        .scrollIndicators(.never)
        .background(FachuanColor.background.ignoresSafeArea())
    }

    @ViewBuilder
    private var skillsTabContent: some View {
        if !customSkills.isEmpty && (availableCustomScopes.count > 1 || customSkills.count >= 4) {
            filterToolbar
        }

        if customSkills.isEmpty {
            customSkillsEmptyCard
        } else if filteredCustomSkills.isEmpty {
            noMatchView
        } else {
            skillList(filteredCustomSkills, allowsDelete: onDeleteSkill != nil)
        }

        if !builtinSkills.isEmpty {
            builtinDisclosureSection
        }
    }

    // MARK: - Editorial Header + Segmented Switcher

    private var headerBlock: some View {
        VStack(alignment: .leading, spacing: 12) {
            if isEmbedded, let onClose {
                Button(action: onClose) {
                    HStack(spacing: 5) {
                        Image(systemName: "arrow.left")
                            .font(.system(size: 11, weight: .medium))
                            .accessibilityHidden(true)
                        Text("返回对话")
                            .fachuanFont(.small, weight: .medium)
                    }
                    .foregroundStyle(isBackHovered ? FachuanColor.foreground : FachuanColor.mutedForeground)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 4)
                    .background(
                        isBackHovered ? FachuanColor.muted : Color.clear,
                        in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                    )
                    .contentShape(RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
                }
                .buttonStyle(.plain)
                .fachuanInteractivePointer()
                .padding(.leading, -8)
                #if os(macOS)
                .onHover { isBackHovered = $0 }
                .animation(FachuanMotion.animation(.easeOut(duration: 0.12), reduceMotion: reduceMotion), value: isBackHovered)
                #endif
                .help("返回当前对话（Esc）")
            }

            HStack(alignment: .center, spacing: 12) {
                Text("技能与 MCP")
                    .fachuanFont(isEmbedded ? .hero : .title, weight: .semibold)
                    .foregroundStyle(FachuanColor.foreground)

                Spacer(minLength: 12)

                headerPrimaryActions
            }

            tabBar

            Text(activeTab == .skills
                 ? "加载并管理你的专属法律技能（兼容标准 SKILL.md 文件或文件夹）。启用后对话将按场景自动调用，也可输入 / 主动唤出。"
                 : "内置法穿本地 MCP 已开启自动懒加载；在此可自由配置外部远程 MCP 服务，并按单个服务控制默认审批或放开全部权限。")
                .fachuanFont(.body)
                .foregroundStyle(FachuanColor.mutedForeground)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private var tabBar: some View {
        HStack(spacing: 4) {
            tabPill(
                tab: .skills,
                icon: "sparkles",
                label: "技能",
                badge: customSkills.isEmpty ? nil : "\(enabledCustomCount)/\(customSkills.count)"
            )
            tabPill(
                tab: .mcp,
                icon: "network",
                label: "MCP 服务",
                badge: mcp.overview.externalServers.isEmpty ? "内置就绪" : "+\(enabledExternalMcpCount)"
            )
        }
        .padding(3)
        .background(FachuanColor.muted.opacity(0.75), in: RoundedRectangle(cornerRadius: FachuanRadius.card + 2, style: .continuous))
    }

    private func tabPill(tab: CapabilitiesTab, icon: String, label: String, badge: String?) -> some View {
        let selected = activeTab == tab
        return Button {
            FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.14)) {
                activeTab = tab
                importErrorMessage = nil
            }
        } label: {
            HStack(spacing: 6) {
                Image(systemName: icon)
                    .font(.system(size: 11.5, weight: .medium))
                    .accessibilityHidden(true)
                Text(label)
                    .fachuanFont(.small, weight: selected ? .semibold : .medium)
                if let badge {
                    Text(badge)
                        .fachuanFont(.micro, weight: .medium)
                        .monospacedDigit()
                        .foregroundStyle(selected ? FachuanColor.foreground.opacity(0.75) : FachuanColor.mutedForeground)
                        .padding(.horizontal, 5.5)
                        .padding(.vertical, 1)
                        .background(
                            selected ? FachuanColor.muted : FachuanColor.background.opacity(0.7),
                            in: Capsule()
                        )
                }
            }
            .foregroundStyle(selected ? FachuanColor.foreground : FachuanColor.mutedForeground)
            .padding(.horizontal, 12)
            .frame(height: 30)
            .background(
                selected ? FachuanColor.card : Color.clear,
                in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
            )
            .shadow(color: Color.black.opacity(selected ? (colorScheme == .dark ? 0.25 : 0.06) : 0), radius: 3, y: 1)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .fachuanInteractivePointer()
    }

    @ViewBuilder
    private var headerPrimaryActions: some View {
        switch activeTab {
        case .skills:
            if onCreateSkill != nil {
                HStack(spacing: 8) {
                    Button { pickLocalSkillFile() } label: {
                        HStack(spacing: 5) {
                            Image(systemName: "square.and.arrow.down")
                                .font(.system(size: 11, weight: .medium))
                                .accessibilityHidden(true)
                            Text("导入本地技能…")
                                .fachuanFont(.small, weight: .medium)
                        }
                        .foregroundStyle(FachuanColor.foreground)
                        .padding(.horizontal, 11)
                        .frame(height: 30)
                        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                                .strokeBorder(FachuanColor.border, lineWidth: 0.75)
                        )
                    }
                    .buttonStyle(.plain)
                    .fachuanInteractivePointer()
                    .help("从本机选择 SKILL.md 文件或包含 SKILL.md 的技能文件夹")

                    Button { openBlankSkillEditor() } label: {
                        HStack(spacing: 5) {
                            Image(systemName: "plus")
                                .font(.system(size: 11, weight: .semibold))
                                .accessibilityHidden(true)
                            Text("新建技能")
                                .fachuanFont(.small, weight: .medium)
                        }
                        .foregroundStyle(FachuanColor.primaryForeground)
                        .padding(.horizontal, 12)
                        .frame(height: 30)
                        .background(FachuanColor.primary, in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
                    }
                    .buttonStyle(.plain)
                    .fachuanInteractivePointer()
                    .help("新建你的个人法律技能")

                    SkillEditorActionHost(
                        onCreateSkill: onCreateSkill,
                        onSaved: { installBannerMessage = "已安装技能「\(Self.displayTitle(for: $0))」，输入 /skill:\($0.name) 即可调用" }
                    )
                }
            }
        case .mcp:
            HStack(spacing: 8) {
                if let refresh = mcp.onRefresh {
                    Button {
                        guard !isRefreshingMcp else { return }
                        isRefreshingMcp = true
                        Task {
                            await refresh()
                            await MainActor.run { isRefreshingMcp = false }
                        }
                    } label: {
                        HStack(spacing: 5) {
                            if isRefreshingMcp {
                                ProgressView().controlSize(.mini)
                            } else {
                                Image(systemName: "arrow.clockwise")
                                    .font(.system(size: 11, weight: .medium))
                                    .accessibilityHidden(true)
                            }
                            Text("刷新")
                                .fachuanFont(.small, weight: .medium)
                        }
                        .foregroundStyle(FachuanColor.foreground)
                        .padding(.horizontal, 11)
                        .frame(height: 30)
                        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                                .strokeBorder(FachuanColor.border, lineWidth: 0.75)
                        )
                    }
                    .buttonStyle(.plain)
                    .disabled(isRefreshingMcp)
                    .fachuanInteractivePointer()
                }

                if mcp.onCreate != nil {
                    Button { openMcpEditor(for: nil) } label: {
                        HStack(spacing: 5) {
                            Image(systemName: "plus")
                                .font(.system(size: 11, weight: .semibold))
                                .accessibilityHidden(true)
                            Text("添加外部 MCP")
                                .fachuanFont(.small, weight: .medium)
                        }
                        .foregroundStyle(FachuanColor.primaryForeground)
                        .padding(.horizontal, 12)
                        .frame(height: 30)
                        .background(FachuanColor.primary, in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
                    }
                    .buttonStyle(.plain)
                    .fachuanInteractivePointer()
                    .help("配置新的外部 Streamable HTTP / SSE MCP 服务")
                }
            }
        }
    }

    private func statusNoticeBanner(text: String, isError: Bool, onDismiss: @escaping () -> Void) -> some View {
        HStack(spacing: 8) {
            Image(systemName: isError ? "exclamationmark.triangle.fill" : "checkmark.circle.fill")
                .font(.system(size: 12))
                .foregroundStyle(isError ? FachuanColor.statusRedFg : FachuanColor.statusGreenFg)
                .accessibilityHidden(true)
            Text(text)
                .fachuanFont(.small)
                .foregroundStyle(isError ? FachuanColor.statusRedFg : FachuanColor.statusGreenFg)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 8)
            Button(action: onDismiss) {
                Image(systemName: "xmark")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(width: 22, height: 22)
                    .accessibilityHidden(true)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("关闭提示")
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 9)
        .background(
            isError ? FachuanColor.statusRedBg : FachuanColor.statusGreenBg,
            in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
        )
    }

    // MARK: - Empty State for User Skills

    private var customSkillsEmptyCard: some View {
        VStack(spacing: 12) {
            ZStack {
                Circle()
                    .fill(FachuanColor.muted)
                    .frame(width: 44, height: 44)
                Image(systemName: "sparkles")
                    .font(.system(size: 17, weight: .regular))
                    .foregroundStyle(FachuanColor.foreground)
                    .accessibilityHidden(true)
            }
            Text("还没有安装自定义技能")
                .fachuanFont(.lead, weight: .medium)
                .foregroundStyle(FachuanColor.foreground)
            Text("你可以从本地导入标准 SKILL.md（如合同审查规范、起诉状模板、类案检索流程），或直接新建一条专属技能。")
                .fachuanFont(.small)
                .foregroundStyle(FachuanColor.mutedForeground)
                .multilineTextAlignment(.center)
                .frame(maxWidth: 420)
                .fixedSize(horizontal: false, vertical: true)
            if onCreateSkill != nil {
                HStack(spacing: 10) {
                    Button { pickLocalSkillFile() } label: {
                        HStack(spacing: 5) {
                            Image(systemName: "square.and.arrow.down")
                                .font(.system(size: 11, weight: .medium))
                                .accessibilityHidden(true)
                            Text("从本地导入 SKILL.md…")
                                .fachuanFont(.small, weight: .medium)
                        }
                        .foregroundStyle(FachuanColor.primaryForeground)
                        .padding(.horizontal, 14)
                        .frame(height: 32)
                        .background(FachuanColor.primary, in: Capsule())
                    }
                    .buttonStyle(.plain)
                    .fachuanInteractivePointer()

                    Button { openBlankSkillEditor() } label: {
                        Text("手动新建")
                            .fachuanFont(.small, weight: .medium)
                            .foregroundStyle(FachuanColor.foreground)
                            .padding(.horizontal, 14)
                            .frame(height: 32)
                            .background(FachuanColor.card, in: Capsule())
                            .overlay(Capsule().strokeBorder(FachuanColor.border, lineWidth: 0.75))
                    }
                    .buttonStyle(.plain)
                    .fachuanInteractivePointer()
                }
                .padding(.top, 4)
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 36)
        .padding(.horizontal, 24)
        .background(
            FachuanColor.card.opacity(colorScheme == .dark ? 0.55 : 0.75),
            in: RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
                .strokeBorder(FachuanColor.borderLight, lineWidth: 0.75)
        )
    }

    // MARK: - Skill & MCP Actions

    private func openMcpEditor(for server: ExternalMcpServerOut?) {
        importErrorMessage = nil
        editingMcpServer = server
        showMcpEditor = true
    }

    private func saveMcpSubmission(_ submission: McpServerEditorSubmission) async throws {
        if let existing = editingMcpServer {
            guard let onUpdate = mcp.onUpdate else {
                throw FachuanAPIError.network("当前环境不支持编辑外部 MCP")
            }
            let updated = try await onUpdate(
                existing.id,
                McpServerUpdateRequest(
                    title: submission.title,
                    description: submission.description,
                    transport: submission.transport,
                    url: submission.url,
                    authType: submission.authType,
                    authHeaderName: submission.authHeaderName,
                    secret: submission.secret,
                    clearSecret: submission.clearSecret ? true : nil,
                    lazyLoad: submission.lazyLoad,
                    approvalMode: submission.approvalMode
                )
            )
            await MainActor.run {
                installBannerMessage = "已更新外部 MCP「\(updated.title)」"
            }
        } else {
            guard let onCreate = mcp.onCreate else {
                throw FachuanAPIError.network("当前环境不支持添加外部 MCP")
            }
            let created = try await onCreate(
                McpServerCreateRequest(
                    scope: submission.scope,
                    name: submission.name,
                    title: submission.title,
                    description: submission.description,
                    transport: submission.transport,
                    url: submission.url,
                    authType: submission.authType,
                    authHeaderName: submission.authHeaderName,
                    secret: submission.secret,
                    lazyLoad: submission.lazyLoad,
                    approvalMode: submission.approvalMode
                )
            )
            await MainActor.run {
                installBannerMessage = "已添加外部 MCP「\(created.title)」（默认\(created.resolvedApprovalMode.displayLabel)）"
            }
        }
    }

    private func handleSetGlobalApprovalMode(_ mode: GlobalApprovalMode) {
        guard let setter = mcp.onSetGlobalApprovalMode, !isUpdatingGlobalApproval else { return }
        importErrorMessage = nil
        isUpdatingGlobalApproval = true
        Task {
            do {
                try await setter(mode)
                await MainActor.run {
                    isUpdatingGlobalApproval = false
                    installBannerMessage = mode == .allowAll
                        ? "已放开全部常规审批权限（批量清空/全删等紧急操作仍需二次确认）"
                        : "已恢复默认需审批模式"
                }
            } catch {
                await MainActor.run {
                    isUpdatingGlobalApproval = false
                    importErrorMessage = error.localizedDescription
                }
            }
        }
    }

    private func handleToggleMcp(_ server: ExternalMcpServerOut, enabled: Bool) {
        guard let onToggle = mcp.onToggle else { return }
        importErrorMessage = nil
        Task {
            do {
                _ = try await onToggle(server.id, enabled)
            } catch {
                await MainActor.run { importErrorMessage = error.localizedDescription }
            }
        }
    }

    private func handleChangeMcpApproval(_ server: ExternalMcpServerOut, mode: McpApprovalMode) {
        guard let onUpdate = mcp.onUpdate else { return }
        importErrorMessage = nil
        updatingMcpApprovalIDs.insert(server.id)
        Task {
            do {
                let updated = try await onUpdate(server.id, McpServerUpdateRequest(approvalMode: mode.rawValue))
                await MainActor.run {
                    updatingMcpApprovalIDs.remove(server.id)
                    installBannerMessage = "「\(updated.title)」权限策略已切换为：\(updated.resolvedApprovalMode.displayLabel)"
                }
            } catch {
                await MainActor.run {
                    updatingMcpApprovalIDs.remove(server.id)
                    importErrorMessage = error.localizedDescription
                }
            }
        }
    }

    private func handleProbeMcp(_ server: ExternalMcpServerOut) {
        guard let onProbe = mcp.onProbe else { return }
        importErrorMessage = nil
        probingMcpIDs.insert(server.id)
        Task {
            do {
                let result = try await onProbe(server.id)
                await MainActor.run {
                    probingMcpIDs.remove(server.id)
                    if result.ok {
                        installBannerMessage = "「\(server.title)」连接成功，共发现 \(result.toolCount) 个工具"
                    } else {
                        importErrorMessage = "「\(server.title)」连接失败：\(result.error)"
                    }
                }
            } catch {
                await MainActor.run {
                    probingMcpIDs.remove(server.id)
                    importErrorMessage = error.localizedDescription
                }
            }
        }
    }

    private func openBlankSkillEditor() {
        importErrorMessage = nil
        editorDraft = ParsedSkillDraft(name: "", title: "", description: "", body: "")
        showEditorSheet = true
    }

    private func pickLocalSkillFile() {
        importErrorMessage = nil
        #if os(macOS)
        let panel = NSOpenPanel()
        panel.title = "选择本地技能文件或文件夹"
        panel.message = "支持标准 SKILL.md / Markdown 文件，或包含 SKILL.md 的技能目录"
        panel.prompt = "加载技能"
        panel.canChooseFiles = true
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        var types: [UTType] = [.plainText, .folder]
        if let md = UTType(filenameExtension: "md") {
            types.insert(md, at: 0)
        }
        panel.allowedContentTypes = types
        guard panel.runModal() == .OK, let url = panel.url else { return }
        loadSkillURL(url)
        #else
        showIOSFileImporter = true
        #endif
    }

    private func loadSkillURL(_ url: URL) {
        do {
            editorDraft = try SkillMarkdownParser.loadFromLocalURL(url)
            showEditorSheet = true
        } catch {
            importErrorMessage = error.localizedDescription
        }
    }
}

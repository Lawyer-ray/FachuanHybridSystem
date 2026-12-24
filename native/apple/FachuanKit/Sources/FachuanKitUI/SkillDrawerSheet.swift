// 技能中心（静谧编辑风）：
// - 主区展示用户的个人 / 团队 / 所内业务技能，支持从本地导入 SKILL.md（单文件或目录）或在线新建并实时安装到后端；
// - 后端内置的 4 项 MCP 调用指引默认折叠收进底部「系统内置调用指引」，不喧宾夺主。
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit
#if os(macOS)
import AppKit
#endif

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

    @Environment(\.dismiss) private var dismiss
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.colorScheme) private var colorScheme

    @State private var searchText = ""
    @State private var selectedScope: String = "all"
    @State private var hoveredKey: String?
    @State private var isBackHovered = false
    @State private var showBuiltinSkills = false
    @State private var isBuiltinToggleHovered = false

    // 安装 / 新建 / 删除交互态
    @State private var showEditorSheet = false
    @State private var editorDraft = ParsedSkillDraft(name: "", title: "", description: "", body: "")
    @State private var importErrorMessage: String?
    @State private var installBannerMessage: String?
    @State private var deletingSkill: SkillOut?
    @State private var showIOSFileImporter = false

    public init(
        skills: [SkillOut],
        isEmbedded: Bool = false,
        onClose: (() -> Void)? = nil,
        onToggle: @escaping (String, Bool) -> Void,
        onCreateSkill: ((SkillCreateRequest) async throws -> SkillOut)? = nil,
        onDeleteSkill: ((String) async throws -> Void)? = nil
    ) {
        self.skills = skills
        self.isEmbedded = isEmbedded
        self.onClose = onClose
        self.onToggle = onToggle
        self.onCreateSkill = onCreateSkill
        self.onDeleteSkill = onDeleteSkill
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

    private var customSkills: [SkillOut] {
        skills.filter { $0.scope != "builtin" }
    }

    private var builtinSkills: [SkillOut] {
        skills.filter { $0.scope == "builtin" }
    }

    private var availableCustomScopes: [String] {
        let order = ["lawyer", "team", "law_firm"]
        let present = Set(customSkills.map(\.scope))
        let ordered = order.filter { present.contains($0) }
        let extras = present.subtracting(order).sorted()
        return ordered + extras
    }

    private var enabledCustomCount: Int {
        customSkills.filter { $0.enabled && $0.effective }.count
    }

    private func matchesSearch(_ skill: SkillOut) -> Bool {
        let query = searchText.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !query.isEmpty else { return true }
        let title = Self.displayTitle(for: skill).lowercased()
        return title.contains(query)
            || skill.name.lowercased().contains(query)
            || skill.description.lowercased().contains(query)
            || Self.scopeLabel(skill.scope).lowercased().contains(query)
    }

    private var filteredCustomSkills: [SkillOut] {
        customSkills.filter { skill in
            if selectedScope != "all", skill.scope != selectedScope {
                return false
            }
            return matchesSearch(skill)
        }
    }

    private var filteredBuiltinSkills: [SkillOut] {
        builtinSkills.filter { matchesSearch($0) }
    }

    private var isSearching: Bool {
        !searchText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    public var body: some View {
        Group {
            if isEmbedded {
                mainCanvas
            } else {
                NavigationStack {
                    mainCanvas
                        .navigationTitle("技能")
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
    }

    private var mainCanvas: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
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
            .frame(maxWidth: 720, alignment: .leading)
            .padding(.horizontal, isEmbedded ? 44 : FachuanSpacing.lg)
            .padding(.top, isEmbedded ? 32 : FachuanSpacing.lg)
            .padding(.bottom, 52)
            .frame(maxWidth: .infinity, alignment: .center)
        }
        .scrollIndicators(.never)
        .background(FachuanColor.background.ignoresSafeArea())
    }

    // MARK: - Editorial Header

    private var headerBlock: some View {
        VStack(alignment: .leading, spacing: 10) {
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
                HStack(alignment: .firstTextBaseline, spacing: 10) {
                    Text("技能")
                        .fachuanFont(isEmbedded ? .hero : .title, weight: .semibold)
                        .foregroundStyle(FachuanColor.foreground)

                    if !customSkills.isEmpty {
                        Text("已启用 \(enabledCustomCount) / \(customSkills.count)")
                            .fachuanFont(.meta, weight: .medium)
                            .monospacedDigit()
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 3)
                            .background(FachuanColor.muted, in: Capsule())
                    }
                }

                Spacer(minLength: 12)

                if onCreateSkill != nil {
                    HStack(spacing: 8) {
                        Button {
                            pickLocalSkillFile()
                        } label: {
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

                        Button {
                            openBlankSkillEditor()
                        } label: {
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
                    }
                }
            }

            Text("加载并管理你的专属法律技能（兼容标准 SKILL.md 文件或文件夹）。启用后对话将按场景自动调用，也可在输入框输入 / 主动唤出。")
                .fachuanFont(.body)
                .foregroundStyle(FachuanColor.mutedForeground)
                .fixedSize(horizontal: false, vertical: true)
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
                    Button {
                        pickLocalSkillFile()
                    } label: {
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

                    Button {
                        openBlankSkillEditor()
                    } label: {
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

    // MARK: - Filter & Search Row

    private var filterToolbar: some View {
        HStack(spacing: 12) {
            if availableCustomScopes.count > 1 {
                HStack(spacing: 4) {
                    scopeFilterChip(id: "all", label: "全部")
                    ForEach(availableCustomScopes, id: \.self) { scope in
                        scopeFilterChip(id: scope, label: Self.scopeLabel(scope))
                    }
                }
            }

            Spacer(minLength: 0)

            HStack(spacing: 6) {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 11.5, weight: .regular))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
                TextField("搜索技能", text: $searchText)
                    .textFieldStyle(.plain)
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.foreground)
                if !searchText.isEmpty {
                    Button {
                        searchText = ""
                    } label: {
                        Image(systemName: "xmark.circle.fill")
                            .font(.system(size: 12))
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .accessibilityHidden(true)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("清除技能搜索词")
                }
            }
            .padding(.horizontal, 10)
            .frame(width: 210, height: 30)
            .background(
                FachuanColor.card.opacity(colorScheme == .dark ? 0.65 : 0.92),
                in: Capsule()
            )
            .overlay(
                Capsule().strokeBorder(FachuanColor.border.opacity(0.85), lineWidth: 0.75)
            )
        }
    }

    private func scopeFilterChip(id: String, label: String) -> some View {
        let active = selectedScope == id
        return Button {
            selectedScope = id
        } label: {
            Text(label)
                .fachuanFont(.small, weight: active ? .medium : .regular)
                .foregroundStyle(active ? FachuanColor.foreground : FachuanColor.mutedForeground)
                .padding(.horizontal, 10)
                .padding(.vertical, 5)
                .background(active ? FachuanColor.muted : Color.clear, in: Capsule())
                .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .fachuanInteractivePointer()
    }

    // MARK: - Hairline Skill List

    private func skillList(_ items: [SkillOut], allowsDelete: Bool) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Rectangle()
                .fill(FachuanColor.borderLight)
                .frame(height: 0.75)

            ForEach(Array(items.enumerated()), id: \.element.key) { index, skill in
                skillRow(
                    skill,
                    showsDivider: index < items.count - 1,
                    allowsDelete: allowsDelete && skill.scope == "lawyer"
                )
            }
        }
    }

    private func skillRow(_ skill: SkillOut, showsDivider: Bool, allowsDelete: Bool) -> some View {
        let isHovered = hoveredKey == skill.key
        let title = Self.displayTitle(for: skill)
        let icon = Self.displayIcon(for: skill)

        return VStack(spacing: 0) {
            HStack(alignment: .center, spacing: 14) {
                ZStack {
                    RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                        .fill(skill.enabled ? FachuanColor.muted : FachuanColor.background)
                        .overlay(
                            RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                                .strokeBorder(FachuanColor.border.opacity(skill.enabled ? 0.85 : 0.55), lineWidth: 0.65)
                        )
                    Image(systemName: icon)
                        .font(.system(size: 14, weight: .regular))
                        .foregroundStyle(skill.enabled ? FachuanColor.foreground : FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                }
                .frame(width: 36, height: 36)

                VStack(alignment: .leading, spacing: 4) {
                    HStack(alignment: .firstTextBaseline, spacing: 7) {
                        Text(title)
                            .fachuanFont(.lead, weight: .medium)
                            .foregroundStyle(skill.enabled ? FachuanColor.foreground : FachuanColor.mutedForeground)
                            .lineLimit(1)

                        Text(Self.scopeLabel(skill.scope))
                            .fachuanFont(.micro, weight: .medium)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .padding(.horizontal, 6)
                            .padding(.vertical, 1.5)
                            .background(FachuanColor.muted, in: Capsule())

                        Text("/skill:\(skill.name)")
                            .font(.system(size: 10.5, weight: .regular, design: .monospaced))
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .lineLimit(1)
                    }

                    if !skill.description.isEmpty {
                        Text(skill.description)
                            .fachuanFont(.small)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .lineSpacing(2.5)
                            .lineLimit(3)
                            .multilineTextAlignment(.leading)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }

                Spacer(minLength: 16)

                HStack(spacing: 10) {
                    if allowsDelete {
                        Button {
                            deletingSkill = skill
                        } label: {
                            Image(systemName: "trash")
                                .font(.system(size: 12, weight: .regular))
                                .foregroundStyle(FachuanColor.mutedForeground)
                                .frame(width: 26, height: 26)
                                .accessibilityHidden(true)
                        }
                        .buttonStyle(.plain)
                        .fachuanInteractivePointer()
                        .opacity(isHovered ? 1 : 0.35)
                        .accessibilityLabel("删除技能 \(title)")
                        .help("删除该个人技能")
                    }

                    Toggle("", isOn: Binding(
                        get: { skill.enabled },
                        set: { enabled in onToggle(skill.key, enabled) }
                    ))
                    .labelsHidden()
                    .toggleStyle(.switch)
                    .controlSize(.small)
                    .accessibilityLabel(skill.enabled ? "停用 \(title)" : "启用 \(title)")
                    .help(skill.enabled ? "停用后 /skill:\(skill.name) 不再参与对话" : "启用 \(title)")
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 15)
            .background(
                isHovered ? FachuanColor.muted.opacity(0.45) : Color.clear,
                in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
            )
            #if os(macOS)
            .onHover { hovered in
                hoveredKey = hovered ? skill.key : (hoveredKey == skill.key ? nil : hoveredKey)
            }
            .animation(FachuanMotion.animation(.easeOut(duration: 0.12), reduceMotion: reduceMotion), value: isHovered)
            #endif

            if showsDivider {
                Rectangle()
                    .fill(FachuanColor.borderLight)
                    .frame(height: 0.75)
                    .padding(.horizontal, 10)
            }
        }
    }

    // MARK: - Collapsible Built-in MCP Playbooks

    private var builtinDisclosureSection: some View {
        let expanded = showBuiltinSkills || (isSearching && !filteredBuiltinSkills.isEmpty)
        let shownItems = isSearching ? filteredBuiltinSkills : builtinSkills

        return VStack(alignment: .leading, spacing: 10) {
            Button {
                FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.18)) {
                    showBuiltinSkills.toggle()
                }
            } label: {
                HStack(spacing: 8) {
                    Image(systemName: expanded ? "chevron.down" : "chevron.right")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .frame(width: 12)
                        .accessibilityHidden(true)

                    Text("系统内置调用指引（\(builtinSkills.count)）")
                        .fachuanFont(.small, weight: .medium)
                        .foregroundStyle(FachuanColor.mutedForeground)

                    Text("· 用于规范模型调用 MCP 业务接口，通常无需手动调整")
                        .fachuanFont(.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(1)

                    Spacer(minLength: 0)
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 8)
                .background(
                    isBuiltinToggleHovered ? FachuanColor.muted.opacity(0.55) : Color.clear,
                    in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                )
                .contentShape(RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
            }
            .buttonStyle(.plain)
            .fachuanInteractivePointer()
            #if os(macOS)
            .onHover { isBuiltinToggleHovered = $0 }
            .animation(FachuanMotion.animation(.easeOut(duration: 0.12), reduceMotion: reduceMotion), value: isBuiltinToggleHovered)
            #endif

            if expanded && !shownItems.isEmpty {
                skillList(shownItems, allowsDelete: false)
            }
        }
        .padding(.top, 8)
    }

    private var noMatchView: some View {
        VStack(spacing: 10) {
            Text("未找到与「\(searchText)」匹配的自定义技能")
                .fachuanFont(.body, weight: .medium)
                .foregroundStyle(FachuanColor.foreground)
            Button("清除筛选") {
                searchText = ""
                selectedScope = "all"
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
        }
        .frame(maxWidth: .infinity)
        .padding(.top, 40)
    }

    // MARK: - Local File Import & Blank Editor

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

// MARK: - Skill Install / Authoring Sheet

private struct SkillInstallSheet: View {
    let initialDraft: ParsedSkillDraft
    let onPickAnotherFile: (() -> Void)?
    let onInstall: (SkillCreateRequest) async throws -> Void

    @Environment(\.dismiss) private var dismiss
    @State private var title: String
    @State private var name: String
    @State private var description: String
    @State private var bodyText: String
    @State private var isSubmitting = false
    @State private var errorMessage: String?

    init(
        initialDraft: ParsedSkillDraft,
        onPickAnotherFile: (() -> Void)?,
        onInstall: @escaping (SkillCreateRequest) async throws -> Void
    ) {
        self.initialDraft = initialDraft
        self.onPickAnotherFile = onPickAnotherFile
        self.onInstall = onInstall
        _title = State(initialValue: initialDraft.title)
        _name = State(initialValue: initialDraft.name)
        _description = State(initialValue: initialDraft.description)
        _bodyText = State(initialValue: initialDraft.body)
    }

    private var sanitizedSlug: String {
        SkillMarkdownParser.sanitizeSlug(name)
    }

    private var canSubmit: Bool {
        !isSubmitting
            && !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && !sanitizedSlug.isEmpty
            && !description.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && !bodyText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // Header
            HStack(alignment: .center) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(initialDraft.sourceFilename == nil ? "新建个人技能" : "安装本地技能")
                        .fachuanFont(.title, weight: .semibold)
                        .foregroundStyle(FachuanColor.foreground)
                    if let source = initialDraft.sourceFilename {
                        Text("已从「\(source)」解析，确认信息后即可安装启用")
                            .fachuanFont(.small)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    } else {
                        Text("填写技能名称、触发说明与 Markdown 操作规程，安装后即可在对话中调用")
                            .fachuanFont(.small)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                }
                Spacer()
                if let onPickAnotherFile {
                    Button("从本地加载…") {
                        dismiss()
                        onPickAnotherFile()
                    }
                    .controlSize(.small)
                }
            }
            .padding(.horizontal, 24)
            .padding(.top, 22)
            .padding(.bottom, 16)

            Rectangle()
                .fill(FachuanColor.borderLight)
                .frame(height: 0.75)

            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let errorMessage {
                        HStack(spacing: 8) {
                            Image(systemName: "exclamationmark.triangle.fill")
                                .font(.system(size: 12))
                                .foregroundStyle(FachuanColor.statusRedFg)
                                .accessibilityHidden(true)
                            Text(errorMessage)
                                .fachuanFont(.small)
                                .foregroundStyle(FachuanColor.statusRedFg)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .padding(10)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(FachuanColor.statusRedBg, in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
                    }

                    HStack(alignment: .top, spacing: 14) {
                        fieldBlock(label: "显示名称", hint: "律师界面展示的中文名称") {
                            TextField("例如：并购尽调清单审查", text: $title)
                                .textFieldStyle(.plain)
                                .fachuanFont(.body)
                                .padding(.horizontal, 10)
                                .frame(height: 32)
                                .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                                        .strokeBorder(FachuanColor.border, lineWidth: 0.75)
                                )
                        }

                        fieldBlock(
                            label: "命令标识",
                            hint: sanitizedSlug.isEmpty ? "小写字母、数字和连字符" : "调用命令：/skill:\(sanitizedSlug)"
                        ) {
                            TextField("例如：ma-dd-review", text: $name)
                                .textFieldStyle(.plain)
                                .font(.system(size: 12.5, design: .monospaced))
                                .padding(.horizontal, 10)
                                .frame(height: 32)
                                .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                                        .strokeBorder(FachuanColor.border, lineWidth: 0.75)
                                )
                        }
                    }

                    fieldBlock(label: "触发说明（单行）", hint: "决定 AI 在什么场景自动启用该技能") {
                        TextField("例如：审查并购交易尽调清单与风险披露事项时使用", text: $description)
                            .textFieldStyle(.plain)
                            .fachuanFont(.body)
                            .padding(.horizontal, 10)
                            .frame(height: 32)
                            .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
                            .overlay(
                                RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                                    .strokeBorder(FachuanColor.border, lineWidth: 0.75)
                            )
                    }

                    fieldBlock(label: "技能正文（Markdown）", hint: "写清审查步骤、输出结构与注意事项") {
                        TextEditor(text: $bodyText)
                            .font(.system(size: 12.5, design: .monospaced))
                            .scrollContentBackground(.hidden)
                            .padding(8)
                            .frame(minHeight: 200, maxHeight: 280)
                            .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
                            .overlay(
                                RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                                    .strokeBorder(FachuanColor.border, lineWidth: 0.75)
                            )
                    }
                }
                .padding(24)
            }

            Rectangle()
                .fill(FachuanColor.borderLight)
                .frame(height: 0.75)

            // Footer
            HStack {
                Spacer()
                Button("取消") { dismiss() }
                    .keyboardShortcut(.cancelAction)
                    .disabled(isSubmitting)

                Button {
                    submit()
                } label: {
                    HStack(spacing: 6) {
                        if isSubmitting {
                            ProgressView().controlSize(.mini)
                        }
                        Text(isSubmitting ? "安装中…" : "安装并启用")
                    }
                }
                .buttonStyle(.borderedProminent)
                .disabled(!canSubmit)
            }
            .padding(.horizontal, 24)
            .padding(.vertical, 14)
        }
        .background(FachuanColor.background)
        #if os(macOS)
        .frame(width: 600, height: 540)
        #endif
    }

    private func fieldBlock<Content: View>(
        label: String,
        hint: String,
        @ViewBuilder content: () -> Content
    ) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(alignment: .firstTextBaseline) {
                Text(label)
                    .fachuanFont(.small, weight: .medium)
                    .foregroundStyle(FachuanColor.foreground)
                Spacer()
                Text(hint)
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
            }
            content()
        }
    }

    private func submit() {
        guard canSubmit else { return }
        errorMessage = nil
        isSubmitting = true
        let cleanDesc = description
            .replacingOccurrences(of: "\r\n", with: " ")
            .replacingOccurrences(of: "\n", with: " ")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let payload = SkillCreateRequest(
            name: sanitizedSlug,
            title: title.trimmingCharacters(in: .whitespacesAndNewlines),
            description: cleanDesc,
            body: bodyText.trimmingCharacters(in: .whitespacesAndNewlines),
            scope: "lawyer"
        )
        Task {
            do {
                try await onInstall(payload)
                dismiss()
            } catch {
                errorMessage = error.localizedDescription
                isSubmitting = false
            }
        }
    }
}

#Preview("Skill drawer") {
    SkillDrawerSheet(
        skills: [
            SkillOut(key: "u:1", name: "contract-review", title: "合同审查", description: "逐条审查合同条款并给出风险提示。", scope: "lawyer", source: "user"),
            SkillOut(key: "b:1", name: "deadline-queries", title: "deadline-queries", description: "期限、排期、开庭、到期事项与异步任务进度的查询指引。", scope: "builtin", source: "builtin"),
        ],
        isEmbedded: true,
        onClose: {},
        onToggle: { _, _ in },
        onCreateSkill: { req in
            SkillOut(key: "u:new", name: req.name ?? "custom", title: req.title, description: req.description, scope: "lawyer", source: "user")
        },
        onDeleteSkill: { _ in }
    )
}

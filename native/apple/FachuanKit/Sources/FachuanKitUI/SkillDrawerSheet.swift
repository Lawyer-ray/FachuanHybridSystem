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

    @Environment(\.dismiss) var dismiss
    @Environment(\.accessibilityReduceMotion) var reduceMotion
    @Environment(\.colorScheme) var colorScheme

    @State var searchText = ""
    @State var selectedScope: String = "all"
    @State var hoveredKey: String?
    @State var isBackHovered = false
    @State var showBuiltinSkills = false
    @State var isBuiltinToggleHovered = false

    // 安装 / 新建 / 删除交互态
    @State var showEditorSheet = false
    @State var editorDraft = ParsedSkillDraft(name: "", title: "", description: "", body: "")
    @State var importErrorMessage: String?
    @State var installBannerMessage: String?
    @State var deletingSkill: SkillOut?
    @State var showIOSFileImporter = false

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
                        SkillEditorActionHost(
                            onCreateSkill: onCreateSkill,
                            onSaved: { installBannerMessage = "已安装技能「\(Self.displayTitle(for: $0))」，输入 /skill:\($0.name) 即可调用" }
                        )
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

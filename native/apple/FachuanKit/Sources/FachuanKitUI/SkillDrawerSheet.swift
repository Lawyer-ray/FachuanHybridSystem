// 技能中心（静谧编辑风）：在 macOS 侧栏右侧画布直接展开，对齐 Codex 极简发丝线排版；iOS 沿用原生抽屉。
// 为系统内置英文 slug 提供清晰中文能力名与语义图标，同时保留 `/skill:name` 触发标识与实时启停开关。
import SwiftUI
import FachuanKit

public struct SkillDrawerSheet: View {
    public let skills: [SkillOut]
    /// 是否作为 macOS 右侧主画布内嵌视图展示（false 时保留 iOS NavigationStack 抽屉壳）。
    public let isEmbedded: Bool
    /// 内嵌模式下「返回对话」回调。
    public let onClose: (() -> Void)?
    /// 开关回调：(技能 key, 新的启用态)。用 `key` 而不是 `name`——同名条目分属不同层。
    public let onToggle: (String, Bool) -> Void

    @Environment(\.dismiss) private var dismiss
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.colorScheme) private var colorScheme

    @State private var searchText = ""
    @State private var selectedScope: String = "all"
    @State private var hoveredKey: String?
    @State private var isBackHovered = false

    public init(
        skills: [SkillOut],
        isEmbedded: Bool = false,
        onClose: (() -> Void)? = nil,
        onToggle: @escaping (String, Bool) -> Void
    ) {
        self.skills = skills
        self.isEmbedded = isEmbedded
        self.onClose = onClose
        self.onToggle = onToggle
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

    private var availableScopes: [String] {
        let order = ["builtin", "lawyer", "team", "law_firm"]
        let present = Set(skills.map(\.scope))
        let ordered = order.filter { present.contains($0) }
        let extras = present.subtracting(order).sorted()
        return ordered + extras
    }

    private var enabledCount: Int {
        skills.filter { $0.enabled && $0.effective }.count
    }

    private var filteredSkills: [SkillOut] {
        let query = searchText.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return skills.filter { skill in
            if selectedScope != "all", skill.scope != selectedScope {
                return false
            }
            guard !query.isEmpty else { return true }
            let title = Self.displayTitle(for: skill).lowercased()
            return title.contains(query)
                || skill.name.lowercased().contains(query)
                || skill.description.lowercased().contains(query)
                || Self.scopeLabel(skill.scope).lowercased().contains(query)
        }
    }

    public var body: some View {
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

    private var mainCanvas: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                headerBlock

                if skills.isEmpty {
                    emptyStateView
                } else {
                    if availableScopes.count > 1 || skills.count >= 4 {
                        filterToolbar
                    }

                    if filteredSkills.isEmpty {
                        noMatchView
                    } else {
                        skillList
                    }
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
                .padding(.leading, -8)
                #if os(macOS)
                .onHover { isBackHovered = $0 }
                .animation(FachuanMotion.animation(.easeOut(duration: 0.12), reduceMotion: reduceMotion), value: isBackHovered)
                #endif
                .help("返回当前对话（Esc）")
            }

            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text("技能")
                    .fachuanFont(isEmbedded ? .hero : .title, weight: .semibold)
                    .foregroundStyle(FachuanColor.foreground)

                if !skills.isEmpty {
                    Text("已启用 \(enabledCount) / \(skills.count)")
                        .fachuanFont(.meta, weight: .medium)
                        .monospacedDigit()
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(FachuanColor.muted, in: Capsule())
                }

                Spacer(minLength: 0)
            }

            Text("按需启停法律检索与分析能力。启用后会在对话中按意图自动调用，也可在输入框输入 / 主动唤出。")
                .fachuanFont(.body)
                .foregroundStyle(FachuanColor.mutedForeground)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    // MARK: - Filter & Search Row

    private var filterToolbar: some View {
        HStack(spacing: 12) {
            if availableScopes.count > 1 {
                HStack(spacing: 4) {
                    scopeFilterChip(id: "all", label: "全部")
                    ForEach(availableScopes, id: \.self) { scope in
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
    }

    // MARK: - Hairline Skill List

    private var skillList: some View {
        VStack(alignment: .leading, spacing: 0) {
            Rectangle()
                .fill(FachuanColor.borderLight)
                .frame(height: 0.75)

            ForEach(Array(filteredSkills.enumerated()), id: \.element.key) { index, skill in
                skillRow(skill, showsDivider: index < filteredSkills.count - 1)
            }
        }
    }

    private func skillRow(_ skill: SkillOut, showsDivider: Bool) -> some View {
        let isHovered = hoveredKey == skill.key
        let title = Self.displayTitle(for: skill)
        let icon = Self.displayIcon(for: skill)

        return VStack(spacing: 0) {
            HStack(alignment: .center, spacing: 14) {
                // 克制单色能力图标块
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
            .padding(.horizontal, 10)
            .padding(.vertical, 16)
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

    private var emptyStateView: some View {
        VStack(spacing: 10) {
            Image(systemName: "sparkles")
                .font(.system(size: 24, weight: .light))
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityHidden(true)
            Text("还没有可用技能")
                .fachuanFont(.lead, weight: .medium)
                .foregroundStyle(FachuanColor.foreground)
            Text("系统或律所配置的法律技能会自动同步到这里。")
                .fachuanFont(.small)
                .foregroundStyle(FachuanColor.mutedForeground)
        }
        .frame(maxWidth: .infinity)
        .padding(.top, 72)
    }

    private var noMatchView: some View {
        VStack(spacing: 10) {
            Text("未找到与「\(searchText)」匹配的技能")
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
        .padding(.top, 56)
    }
}

#Preview("Skill drawer") {
    SkillDrawerSheet(
        skills: [
            SkillOut(key: "b:1", name: "deadline-queries", title: "deadline-queries", description: "期限、排期、开庭、到期事项与异步任务进度的查询指引。", scope: "builtin", source: "builtin"),
            SkillOut(key: "b:2", name: "materials-parsing", title: "materials-parsing", description: "读取归档材料正文、解析文档、提取表格内容的指引。", scope: "builtin", source: "builtin"),
            SkillOut(key: "u:1", name: "contract-review", title: "合同审查", description: "逐条审查合同条款并给出风险提示。", scope: "lawyer", source: "user"),
        ],
        isEmbedded: true,
        onClose: {},
        onToggle: { _, _ in }
    )
}

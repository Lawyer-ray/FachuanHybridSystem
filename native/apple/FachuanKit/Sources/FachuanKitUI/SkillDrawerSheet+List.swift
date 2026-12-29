// SkillDrawerSheet 筛选栏、技能列表行与系统内置调用指引折叠区。
import SwiftUI
import FachuanKit

extension SkillDrawerSheet {
    // MARK: - Filter & Search Row

    var filterToolbar: some View {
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

    func skillList(_ items: [SkillOut], allowsDelete: Bool) -> some View {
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
                    SkillRowManageButtons(skill: skill, isHovered: isHovered) { message, isError in
                        if isError {
                            importErrorMessage = message
                        } else {
                            importErrorMessage = nil
                            installBannerMessage = message
                        }
                    }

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

    var builtinDisclosureSection: some View {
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

    var noMatchView: some View {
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
}

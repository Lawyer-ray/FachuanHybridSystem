// 技能抽屉（轻量只读版）：标题 / 技能名 / 作用域徽标 / 描述 + 启停开关。
//
// 编辑、提审、复制等写操作仍在工作台里做（对齐 Web `SkillDrawer` 的触达面）；
// 这里只解决一件事：律师要能看到自己有哪些技能、并当场开关。
import SwiftUI
import FachuanKit

public struct SkillDrawerSheet: View {
    public let skills: [SkillOut]
    /// 开关回调：(技能 key, 新的启用态)。用 `key` 而不是 `name`——同名条目分属不同层。
    public let onToggle: (String, Bool) -> Void

    @Environment(\.dismiss) private var dismiss

    public init(skills: [SkillOut], onToggle: @escaping (String, Bool) -> Void) {
        self.skills = skills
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

    public var body: some View {
        NavigationStack {
            Group {
                if skills.isEmpty {
                    VStack(spacing: FachuanSpacing.sm) {
                        Image(systemName: "sparkles")
                            .font(FachuanType.title)
                            .foregroundStyle(FachuanColor.mutedForeground)
                        Text("还没有可用技能")
                            .font(FachuanType.small)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else {
                    ScrollView {
                        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
                            ForEach(skills, id: \.key) { skill in
                                row(skill)
                            }
                        }
                        .padding(FachuanSpacing.md)
                    }
                }
            }
            .background(FachuanColor.background)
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

    private func row(_ skill: SkillOut) -> some View {
        HStack(alignment: .top, spacing: FachuanSpacing.sm) {
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: FachuanSpacing.xs) {
                    Text(skill.title.isEmpty ? skill.name : skill.title)
                        .font(FachuanType.lead)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                    Text(Self.scopeLabel(skill.scope))
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(.horizontal, 4)
                        .padding(.vertical, 1)
                        .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.tag))
                }
                if !skill.title.isEmpty && skill.title != skill.name {
                    Text("/skill:\(skill.name)")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(1)
                }
                if !skill.description.isEmpty {
                    Text(skill.description)
                        .font(FachuanType.small)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(3)
                        .multilineTextAlignment(.leading)
                }
            }
            Spacer(minLength: 0)
            Toggle("", isOn: Binding(
                get: { skill.enabled },
                set: { enabled in onToggle(skill.key, enabled) }
            ))
            .labelsHidden()
            .toggleStyle(.switch)
            .controlSize(.mini)
            .accessibilityLabel(skill.enabled ? "停用 \(skill.name)" : "启用 \(skill.name)")
            .help("停用后 `/skill:\(skill.name)` 不再可用")
        }
        .padding(FachuanSpacing.md)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
    }
}

#Preview("Skill drawer") {
    SkillDrawerSheet(
        skills: [
            SkillOut(key: "u:1", name: "contract-review", title: "合同审查", description: "逐条审查合同条款并给出风险提示。", scope: "lawyer", source: "user"),
            SkillOut(key: "b:1", name: "case-brief", title: "案情摘要", description: "把卷宗材料压缩成一页案情摘要。", scope: "builtin", source: "builtin"),
        ],
        onToggle: { _, _ in }
    )
}

// 底部悬浮输入卡片顶部的薄荷绿附属状态条：展示已启用技能与/或当前案卷范围。
import SwiftUI
import FachuanKit

struct ComposerTopStrip: View {
    let skills: [SkillOut]
    let activeScopeTitle: String?
    let onManageSkills: (() -> Void)?
    let onDismiss: () -> Void

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var isSummaryHovered = false
    @State private var isDismissHovered = false

    private var enabledSkills: [SkillOut] {
        skills.filter { $0.enabled && $0.effective }
    }

    private var trimmedScope: String? {
        guard let raw = activeScopeTitle?.trimmingCharacters(in: .whitespacesAndNewlines),
              !raw.isEmpty else { return nil }
        return raw
    }

    private var hasEnabledSkills: Bool { !enabledSkills.isEmpty }

    private var topSkillNames: String {
        let names = enabledSkills.prefix(2).map { $0.title.isEmpty ? $0.name : $0.title }
        let joined = names.joined(separator: "、")
        return enabledSkills.count > 2 ? "\(joined) 等" : joined
    }

    private var summaryText: String {
        if hasEnabledSkills {
            let base = "已启用 \(enabledSkills.count)/\(skills.count) 项技能：\(topSkillNames)"
            if let scope = trimmedScope {
                return "\(base) · \(scope)"
            }
            return base
        }
        if let scope = trimmedScope {
            return "当前范围：\(scope)"
        }
        return ""
    }

    private var stripBackground: Color {
        FachuanColor.composerStripBg.opacity(colorScheme == .dark ? 0.55 : 0.75)
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 6) {
                Image(systemName: hasEnabledSkills ? "sparkles" : "briefcase")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(FachuanColor.composerStripFg)
                    .accessibilityHidden(true)

                Text(hasEnabledSkills ? "技能" : "案卷")
                    .fachuanFont(.micro, weight: .semibold)
                    .foregroundStyle(FachuanColor.composerStripFg)
                    .padding(.horizontal, 5)
                    .padding(.vertical, 1.5)
                    .background(
                        FachuanColor.composerStripFg.opacity(colorScheme == .dark ? 0.16 : 0.11),
                        in: Capsule()
                    )

                if hasEnabledSkills, let onManageSkills {
                    Button(action: onManageSkills) {
                        Text(summaryText)
                            .fachuanFont(.meta)
                            .foregroundStyle(FachuanColor.foreground)
                            .underline(isSummaryHovered, color: FachuanColor.composerStripFg)
                            .lineLimit(1)
                            .truncationMode(.tail)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .buttonStyle(.plain)
                    .onHover { isSummaryHovered = $0 }
                    .accessibilityLabel("管理技能，\(summaryText)")
                    .help("点击打开技能管理抽屉")
                } else {
                    Text(summaryText)
                        .fachuanFont(.meta)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                        .truncationMode(.tail)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }

                Button(action: onDismiss) {
                    Image(systemName: "xmark")
                        .font(.system(size: 9, weight: .semibold))
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                        .frame(width: 20, height: 20)
                        .background(
                            isDismissHovered ? FachuanColor.foreground.opacity(0.08) : Color.clear,
                            in: Circle()
                        )
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .onHover { isDismissHovered = $0 }
                .animation(reduceMotion ? nil : .easeOut(duration: 0.12), value: isDismissHovered)
                .accessibilityLabel("收起状态条")
                .help("收起状态条")
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 6)
            .background(stripBackground)

            Rectangle()
                .fill(FachuanColor.borderLight)
                .frame(height: 0.5)
        }
    }
}

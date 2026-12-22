import Foundation

/// `/` 命令菜单的纯函数：命令 + 技能清单、输入过滤与触发判定。
///
/// 对齐 `frontend/src/features/copilot/domain/slash.ts`。
public struct SlashItem: Equatable, Sendable {
    /// `"command"` / `"skill"`
    public var kind: String
    public var id: String
    public var label: String
    public var title: String?
    public var description: String
    public var badge: String?
    public var disabled: Bool
    public var disabledHint: String?

    public init(
        kind: String,
        id: String,
        label: String,
        title: String? = nil,
        description: String,
        badge: String? = nil,
        disabled: Bool = false,
        disabledHint: String? = nil
    ) {
        self.kind = kind
        self.id = id
        self.label = label
        self.title = title
        self.description = description
        self.badge = badge
        self.disabled = disabled
        self.disabledHint = disabledHint
    }
}

public enum SlashCommand {
    private static let sourceBadges: [String: String] = [
        "builtin": "系统",
        "user": "我的",
        "team": "团队",
        "law_firm": "所内",
    ]

    /// 内置命令 + 「启用且生效」的技能，命令在前。
    public static func items(
        skills: [SkillOut],
        hasSession: Bool,
        compactionEnabled: Bool = true
    ) -> [SlashItem] {
        var result: [SlashItem] = []
        if compactionEnabled {
            result.append(SlashItem(
                kind: "command",
                id: "compact",
                label: "压缩上下文",
                description: "总结当前会话历史，释放上下文空间（保留案号/期限等锚点）",
                disabled: !hasSession,
                disabledHint: hasSession ? nil : "先开始对话"
            ))
        }
        result.append(SlashItem(
            kind: "command",
            id: "manage-skills",
            label: "管理技能",
            description: "查看、新建、编辑与提审技能"
        ))
        for skill in skills where skill.enabled && skill.effective {
            result.append(SlashItem(
                kind: "skill",
                id: skill.name,
                label: skill.name,
                title: skill.title,
                description: skill.description,
                badge: sourceBadges[skill.source]
            ))
        }
        return result
    }

    /// 按 `/` 之后的文本过滤：`skill:xxx` 只筛技能，其余按 id/title/label/description 子串。
    public static func filter(_ items: [SlashItem], query: String) -> [SlashItem] {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if q.hasPrefix("skill:") {
            let rest = String(q.dropFirst("skill:".count))
                .trimmingCharacters(in: .whitespacesAndNewlines)
            return items.filter { item in
                item.kind == "skill" && (rest.isEmpty || matchesNameOrTitle(item, rest))
            }
        }
        if q.isEmpty { return items }
        return items.filter { item in
            matchesNameOrTitle(item, q)
                || item.label.lowercased().contains(q)
                || item.description.lowercased().contains(q)
        }
    }

    /// 输入是否应触发菜单：单行且以 `/` 开头；返回去掉首字符的剩余。
    public static func query(from text: String) -> String? {
        guard text.hasPrefix("/"), !text.contains("\n") else { return nil }
        return String(text.dropFirst())
    }

    private static func matchesNameOrTitle(_ item: SlashItem, _ q: String) -> Bool {
        item.id.lowercased().contains(q) || (item.title?.lowercased().contains(q) ?? false)
    }
}

//! `/` 命令菜单的纯函数：命令 + 技能清单、输入过滤与触发判定。
//!
//! 1:1 移植自 Swift `SlashCommand.swift`（对齐 `frontend/src/features/copilot/domain/slash.ts`）。

use crate::models::SkillOut;

/// `/` 菜单候选项。
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct SlashItem {
    /// `"command"` / `"skill"`
    pub kind: String,
    pub id: String,
    pub label: String,
    pub title: Option<String>,
    pub description: String,
    pub badge: Option<String>,
    pub disabled: bool,
    pub disabled_hint: Option<String>,
}

pub struct SlashCommand;

fn source_badge(source: &str) -> Option<String> {
    let badge = match source {
        "builtin" => "系统",
        "user" => "我的",
        "team" => "团队",
        "law_firm" => "所内",
        _ => return None,
    };
    Some(badge.to_string())
}

fn matches_name_or_title(item: &SlashItem, q: &str) -> bool {
    item.id.to_lowercase().contains(q)
        || item
            .title
            .as_ref()
            .map(|title| title.to_lowercase().contains(q))
            .unwrap_or(false)
}

impl SlashCommand {
    /// 内置命令 + 「启用且生效」的技能，命令在前。
    pub fn items(skills: &[SkillOut], has_session: bool, compaction_enabled: bool) -> Vec<SlashItem> {
        let mut result: Vec<SlashItem> = Vec::new();
        if compaction_enabled {
            result.push(SlashItem {
                kind: "command".to_string(),
                id: "compact".to_string(),
                label: "压缩上下文".to_string(),
                title: None,
                description: "总结当前会话历史，释放上下文空间（保留案号/期限等锚点）".to_string(),
                badge: None,
                disabled: !has_session,
                disabled_hint: if has_session {
                    None
                } else {
                    Some("先开始对话".to_string())
                },
            });
        }
        result.push(SlashItem {
            kind: "command".to_string(),
            id: "manage-skills".to_string(),
            label: "管理技能".to_string(),
            title: None,
            description: "查看、新建、编辑与提审技能".to_string(),
            badge: None,
            disabled: false,
            disabled_hint: None,
        });
        for skill in skills.iter().filter(|skill| skill.enabled && skill.effective) {
            result.push(SlashItem {
                kind: "skill".to_string(),
                id: skill.name.clone(),
                label: skill.name.clone(),
                title: Some(skill.title.clone()),
                description: skill.description.clone(),
                badge: source_badge(&skill.source),
                disabled: false,
                disabled_hint: None,
            });
        }
        result
    }

    /// 按 `/` 之后的文本过滤：`skill:xxx` 只筛技能，其余按 id/title/label/description 子串。
    pub fn filter(items: &[SlashItem], query: &str) -> Vec<SlashItem> {
        let q = query.trim().to_lowercase();
        if let Some(rest) = q.strip_prefix("skill:") {
            let rest = rest.trim();
            return items
                .iter()
                .filter(|item| {
                    item.kind == "skill" && (rest.is_empty() || matches_name_or_title(item, rest))
                })
                .cloned()
                .collect();
        }
        if q.is_empty() {
            return items.to_vec();
        }
        items
            .iter()
            .filter(|item| {
                matches_name_or_title(item, &q)
                    || item.label.to_lowercase().contains(&q)
                    || item.description.to_lowercase().contains(&q)
            })
            .cloned()
            .collect()
    }

    /// 输入是否应触发菜单：单行且以 `/` 开头；返回去掉首字符的剩余。
    pub fn query(text: &str) -> Option<String> {
        if !text.starts_with('/') || text.contains('\n') {
            return None;
        }
        Some(text.chars().skip(1).collect())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn skill(name: &str, title: &str, source: &str, enabled: bool, effective: bool) -> SkillOut {
        SkillOut {
            key: format!("skill-{name}"),
            name: name.to_string(),
            title: title.to_string(),
            description: "示例说明".to_string(),
            source: source.to_string(),
            enabled,
            effective,
            ..Default::default()
        }
    }

    #[test]
    fn items_orders_commands_first_and_filters_skills() {
        let skills = vec![
            skill("draft", "起草助手", "user", true, true),
            skill("disabled-one", "停用", "team", false, true),
            skill("shadowed", "被遮蔽", "law_firm", true, false),
        ];
        let items = SlashCommand::items(&skills, false, true);
        assert_eq!(items.len(), 3);
        assert_eq!(items[0].id, "compact");
        assert!(items[0].disabled);
        assert_eq!(items[0].disabled_hint.as_deref(), Some("先开始对话"));
        assert_eq!(items[1].id, "manage-skills");
        assert!(!items[1].disabled);
        assert_eq!(items[2].id, "draft");
        assert_eq!(items[2].badge.as_deref(), Some("我的"));
        assert_eq!(items[2].title.as_deref(), Some("起草助手"));
    }

    #[test]
    fn items_respects_session_and_compaction_flags() {
        let with_session = SlashCommand::items(&[], true, true);
        assert_eq!(with_session.len(), 2);
        assert!(!with_session[0].disabled);
        assert_eq!(with_session[0].disabled_hint, None);

        let no_compaction = SlashCommand::items(&[], true, false);
        assert_eq!(no_compaction.iter().map(|i| i.id.clone()).collect::<Vec<_>>(), vec!["manage-skills"]);
    }

    #[test]
    fn filter_and_query_match_swift_semantics() {
        let skills = vec![
            skill("draft", "起草助手", "user", true, true),
            skill("review", "审查合同", "law_firm", true, true),
        ];
        let items = SlashCommand::items(&skills, true, true);

        assert_eq!(SlashCommand::filter(&items, "  ").len(), items.len());
        assert_eq!(
            SlashCommand::filter(&items, "skill:").iter().map(|i| i.id.clone()).collect::<Vec<_>>(),
            vec!["draft", "review"]
        );
        assert_eq!(
            SlashCommand::filter(&items, "skill:起草").iter().map(|i| i.id.clone()).collect::<Vec<_>>(),
            vec!["draft"]
        );
        assert_eq!(
            SlashCommand::filter(&items, "管理").iter().map(|i| i.id.clone()).collect::<Vec<_>>(),
            vec!["manage-skills"]
        );
        assert_eq!(
            SlashCommand::filter(&items, "审查").iter().map(|i| i.id.clone()).collect::<Vec<_>>(),
            vec!["review"]
        );
        assert_eq!(SlashCommand::filter(&items, "示例说明").len(), 2);

        assert_eq!(SlashCommand::query("/skill:draft"), Some("skill:draft".to_string()));
        assert_eq!(SlashCommand::query("hello"), None);
        assert_eq!(SlashCommand::query("/a\nb"), None);
    }
}

//! 侧边栏会话树：通用对话 / 项目（合同）→ 子项目（案件）/ 后台任务。
//!
//! 对齐 Apple `FachuanKit/SessionTree.swift`（其 Web 原型为 `domain/location.ts` 的 `groupSessions`）：
//! 合同会话挂项目组、案件会话挂子项目组（归属合同已知时嵌套在项目组下）；
//! `scope_name` 是后端列表接口批量注水的业务名，缺失时回退「合同 #id」「案件 #id」。

use crate::models::{AgentSession, ScopeOption};
use std::collections::{BTreeMap, BTreeSet, HashMap};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SessionGroupKind {
    Chat,
    Contract,
    CaseGroup,
    Task,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SessionGroupNode {
    pub id: String,
    pub kind: SessionGroupKind,
    pub label: String,
    pub ref_id: Option<i64>,
    pub sessions: Vec<AgentSession>,
    pub children: Vec<SessionGroupNode>,
}

impl SessionGroupNode {
    pub fn flattened_session_count(&self) -> usize {
        self.sessions.len()
            + self
                .children
                .iter()
                .map(SessionGroupNode::flattened_session_count)
                .sum::<usize>()
    }
}

pub struct SessionTreeBuilder;

impl SessionTreeBuilder {
    /// 把会话列表组织成「通用对话 + 项目（合同，含其下子项目案件）+ 孤儿子项目 + 后台任务」。
    pub fn build(sessions: &[AgentSession], scope_options: &[ScopeOption]) -> Vec<SessionGroupNode> {
        // 上游列表异常/重复数据不能崩溃；保留首次出现的名称，与列表顺序一致。
        let mut contract_names: HashMap<i64, String> = HashMap::new();
        let mut case_names: HashMap<i64, String> = HashMap::new();
        for option in scope_options {
            if option.kind == "contract" {
                if let Some(id) = option.contract_id {
                    contract_names.entry(id).or_insert_with(|| option.name.clone());
                }
            } else if option.kind == "case" {
                if let Some(id) = option
                    .id
                    .rsplit(':')
                    .next()
                    .and_then(|raw| raw.trim().parse::<i64>().ok())
                {
                    case_names.entry(id).or_insert_with(|| option.name.clone());
                }
            }
        }

        let mut chat_sessions: Vec<&AgentSession> = Vec::new();
        let mut task_sessions: Vec<&AgentSession> = Vec::new();
        let mut contract_direct: BTreeMap<i64, Vec<&AgentSession>> = BTreeMap::new();
        let mut case_sessions: BTreeMap<i64, Vec<&AgentSession>> = BTreeMap::new();
        let mut case_contract: HashMap<i64, i64> = HashMap::new();
        let mut case_name_fallback: HashMap<i64, String> = HashMap::new();

        for session in sessions {
            let origin = session.origin.as_deref().unwrap_or("");
            if origin == "task" {
                task_sessions.push(session);
                continue;
            }
            if let Some(case_id) = session.case_id {
                case_sessions.entry(case_id).or_default().push(session);
                if let Some(contract_id) = session.contract_id {
                    case_contract.insert(case_id, contract_id);
                }
                if let Some(name) = session.scope_name.as_deref() {
                    if !name.trim().is_empty() {
                        case_name_fallback.insert(case_id, name.to_string());
                    }
                }
                continue;
            }
            if let Some(contract_id) = session.contract_id {
                contract_direct.entry(contract_id).or_default().push(session);
                continue;
            }
            chat_sessions.push(session);
        }

        let mut nodes: Vec<SessionGroupNode> = Vec::new();
        let mut placed_cases: BTreeSet<i64> = BTreeSet::new();

        // 项目（合同）组：直属合同会话 + 归属它的子项目（案件）组
        let mut contract_ids: BTreeSet<i64> = contract_direct.keys().copied().collect();
        contract_ids.extend(case_contract.values().copied());
        for contract_id in contract_ids {
            let direct = sorted_sessions(contract_direct.get(&contract_id).cloned().unwrap_or_default());
            let mut children: Vec<SessionGroupNode> = Vec::new();
            for (&case_id, _) in case_sessions.iter() {
                if case_contract.get(&case_id) != Some(&contract_id) {
                    continue;
                }
                placed_cases.insert(case_id);
                let case_list = sorted_sessions(case_sessions.get(&case_id).cloned().unwrap_or_default());
                let label = case_label(&case_names, &case_name_fallback, case_id);
                children.push(SessionGroupNode {
                    id: format!("case:{}", case_id),
                    kind: SessionGroupKind::CaseGroup,
                    label,
                    ref_id: Some(case_id),
                    sessions: case_list,
                    children: Vec::new(),
                });
            }
            let label = contract_names.get(&contract_id).cloned().unwrap_or_else(|| {
                direct
                    .iter()
                    .filter_map(|s| s.scope_name.as_deref())
                    .map(str::trim)
                    .find(|name| !name.is_empty())
                    .map(str::to_string)
                    .unwrap_or_else(|| format!("合同 #{}", contract_id))
            });
            nodes.push(SessionGroupNode {
                id: format!("contract:{}", contract_id),
                kind: SessionGroupKind::Contract,
                label,
                ref_id: Some(contract_id),
                sessions: direct,
                children,
            });
        }

        // 孤儿子项目（合同归属未知）
        for (&case_id, _) in case_sessions.iter() {
            if placed_cases.contains(&case_id) {
                continue;
            }
            let case_list = sorted_sessions(case_sessions.get(&case_id).cloned().unwrap_or_default());
            let label = case_label(&case_names, &case_name_fallback, case_id);
            nodes.push(SessionGroupNode {
                id: format!("case:{}", case_id),
                kind: SessionGroupKind::CaseGroup,
                label,
                ref_id: Some(case_id),
                sessions: case_list,
                children: Vec::new(),
            });
        }

        // 通用对话 / 后台任务
        if !chat_sessions.is_empty() {
            nodes.push(SessionGroupNode {
                id: "chat".to_string(),
                kind: SessionGroupKind::Chat,
                label: "通用对话".to_string(),
                ref_id: None,
                sessions: sorted_sessions(chat_sessions),
                children: Vec::new(),
            });
        }
        if !task_sessions.is_empty() {
            nodes.push(SessionGroupNode {
                id: "task".to_string(),
                kind: SessionGroupKind::Task,
                label: "后台任务".to_string(),
                ref_id: None,
                sessions: sorted_sessions(task_sessions),
                children: Vec::new(),
            });
        }

        // 组间排序：按组内最新会话时间倒序（同 Web groupSessions）
        nodes.sort_by(|a, b| group_latest(b).cmp(&group_latest(a)));
        nodes
    }

    /// 搜索过滤：保留命中会话、含命中子项的分组与路径上的祖先分组；组名命中时保留整组。
    pub fn filter(nodes: &[SessionGroupNode], query: &str) -> Vec<SessionGroupNode> {
        let q = query.trim();
        if q.is_empty() {
            return nodes.to_vec();
        }
        let needle = q.to_lowercase();
        let mut out: Vec<SessionGroupNode> = Vec::new();
        for node in nodes {
            if node.label.to_lowercase().contains(&needle) {
                out.push(node.clone());
                continue;
            }
            let children = Self::filter(&node.children, q);
            let sessions: Vec<AgentSession> = node
                .sessions
                .iter()
                .filter(|s| s.title.to_lowercase().contains(&needle))
                .cloned()
                .collect();
            if !sessions.is_empty() || !children.is_empty() {
                out.push(SessionGroupNode {
                    id: node.id.clone(),
                    kind: node.kind,
                    label: node.label.clone(),
                    ref_id: node.ref_id,
                    sessions,
                    children,
                });
            }
        }
        out
    }
}

fn case_label(
    case_names: &HashMap<i64, String>,
    fallback: &HashMap<i64, String>,
    case_id: i64,
) -> String {
    let resolved = case_names
        .get(&case_id)
        .or_else(|| fallback.get(&case_id))
        .filter(|name| !name.is_empty());
    match resolved {
        Some(name) => name.clone(),
        None => format!("案件 #{}", case_id),
    }
}

fn sorted_sessions(list: Vec<&AgentSession>) -> Vec<AgentSession> {
    let mut owned: Vec<AgentSession> = list.into_iter().cloned().collect();
    owned.sort_by(|a, b| b.updated_at.cmp(&a.updated_at));
    owned
}

/// 组内最新会话时间（含子组），按字符串比较（ISO8601 字典序即时间序）。
fn group_latest(node: &SessionGroupNode) -> String {
    let mut latest = String::new();
    for session in &node.sessions {
        if session.updated_at > latest {
            latest = session.updated_at.clone();
        }
    }
    for child in &node.children {
        let child_latest = group_latest(child);
        if child_latest > latest {
            latest = child_latest;
        }
    }
    latest
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::AgentSession;

    fn session(id: &str, title: &str, updated: &str) -> AgentSession {
        AgentSession {
            session_id: id.to_string(),
            title: title.to_string(),
            updated_at: updated.to_string(),
            ..Default::default()
        }
    }

    #[test]
    fn groups_chat_contract_case_and_task_sessions() {
        let mut contract_session = session("s-contract", "合同审查", "2024-05-02T10:00:00Z");
        contract_session.origin = Some("contract".into());
        contract_session.contract_id = Some(7);

        let mut case_session = session("s-case", "案件分析", "2024-05-03T10:00:00Z");
        case_session.origin = Some("case".into());
        case_session.case_id = Some(11);
        case_session.contract_id = Some(7);

        let chat = session("s-chat", "通用问答", "2024-05-01T10:00:00Z");

        let mut task = session("s-task", "后台起草", "2024-05-04T10:00:00Z");
        task.origin = Some("task".into());

        let scope_options = vec![ScopeOption {
            id: "contract:7".into(),
            kind: "contract".into(),
            name: "样例采购合同".into(),
            contract_id: Some(7),
            status: None,
        }];

        let nodes = SessionTreeBuilder::build(
            &[contract_session, case_session, chat, task],
            &scope_options,
        );
        assert_eq!(nodes.len(), 3);
        // 最新会话最靠前：后台任务组（05-04）> 项目组（子案件 05-03）> 通用对话（05-01）
        assert_eq!(nodes[0].id, "task");
        assert_eq!(nodes[1].id, "contract:7");
        assert_eq!(nodes[1].label, "样例采购合同");
        assert_eq!(nodes[1].children.len(), 1);
        assert_eq!(nodes[1].children[0].id, "case:11");
        // scope_name 缺失 → 「案件 #11」
        assert_eq!(nodes[1].children[0].label, "案件 #11");
        assert_eq!(nodes[1].flattened_session_count(), 2);
        assert_eq!(nodes[2].id, "chat");
    }

    #[test]
    fn orphan_case_uses_scope_name_fallback_and_sorted_ids() {
        let mut first = session("s-2", "案件乙", "2024-06-02T10:00:00Z");
        first.origin = Some("case".into());
        first.case_id = Some(22);
        first.scope_name = Some("样例案件二号".into());

        let mut second = session("s-1", "案件甲", "2024-06-01T10:00:00Z");
        second.origin = Some("case".into());
        second.case_id = Some(21);

        let nodes = SessionTreeBuilder::build(&[first, second], &[]);
        assert_eq!(nodes.len(), 2);
        assert_eq!(nodes[0].id, "case:22");
        assert_eq!(nodes[0].label, "样例案件二号");
        assert_eq!(nodes[1].id, "case:21");
        assert_eq!(nodes[1].label, "案件 #21");
    }

    #[test]
    fn filter_keeps_matching_sessions_and_ancestors() {
        let mut contract_session = session("s-contract", "合同审查", "2024-05-02T10:00:00Z");
        contract_session.origin = Some("contract".into());
        contract_session.contract_id = Some(7);

        let mut case_session = session("s-case", "股权质押分析", "2024-05-03T10:00:00Z");
        case_session.origin = Some("case".into());
        case_session.case_id = Some(11);
        case_session.contract_id = Some(7);

        let nodes = SessionTreeBuilder::build(&[contract_session, case_session], &[]);

        let filtered = SessionTreeBuilder::filter(&nodes, "股权");
        assert_eq!(filtered.len(), 1);
        assert_eq!(filtered[0].id, "contract:7");
        assert!(filtered[0].sessions.is_empty());
        assert_eq!(filtered[0].children.len(), 1);
        assert_eq!(filtered[0].children[0].sessions.len(), 1);

        // 组名命中保留整组
        let by_group = SessionTreeBuilder::filter(&nodes, "项目");
        assert!(by_group.is_empty());
        let by_label = SessionTreeBuilder::filter(&nodes, "案件 #11");
        assert_eq!(by_label.len(), 1);
        assert_eq!(by_label[0].children.len(), 1);

        // 空查询原样返回
        assert_eq!(SessionTreeBuilder::filter(&nodes, "  ").len(), nodes.len());
    }
}

//! Parity module `chat_scroll` (ported from native/apple FachuanKit).
//!
//! 聊天滚动位置模型：纯值类型 + 纯函数（对齐 Apple `ChatScrollModel.swift`）。
//!
//! 语义锚点 = 消息稳定 ID + 该行顶部相对视口顶部的偏移。转录高度会变（流式增量、
//! 展开工具行、`loadOlderHistory` 在顶上插一整页），所以不记像素 scrollTop，只记
//! 「读到哪里」。动作（[`ChatScrollAction`]）由调用方翻译成滚动容器调用：
//! - [`ChatScrollAction::FollowBottom`]：贴底跟随；
//! - [`ChatScrollAction::KeepAnchor`]：把指定消息行对齐回原偏移；
//! - [`ChatScrollAction::ShowNewContentBadge`]：上翻阅读时提示有新内容。

use std::collections::HashMap;

/// 滚动锚点：一条消息的稳定 ID + 该行顶部相对视口顶部的偏移。
#[derive(Debug, Clone, PartialEq)]
pub struct ChatScrollAnchor {
    pub id: String,
    /// 锚点行顶部相对滚动容器顶部的偏移（负数 = 行的上半截被切在视口外）。
    pub offset: f64,
}

impl ChatScrollAnchor {
    pub fn new(id: impl Into<String>, offset: f64) -> Self {
        Self {
            id: id.into(),
            offset,
        }
    }
}

/// 某一会话上次离开时的滚动位置。
#[derive(Debug, Clone, PartialEq)]
pub struct ChatScrollPosition {
    pub anchor: Option<ChatScrollAnchor>,
    /// 保存时锚点行在列表中的序号：消息被删除/替代、原 ID 找不到时用它选最近有效锚。
    pub anchor_index: usize,
    pub at_bottom: bool,
}

impl Default for ChatScrollPosition {
    fn default() -> Self {
        Self {
            anchor: None,
            anchor_index: 0,
            at_bottom: true,
        }
    }
}

/// 滚动模型对壳层的动作请求。
#[derive(Debug, Clone, PartialEq)]
pub enum ChatScrollAction {
    FollowBottom { animated: bool },
    KeepAnchor { id: String, offset: f64 },
    ShowNewContentBadge(bool),
}

/// 当前会话的滚动状态。
#[derive(Debug, Clone, PartialEq, Default)]
pub struct ChatScrollState {
    pub session_id: Option<String>,
    pub at_bottom: bool,
    pub anchor: Option<ChatScrollAnchor>,
    pub anchor_index: usize,
    pub shows_new_content_badge: bool,
}

impl ChatScrollState {
    fn new(session_id: Option<String>) -> Self {
        Self {
            session_id,
            at_bottom: true,
            anchor: None,
            anchor_index: 0,
            shows_new_content_badge: false,
        }
    }
}

/// 滚动位置模型：当前会话状态 + per-session 位置表（内存生命周期）。
#[derive(Debug, Clone, PartialEq, Default)]
pub struct ChatScrollModel {
    state: ChatScrollState,
    /// per-session 位置表（内存生命周期；退登/删除会话时 `release`）。
    positions: HashMap<String, ChatScrollPosition>,
}

impl ChatScrollModel {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn state(&self) -> &ChatScrollState {
        &self.state
    }

    pub fn saved_position(&self, session_id: &str) -> Option<&ChatScrollPosition> {
        self.positions.get(session_id)
    }

    /// 初次载入或切回会话。
    /// - 首次进入：贴底（`follow_bottom(animated: false)`）。
    /// - 上次停在底部：贴底。
    /// - 上次停在中间：按锚点恢复；原消息已不存在时选最近的有效锚。
    pub fn open(&mut self, session_id: &str, available_ids: &[String]) -> Vec<ChatScrollAction> {
        self.save_current_position();
        let saved = self.positions.get(session_id).cloned();
        self.state = ChatScrollState::new(Some(session_id.to_string()));

        let Some(saved) = saved else {
            self.state.at_bottom = true;
            return vec![ChatScrollAction::FollowBottom { animated: false }];
        };

        self.state.at_bottom = saved.at_bottom;
        if saved.at_bottom {
            self.state.anchor = saved.anchor;
            self.state.anchor_index = saved.anchor_index;
            return vec![ChatScrollAction::FollowBottom { animated: false }];
        }

        let Some(anchor) = saved.anchor else {
            return Vec::new();
        };
        let Some(resolved) = Self::resolve(&anchor, saved.anchor_index, available_ids) else {
            return Vec::new();
        };
        self.state.anchor_index = position_of(&resolved.id, available_ids)
            .unwrap_or(saved.anchor_index);
        self.state.anchor = Some(resolved.clone());
        self.positions.insert(
            session_id.to_string(),
            ChatScrollPosition {
                anchor: Some(resolved.clone()),
                anchor_index: self.state.anchor_index,
                at_bottom: false,
            },
        );
        vec![ChatScrollAction::KeepAnchor {
            id: resolved.id,
            offset: resolved.offset,
        }]
    }

    /// 主动发送：回到最底部并清掉新内容提示。
    pub fn send(&mut self) -> Vec<ChatScrollAction> {
        let mut actions = vec![ChatScrollAction::FollowBottom { animated: true }];
        if self.state.shows_new_content_badge {
            self.state.shows_new_content_badge = false;
            actions.push(ChatScrollAction::ShowNewContentBadge(false));
        }
        self.state.at_bottom = true;
        self.state.anchor = None;
        self.save_current_position();
        actions
    }

    /// 用户滚动：上翻只记录语义锚点，绝不触发贴底；回到底部时收起新内容提示。
    pub fn user_scrolled(
        &mut self,
        at_bottom: bool,
        anchor: Option<ChatScrollAnchor>,
        available_ids: &[String],
    ) -> Vec<ChatScrollAction> {
        self.state.at_bottom = at_bottom;
        if at_bottom {
            self.state.anchor = None;
            self.state.anchor_index = available_ids.len().saturating_sub(1);
            let mut actions = Vec::new();
            if self.state.shows_new_content_badge {
                self.state.shows_new_content_badge = false;
                actions.push(ChatScrollAction::ShowNewContentBadge(false));
            }
            self.save_current_position();
            return actions;
        }
        if let Some(anchor) = anchor {
            if let Some(index) = position_of(&anchor.id, available_ids) {
                self.state.anchor_index = index;
            }
            self.state.anchor = Some(anchor);
        } else {
            self.state.anchor = None;
        }
        self.save_current_position();
        Vec::new()
    }

    /// 转录内容变化（流式增量 / 新消息）：贴底时跟随；用户上翻时只弹新内容提示，不跳底。
    pub fn content_did_change(&mut self, available_ids: &[String]) -> Vec<ChatScrollAction> {
        if self.state.at_bottom {
            return vec![ChatScrollAction::FollowBottom { animated: false }];
        }
        if let Some(anchor) = &self.state.anchor {
            if let Some(index) = position_of(&anchor.id, available_ids) {
                self.state.anchor_index = index;
            }
        }
        if !self.state.shows_new_content_badge {
            self.state.shows_new_content_badge = true;
            return vec![ChatScrollAction::ShowNewContentBadge(true)];
        }
        Vec::new()
    }

    /// `loadOlderHistory` 头插一页：保持用户正在读的那一行和视口偏移不变（不跳底）。
    pub fn load_older_history(
        &mut self,
        available_ids: &[String],
        anchor: &ChatScrollAnchor,
    ) -> Vec<ChatScrollAction> {
        let Some(resolved) = Self::resolve(anchor, self.state.anchor_index, available_ids) else {
            return Vec::new();
        };
        self.state.at_bottom = false;
        self.state.anchor_index =
            position_of(&resolved.id, available_ids).unwrap_or(self.state.anchor_index);
        self.state.anchor = Some(resolved.clone());
        self.save_current_position();
        vec![ChatScrollAction::KeepAnchor {
            id: resolved.id,
            offset: resolved.offset,
        }]
    }

    /// 用户点「回到底部」：贴底并收起提示。
    pub fn scroll_to_bottom(&mut self) -> Vec<ChatScrollAction> {
        let mut actions = vec![ChatScrollAction::FollowBottom { animated: true }];
        if self.state.shows_new_content_badge {
            self.state.shows_new_content_badge = false;
            actions.push(ChatScrollAction::ShowNewContentBadge(false));
        }
        self.state.at_bottom = true;
        self.state.anchor = None;
        self.save_current_position();
        actions
    }

    /// 删除会话 / 退登时释放该会话记录。
    pub fn release(&mut self, session_id: &str) {
        self.positions.remove(session_id);
        if self.state.session_id.as_deref() == Some(session_id) {
            self.state = ChatScrollState::new(None);
        }
    }

    /// 把任意（可能越界的）序号夹进 `0..count`；空列表返回 `None`。
    pub fn nearest_anchor_index(index: i64, count: usize) -> Option<usize> {
        if count == 0 {
            return None;
        }
        Some(index.clamp(0, count as i64 - 1) as usize)
    }

    /// 越界序号对应的最近消息 ID；空列表返回 `None`。
    pub fn nearest_anchor_id(index: i64, available_ids: &[String]) -> Option<&String> {
        let resolved = Self::nearest_anchor_index(index, available_ids.len())?;
        available_ids.get(resolved)
    }

    fn resolve(
        anchor: &ChatScrollAnchor,
        saved_index: usize,
        available_ids: &[String],
    ) -> Option<ChatScrollAnchor> {
        if available_ids.is_empty() {
            return None;
        }
        if available_ids.iter().any(|id| id == &anchor.id) {
            return Some(anchor.clone());
        }
        let nearest = Self::nearest_anchor_id(saved_index as i64, available_ids)?;
        Some(ChatScrollAnchor {
            id: nearest.clone(),
            offset: anchor.offset,
        })
    }

    fn save_current_position(&mut self) {
        let Some(session_id) = self.state.session_id.clone() else {
            return;
        };
        self.positions.insert(
            session_id,
            ChatScrollPosition {
                anchor: self.state.anchor.clone(),
                anchor_index: self.state.anchor_index,
                at_bottom: self.state.at_bottom,
            },
        );
    }
}

fn position_of(id: &str, available_ids: &[String]) -> Option<usize> {
    available_ids.iter().position(|candidate| candidate == id)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ids(values: &[&str]) -> Vec<String> {
        values.iter().map(|value| value.to_string()).collect()
    }

    #[test]
    fn first_open_follows_bottom_and_remembers_position() {
        let mut model = ChatScrollModel::new();
        let page = ids(&["u1", "a1"]);
        let actions = model.open("s1", &page);
        assert_eq!(actions, vec![ChatScrollAction::FollowBottom { animated: false }]);
        assert!(model.state().at_bottom);
        assert_eq!(model.state().session_id.as_deref(), Some("s1"));
        // open() 只保存**上一个**会话的位置：首次进入前 s1 还没有历史位置。
        assert!(model.saved_position("s1").is_none());
        model.user_scrolled(false, Some(ChatScrollAnchor::new("a1", -4.0)), &page);
        let saved = model.saved_position("s1").expect("saved position");
        assert!(!saved.at_bottom);
        assert_eq!(saved.anchor, Some(ChatScrollAnchor::new("a1", -4.0)));
    }

    #[test]
    fn scrolling_up_records_anchor_without_following_bottom() {
        let mut model = ChatScrollModel::new();
        let page = ids(&["u1", "a1", "u2", "a2"]);
        model.open("s1", &page);
        let actions = model.user_scrolled(false, Some(ChatScrollAnchor::new("a1", -12.5)), &page);
        assert!(actions.is_empty(), "上翻不得触发任何贴底动作");
        assert_eq!(model.state().anchor.clone(), Some(ChatScrollAnchor::new("a1", -12.5)));
        assert_eq!(model.state().anchor_index, 1);
        assert!(!model.state().at_bottom);

        // 内容变化：上翻时只弹一次新内容提示。
        assert_eq!(
            model.content_did_change(&page),
            vec![ChatScrollAction::ShowNewContentBadge(true)]
        );
        assert!(model.content_did_change(&page).is_empty());
        assert!(model.state().shows_new_content_badge);
    }

    #[test]
    fn switching_sessions_restores_saved_anchor_and_falls_back_to_nearest() {
        let mut model = ChatScrollModel::new();
        let page = ids(&["u1", "a1", "u2", "a2"]);
        model.open("s1", &page);
        model.user_scrolled(false, Some(ChatScrollAnchor::new("a1", -20.0)), &page);

        model.open("s2", &ids(&["u9"]));
        assert!(model.state().at_bottom, "新会话首次进入贴底");

        // 切回 s1：原锚点仍在 → 精确恢复。
        let restore = model.open("s1", &page);
        assert_eq!(
            restore,
            vec![ChatScrollAction::KeepAnchor {
                id: "a1".to_string(),
                offset: -20.0
            }]
        );

        // 原锚点被删（替换为 a1x）→ 按保存序号选最近有效锚并保留偏移。
        let replaced = ids(&["u1", "a1x", "u2", "a2"]);
        model.open("s2", &ids(&["u9"]));
        let fallback = model.open("s1", &replaced);
        assert_eq!(
            fallback,
            vec![ChatScrollAction::KeepAnchor {
                id: "a1x".to_string(),
                offset: -20.0
            }]
        );
        assert_eq!(model.state().anchor_index, 1);
    }

    #[test]
    fn opening_mid_scroll_session_with_empty_list_emits_nothing() {
        let mut model = ChatScrollModel::new();
        let page = ids(&["u1", "a1"]);
        model.open("s1", &page);
        model.user_scrolled(false, Some(ChatScrollAnchor::new("a1", -5.0)), &page);
        assert!(model.open("s2", &ids(&["u9"])).len() == 1);
        assert!(model.open("s1", &[]).is_empty(), "空列表没有可恢复的锚点");
    }

    #[test]
    fn send_and_scroll_to_bottom_clear_badge_and_follow() {
        let mut model = ChatScrollModel::new();
        let page = ids(&["u1", "a1"]);
        model.open("s1", &page);
        model.user_scrolled(false, Some(ChatScrollAnchor::new("a1", -3.0)), &page);
        model.content_did_change(&page);

        assert_eq!(
            model.send(),
            vec![
                ChatScrollAction::FollowBottom { animated: true },
                ChatScrollAction::ShowNewContentBadge(false),
            ]
        );
        assert!(model.state().at_bottom);
        assert!(model.state().anchor.is_none());
        assert!(!model.state().shows_new_content_badge);

        // 无提示时只贴底。
        assert_eq!(
            model.scroll_to_bottom(),
            vec![ChatScrollAction::FollowBottom { animated: true }]
        );
    }

    #[test]
    fn load_older_history_keeps_reading_row() {
        let mut model = ChatScrollModel::new();
        let page = ids(&["u2", "a2"]);
        model.open("s1", &page);
        model.user_scrolled(false, Some(ChatScrollAnchor::new("u2", -8.0)), &page);

        let older = ids(&["u0", "a0", "u1", "a1", "u2", "a2"]);
        let actions = model.load_older_history(&older, &ChatScrollAnchor::new("u2", -8.0));
        assert_eq!(
            actions,
            vec![ChatScrollAction::KeepAnchor {
                id: "u2".to_string(),
                offset: -8.0
            }]
        );
        assert_eq!(model.state().anchor_index, 4);
        assert!(!model.state().at_bottom);
    }

    #[test]
    fn nearest_anchor_helpers_clamp_and_report_empty() {
        assert_eq!(ChatScrollModel::nearest_anchor_index(-5, 3), Some(0));
        assert_eq!(ChatScrollModel::nearest_anchor_index(9, 3), Some(2));
        assert_eq!(ChatScrollModel::nearest_anchor_index(0, 0), None);

        let page = ids(&["u1", "a1"]);
        assert_eq!(ChatScrollModel::nearest_anchor_id(99, &page).map(String::as_str), Some("a1"));
        assert_eq!(ChatScrollModel::nearest_anchor_id(-1, &page).map(String::as_str), Some("u1"));
        assert!(ChatScrollModel::nearest_anchor_id(0, &[]).is_none());
    }

    #[test]
    fn release_forgets_session_and_resets_current_state() {
        let mut model = ChatScrollModel::new();
        let page = ids(&["u1", "a1"]);
        model.open("s1", &page);
        model.user_scrolled(false, Some(ChatScrollAnchor::new("a1", -1.0)), &page);
        model.release("s1");
        assert!(model.saved_position("s1").is_none());
        assert!(model.state().session_id.is_none());
        assert!(model.state().at_bottom);

        // 释放后再进入等于首次进入。
        assert_eq!(
            model.open("s1", &page),
            vec![ChatScrollAction::FollowBottom { animated: false }]
        );
    }
}

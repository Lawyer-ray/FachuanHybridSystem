//! Parity module `chat_layout` (ported from native/apple FachuanKit).
//!
//! 聊天工作台的可用宽度裁决与三栏几何（对齐 Apple `ChatLayout.swift` +
//! `ChatLayoutPreferences.swift` 的纯宽度策略与清洗，**不含**平台偏好存储）：
//! 只用真实可用宽度与动态字号等输入决定列数与默认面板，不把 CSS 像素当设备型号，
//! 也不在布局切换时重建会话数据。

use serde::{Deserialize, Serialize};

/// 动态字号（text scale）允许区间；与 Apple `FachuanTextScale.clampRange` 同值。
pub const TEXT_SCALE_LOWER: f64 = 0.85;
pub const TEXT_SCALE_UPPER: f64 = 1.65;

/// 侧栏理想宽随界面字号放宽的每单位增量：1.0 → 304；1.6 → 348。
/// （44 / 0.6 = 73.333…，1.6 时精确落 348 而非 347.998）
pub const SIDEBAR_TEXT_SCALE_BONUS_PER_UNIT: f64 = 73.333_333_333_333_33;

/// 聊天工作台的列数裁决结果。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ChatLayoutMode {
    /// 宽 Mac / 宽 iPad：侧栏 + 聊天；打开来源/稿件时第三栏。
    Wide,
    /// 小 Mac / 中等 iPad 分屏：聊天为主，侧栏可折叠为覆盖层。
    Medium,
    /// iPhone / 紧凑尺寸：单栏。
    Compact,
}

/// 三栏几何的单一真源：视图、阈值判定与偏好持久化都只读这里。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ChatLayoutPolicy {
    pub wide_minimum_width: f64,
    pub medium_minimum_width: f64,
    pub inspector_minimum_width: f64,
    pub sidebar_minimum_width: f64,
    pub chat_minimum_width: f64,
    pub max_reading_width: f64,
    /// 宽屏（`available >= wide_reading_threshold`）时允许正文列放宽到的可读上限（< Web max-w-6xl 1152）。
    pub max_wide_reading_width: f64,
    /// 触发宽屏正文列放宽的聊天可用宽度阈值（默认 1440）。
    pub wide_reading_threshold: f64,
    pub sidebar_ideal_width: f64,
    pub sidebar_maximum_width: f64,
    pub inspector_ideal_width: f64,
    pub inspector_maximum_width: f64,
    /// 侧栏 / 检查器与正文之间由系统分栏绘制的分隔线宽度。
    pub divider_width: f64,
    /// 窄窗自动折叠侧栏后，回开时需要的滞回余量。
    pub sidebar_restore_margin: f64,
    /// 系统分栏（列内边距 + 分栏手柄）实测吃掉的水平余量。
    ///
    /// 分栏存在「内禀最小宽 = 各列 ideal 之和 + chrome」：窗口低于它时系统不压缩列，
    /// 而是把整张分栏居中，导致 `origin.x < 0`、侧栏左侧被裁掉。把这段 chrome 计入可用宽度
    /// 预算，才能保证任何窗口宽度下侧栏要么完整可见、要么整栏收起。
    pub layout_chrome_allowance: f64,
}

impl Default for ChatLayoutPolicy {
    fn default() -> Self {
        Self {
            wide_minimum_width: 880.0,
            medium_minimum_width: 700.0,
            inspector_minimum_width: 340.0,
            sidebar_minimum_width: 272.0,
            chat_minimum_width: 520.0,
            max_reading_width: 780.0,
            max_wide_reading_width: 1060.0,
            wide_reading_threshold: 1440.0,
            sidebar_ideal_width: 304.0,
            sidebar_maximum_width: 368.0,
            inspector_ideal_width: 390.0,
            inspector_maximum_width: 460.0,
            divider_width: 1.0,
            sidebar_restore_margin: 24.0,
            layout_chrome_allowance: 40.0,
        }
    }
}

impl ChatLayoutPolicy {
    /// 侧栏理想宽随界面字号放宽（夹在 `sidebar_ideal_width..=sidebar_maximum_width` 内），
    /// 避免 160% 时侧栏标题被过早截断。
    pub fn scaled_sidebar_ideal_width(&self, text_scale: f64) -> f64 {
        let applied = applied_text_scale(text_scale);
        let bonus = (applied - 1.0).max(0.0) * SIDEBAR_TEXT_SCALE_BONUS_PER_UNIT;
        (self.sidebar_ideal_width + bonus)
            .max(self.sidebar_ideal_width)
            .min(self.sidebar_maximum_width)
    }

    /// 侧栏理想宽随字号放宽后的上限也同步放宽（但不超过 420）。
    pub fn scaled_sidebar_maximum_width(&self, text_scale: f64) -> f64 {
        let applied = applied_text_scale(text_scale);
        let bonus = (applied - 1.0).max(0.0) * 24.0;
        (self.sidebar_maximum_width + bonus)
            .max(self.sidebar_maximum_width)
            .min(420.0)
    }

    /// 正文列可读上限：窗口可用宽达到 `wide_reading_threshold` 后从 `max_reading_width`
    /// 线性放宽到 `max_wide_reading_width`（240pt 内平滑，避免跨阈值跳变）。
    /// `available_width` 缺省时用 `chat_width` 替代。
    pub fn reading_width(&self, chat_width: f64, available_width: Option<f64>) -> f64 {
        let usable = (chat_width - 32.0).max(0.0);
        let narrow = self.max_reading_width.min(usable);
        let trigger = available_width.unwrap_or(chat_width);
        if trigger < self.wide_reading_threshold || self.max_wide_reading_width <= self.max_reading_width {
            return narrow;
        }
        let ramp = ((trigger - self.wide_reading_threshold).max(0.0) / 240.0).min(1.0);
        let wide_cap = self.max_wide_reading_width.min(
            self.max_reading_width
                + (self.max_wide_reading_width - self.max_reading_width) * ramp,
        );
        wide_cap.min(usable)
    }

    /// 居中阅读列的左右留白（宽屏不贴窗口边）。
    pub fn overlay_inset(container_width: f64, reading_width: f64, horizontal_padding: f64) -> f64 {
        let safe_container = if container_width.is_finite() {
            container_width.max(0.0)
        } else {
            0.0
        };
        if !reading_width.is_finite() || reading_width <= 0.0 {
            return horizontal_padding;
        }
        ((safe_container - reading_width) / 2.0).max(horizontal_padding)
    }

    /// 首页 hero 内容宽度：常规屏 680–760，宽屏放宽到上限 860。
    pub fn hero_content_width(reading_width: f64) -> f64 {
        let safe = if reading_width.is_finite() {
            reading_width.max(0.0)
        } else {
            0.0
        };
        if safe <= 0.0 {
            return 760.0;
        }
        if safe >= 900.0 {
            return safe.min(860.0);
        }
        safe.min(760.0)
    }

    /// 侧栏 + 分隔线 + 聊天 + 分隔线 + 检查器同时停靠的名义最小宽度（默认 1134）。
    /// 实际可用阈值还必须叠加 `layout_chrome_allowance`（见
    /// [`ChatLayoutPolicy::docked_inspector_minimum_available_width`]）。
    pub fn docked_inspector_minimum_width(&self) -> f64 {
        self.sidebar_minimum_width
            + self.divider_width
            + self.chat_minimum_width
            + self.divider_width
            + self.inspector_minimum_width
    }

    /// 侧栏折叠时，聊天 + 分隔线 + 检查器停靠的名义最小宽度（默认 861）。
    pub fn collapsed_sidebar_inspector_minimum_width(&self) -> f64 {
        self.chat_minimum_width + self.divider_width + self.inspector_minimum_width
    }

    /// 侧栏保持展开所需的最小可用宽度（默认 833）。
    pub fn wide_sidebar_minimum_available_width(&self) -> f64 {
        self.sidebar_minimum_width + self.divider_width + self.chat_minimum_width + self.layout_chrome_allowance
    }

    /// 检查器能真正停靠（而非覆盖/sheet）所需的最小可用宽度。
    pub fn docked_inspector_minimum_available_width(
        &self,
        sidebar_width: f64,
        inspector_width: f64,
        sidebar_visible: bool,
    ) -> f64 {
        (if sidebar_visible {
            sidebar_width + self.divider_width
        } else {
            0.0
        }) + self.chat_minimum_width
            + self.divider_width
            + inspector_width
            + self.layout_chrome_allowance
    }
}

/// 裁决结果：列模式、面板可见性与喂给分栏的理想宽。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ChatLayoutDecision {
    pub mode: ChatLayoutMode,
    /// 侧栏默认展开（宽屏保持左导航；中屏默认收起）。
    pub sidebar_visible: bool,
    /// 当前可用宽度是否放得下 侧栏 + 聊天 + 检查器。
    pub can_show_inspector: bool,
    /// 检查器打开时无法停靠（以覆盖/sheet 方式呈现）。
    pub inspector_as_overlay: bool,
    pub chat_width: f64,
    /// 正文与 Composer 共享的阅读宽度上限。
    pub reading_width: f64,
    /// 随可用宽度夹紧后的侧栏上限。
    pub sidebar_maximum_width: f64,
    /// 已按可用宽度夹紧的侧栏理想宽：保证 侧栏 ideal + 聊天最小宽 + chrome ≤ 可用宽度。
    pub sidebar_width: f64,
    /// 随可用宽度夹紧后的检查器上限（仅 `can_show_inspector` 时非零语义）。
    pub inspector_maximum_width: f64,
    /// 已按可用宽度夹紧的检查器理想宽：保证三列 ideal 之和 + chrome ≤ 可用宽度。
    pub inspector_width: f64,
}

/// 裁决输入：窗口/容器可用宽 + 面板偏好。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ChatLayoutRequest {
    pub width: f64,
    pub sidebar_preferred: bool,
    pub inspector_open: bool,
    pub sidebar_preferred_width: f64,
    pub inspector_preferred_width: f64,
    pub text_scale: f64,
}

impl Default for ChatLayoutRequest {
    fn default() -> Self {
        let policy = ChatLayoutPolicy::default();
        Self {
            width: 0.0,
            sidebar_preferred: true,
            inspector_open: false,
            sidebar_preferred_width: policy.sidebar_ideal_width,
            inspector_preferred_width: policy.inspector_ideal_width,
            text_scale: 1.0,
        }
    }
}

impl ChatLayoutRequest {
    pub fn new(width: f64) -> Self {
        Self {
            width,
            ..Self::default()
        }
    }
}

pub struct ChatLayout;

impl ChatLayout {
    /// 居中阅读列的左右留白。
    pub fn overlay_inset(container_width: f64, reading_width: f64, horizontal_padding: f64) -> f64 {
        ChatLayoutPolicy::overlay_inset(container_width, reading_width, horizontal_padding)
    }

    /// 首页 hero 宽度。
    pub fn hero_content_width(reading_width: f64) -> f64 {
        ChatLayoutPolicy::hero_content_width(reading_width)
    }

    /// 根据窗口/容器宽度裁决列数；宽度未知（0）按宽布局处理，不闪缩。
    ///
    /// 关键不变量：系统分栏的内禀最小宽 = 各列 ideal 之和 + chrome；窗口低于它时不是压缩列，
    /// 而是居中分栏、左侧被裁。因此返回的 `sidebar_width` / `inspector_width` 都是**已按可用宽度
    /// 夹紧、可以直接喂给分栏的理想宽**，且 `can_show_inspector` 只有在「侧栏理想宽 + 聊天最小宽 +
    /// 检查器理想宽 + 2*分隔 + chrome ≤ 可用宽度」时才为真。
    pub fn decide(request: &ChatLayoutRequest, policy: &ChatLayoutPolicy) -> ChatLayoutDecision {
        let available = request.width.max(0.0);
        let policy_max_sidebar = policy.scaled_sidebar_maximum_width(request.text_scale);
        let scaled_sidebar_preferred = if request.text_scale > 1.0 {
            request
                .sidebar_preferred_width
                .max(policy.scaled_sidebar_ideal_width(request.text_scale))
                .min(policy_max_sidebar)
        } else {
            request.sidebar_preferred_width
        };
        let mode = if available == 0.0 || available >= policy.wide_minimum_width {
            ChatLayoutMode::Wide
        } else if available >= policy.medium_minimum_width {
            ChatLayoutMode::Medium
        } else {
            ChatLayoutMode::Compact
        };
        let pref_sidebar = clamp_range(
            scaled_sidebar_preferred,
            policy.sidebar_minimum_width,
            policy_max_sidebar,
            policy.scaled_sidebar_ideal_width(request.text_scale),
        );
        let pref_inspector = clamp_range(
            request.inspector_preferred_width,
            policy.inspector_minimum_width,
            policy.inspector_maximum_width,
            policy.inspector_ideal_width,
        );

        // 非宽屏：单栏聊天，侧栏与检查器都走覆盖层，不参与分栏几何。
        if mode != ChatLayoutMode::Wide {
            let chat_width = available;
            return ChatLayoutDecision {
                mode,
                sidebar_visible: false,
                can_show_inspector: false,
                inspector_as_overlay: request.inspector_open,
                chat_width,
                reading_width: policy.reading_width(chat_width, Some(available)),
                sidebar_maximum_width: policy_max_sidebar,
                sidebar_width: pref_sidebar,
                inspector_maximum_width: policy.inspector_maximum_width,
                inspector_width: pref_inspector,
            };
        }

        // 宽度未知（首帧）沿用默认宽布局，不做几何夹紧。
        if available == 0.0 {
            let sidebar_visible = request.sidebar_preferred;
            let inspector_dock = request.inspector_open;
            let chat_width = policy.max_reading_width + 64.0;
            return ChatLayoutDecision {
                mode: ChatLayoutMode::Wide,
                sidebar_visible,
                can_show_inspector: inspector_dock,
                inspector_as_overlay: request.inspector_open && !inspector_dock,
                chat_width,
                reading_width: policy.max_reading_width.min((chat_width - 32.0).max(0.0)),
                sidebar_maximum_width: policy_max_sidebar,
                sidebar_width: pref_sidebar,
                inspector_maximum_width: policy.inspector_maximum_width,
                inspector_width: pref_inspector,
            };
        }

        // 侧栏保持展开的前提：最小侧栏 + 分隔 + 聊天最小宽 + chrome ≤ 可用宽。
        // 不足则整栏收起，绝不留被负偏移裁掉的半截侧栏。
        let sidebar_visible =
            request.sidebar_preferred && available >= policy.wide_sidebar_minimum_available_width();

        // 检查器关闭时也要把侧栏理想宽夹到「剩余空间能给聊天至少 chat_min」。
        let sidebar_max_without_inspector = policy.sidebar_minimum_width.max(
            policy_max_sidebar.min(
                available
                    - (policy.layout_chrome_allowance + policy.divider_width + policy.chat_minimum_width),
            ),
        );
        let sidebar_width_without_inspector = if sidebar_visible {
            pref_sidebar.min(sidebar_max_without_inspector)
        } else {
            pref_sidebar
        };

        // 检查器停靠阈值：用当前夹紧后的侧栏宽与检查器偏好宽，加 2 条分隔与 chrome。
        let dock_threshold = policy.docked_inspector_minimum_available_width(
            sidebar_width_without_inspector,
            pref_inspector,
            sidebar_visible,
        );
        let can_show_inspector = request.inspector_open && available >= dock_threshold;
        let inspector_as_overlay = request.inspector_open && !can_show_inspector;

        let (sidebar_maximum_width, sidebar_width) = if sidebar_visible {
            let reserved_for_sidebar = policy.layout_chrome_allowance
                + policy.divider_width
                + policy.chat_minimum_width
                + if can_show_inspector {
                    policy.divider_width + pref_inspector
                } else {
                    0.0
                };
            let maximum = policy
                .sidebar_minimum_width
                .max(policy_max_sidebar.min(available - reserved_for_sidebar));
            (maximum, pref_sidebar.min(maximum))
        } else {
            (sidebar_max_without_inspector, pref_sidebar)
        };

        let (inspector_maximum_width, inspector_width) = if can_show_inspector {
            let reserved_for_inspector = policy.layout_chrome_allowance
                + if sidebar_visible {
                    sidebar_width + policy.divider_width
                } else {
                    0.0
                }
                + policy.chat_minimum_width
                + policy.divider_width;
            let maximum = policy
                .inspector_minimum_width
                .max(policy.inspector_maximum_width.min(available - reserved_for_inspector));
            (maximum, pref_inspector.min(maximum))
        } else {
            (policy.inspector_maximum_width, pref_inspector)
        };

        let used = policy.layout_chrome_allowance
            + if sidebar_visible {
                sidebar_width + policy.divider_width
            } else {
                0.0
            }
            + if can_show_inspector {
                inspector_width + policy.divider_width
            } else {
                0.0
            };
        let chat_width = (available - used).max(0.0);
        let reading_width = policy.reading_width(chat_width, Some(available));
        ChatLayoutDecision {
            mode,
            sidebar_visible,
            can_show_inspector,
            inspector_as_overlay,
            chat_width,
            reading_width,
            sidebar_maximum_width,
            sidebar_width,
            inspector_maximum_width,
            inspector_width,
        }
    }
}

/// 非有限值（NaN / ±inf）回落 fallback，越界值 clamp。
fn clamp_range(value: f64, lower: f64, upper: f64, fallback: f64) -> f64 {
    if !value.is_finite() {
        return fallback;
    }
    value.min(upper).max(lower)
}

/// 字号夹进允许区间；非有限值回落 1.0。
fn applied_text_scale(text_scale: f64) -> f64 {
    if text_scale.is_finite() {
        text_scale.min(TEXT_SCALE_UPPER).max(TEXT_SCALE_LOWER)
    } else {
        1.0
    }
}

/// 窗口角色：主窗与「独立办案窗口」共用同一进程，偏好键必须按角色分开。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum ChatWindowRole {
    #[serde(rename = "main")]
    Main,
    #[serde(rename = "secondary-bot")]
    SecondaryBot,
}

impl ChatWindowRole {
    pub fn raw_value(&self) -> &'static str {
        match self {
            ChatWindowRole::Main => "main",
            ChatWindowRole::SecondaryBot => "secondary-bot",
        }
    }
}

/// 三栏几何与开合的持久化值（只存几何与布尔，不存案号、草稿、选中项或任何业务数据）。
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct ChatLayoutPreferences {
    pub sidebar_width: f64,
    pub sidebar_visible: bool,
    pub inspector_width: f64,
    pub inspector_open: bool,
}

impl Default for ChatLayoutPreferences {
    fn default() -> Self {
        let policy = ChatLayoutPolicy::default();
        Self {
            sidebar_width: policy.sidebar_ideal_width,
            sidebar_visible: true,
            inspector_width: policy.inspector_ideal_width,
            inspector_open: false,
        }
    }
}

impl ChatLayoutPreferences {
    /// 账号 × 窗口角色 的偏好键；账号标识沿用账号命名空间标识（改名/跨租户不会撞键）。
    pub fn storage_key(account_identifier: &str, role: ChatWindowRole) -> String {
        format!("{KEY_PREFIX}.v{SCHEMA_VERSION}.{account_identifier}.{}", role.raw_value())
    }

    /// 把任何来源（旧版本、手改配置、损坏 JSON）的数值收进 policy 区间：
    /// 非有限值（NaN / ±inf）回落 ideal，越界值 clamp，绝不把坏宽度送进分栏。
    pub fn sanitized(&self, policy: &ChatLayoutPolicy) -> ChatLayoutPreferences {
        ChatLayoutPreferences {
            sidebar_width: clamp_range(
                self.sidebar_width,
                policy.sidebar_minimum_width,
                policy.sidebar_maximum_width,
                policy.sidebar_ideal_width,
            ),
            sidebar_visible: self.sidebar_visible,
            inspector_width: clamp_range(
                self.inspector_width,
                policy.inspector_minimum_width,
                policy.inspector_maximum_width,
                policy.inspector_ideal_width,
            ),
            inspector_open: self.inspector_open,
        }
    }
}

/// 偏好键前缀与 schema 版本（升版本即可丢弃旧值）。
pub const KEY_PREFIX: &str = "chatLayout";
pub const SCHEMA_VERSION: u32 = 1;

#[cfg(test)]
mod tests {
    use super::*;

    fn decide(width: f64, sidebar_preferred: bool, inspector_open: bool) -> ChatLayoutDecision {
        ChatLayout::decide(
            &ChatLayoutRequest {
                width,
                sidebar_preferred,
                inspector_open,
                ..ChatLayoutRequest::default()
            },
            &ChatLayoutPolicy::default(),
        )
    }

    #[test]
    fn wide_window_keeps_sidebar_and_reading_width() {
        let decision = decide(1340.0, true, false);
        assert_eq!(decision.mode, ChatLayoutMode::Wide);
        assert!(decision.sidebar_visible);
        assert!(!decision.can_show_inspector);
        assert!(!decision.inspector_as_overlay);
        assert_eq!(decision.reading_width, 780.0);
    }

    #[test]
    fn medium_and_compact_windows_single_column() {
        let medium = decide(785.0, true, false);
        assert_eq!(medium.mode, ChatLayoutMode::Medium);
        assert!(!medium.sidebar_visible);
        assert!(medium.chat_width >= 600.0);
        assert_eq!(medium.reading_width, 753.0);

        let compact = decide(390.0, true, true);
        assert_eq!(compact.mode, ChatLayoutMode::Compact);
        assert!(!compact.sidebar_visible);
        assert!(!compact.can_show_inspector);
        assert!(compact.inspector_as_overlay, "窄屏检查器走覆盖，不挤聊天");
        assert!(compact.reading_width < 390.0);
    }

    #[test]
    fn unknown_width_falls_back_to_wide_without_clamping() {
        let decision = ChatLayout::decide(
            &ChatLayoutRequest {
                width: 0.0,
                sidebar_preferred: true,
                inspector_open: true,
                sidebar_preferred_width: 368.0,
                inspector_preferred_width: 460.0,
                text_scale: 1.0,
            },
            &ChatLayoutPolicy::default(),
        );
        assert_eq!(decision.mode, ChatLayoutMode::Wide);
        assert!(decision.sidebar_visible);
        assert!(decision.can_show_inspector);
        assert!(!decision.inspector_as_overlay);
        assert_eq!(decision.sidebar_width, 368.0);
        assert_eq!(decision.inspector_width, 460.0);
        assert_eq!(decision.chat_width, 844.0);
    }

    #[test]
    fn policy_thresholds_derive_from_same_numbers() {
        let policy = ChatLayoutPolicy::default();
        assert_eq!(policy.sidebar_minimum_width, 272.0);
        assert_eq!(policy.chat_minimum_width, 520.0);
        assert_eq!(policy.inspector_minimum_width, 340.0);
        assert_eq!(policy.docked_inspector_minimum_width(), 1134.0);
        assert_eq!(policy.collapsed_sidebar_inspector_minimum_width(), 861.0);
        assert_eq!(policy.layout_chrome_allowance, 40.0);
        assert_eq!(policy.wide_sidebar_minimum_available_width(), 833.0);
        assert_eq!(
            policy.docked_inspector_minimum_available_width(
                policy.sidebar_ideal_width,
                policy.inspector_ideal_width,
                true
            ),
            1256.0
        );

        for width in [1174.0, 1200.0, 1255.0] {
            let decision = decide(width, true, true);
            assert!(!decision.can_show_inspector, "{width} pt 放不下三栏");
            assert!(decision.inspector_as_overlay);
        }
        for width in [1256.0, 1300.0, 1340.0] {
            let decision = decide(width, true, true);
            assert!(decision.can_show_inspector, "{width} pt 放得下三栏");
            assert!(!decision.inspector_as_overlay);
            assert!(decision.chat_width >= policy.chat_minimum_width);
            assert!(decision.inspector_width <= decision.inspector_maximum_width);
        }
    }

    #[test]
    fn collapsed_sidebar_lets_inspector_dock_earlier() {
        let too_narrow = decide(900.0, false, true);
        assert_eq!(too_narrow.mode, ChatLayoutMode::Wide);
        assert!(!too_narrow.sidebar_visible);
        assert!(!too_narrow.can_show_inspector);
        assert!(too_narrow.inspector_as_overlay);

        let docked = decide(960.0, false, true);
        assert_eq!(docked.mode, ChatLayoutMode::Wide);
        assert!(!docked.sidebar_visible);
        assert!(docked.can_show_inspector, "侧栏折叠后 960 pt 可停靠 520 + 1 + 390 + chrome");
        assert!(docked.chat_width >= 520.0);
    }

    #[test]
    fn sidebar_maximum_width_clamps_with_available_width() {
        let wide = decide(1440.0, true, true);
        assert_eq!(wide.sidebar_maximum_width, 368.0);
        assert_eq!(wide.sidebar_width, 304.0);

        // 880 - 40(chrome) - 1(divider) - 520(chatMin) = 319
        let tight = decide(880.0, true, false);
        assert_eq!(tight.sidebar_maximum_width, 319.0);
        assert_eq!(tight.sidebar_width, 304.0);

        let dragged = ChatLayout::decide(
            &ChatLayoutRequest {
                width: 880.0,
                sidebar_preferred_width: 368.0,
                ..ChatLayoutRequest::default()
            },
            &ChatLayoutPolicy::default(),
        );
        assert_eq!(dragged.sidebar_width, 319.0);
        assert!(dragged.chat_width >= 520.0);
    }

    #[test]
    fn resize_invariants_hold_across_widths_and_panel_states() {
        let policy = ChatLayoutPolicy::default();
        let widths = [
            1440.0, 1340.0, 1256.0, 1255.0, 1134.0, 960.0, 900.0, 880.0, 879.0, 700.0, 699.0, 640.0,
            520.0, 390.0,
        ];
        for width in widths {
            for sidebar_preferred in [true, false] {
                for inspector_open in [true, false] {
                    let decision = decide(width, sidebar_preferred, inspector_open);
                    let label = format!("w={width} sidebar={sidebar_preferred} inspector={inspector_open}");
                    if decision.mode != ChatLayoutMode::Wide {
                        assert!(!decision.sidebar_visible, "{label}");
                    }
                    if width >= policy.wide_minimum_width && sidebar_preferred {
                        assert_eq!(
                            decision.sidebar_visible,
                            width >= policy.wide_sidebar_minimum_available_width(),
                            "{label}"
                        );
                    }
                    if decision.sidebar_visible {
                        assert!(decision.sidebar_width >= policy.sidebar_minimum_width, "{label}");
                        assert!(decision.sidebar_width <= policy.sidebar_maximum_width, "{label}");
                        assert!(decision.sidebar_width <= decision.sidebar_maximum_width, "{label}");
                    }
                    if decision.can_show_inspector {
                        let needed = policy.layout_chrome_allowance
                            + if decision.sidebar_visible {
                                decision.sidebar_width + policy.divider_width
                            } else {
                                0.0
                            }
                            + policy.chat_minimum_width
                            + policy.divider_width
                            + decision.inspector_width;
                        assert!(needed <= width + 1e-9, "{label}: 三列内禀最小宽不得超过可用宽度");
                        assert!(decision.inspector_width >= policy.inspector_minimum_width, "{label}");
                        assert!(
                            decision.inspector_width <= decision.inspector_maximum_width,
                            "{label}"
                        );
                    }
                    if width > 0.0 && decision.mode == ChatLayoutMode::Wide {
                        assert!(decision.chat_width >= policy.chat_minimum_width, "{label}");
                        let expected = (width
                            - policy.layout_chrome_allowance
                            - if decision.sidebar_visible {
                                decision.sidebar_width + policy.divider_width
                            } else {
                                0.0
                            }
                            - if decision.can_show_inspector {
                                decision.inspector_width + policy.divider_width
                            } else {
                                0.0
                            })
                        .max(0.0);
                        assert!((decision.chat_width - expected).abs() < 0.001, "{label}");
                    }
                }
            }
        }
    }

    #[test]
    fn reading_width_ramps_and_helpers_behave() {
        let policy = ChatLayoutPolicy::default();
        assert_eq!(policy.reading_width(900.0, None), 780.0);
        // 触发阈值 1440：过阈值后 240pt 内线性放宽到 1060。
        assert_eq!(policy.reading_width(1500.0, Some(1500.0)), 850.0);
        assert_eq!(policy.reading_width(1700.0, Some(1700.0)), 1060.0);
        // 聊天可用宽不足 32pt 时阅读宽为 0，不出现负数。
        assert_eq!(policy.reading_width(20.0, None), 0.0);

        assert_eq!(ChatLayout::overlay_inset(1400.0, 780.0, 16.0), 310.0);
        assert_eq!(ChatLayout::overlay_inset(f64::NAN, 780.0, 16.0), 16.0);
        assert_eq!(ChatLayout::hero_content_width(0.0), 760.0);
        assert_eq!(ChatLayout::hero_content_width(700.0), 700.0);
        assert_eq!(ChatLayout::hero_content_width(1000.0), 860.0);
    }

    #[test]
    fn text_scale_widens_sidebar_ideal_within_bounds() {
        let policy = ChatLayoutPolicy::default();
        assert_eq!(policy.scaled_sidebar_ideal_width(1.0), 304.0);
        assert_eq!(policy.scaled_sidebar_ideal_width(1.6), 348.0);
        assert_eq!(policy.scaled_sidebar_ideal_width(f64::NAN), 304.0);
        assert_eq!(policy.scaled_sidebar_maximum_width(1.0), 368.0);
        assert_eq!(policy.scaled_sidebar_maximum_width(2.0), 383.6);
        assert_eq!(policy.scaled_sidebar_maximum_width(99.0), 383.6);

        // 放大字号时侧栏偏好宽被抬到随字号放宽后的理想宽。
        let decision = ChatLayout::decide(
            &ChatLayoutRequest {
                width: 1440.0,
                text_scale: 1.6,
                ..ChatLayoutRequest::default()
            },
            &policy,
        );
        assert_eq!(decision.sidebar_width, 348.0);
    }

    #[test]
    fn preferences_sanitize_clamps_and_rejects_non_finite() {
        let policy = ChatLayoutPolicy::default();
        let dirty = ChatLayoutPreferences {
            sidebar_width: 9999.0,
            sidebar_visible: false,
            inspector_width: -20.0,
            inspector_open: true,
        };
        let clean = dirty.sanitized(&policy);
        assert_eq!(clean.sidebar_width, 368.0);
        assert_eq!(clean.inspector_width, 340.0);
        assert!(!clean.sidebar_visible);
        assert!(clean.inspector_open);

        let broken = ChatLayoutPreferences {
            sidebar_width: f64::NAN,
            sidebar_visible: true,
            inspector_width: f64::INFINITY,
            inspector_open: false,
        };
        let recovered = broken.sanitized(&policy);
        assert_eq!(recovered.sidebar_width, policy.sidebar_ideal_width);
        assert_eq!(recovered.inspector_width, policy.inspector_ideal_width);

        assert_eq!(ChatLayoutPreferences::default().sanitized(&policy), ChatLayoutPreferences::default());
        assert_eq!(
            ChatLayoutPreferences::storage_key("acct-1", ChatWindowRole::Main),
            "chatLayout.v1.acct-1.main"
        );
        assert_eq!(
            ChatLayoutPreferences::storage_key("acct-1", ChatWindowRole::SecondaryBot),
            "chatLayout.v1.acct-1.secondary-bot"
        );
    }
}

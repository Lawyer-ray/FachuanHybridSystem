//! 窗口级快捷键的单一真源：动作表 `ACCELS` + 键位→动作解析 + 速查表分组。
//!
//! `app.rs` 的窗口级 `EventControllerKey` 与 `dialogs.rs` 的快捷键速查表都从这里取数据，
//! 避免「能按哪些键」与「帮助里写哪些键」两份硬编码各自漂移。
//! 输入框级快捷键（Ctrl+Enter / Ctrl+V / Esc 等）属于 `composer.rs`，不在本表内。

use gtk4::gdk::{Key, ModifierType};

/// 快捷键触发的窗口级动作。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AppAction {
    NewDraft,
    FocusSearch,
    ToggleSidebar,
    ShowBot,
    ShowWeb,
    OpenSettings,
    ShowShortcuts,
    Quit,
}

/// 一条快捷键记录：动作 + 速查表文案 + 键位展示文本 + 分组 + 是否要求已进入主界面。
pub struct Accel {
    pub action: AppAction,
    pub title: &'static str,
    pub keys: &'static str,
    pub group: &'static str,
    pub needs_main: bool,
}

/// 窗口级动作在速查表里的分组名。
pub const GROUP_NAVIGATION: &str = "导航与窗口";

/// 全部窗口级快捷键；顺序即速查表渲染顺序（同标题的相邻记录合并为一行）。
pub const ACCELS: &[Accel] = &[
    Accel {
        action: AppAction::NewDraft,
        title: "新建对话",
        keys: "Ctrl + N",
        group: GROUP_NAVIGATION,
        needs_main: true,
    },
    Accel {
        action: AppAction::FocusSearch,
        title: "搜索会话",
        keys: "Ctrl + K",
        group: GROUP_NAVIGATION,
        needs_main: true,
    },
    Accel {
        action: AppAction::ToggleSidebar,
        title: "折叠 / 展开侧栏",
        keys: "Ctrl + B",
        group: GROUP_NAVIGATION,
        needs_main: true,
    },
    Accel {
        action: AppAction::ShowBot,
        title: "切换到 Bot / Web",
        keys: "Ctrl + 1",
        group: GROUP_NAVIGATION,
        needs_main: true,
    },
    Accel {
        action: AppAction::ShowWeb,
        title: "切换到 Bot / Web",
        keys: "Ctrl + 2",
        group: GROUP_NAVIGATION,
        needs_main: true,
    },
    Accel {
        action: AppAction::OpenSettings,
        title: "打开设置",
        keys: "Ctrl + ,",
        group: GROUP_NAVIGATION,
        needs_main: false,
    },
    Accel {
        action: AppAction::ShowShortcuts,
        title: "快捷键帮助",
        keys: "F1",
        group: GROUP_NAVIGATION,
        needs_main: false,
    },
    Accel {
        action: AppAction::ShowShortcuts,
        title: "快捷键帮助",
        keys: "Ctrl + ?",
        group: GROUP_NAVIGATION,
        needs_main: false,
    },
    Accel {
        action: AppAction::Quit,
        title: "退出应用",
        keys: "Ctrl + Q",
        group: GROUP_NAVIGATION,
        needs_main: false,
    },
];

/// 该动作是否要求已进入主界面（登录页只响应设置/帮助/退出）。
pub fn needs_main(action: AppAction) -> bool {
    ACCELS
        .iter()
        .find(|accel| accel.action == action)
        .is_some_and(|accel| accel.needs_main)
}

/// 键位解析（纯函数）：窗口级按键控制器的唯一匹配点。
///
/// F1 不要求 Ctrl（与历史行为一致）；其余动作要求含 Ctrl 且不含 Alt。
/// `in_main` 为假时，`needs_main` 的动作一律不响应。
pub fn dispatch_key(key: Key, state: ModifierType, in_main: bool) -> Option<AppAction> {
    let action = if key == Key::F1 {
        AppAction::ShowShortcuts
    } else {
        if !state.contains(ModifierType::CONTROL_MASK) || state.contains(ModifierType::ALT_MASK) {
            return None;
        }
        match key {
            Key::n | Key::N => AppAction::NewDraft,
            Key::k | Key::K => AppAction::FocusSearch,
            Key::b | Key::B => AppAction::ToggleSidebar,
            Key::_1 => AppAction::ShowBot,
            Key::_2 => AppAction::ShowWeb,
            Key::comma => AppAction::OpenSettings,
            // GTK 的 `?` 键是 `question`；非 US 布局下由 GTK 负责映射。
            Key::question => AppAction::ShowShortcuts,
            Key::q | Key::Q => AppAction::Quit,
            _ => return None,
        }
    };
    if needs_main(action) && !in_main {
        return None;
    }
    Some(action)
}

/// 取某分组的速查表行：相邻同标题记录合并成一行（键位用「 / 」连接），保持 `ACCELS` 顺序。
pub fn shortcut_rows(group: &str) -> Vec<(&'static str, String)> {
    let mut rows: Vec<(&'static str, String)> = Vec::new();
    for accel in ACCELS.iter().filter(|accel| accel.group == group) {
        match rows.last_mut() {
            Some((title, keys)) if *title == accel.title => {
                keys.push_str(" / ");
                keys.push_str(accel.keys);
            }
            _ => rows.push((accel.title, accel.keys.to_string())),
        }
    }
    rows
}

#[cfg(test)]
mod tests {
    use super::*;

    const ALL_ACTIONS: [AppAction; 8] = [
        AppAction::NewDraft,
        AppAction::FocusSearch,
        AppAction::ToggleSidebar,
        AppAction::ShowBot,
        AppAction::ShowWeb,
        AppAction::OpenSettings,
        AppAction::ShowShortcuts,
        AppAction::Quit,
    ];

    /// ACCELS 非空、覆盖全部 8 个动作（ShowShortcuts 2 条），且每条字段齐备。
    #[test]
    fn accels_cover_every_action() {
        assert!(!ACCELS.is_empty());
        for action in ALL_ACTIONS {
            assert!(
                ACCELS.iter().any(|accel| accel.action == action),
                "{action:?} 未纳入 ACCELS"
            );
        }
        assert_eq!(
            ACCELS
                .iter()
                .filter(|accel| accel.action == AppAction::ShowShortcuts)
                .count(),
            2,
            "ShowShortcuts 应有 F1 与 Ctrl + ? 两条记录"
        );
        for accel in ACCELS {
            assert!(!accel.title.trim().is_empty(), "{:?} 缺标题", accel.action);
            assert!(!accel.keys.trim().is_empty(), "{:?} 缺键位", accel.action);
            assert!(!accel.group.trim().is_empty(), "{:?} 缺分组", accel.action);
        }
    }

    /// 键位解析与历史行为一致：F1 免 Ctrl，其余需 Ctrl 且不带 Alt，needs_main 走门控。
    #[test]
    fn dispatch_key_maps_window_shortcuts() {
        let ctrl = ModifierType::CONTROL_MASK;
        let none = ModifierType::empty();
        assert_eq!(
            dispatch_key(Key::n, ctrl, true),
            Some(AppAction::NewDraft)
        );
        assert_eq!(dispatch_key(Key::N, ctrl, true), Some(AppAction::NewDraft));
        assert_eq!(dispatch_key(Key::k, ctrl, true), Some(AppAction::FocusSearch));
        assert_eq!(
            dispatch_key(Key::b, ctrl, true),
            Some(AppAction::ToggleSidebar)
        );
        assert_eq!(dispatch_key(Key::_1, ctrl, true), Some(AppAction::ShowBot));
        assert_eq!(dispatch_key(Key::_2, ctrl, true), Some(AppAction::ShowWeb));
        assert_eq!(
            dispatch_key(Key::question, ctrl, true),
            Some(AppAction::ShowShortcuts)
        );
        assert_eq!(dispatch_key(Key::q, ctrl, true), Some(AppAction::Quit));
        // F1 不带 Ctrl 也生效；对话框外总可用。
        assert_eq!(dispatch_key(Key::F1, none, true), Some(AppAction::ShowShortcuts));
        assert_eq!(
            dispatch_key(Key::F1, none, false),
            Some(AppAction::ShowShortcuts)
        );
        // 打开设置/退出不要求已进入主界面。
        assert_eq!(
            dispatch_key(Key::comma, ctrl, false),
            Some(AppAction::OpenSettings)
        );
        assert_eq!(dispatch_key(Key::q, ctrl, false), Some(AppAction::Quit));
        // 要求主界面的动作在登录页不响应。
        assert_eq!(dispatch_key(Key::n, ctrl, false), None);
        assert_eq!(dispatch_key(Key::_1, ctrl, false), None);
        // 无 Ctrl、或带 Alt、或非绑定键一律不拦。
        assert_eq!(dispatch_key(Key::n, none, true), None);
        assert_eq!(dispatch_key(Key::n, ctrl | ModifierType::ALT_MASK, true), None);
        assert_eq!(dispatch_key(Key::z, ctrl, true), None);
    }

    /// 速查表「导航与窗口」仍渲染 7 行（Ctrl + 1 / Ctrl + 2 与 F1 / Ctrl + ? 合并）。
    #[test]
    fn shortcut_rows_merges_same_titled_accels() {
        let rows = shortcut_rows(GROUP_NAVIGATION);
        assert_eq!(rows.len(), 7);
        assert_eq!(rows[0], ("新建对话", "Ctrl + N".to_string()));
        assert_eq!(
            rows[3],
            ("切换到 Bot / Web", "Ctrl + 1 / Ctrl + 2".to_string())
        );
        assert_eq!(rows[5], ("快捷键帮助", "F1 / Ctrl + ?".to_string()));
        assert_eq!(rows[6], ("退出应用", "Ctrl + Q".to_string()));
        assert!(shortcut_rows("不存在分组").is_empty());
    }
}

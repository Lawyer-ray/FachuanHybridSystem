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
    /// 打开全局命令面板（Ctrl + P，对齐 macOS ⌘K 的 omnibar）。
    OpenCommandPalette,
    ToggleSidebar,
    ShowBot,
    ShowWeb,
    /// 切到 Web 页并重新加载当前页面（Ctrl + R）。
    ReloadWeb,
    /// Web 页后退一页（Alt + ←）。
    WebBack,
    /// Web 页前进一页（Alt + →）。
    WebForward,
    OpenSettings,
    ShowShortcuts,
    /// 放大界面字号（Ctrl + = / Ctrl + +），步进 0.1（对齐 macOS ⌘+）。
    TextScaleUp,
    /// 缩小界面字号（Ctrl + -），步进 0.1（对齐 macOS ⌘−）。
    TextScaleDown,
    /// 界面字号回到默认 100%（Ctrl + 0，对齐 macOS ⌘0）。
    TextScaleReset,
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
    // 与 Ctrl + K 紧邻同标题：速查表合并显示为「Ctrl + K / Ctrl + F」。
    Accel {
        action: AppAction::FocusSearch,
        title: "搜索会话",
        keys: "Ctrl + F",
        group: GROUP_NAVIGATION,
        needs_main: true,
    },
    Accel {
        action: AppAction::OpenCommandPalette,
        title: "命令面板",
        keys: "Ctrl + P",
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
    // 与 Ctrl + B 紧邻同标题：速查表合并显示为「Ctrl + B / F9」。
    Accel {
        action: AppAction::ToggleSidebar,
        title: "折叠 / 展开侧栏",
        keys: "F9",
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
        action: AppAction::ReloadWeb,
        title: "刷新 Web 页面",
        keys: "Ctrl + R",
        group: GROUP_NAVIGATION,
        needs_main: true,
    },
    Accel {
        action: AppAction::WebBack,
        title: "Web 后退 / 前进",
        keys: "Alt + ←",
        group: GROUP_NAVIGATION,
        needs_main: true,
    },
    // 与 Alt + ← 紧邻同标题：速查表合并显示为「Alt + ← / Alt + →」。
    Accel {
        action: AppAction::WebForward,
        title: "Web 后退 / 前进",
        keys: "Alt + →",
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
        action: AppAction::TextScaleUp,
        title: "放大字号",
        keys: "Ctrl + =",
        group: GROUP_NAVIGATION,
        needs_main: false,
    },
    // 与 Ctrl + = 紧邻同标题：速查表合并显示为「Ctrl + = / Ctrl + +」。
    // US 布局下 Ctrl + Shift + = 报 `plus`，不补这条会「按下没反应」。
    Accel {
        action: AppAction::TextScaleUp,
        title: "放大字号",
        keys: "Ctrl + +",
        group: GROUP_NAVIGATION,
        needs_main: false,
    },
    Accel {
        action: AppAction::TextScaleDown,
        title: "缩小字号",
        keys: "Ctrl + -",
        group: GROUP_NAVIGATION,
        needs_main: false,
    },
    Accel {
        action: AppAction::TextScaleReset,
        title: "恢复默认字号",
        keys: "Ctrl + 0",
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

/// 搜索框的 a11y `KeyShortcuts` 值：同一属性只能存一个字符串，多组快捷键按
/// WAI-ARIA / GTK 约定用空格分隔（GTK `KEY_SHORTCUTS` 文档；Orca 按空格切分）。
/// 键位与 `ACCELS` 里 `FocusSearch` 的两条（Ctrl + K / Ctrl + F）一致。
pub const SEARCH_KEY_SHORTCUTS: &str = "Ctrl+K Ctrl+F";

/// 侧栏折叠按钮的 a11y `KeyShortcuts` 值（空格分隔，同上）；
/// 键位与 `ACCELS` 里 `ToggleSidebar` 的两条（Ctrl + B / F9）一致。
pub const SIDEBAR_KEY_SHORTCUTS: &str = "Ctrl+B F9";

/// 该动作是否要求已进入主界面（登录页只响应设置/帮助/退出）。
pub fn needs_main(action: AppAction) -> bool {
    ACCELS
        .iter()
        .find(|accel| accel.action == action)
        .is_some_and(|accel| accel.needs_main)
}

/// 键位解析（纯函数）：窗口级按键控制器的唯一匹配点。
///
/// 功能键别名 F1 / F9 不要求 Ctrl，但带 Ctrl / Alt 时不响应（F1 与历史行为一致，
/// F9 是侧栏折叠的备用键）；Alt + ←/→（不带 Ctrl）是 Web 页后退 / 前进；
/// 其余动作要求含 Ctrl 且不含 Alt。
/// `in_main` 为假时，`needs_main` 的动作一律不响应。
pub fn dispatch_key(key: Key, state: ModifierType, in_main: bool) -> Option<AppAction> {
    let ctrl = state.contains(ModifierType::CONTROL_MASK);
    let alt = state.contains(ModifierType::ALT_MASK);
    let action = if key == Key::F1 && !ctrl && !alt {
        AppAction::ShowShortcuts
    } else if key == Key::F9 && !ctrl && !alt {
        AppAction::ToggleSidebar
    } else if alt && !ctrl {
        // 浏览器习惯的 Alt + ←/→：必须在 Ctrl 门控之前判，否则会被「带 Alt 一律拒绝」吃掉。
        match key {
            Key::Left => AppAction::WebBack,
            Key::Right => AppAction::WebForward,
            _ => return None,
        }
    } else {
        if !ctrl || alt {
            return None;
        }
        match key {
            Key::n | Key::N => AppAction::NewDraft,
            Key::k | Key::K | Key::f | Key::F => AppAction::FocusSearch,
            Key::p | Key::P => AppAction::OpenCommandPalette,
            Key::b | Key::B => AppAction::ToggleSidebar,
            Key::_1 => AppAction::ShowBot,
            Key::_2 => AppAction::ShowWeb,
            Key::r | Key::R => AppAction::ReloadWeb,
            Key::comma => AppAction::OpenSettings,
            // GTK 的 `?` 键是 `question`；非 US 布局下由 GTK 负责映射。
            Key::question => AppAction::ShowShortcuts,
            // 界面字号：`=` 与 `+`（Ctrl + Shift + =）都算放大，`-` 缩小，`0` 恢复默认。
            Key::equal | Key::plus => AppAction::TextScaleUp,
            Key::minus => AppAction::TextScaleDown,
            Key::_0 => AppAction::TextScaleReset,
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

    const ALL_ACTIONS: [AppAction; 15] = [
        AppAction::NewDraft,
        AppAction::FocusSearch,
        AppAction::OpenCommandPalette,
        AppAction::ToggleSidebar,
        AppAction::ShowBot,
        AppAction::ShowWeb,
        AppAction::ReloadWeb,
        AppAction::WebBack,
        AppAction::WebForward,
        AppAction::OpenSettings,
        AppAction::ShowShortcuts,
        AppAction::TextScaleUp,
        AppAction::TextScaleDown,
        AppAction::TextScaleReset,
        AppAction::Quit,
    ];

    /// ACCELS 非空、覆盖全部 15 个动作（ShowShortcuts 与 TextScaleUp 各 2 条），且每条字段齐备。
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
        assert_eq!(
            ACCELS
                .iter()
                .filter(|accel| accel.action == AppAction::TextScaleUp)
                .count(),
            2,
            "TextScaleUp 应有 Ctrl + = 与 Ctrl + + 两条记录"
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
        // 命令面板：Ctrl + P（大小写同键）。
        assert_eq!(
            dispatch_key(Key::p, ctrl, true),
            Some(AppAction::OpenCommandPalette)
        );
        assert_eq!(
            dispatch_key(Key::P, ctrl, true),
            Some(AppAction::OpenCommandPalette)
        );
        assert_eq!(dispatch_key(Key::p, ctrl, false), None);
        assert_eq!(dispatch_key(Key::p, none, true), None);
        // 别名：Ctrl + F 同 Ctrl + K；F9 同 Ctrl + B；Ctrl + R 刷新 Web 页。
        assert_eq!(dispatch_key(Key::f, ctrl, true), Some(AppAction::FocusSearch));
        assert_eq!(dispatch_key(Key::F, ctrl, true), Some(AppAction::FocusSearch));
        assert_eq!(
            dispatch_key(Key::F9, none, true),
            Some(AppAction::ToggleSidebar)
        );
        assert_eq!(dispatch_key(Key::r, ctrl, true), Some(AppAction::ReloadWeb));
        // Alt + ←/→：Web 页后退 / 前进（不带 Ctrl）。
        let alt = ModifierType::ALT_MASK;
        assert_eq!(dispatch_key(Key::Left, alt, true), Some(AppAction::WebBack));
        assert_eq!(
            dispatch_key(Key::Right, alt, true),
            Some(AppAction::WebForward)
        );
        // Alt + Ctrl + ← 仍按「带 Alt」拒绝；Alt + 其它键也不拦。
        assert_eq!(dispatch_key(Key::Left, ctrl | alt, true), None);
        assert_eq!(dispatch_key(Key::Left, none, true), None);
        assert_eq!(dispatch_key(Key::z, alt, true), None);
        // Web 动作同样要求已进入主界面。
        assert_eq!(dispatch_key(Key::r, ctrl, false), None);
        assert_eq!(dispatch_key(Key::Left, alt, false), None);
        // F1 不带 Ctrl 也生效；对话框外总可用。
        assert_eq!(dispatch_key(Key::F1, none, true), Some(AppAction::ShowShortcuts));
        assert_eq!(
            dispatch_key(Key::F1, none, false),
            Some(AppAction::ShowShortcuts)
        );
        // F1 / F9 带修饰键时不响应：Ctrl+F1、Alt+F9 等组合键不能被它们抢走。
        assert_eq!(dispatch_key(Key::F1, ctrl, true), None);
        assert_eq!(dispatch_key(Key::F1, alt, true), None);
        assert_eq!(dispatch_key(Key::F9, ctrl, true), None);
        assert_eq!(dispatch_key(Key::F9, alt, true), None);
        // 打开设置/退出不要求已进入主界面。
        assert_eq!(
            dispatch_key(Key::comma, ctrl, false),
            Some(AppAction::OpenSettings)
        );
        assert_eq!(dispatch_key(Key::q, ctrl, false), Some(AppAction::Quit));
        // 界面字号：Ctrl + = / Ctrl + + 放大、Ctrl + - 缩小、Ctrl + 0 恢复默认；
        // 登录页与主界面都能用，不要求主界面。
        assert_eq!(
            dispatch_key(Key::equal, ctrl, true),
            Some(AppAction::TextScaleUp)
        );
        assert_eq!(
            dispatch_key(Key::plus, ctrl, true),
            Some(AppAction::TextScaleUp)
        );
        assert_eq!(
            dispatch_key(Key::minus, ctrl, true),
            Some(AppAction::TextScaleDown)
        );
        assert_eq!(
            dispatch_key(Key::_0, ctrl, true),
            Some(AppAction::TextScaleReset)
        );
        for action in [
            AppAction::TextScaleUp,
            AppAction::TextScaleDown,
            AppAction::TextScaleReset,
        ] {
            assert!(!needs_main(action), "{action:?} 不应要求主界面");
        }
        assert_eq!(
            dispatch_key(Key::plus, ctrl, false),
            Some(AppAction::TextScaleUp)
        );
        assert_eq!(
            dispatch_key(Key::minus, ctrl, false),
            Some(AppAction::TextScaleDown)
        );
        assert_eq!(
            dispatch_key(Key::_0, ctrl, false),
            Some(AppAction::TextScaleReset)
        );
        // 裸 = / - / 0 不带 Ctrl 不拦（输入框要能正常打这些字符）。
        assert_eq!(dispatch_key(Key::equal, none, true), None);
        assert_eq!(dispatch_key(Key::minus, none, true), None);
        assert_eq!(dispatch_key(Key::_0, none, true), None);
        assert_eq!(dispatch_key(Key::minus, alt, true), None);
        // 要求主界面的动作在登录页不响应。
        assert_eq!(dispatch_key(Key::n, ctrl, false), None);
        assert_eq!(dispatch_key(Key::_1, ctrl, false), None);
        // 无 Ctrl、或带 Alt、或非绑定键一律不拦。
        assert_eq!(dispatch_key(Key::n, none, true), None);
        assert_eq!(dispatch_key(Key::n, ctrl | ModifierType::ALT_MASK, true), None);
        assert_eq!(dispatch_key(Key::z, ctrl, true), None);
    }

    /// 速查表「导航与窗口」渲染 13 行：同标题相邻记录合并（Ctrl + K / Ctrl + F、
    /// Ctrl + B / F9、Ctrl + 1 / Ctrl + 2、Alt + ← / Alt + →、F1 / Ctrl + ?、Ctrl + = / Ctrl + +）。
    #[test]
    fn shortcut_rows_merges_same_titled_accels() {
        let rows = shortcut_rows(GROUP_NAVIGATION);
        assert_eq!(rows.len(), 13);
        assert_eq!(rows[0], ("新建对话", "Ctrl + N".to_string()));
        assert_eq!(rows[1], ("搜索会话", "Ctrl + K / Ctrl + F".to_string()));
        assert_eq!(rows[2], ("命令面板", "Ctrl + P".to_string()));
        assert_eq!(rows[3], ("折叠 / 展开侧栏", "Ctrl + B / F9".to_string()));
        assert_eq!(
            rows[4],
            ("切换到 Bot / Web", "Ctrl + 1 / Ctrl + 2".to_string())
        );
        assert_eq!(rows[5], ("刷新 Web 页面", "Ctrl + R".to_string()));
        assert_eq!(
            rows[6],
            ("Web 后退 / 前进", "Alt + ← / Alt + →".to_string())
        );
        assert_eq!(rows[7], ("打开设置", "Ctrl + ,".to_string()));
        assert_eq!(rows[8], ("快捷键帮助", "F1 / Ctrl + ?".to_string()));
        assert_eq!(rows[9], ("放大字号", "Ctrl + = / Ctrl + +".to_string()));
        assert_eq!(rows[10], ("缩小字号", "Ctrl + -".to_string()));
        assert_eq!(rows[11], ("恢复默认字号", "Ctrl + 0".to_string()));
        assert_eq!(rows[12], ("退出应用", "Ctrl + Q".to_string()));
        assert!(shortcut_rows("不存在分组").is_empty());
    }

    /// a11y 快捷键字符串必须空格分隔：GTK 同一属性只有一个槽，
    /// 两条 `KeyShortcuts` 并列会让后一条覆盖前一条。
    #[test]
    fn a11y_key_shortcuts_are_space_separated_pairs() {
        let search: Vec<&str> = SEARCH_KEY_SHORTCUTS.split(' ').collect();
        assert_eq!(search.len(), 2, "搜索框应有空格分隔的两组键位");
        assert!(search.contains(&"Ctrl+K") && search.contains(&"Ctrl+F"));

        let sidebar: Vec<&str> = SIDEBAR_KEY_SHORTCUTS.split(' ').collect();
        assert_eq!(sidebar.len(), 2, "侧栏按钮应有空格分隔的两组键位");
        assert!(sidebar.contains(&"Ctrl+B") && sidebar.contains(&"F9"));
    }
}

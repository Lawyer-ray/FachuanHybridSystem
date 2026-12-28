//! Header menu, Libadwaita PreferencesDialog, AlertDialog confirmation,
//! rename dialog and keyboard shortcuts dialog.

use std::rc::Rc;
use std::sync::Arc;

use gtk4::prelude::*;
use gtk4::{glib, Align, Orientation};
use libadwaita::prelude::*;

use crate::actions;
use crate::app::{AppContext, APP_ID};
use crate::settings::{text_scale, Appearance, Settings};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum HeaderMenuAction {
    OpenSettings,
    OpenTaskCenter,
    OpenSkills,
    OpenUsage,
    OpenShortcuts,
    OpenLogs,
    OpenAbout,
}

/// Install the header-bar menu button (设置 / 任务中心 / 技能 / 用量 / 快捷键 / 运行日志 / 关于).
pub fn install_header_menu(
    header: &libadwaita::HeaderBar,
    on_action: impl Fn(HeaderMenuAction) + 'static,
) {
    let menu_button = gtk4::MenuButton::new();
    menu_button.set_icon_name("open-menu-symbolic");
    menu_button.set_tooltip_text(Some("主菜单"));
    // 图标按钮无可见文字：补 a11y 名称，沿用 tooltip 文案。
    menu_button.update_property(&[gtk4::accessible::Property::Label("主菜单")]);
    menu_button.add_css_class("flat");

    let popover = gtk4::Popover::new();
    let menu = gtk4::Box::new(Orientation::Vertical, 2);
    menu.set_margin_top(6);
    menu.set_margin_bottom(6);
    menu.set_margin_start(6);
    menu.set_margin_end(6);

    let on_action = Rc::new(on_action);
    for (label, action) in [
        ("设置…", HeaderMenuAction::OpenSettings),
        ("任务中心…", HeaderMenuAction::OpenTaskCenter),
        ("技能…", HeaderMenuAction::OpenSkills),
        ("用量…", HeaderMenuAction::OpenUsage),
        ("快捷键…", HeaderMenuAction::OpenShortcuts),
        ("运行日志…", HeaderMenuAction::OpenLogs),
        ("关于…", HeaderMenuAction::OpenAbout),
    ] {
        let button = gtk4::Button::with_label(label);
        button.add_css_class("flat");
        button.set_halign(Align::Fill);
        if let Some(inner) = button.child().and_downcast::<gtk4::Label>() {
            inner.set_xalign(0.0);
        }
        // 弱引用：闭包挂在按钮上，按钮是 popover 子树 → 强持有 popover 会成环（审计 P2-1）。
        let popover_ref = popover.downgrade();
        let on_action = on_action.clone();
        button.connect_clicked(move |_| {
            if let Some(popover) = popover_ref.upgrade() {
                popover.popdown();
            }
            on_action(action);
        });
        menu.append(&button);
    }
    popover.set_child(Some(&menu));
    menu_button.set_popover(Some(&popover));
    header.pack_start(&menu_button);
}

/// 「服务器地址」分组默认说明：地址类设置需重启才生效，其余立即生效。
const SERVER_GROUP_DESCRIPTION: &str =
    "服务器地址修改后需重启应用生效；外观、通知、默认后端与界面字号立即生效。";
/// 行内「应用」把地址落盘后的说明：明确告知已存盘、待重启生效。
const SERVER_GROUP_DESCRIPTION_APPLIED: &str = "已保存服务器地址，重启应用后生效。";
/// 「恢复默认设置」实际改了值后的反馈（副标题 + 读屏播报共用）。
const RESET_DONE_DESCRIPTION: &str = "已恢复默认设置。";
/// 「恢复默认设置」时本来就已经是默认值的反馈（幂等，不谎称改了）。
const RESET_NOOP_DESCRIPTION: &str = "当前已是默认设置。";

/// 设置页保存 URL 的结果：C-05 非法输入 fail-closed（不覆盖已存值，给出原因）。
#[derive(Clone, Debug, PartialEq, Eq)]
enum UrlSaveOutcome {
    Saved,
    Unchanged,
    Rejected(String),
}

/// 「重新检测」异常回滚的文案：副标题与播报共用一份，避免两处漂移（UX-205e）。
const KEYRING_RETRY_FAILED: &str = "重新检测失败，请查看日志";

/// 密钥环三态 → 设置页「凭据存储状态」副标题（文案不含路径与密钥）。
///
/// 探测只反映一次 D-Bus 调用级的结果（见 `probe_keyring_status`），
/// 所以文案一概不承诺具体的降级行为（UX-205b）。
fn keyring_status_subtitle(status: fachuan_core::KeyringStatus) -> &'static str {
    match status {
        fachuan_core::KeyringStatus::Available => {
            "可访问：登录令牌与草稿加密密钥使用系统密钥环（未做解锁校验）"
        }
        fachuan_core::KeyringStatus::Locked => {
            "已锁定：请先解锁系统密钥环；期间草稿仅保存在内存中（关窗即失）"
        }
        fachuan_core::KeyringStatus::Unavailable => "不可用：无法访问系统密钥环（未安装 / 未启动 / D-Bus 异常）；草稿可能降级为 0600 本地文件或仅存内存，详见日志；可安装并启动 gnome-keyring 后重启应用",
    }
}

/// Native `AdwPreferencesDialog`: server URLs (restart required), appearance,
/// notifications and default backend. Environment overrides are read-only.
///
/// `on_before_restart`：点「立即重启」时在设置写盘之后、`restart_self` 之前调用；
/// 调用方用它把输入框里的草稿先同步进 store，否则重启会丢掉未发送的文字。
pub fn open_settings_dialog(
    window: &libadwaita::ApplicationWindow,
    ctx: &Arc<AppContext>,
    on_saved: impl Fn() + 'static,
    on_before_restart: impl Fn() + 'static,
) {
    let (
        api_base,
        web_url,
        appearance,
        notifications,
        default_backend,
        text_scale_value,
        api_from_env,
        web_from_env,
        stored_api,
        stored_web,
    ) = {
        let settings = ctx.settings.borrow();
        (
            settings.api_base_url.clone(),
            settings.web_url.clone(),
            settings.appearance,
            settings.notifications_enabled,
            settings.default_backend.clone(),
            settings.text_scale,
            settings.api_base_from_env,
            settings.web_url_from_env,
            settings.stored_api_base_url().to_string(),
            settings.stored_web_url().to_string(),
        )
    };

    let dialog = libadwaita::PreferencesDialog::new();
    dialog.set_title("设置");
    dialog.set_search_enabled(false);

    let page = libadwaita::PreferencesPage::new();
    page.set_title("常规");
    page.set_icon_name(Some("preferences-system-symbolic"));

    // Appearance & notifications group.
    let ui_group = libadwaita::PreferencesGroup::new();
    ui_group.set_title("外观与通知");

    let appearance_model = gtk4::StringList::new(&["跟随系统", "浅色", "深色"]);
    let appearance_row = libadwaita::ComboRow::new();
    appearance_row.set_title("外观主题");
    appearance_row.set_model(Some(&appearance_model));
    appearance_row.set_selected(match appearance {
        Appearance::System => 0,
        Appearance::Light => 1,
        Appearance::Dark => 2,
    });
    ui_group.add(&appearance_row);

    // 「界面字号」：对齐 macOS `FachuanTextScale`（0.9..1.6，步进 0.1，默认 100%）。
    let text_scale_row = libadwaita::ActionRow::new();
    text_scale_row.set_title("界面字号");
    text_scale_row.set_subtitle("仅影响原生界面文字大小，Web 标签页不受影响");
    let text_scale_label =
        gtk4::Label::new(Some(&format!("{}%", text_scale::percent(text_scale_value))));
    text_scale_label.add_css_class("numeric");
    text_scale_label.set_width_chars(4);
    let decrease_button = gtk4::Button::with_label("−");
    decrease_button.set_valign(Align::Center);
    decrease_button.set_tooltip_text(Some("减小界面字号"));
    decrease_button.update_property(&[gtk4::accessible::Property::Label("减小界面字号")]);
    let increase_button = gtk4::Button::with_label("+");
    increase_button.set_valign(Align::Center);
    increase_button.set_tooltip_text(Some("增大界面字号"));
    increase_button.update_property(&[gtk4::accessible::Property::Label("增大界面字号")]);
    let text_scale_reset_button = gtk4::Button::with_label("恢复默认");
    text_scale_reset_button.set_valign(Align::Center);
    text_scale_reset_button.set_tooltip_text(Some("恢复默认字号（100%）"));
    text_scale_reset_button.set_sensitive(!text_scale::is_default(text_scale_value));
    let text_scale_box = gtk4::Box::new(Orientation::Horizontal, 6);
    text_scale_box.set_valign(Align::Center);
    text_scale_box.append(&text_scale_label);
    text_scale_box.append(&decrease_button);
    text_scale_box.append(&increase_button);
    text_scale_box.append(&text_scale_reset_button);
    text_scale_row.add_suffix(&text_scale_box);
    ui_group.add(&text_scale_row);

    let notifications_row = libadwaita::SwitchRow::new();
    notifications_row.set_title("后台任务完成通知");
    notifications_row.set_subtitle("使用通用提示文案，绝不在系统通知中暴露案名");
    notifications_row.set_active(notifications);
    ui_group.add(&notifications_row);
    page.add(&ui_group);

    // Agent backend group.
    let agent_group = libadwaita::PreferencesGroup::new();
    agent_group.set_title("默认 Agent 后端");

    let backends = ctx.store.backends();
    let mut backend_ids: Vec<String> = vec![String::new()];
    let mut backend_labels: Vec<String> = vec!["自动（后端默认）".to_string()];
    for backend in &backends {
        let label = if backend.label.is_empty() {
            backend.kind.clone()
        } else {
            backend.label.clone()
        };
        backend_ids.push(backend.kind.clone());
        backend_labels.push(label);
    }
    if !default_backend.is_empty() && !backend_ids.iter().any(|id| id == &default_backend) {
        backend_ids.push(default_backend.clone());
        backend_labels.push(default_backend.clone());
    }
    let label_refs: Vec<&str> = backend_labels.iter().map(String::as_str).collect();
    let backend_model = gtk4::StringList::new(&label_refs);
    let backend_row = libadwaita::ComboRow::new();
    backend_row.set_title("默认后端");
    backend_row.set_model(Some(&backend_model));
    let selected_idx = backend_ids
        .iter()
        .position(|id| id == &default_backend)
        .unwrap_or(0) as u32;
    backend_row.set_selected(selected_idx);
    agent_group.add(&backend_row);
    page.add(&agent_group);

    // 系统密钥环状态：只读探测 + 「重新检测」，让用户知道令牌与草稿密钥受什么保护（UX-205）。
    let keyring_group = libadwaita::PreferencesGroup::new();
    keyring_group.set_title("系统密钥环");

    let keyring_row = libadwaita::ActionRow::new();
    keyring_row.set_title("凭据存储状态");
    let keyring_retry_button = gtk4::Button::with_label("重新检测");
    keyring_retry_button.set_valign(Align::Center);
    keyring_row.add_suffix(&keyring_retry_button);
    // 首次探测同步做一次（打开设置页时后台通常空闲）；文案映射集中在 `keyring_status_subtitle`。
    {
        let (status, detail) = fachuan_core::probe_keyring_status();
        keyring_row.set_subtitle(keyring_status_subtitle(status));
        tracing::debug!(?status, detail = %detail, "系统密钥环探测结果");
    }
    keyring_group.add(&keyring_row);
    page.add(&keyring_group);

    // 「重新检测」：探测是同步阻塞调用，可能卡在 keyring store 的互斥锁上（后台 token 刷新
    // 正等解锁提示时），所以放后台线程跑，结果经 channel 回主线程更新副标题并给读屏播报
    // （不弹窗打断）。行与按钮都只持弱引用：闭包挂在按钮信号上，强引用会成环，
    // 对话框关闭后控件也可能已销毁。
    {
        let row_ref = keyring_row.downgrade();
        let button_ref = keyring_retry_button.downgrade();
        keyring_retry_button.connect_clicked(move |button| {
            let row_ref = row_ref.clone();
            let button_ref = button_ref.clone();
            // 点击即给反馈并禁用按钮（探测可能等 store 锁，在途期间不接第二次点击）。
            if let Some(row) = row_ref.upgrade() {
                row.set_subtitle("正在检测系统密钥环…");
            }
            button.set_sensitive(false);
            crate::a11y::announce_status(
                button,
                "正在重新检测系统密钥环",
                gtk4::AccessibleAnnouncementPriority::Medium,
            );
            let (tx, rx) = async_channel::unbounded();
            std::thread::spawn(move || {
                let _ = tx.try_send(fachuan_core::probe_keyring_status());
            });
            glib::spawn_future_local(async move {
                let Ok((status, detail)) = rx.recv().await else {
                    // 探测线程 panic（tx 被丢弃）也要回滚按钮与副标题，避免永久卡在「正在检测…」。
                    // 「请查看日志」自此在 fachuan.log 里有据（UX-205e）。
                    tracing::warn!("系统密钥环探测线程异常退出");
                    if let Some(row) = row_ref.upgrade() {
                        row.set_subtitle(KEYRING_RETRY_FAILED);
                    }
                    if let Some(button) = button_ref.upgrade() {
                        button.set_sensitive(true);
                        crate::a11y::announce_status(
                            &button,
                            KEYRING_RETRY_FAILED,
                            gtk4::AccessibleAnnouncementPriority::High,
                        );
                    }
                    return;
                };
                let subtitle = keyring_status_subtitle(status);
                tracing::debug!(?status, detail = %detail, "系统密钥环探测结果");
                let Some(row) = row_ref.upgrade() else {
                    return;
                };
                row.set_subtitle(subtitle);
                if let Some(button) = button_ref.upgrade() {
                    button.set_sensitive(true);
                    crate::a11y::announce_status(
                        &button,
                        subtitle,
                        gtk4::AccessibleAnnouncementPriority::Medium,
                    );
                }
            });
        });
    }

    // Server endpoints group.
    let server_group = libadwaita::PreferencesGroup::new();
    server_group.set_title("服务器地址");
    server_group.set_description(Some(SERVER_GROUP_DESCRIPTION));

    let api_row = libadwaita::EntryRow::new();
    api_row.set_title(if api_from_env {
        "API 地址（已由 FACHUAN_API_BASE_URL 覆盖）"
    } else {
        "API 地址"
    });
    api_row.set_text(if api_from_env { &api_base } else { &stored_api });
    api_row.set_sensitive(!api_from_env);
    // 行内「应用」按钮：不用关窗也能确认已落盘（环境变量覆盖时整行不可用，自然也不显示）。
    api_row.set_show_apply_button(true);
    server_group.add(&api_row);

    let web_row = libadwaita::EntryRow::new();
    web_row.set_title(if web_from_env {
        "Web 地址（已由 FACHUAN_WEB_URL 覆盖）"
    } else {
        "Web 地址"
    });
    web_row.set_text(if web_from_env { &web_url } else { &stored_web });
    web_row.set_sensitive(!web_from_env);
    web_row.set_show_apply_button(true);
    server_group.add(&web_row);

    // 「立即重启」：地址改完不想手动退出重进时的快捷入口。
    let restart_row = libadwaita::ActionRow::new();
    restart_row.set_title("立即重启应用");
    restart_row.set_subtitle("使服务器地址修改生效");
    let restart_button = gtk4::Button::with_label("立即重启");
    restart_button.set_valign(Align::Center);
    restart_row.add_suffix(&restart_button);
    server_group.add(&restart_row);
    page.add(&server_group);

    // 「恢复默认设置」：把设置页可改的 6 项（外观/通知/默认后端/界面字号/两个已存地址）重置为默认值，
    // 立即应用并落盘；窗口尺寸、侧栏开合、登录态不受影响（R1 P2④）。破坏性动作先二次确认。
    let reset_group = libadwaita::PreferencesGroup::new();
    reset_group.set_title("恢复默认");
    let reset_row = libadwaita::ActionRow::new();
    reset_row.set_title("恢复默认设置");
    reset_row.set_subtitle("外观跟随系统、通知开启、默认后端自动、界面字号 100%，服务器地址恢复默认；不改窗口尺寸与登录状态");
    let reset_button = gtk4::Button::with_label("恢复默认");
    reset_button.add_css_class("destructive-action");
    reset_button.set_valign(Align::Center);
    reset_row.add_suffix(&reset_button);
    reset_group.add(&reset_row);
    page.add(&reset_group);

    dialog.add(&page);

    let on_saved = Rc::new(on_saved);

    // 「界面字号」改动（−/+ 与「恢复默认」共用）：写盘 → 重建样式表（即时生效）→
    // 刷百分比与按钮态 → 读屏播报。
    let apply_text_scale: Rc<dyn Fn(f64, &gtk4::Button)> = {
        let ctx = ctx.clone();
        let label_ref = text_scale_label.downgrade();
        let reset_ref = text_scale_reset_button.downgrade();
        Rc::new(move |requested: f64, host: &gtk4::Button| {
            let next = text_scale::clamped(requested);
            {
                let mut settings = ctx.settings.borrow_mut();
                settings.text_scale = next;
                settings.save();
            }
            crate::theme::install_with_scale(next);
            let percent = text_scale::percent(next);
            if let Some(label) = label_ref.upgrade() {
                label.set_text(&format!("{percent}%"));
            }
            if let Some(button) = reset_ref.upgrade() {
                button.set_sensitive(!text_scale::is_default(next));
            }
            crate::a11y::announce_status(
                host,
                &format!("界面字号 {percent}%"),
                gtk4::AccessibleAnnouncementPriority::Medium,
            );
        })
    };
    {
        let ctx = ctx.clone();
        let apply_text_scale = apply_text_scale.clone();
        decrease_button.connect_clicked(move |button| {
            let current = ctx.settings.borrow().text_scale;
            apply_text_scale(text_scale::stepped(current, -text_scale::STEP), button);
        });
    }
    {
        let ctx = ctx.clone();
        let apply_text_scale = apply_text_scale.clone();
        increase_button.connect_clicked(move |button| {
            let current = ctx.settings.borrow().text_scale;
            apply_text_scale(text_scale::stepped(current, text_scale::STEP), button);
        });
    }
    {
        let apply_text_scale = apply_text_scale.clone();
        text_scale_reset_button.connect_clicked(move |button| {
            apply_text_scale(text_scale::DEFAULT, button);
        });
    }

    // 「恢复默认」：弹 AdwAlertDialog 确认 → apply_reset_defaults + save + 立即应用外观 +
    // 把 5 个可见控件刷成默认值 + 读屏播报结果。所有闭包只持弱引用，避免与行/对话框成环。
    {
        let ctx = ctx.clone();
        let on_saved = on_saved.clone();
        let appearance_row_ref = appearance_row.downgrade();
        let text_scale_label_ref = text_scale_label.downgrade();
        let text_scale_reset_button_ref = text_scale_reset_button.downgrade();
        let notifications_row_ref = notifications_row.downgrade();
        let backend_row_ref = backend_row.downgrade();
        let api_row_ref = api_row.downgrade();
        let web_row_ref = web_row.downgrade();
        let reset_button_ref = reset_button.downgrade();
        let reset_row_ref = reset_row.downgrade();
        reset_button.connect_clicked(move |button| {
            let ctx = ctx.clone();
            let on_saved = on_saved.clone();
            let appearance_row_ref = appearance_row_ref.clone();
            let text_scale_label_ref = text_scale_label_ref.clone();
            let text_scale_reset_button_ref = text_scale_reset_button_ref.clone();
            let notifications_row_ref = notifications_row_ref.clone();
            let backend_row_ref = backend_row_ref.clone();
            let api_row_ref = api_row_ref.clone();
            let web_row_ref = web_row_ref.clone();
            let reset_button_ref = reset_button_ref.clone();
            let reset_row_ref = reset_row_ref.clone();
            confirm_dialog(
                Some(button.clone().upcast()),
                "恢复默认设置？",
                "外观、通知、默认后端、界面字号与服务器地址会回到默认值；窗口尺寸与登录状态不受影响。",
                "恢复默认",
                move || {
                    let defaults = Settings::reset_defaults();
                    let changed = {
                        let mut settings = ctx.settings.borrow_mut();
                        let changed = settings.apply_reset_defaults(&defaults);
                        if changed {
                            settings.save();
                        }
                        changed
                    };
                    // 立即应用外观（即使外观没变也套一次，幂等）。
                    ctx.settings.borrow().appearance.apply();
                    // 界面字号回到默认（100%）：重建样式表并刷新百分比与按钮态。
                    crate::theme::install_with_scale(defaults.text_scale);
                    if let Some(label) = text_scale_label_ref.upgrade() {
                        label.set_text(&format!("{}%", text_scale::percent(defaults.text_scale)));
                    }
                    if let Some(button) = text_scale_reset_button_ref.upgrade() {
                        button.set_sensitive(!text_scale::is_default(defaults.text_scale));
                    }
                    // 同步可见控件：程序化 set 会触发各自的 notify 处理器，但此时 settings
                    // 已是默认值，处理器读到的就是默认值再存一次 → 幂等，无副作用。
                    if let Some(row) = appearance_row_ref.upgrade() {
                        if row.selected() != 0 {
                            row.set_selected(0);
                        }
                    }
                    if let Some(row) = notifications_row_ref.upgrade() {
                        if !row.is_active() {
                            row.set_active(true);
                        }
                    }
                    if let Some(row) = backend_row_ref.upgrade() {
                        if row.selected() != 0 {
                            row.set_selected(0);
                        }
                    }
                    if let Some(row) = api_row_ref.upgrade() {
                        if row.is_sensitive() {
                            row.set_text(&defaults.stored_api_base_url);
                        }
                    }
                    if let Some(row) = web_row_ref.upgrade() {
                        if row.is_sensitive() {
                            row.set_text(&defaults.stored_web_url);
                        }
                    }
                    on_saved();
                    // 反馈：分组副标题 + 读屏播报（复用 server_group 的说明更新路径）。
                    let message = if changed {
                        RESET_DONE_DESCRIPTION
                    } else {
                        RESET_NOOP_DESCRIPTION
                    };
                    if let Some(button) = reset_button_ref.upgrade() {
                        crate::a11y::announce_status(
                            &button,
                            message,
                            gtk4::AccessibleAnnouncementPriority::Medium,
                        );
                    }
                    if let Some(row) = reset_row_ref.upgrade() {
                        row.set_subtitle(message);
                    }
                },
            );
        });
    }

    // Apply appearance immediately on change.
    {
        let ctx = ctx.clone();
        appearance_row.connect_selected_notify(move |row| {
            let next = match row.selected() {
                1 => Appearance::Light,
                2 => Appearance::Dark,
                _ => Appearance::System,
            };
            let mut settings = ctx.settings.borrow_mut();
            settings.appearance = next;
            settings.save();
            next.apply();
        });
    }
    {
        let ctx = ctx.clone();
        notifications_row.connect_active_notify(move |row| {
            let mut settings = ctx.settings.borrow_mut();
            settings.notifications_enabled = row.is_active();
            settings.save();
        });
    }
    {
        let ctx = ctx.clone();
        let on_saved = on_saved.clone();
        let backend_ids = Rc::new(backend_ids);
        backend_row.connect_selected_notify(move |row| {
            let idx = row.selected() as usize;
            let chosen = backend_ids.get(idx).cloned().unwrap_or_default();
            {
                let mut settings = ctx.settings.borrow_mut();
                settings.default_backend = chosen;
                settings.save();
            }
            on_saved();
        });
    }

    // URL 落盘的唯一入口：行内「应用」、关窗、重启按钮共用；值没变就不重复写盘。
    // C-05：保存前统一走 `validate_deployment_url`（仅 https 或回环 http、拒 userinfo/query/fragment），
    // 非法输入 fail-closed（不覆盖已存值）并在分组说明里给出原因。
    // 行对象只持弱引用：`save_urls` 会被挂在行自己的信号闭包上，强持有行会成环。
    let save_urls: Rc<dyn Fn() -> UrlSaveOutcome> = {
        let ctx = ctx.clone();
        let api_row = api_row.downgrade();
        let web_row = web_row.downgrade();
        Rc::new(move || {
            // 行已销毁（对话框关闭后）就没有可落盘的输入，直接视为未改动。
            let (Some(api_row), Some(web_row)) = (api_row.upgrade(), web_row.upgrade()) else {
                return UrlSaveOutcome::Unchanged;
            };
            let mut settings = ctx.settings.borrow_mut();
            // 先统一校验再落盘：任一地址非法则整组拒绝（不半保存、不覆盖已存值）。
            // 空输入沿用旧语义视为未改动（不会落盘）；非空且变化才校验。
            let api_next = api_row
                .is_sensitive()
                .then(|| api_row.text().trim().to_string())
                .filter(|next| !next.is_empty() && next != settings.stored_api_base_url());
            let web_next = web_row
                .is_sensitive()
                .then(|| web_row.text().trim().to_string())
                .filter(|next| !next.is_empty() && next != settings.stored_web_url());
            let mut validated_api: Option<String> = None;
            if let Some(next) = api_next.as_deref() {
                match fachuan_core::validate_deployment_url(next) {
                    Ok(normalized) => validated_api = Some(normalized),
                    Err(err) => return UrlSaveOutcome::Rejected(format!("API 地址无效：{}", err.message())),
                }
            }
            let mut validated_web: Option<String> = None;
            if let Some(next) = web_next.as_deref() {
                match fachuan_core::validate_deployment_url(next) {
                    Ok(normalized) => validated_web = Some(normalized),
                    Err(err) => return UrlSaveOutcome::Rejected(format!("Web 地址无效：{}", err.message())),
                }
            }
            let mut changed = false;
            if let Some(api) = validated_api {
                if settings.set_stored_api_base_url(&api).is_ok() {
                    changed = true;
                }
            }
            if let Some(web) = validated_web {
                if settings.set_stored_web_url(&web).is_ok() {
                    changed = true;
                }
            }
            if changed {
                settings.save();
                UrlSaveOutcome::Saved
            } else {
                UrlSaveOutcome::Unchanged
            }
        })
    };

    // 「应用」成功后的统一反馈：分组说明改成「已保存…」并给读屏播报一次（不弹窗打断）。
    // 分组只持弱引用：回调被挂在分组子树的信号上，强引用会与行构成引用环。
    let notify_applied: Rc<dyn Fn()> = {
        let server_group = server_group.downgrade();
        Rc::new(move || {
            let Some(group) = server_group.upgrade() else {
                return;
            };
            group.set_description(Some(SERVER_GROUP_DESCRIPTION_APPLIED));
            crate::a11y::announce_status(
                &group,
                SERVER_GROUP_DESCRIPTION_APPLIED,
                gtk4::AccessibleAnnouncementPriority::Medium,
            );
        })
    };

    // 非法输入的反馈：分组说明写明原因并读屏播报（不弹窗打断）。
    let notify_rejected: Rc<dyn Fn(&str)> = {
        let server_group = server_group.downgrade();
        Rc::new(move |message: &str| {
            let Some(group) = server_group.upgrade() else {
                return;
            };
            group.set_description(Some(message));
            crate::a11y::announce_status(
                &group,
                message,
                gtk4::AccessibleAnnouncementPriority::High,
            );
        })
    };

    // 行内「应用」：落盘后在分组说明里提示需重启（不弹窗打断）。
    {
        let save_urls = save_urls.clone();
        let notify_applied = notify_applied.clone();
        let notify_rejected = notify_rejected.clone();
        let on_saved = on_saved.clone();
        api_row.connect_apply(move |_| match save_urls() {
            UrlSaveOutcome::Saved => {
                notify_applied();
                on_saved();
            }
            UrlSaveOutcome::Rejected(message) => notify_rejected(&message),
            UrlSaveOutcome::Unchanged => {}
        });
    }
    {
        let save_urls = save_urls.clone();
        let notify_applied = notify_applied.clone();
        let notify_rejected = notify_rejected.clone();
        let on_saved = on_saved.clone();
        web_row.connect_apply(move |_| match save_urls() {
            UrlSaveOutcome::Saved => {
                notify_applied();
                on_saved();
            }
            UrlSaveOutcome::Rejected(message) => notify_rejected(&message),
            UrlSaveOutcome::Unchanged => {}
        });
    }

    // 「立即重启」：先把当前输入与草稿落盘，再以相同参数重启自身进程。
    {
        let ctx = ctx.clone();
        let save_urls = save_urls.clone();
        let notify_rejected = notify_rejected.clone();
        let on_saved = on_saved.clone();
        restart_button.connect_clicked(move |_| {
            match save_urls() {
                UrlSaveOutcome::Saved => on_saved(),
                UrlSaveOutcome::Rejected(message) => {
                    notify_rejected(&message);
                    return;
                }
                UrlSaveOutcome::Unchanged => {}
            }
            // 输入框文本此时还在 composer 里，先同步进 store 再落盘（与关窗路径一致）。
            on_before_restart();
            ctx.store.flush_drafts();
            restart_self(&ctx);
        });
    }

    // 直接改字后关窗也保存（兼容不点「应用」的老习惯）。
    {
        let save_urls = save_urls.clone();
        let on_saved = on_saved.clone();
        let notify_rejected = notify_rejected.clone();
        dialog.connect_closed(move |_| match save_urls() {
            UrlSaveOutcome::Saved => on_saved(),
            UrlSaveOutcome::Rejected(message) => notify_rejected(&message),
            UrlSaveOutcome::Unchanged => {}
        });
    }

    dialog.present(Some(window));
}

/// 以相同命令行参数重启自身进程（调用方负责先落盘设置与草稿）。
///
/// 拉起失败时不退出，只把失败告知用户并请其手动重启，避免变成「窗口没了进程还在」。
fn restart_self(ctx: &Arc<AppContext>) {
    let args: Vec<std::ffi::OsString> = std::env::args_os().skip(1).collect();
    let spawned = std::env::current_exe()
        .map(|exe| std::process::Command::new(exe).args(&args).spawn());
    match spawned {
        Ok(Ok(_child)) => {
            // 与正常关窗一致：标记干净退出，下次启动不会当成崩溃恢复。
            {
                let mut settings = ctx.settings.borrow_mut();
                settings.clean_shutdown = true;
                settings.save();
            }
            std::process::exit(0);
        }
        Ok(Err(err)) => {
            tracing::warn!("重启自身进程失败：{err}");
            ctx.notify("重启失败，请手动关闭并重新打开应用");
        }
        Err(err) => {
            tracing::warn!("取当前可执行文件路径失败：{err}");
            ctx.notify("重启失败，请手动关闭并重新打开应用");
        }
    }
}

/// Native `AdwAlertDialog` confirmation (destructive action styling).
pub fn confirm_dialog(
    parent: Option<gtk4::Widget>,
    title: &str,
    body: &str,
    confirm_label: &str,
    on_confirm: impl Fn() + 'static,
) {
    let dialog = libadwaita::AlertDialog::new(Some(title), Some(body));
    dialog.add_response("cancel", "取消");
    dialog.add_response("confirm", confirm_label);
    dialog.set_response_appearance("confirm", libadwaita::ResponseAppearance::Destructive);
    dialog.set_default_response(Some("cancel"));
    dialog.set_close_response("cancel");

    let on_confirm = Rc::new(on_confirm);
    dialog.connect_response(None, move |_, response| {
        if response == "confirm" {
            on_confirm();
        }
    });
    dialog.present(parent.as_ref());
}

/// 详情文本最多展示的字符数：避免把整段 JSON 塞进对话框。
const ERROR_DETAIL_MAX_CHARS: usize = 400;

/// 命中任一敏感字段名或凭据前缀（小写比较）时，整段详情一律省略。
/// 宁可多遮：漏遮会把凭据送进弹窗与剪贴板，多遮只是一句话不显示。
const SENSITIVE_DETAIL_MARKERS: [&str; 13] = [
    "token",
    "authorization",
    "cookie",
    "password",
    "api_key",
    "apikey",
    "key=",
    "secret",
    "bearer",
    "session",
    "credential",
    "signature",
    "sk-",
];

/// 只做 trim + 长度截断（超长补省略号），不走敏感词黑名单：
/// 供协议枚举字段（`code`/`scope`）使用，避免真实错误码被整段抹掉。
pub fn truncate_error_field(raw: &str) -> String {
    let trimmed = raw.trim();
    if trimmed.chars().count() <= ERROR_DETAIL_MAX_CHARS {
        return trimmed.to_string();
    }
    let mut cut: String = trimmed.chars().take(ERROR_DETAIL_MAX_CHARS).collect();
    cut.push('…');
    cut
}

/// 清洗要展示给用户的错误细节：截断到 `ERROR_DETAIL_MAX_CHARS`，
/// 命中敏感字段名则整段替换为「（已省略敏感字段）」。
pub fn sanitize_error_detail(raw: &str) -> String {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return String::new();
    }
    let lowered = trimmed.to_ascii_lowercase();
    if SENSITIVE_DETAIL_MARKERS
        .iter()
        .any(|marker| lowered.contains(marker))
    {
        return "（已省略敏感字段）".to_string();
    }
    if trimmed.chars().count() <= ERROR_DETAIL_MAX_CHARS {
        return trimmed.to_string();
    }
    let mut cut: String = trimmed.chars().take(ERROR_DETAIL_MAX_CHARS).collect();
    cut.push('…');
    cut
}

/// 错误详情对话框：只放人话错误文案与脱敏后的结构化字段，可一键复制；
/// 「关闭」同时调 `on_dismiss`（banner 按钮已改成「详情」，此处是唯一的关闭入口）。
pub fn error_details_dialog(
    parent: Option<gtk4::Widget>,
    summary: &str,
    code: Option<&str>,
    scope: Option<&str>,
    detail: Option<&str>,
    logs_dir: Option<&str>,
    on_dismiss: impl Fn() + 'static,
) {
    // 结构化字段按「非空才显示」拼装，顺序固定便于用户对口。
    let mut lines: Vec<String> = Vec::new();
    for (label, value) in [
        ("错误代码", code),
        ("范围", scope),
        ("详情", detail),
        ("日志目录", logs_dir),
    ] {
        if let Some(value) = value.map(str::trim).filter(|value| !value.is_empty()) {
            lines.push(format!("{label}：{value}"));
        }
    }
    let metadata = lines.join("\n");

    let dialog = libadwaita::AlertDialog::new(Some("错误详情"), Some(summary));
    // 详情可能很长：用可选中的 Label 放进 extra_child，方便用户局部拷贝。
    if !metadata.is_empty() {
        let label = gtk4::Label::new(Some(metadata.as_str()));
        label.set_selectable(true);
        label.set_wrap(true);
        label.set_xalign(0.0);
        label.add_css_class("dim-label");
        dialog.set_extra_child(Some(&label));
    }

    dialog.add_response("copy", "复制详情");
    dialog.add_response("close", "关闭");
    dialog.set_close_response("close");
    dialog.set_default_response(Some("close"));

    // 复制内容 = 人话文案 + 结构化字段，不含任何未脱敏的原始响应体。
    let full_text = Rc::new(if metadata.is_empty() {
        summary.to_string()
    } else {
        format!("{summary}\n\n{metadata}")
    });
    let on_dismiss = Rc::new(on_dismiss);
    dialog.connect_response(None, move |_, response| match response {
        "copy" => {
            if let Some(display) = gtk4::gdk::Display::default() {
                display.clipboard().set_text(&full_text);
            }
        }
        _ => on_dismiss(),
    });

    dialog.present(parent.as_ref());
}

/// 发送预览的「方式」文案（对齐 Apple `SendReview.mode`，UX-249）。
fn send_mode_label(mode: fachuan_core::draft::SendMode) -> &'static str {
    use fachuan_core::draft::SendMode;
    match mode {
        SendMode::Message => "普通发送",
        SendMode::Background => "后台任务",
        SendMode::Steer => "插话",
        SendMode::FollowUp => "结束后追问",
    }
}

/// 发送预览弹层（对齐 Apple `SendReview`，UX-249）：展示这次要发的范围、正文、选段与材料；
/// 点「确认发送」才真正提交——`CopilotStore::confirm_send` 会再校验内容/归属/模型没变。
pub fn send_preview_dialog(
    window: &libadwaita::ApplicationWindow,
    snapshot: &fachuan_core::draft::SendSnapshot,
    on_confirm: impl Fn() + 'static,
) {
    use fachuan_core::draft::SendMode;

    let dialog = libadwaita::Dialog::new();
    dialog.set_title("预览发送");
    dialog.set_content_width(520);
    dialog.set_content_height(560);

    let toolbar = libadwaita::ToolbarView::new();
    toolbar.add_top_bar(&libadwaita::HeaderBar::new());

    let page = libadwaita::PreferencesPage::new();

    // 发送范围：方式 + 归属 +（仅普通发送）参与回答的 Agent。
    let meta_group = libadwaita::PreferencesGroup::new();
    meta_group.set_title("发送范围");
    let mode_row = libadwaita::ActionRow::new();
    mode_row.set_title("方式");
    mode_row.set_subtitle(send_mode_label(snapshot.intent.mode));
    meta_group.add(&mode_row);
    let scope_row = libadwaita::ActionRow::new();
    scope_row.set_title("归属");
    scope_row.set_subtitle(&crate::parity::scope_label(&snapshot.scope));
    meta_group.add(&scope_row);
    if snapshot.intent.mode == SendMode::Message {
        for agent in &snapshot.agents {
            let row = libadwaita::ActionRow::new();
            row.set_title(if agent.kind.is_empty() {
                "Agent"
            } else {
                agent.kind.as_str()
            });
            let detail = [
                agent.model.as_deref(),
                agent.thinking_level.as_deref(),
            ]
            .into_iter()
            .flatten()
            .filter(|value| !value.is_empty())
            .collect::<Vec<_>>()
            .join(" · ");
            if !detail.is_empty() {
                row.set_subtitle(&detail);
            }
            meta_group.add(&row);
        }
    }
    page.add(&meta_group);

    // 正文：可选中、不限行数（长正文也不截断）。
    let body_group = libadwaita::PreferencesGroup::new();
    body_group.set_title("正文");
    let body = snapshot.text();
    let body_row = libadwaita::ActionRow::new();
    body_row.set_title("内容");
    body_row.set_subtitle(if body.is_empty() { "（无正文）" } else { body.as_str() });
    body_row.set_subtitle_selectable(true);
    // 0 = 不限行数（libadwaita 默认值；写明以免被读成「0 行」）。
    body_row.set_subtitle_lines(0);
    body_group.add(&body_row);
    page.add(&body_group);

    // 选段（若有）。
    if let Some(quote) = &snapshot.draft.quote {
        let quote_group = libadwaita::PreferencesGroup::new();
        quote_group.set_title("选段");
        let row = libadwaita::ActionRow::new();
        row.set_title(if quote.subpath.is_empty() {
            quote.name.as_str()
        } else {
            quote.subpath.as_str()
        });
        row.set_subtitle(&quote.text);
        row.set_subtitle_selectable(true);
        // 0 = 不限行数（同上）。
        row.set_subtitle_lines(0);
        quote_group.add(&row);
        page.add(&quote_group);
    }

    // 材料（@ 提及 + 附件）：附件需重新选择时明确标出。
    // 不收 quote——选段已单独成组，用 has_materials() 会在只有选段时留下空的「材料」分组
    // （review/UX-249 低-1）。
    if !snapshot.draft.mentions.is_empty() || !snapshot.draft.attachments.is_empty() {
        let materials_group = libadwaita::PreferencesGroup::new();
        materials_group.set_title("材料");
        for mention in &snapshot.draft.mentions {
            let row = libadwaita::ActionRow::new();
            row.set_title(&format!("@{}", mention.label));
            if let Some(subpath) = mention.subpath.as_deref().filter(|value| *value != "." && !value.is_empty()) {
                row.set_subtitle(subpath);
            }
            materials_group.add(&row);
        }
        for file in &snapshot.draft.attachments {
            let row = libadwaita::ActionRow::new();
            row.set_title(&file.filename);
            if file.needs_reselection() {
                row.set_subtitle("需重新选择");
            } else if !file.mime.is_empty() {
                row.set_subtitle(&file.mime);
            }
            materials_group.add(&row);
        }
        page.add(&materials_group);
    }

    let root = gtk4::Box::new(Orientation::Vertical, 0);
    let button_row = gtk4::Box::new(Orientation::Horizontal, 8);
    button_row.set_halign(Align::End);
    button_row.set_margin_top(6);
    button_row.set_margin_bottom(12);
    button_row.set_margin_start(12);
    button_row.set_margin_end(12);
    let close_button = gtk4::Button::with_label("关闭");
    let confirm_button = gtk4::Button::with_label("确认发送");
    confirm_button.add_css_class("suggested-action");
    button_row.append(&close_button);
    button_row.append(&confirm_button);
    root.append(&page);
    root.append(&button_row);
    toolbar.set_content(Some(&root));
    dialog.set_child(Some(&toolbar));

    // 按钮闭包只持 dialog 的弱引用：强持会与对话框子树成环，每次开预览泄漏整棵控件树
    // （review/UX-249 中-1，同 rename_dialog 既有写法的教训）。
    {
        let dialog_weak = dialog.downgrade();
        close_button.connect_clicked(move |_| {
            if let Some(dialog) = dialog_weak.upgrade() {
                dialog.close();
            }
        });
    }
    {
        let dialog_weak = dialog.downgrade();
        confirm_button.connect_clicked(move |button| {
            // 先置灰再关：关闭动画期间再点一次会二次 confirm_send（review/UX-249 低-3）。
            button.set_sensitive(false);
            if let Some(dialog) = dialog_weak.upgrade() {
                dialog.close();
            }
            on_confirm();
        });
    }
    dialog.present(Some(window));
}

/// Rename dialog (`AdwDialog`): pre-filled entry, Enter or 保存 confirms.
pub fn rename_dialog(
    window: &libadwaita::ApplicationWindow,
    initial: &str,
    on_rename: impl Fn(String) + 'static,
) {
    let dialog = libadwaita::Dialog::new();
    dialog.set_title("重命名会话");
    dialog.set_content_width(420);

    let toolbar = libadwaita::ToolbarView::new();
    let header = libadwaita::HeaderBar::new();
    toolbar.add_top_bar(&header);

    let root = gtk4::Box::new(Orientation::Vertical, 12);
    root.set_margin_top(16);
    root.set_margin_bottom(16);
    root.set_margin_start(16);
    root.set_margin_end(16);

    let entry = gtk4::Entry::new();
    // 重命名输入框无 placeholder：补 a11y 名称（UX-244）。
    entry.update_property(&[gtk4::accessible::Property::Label("会话名称")]);
    entry.set_text(initial);
    entry.set_hexpand(true);
    entry.select_region(0, -1);
    root.append(&entry);

    let button_row = gtk4::Box::new(Orientation::Horizontal, 8);
    button_row.set_halign(Align::End);
    let cancel_button = gtk4::Button::with_label("取消");
    let save_button = gtk4::Button::with_label("保存");
    save_button.add_css_class("suggested-action");
    button_row.append(&cancel_button);
    button_row.append(&save_button);
    root.append(&button_row);

    toolbar.set_content(Some(&root));
    dialog.set_child(Some(&toolbar));

    // 与 send_preview_dialog 同型：按钮/输入框回调只持 dialog / entry 弱引用，避免成环
    // （review/UX-249b 低-3；entry 自己也会与挂在它 activate 上的 commit 成环，review/UX-249c 中-1）。
    {
        let dialog_weak = dialog.downgrade();
        cancel_button.connect_clicked(move |_| {
            if let Some(dialog) = dialog_weak.upgrade() {
                dialog.close();
            }
        });
    }
    let commit = {
        let dialog_weak = dialog.downgrade();
        let entry_weak = entry.downgrade();
        Rc::new(move || {
            let Some(entry) = entry_weak.upgrade() else {
                return;
            };
            let title = entry.text().trim().to_string();
            if let Some(dialog) = dialog_weak.upgrade() {
                dialog.close();
            }
            if !title.is_empty() {
                on_rename(title);
            }
        })
    };
    {
        let commit = commit.clone();
        save_button.connect_clicked(move |_| commit());
    }
    {
        let commit = commit.clone();
        entry.connect_activate(move |_| commit());
    }
    dialog.present(Some(window));
    entry.grab_focus();
}

/// Keyboard shortcuts cheat-sheet (`AdwDialog`).
pub fn open_shortcuts_dialog(window: &libadwaita::ApplicationWindow) {
    let dialog = libadwaita::Dialog::new();
    dialog.set_title("快捷键");
    dialog.set_content_width(480);
    dialog.set_content_height(460);

    let toolbar = libadwaita::ToolbarView::new();
    toolbar.add_top_bar(&libadwaita::HeaderBar::new());

    let page = libadwaita::PreferencesPage::new();

    // 「导航与窗口」直接由 `actions::ACCELS` 生成（与窗口级按键控制器同一真源，不在这里重复字面量）。
    // 下面两组是输入框/附件级快捷键：不经过窗口级按键控制器，因此未纳入 ACCELS，保留本地字面量。
    let local_sections: [(&str, &[(&str, &str)]); 2] = [
        (
            "输入框",
            &[
                ("发送 / 生成中插话", "Ctrl + Enter"),
                ("换行", "Enter"),
                ("粘贴剪贴板图片为附件", "Ctrl + V"),
                ("引用案件 / 合同 / 文件", "@"),
                ("命令与技能菜单", "/"),
                ("关闭补全浮层", "Esc"),
            ],
        ),
        (
            "附件",
            &[("拖放 PDF / Word / 图片", "直接拖入输入框")],
        ),
    ];

    let mut sections: Vec<(&str, Vec<(&str, String)>)> = vec![(
        actions::GROUP_NAVIGATION,
        actions::shortcut_rows(actions::GROUP_NAVIGATION),
    )];
    for (title, rows) in local_sections {
        sections.push((
            title,
            rows.iter()
                .map(|(action, keys)| (*action, keys.to_string()))
                .collect(),
        ));
    }

    for (title, rows) in &sections {
        let group = libadwaita::PreferencesGroup::new();
        group.set_title(title);
        for (action, keys) in rows {
            let row = libadwaita::ActionRow::new();
            row.set_title(action);
            let badge = gtk4::Label::new(Some(keys.as_str()));
            badge.add_css_class("chip");
            badge.add_css_class("chip-meta");
            badge.set_valign(Align::Center);
            row.add_suffix(&badge);
            group.add(&row);
        }
        page.add(&group);
    }

    toolbar.set_content(Some(&page));
    dialog.set_child(Some(&toolbar));
    dialog.present(Some(window));
}

/// 「关于」对话框（`AdwAboutDialog`）：应用图标、名称、版本与官网。
///
/// 不设 `license_type`：打包元数据（metainfo）声明的是 `LicenseRef-proprietary`，
/// 在关于页面上摆一个通用许可徽标反而会误导。
pub fn open_about_dialog(window: &libadwaita::ApplicationWindow) {
    let dialog = libadwaita::AboutDialog::new();
    dialog.set_application_icon(APP_ID);
    dialog.set_application_name("法穿SI Copilot");
    dialog.set_developer_name("法穿团队");
    dialog.set_version(env!("CARGO_PKG_VERSION"));
    dialog.set_website("https://app.xlaw.top");
    dialog.set_comments("面向律师的原生 AI Copilot 与法务工作台");
    dialog.present(Some(window));
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 详情脱敏：命中 token/cookie 等字段整段省略；超长文本按字符截断不劈中文。
    #[test]
    fn sanitize_error_detail_omits_sensitive_and_truncates_long_text() {
        assert_eq!(sanitize_error_detail("   "), "");
        assert_eq!(sanitize_error_detail("scope=chat"), "scope=chat");
        assert_eq!(
            sanitize_error_detail("{\"authorization\":\"Bearer x\"}"),
            "（已省略敏感字段）"
        );
        assert_eq!(
            sanitize_error_detail("{\"Access_Token\":\"x\"}"),
            "（已省略敏感字段）"
        );
        assert_eq!(sanitize_error_detail("Cookie: a=b"), "（已省略敏感字段）");
        assert_eq!(
            sanitize_error_detail("{\"api_key\":\"x\"}"),
            "（已省略敏感字段）"
        );
        assert_eq!(
            sanitize_error_detail("key=sk-abc123"),
            "（已省略敏感字段）"
        );
        assert_eq!(
            sanitize_error_detail("https://host/x?key=abc123"),
            "（已省略敏感字段）"
        );
        let long = "案".repeat(ERROR_DETAIL_MAX_CHARS + 20);
        let cleaned = sanitize_error_detail(&long);
        // 截断后恰好 400 字符 + 省略号。
        assert_eq!(cleaned.chars().count(), ERROR_DETAIL_MAX_CHARS + 1);
        assert!(cleaned.ends_with('…'));
    }

    /// 副标题不得承诺降级：只有 `Unavailable` 且只说「可能降级」，三态文案各就各位（UX-205c）。
    #[test]
    fn keyring_status_subtitle_never_promises_fallback() {
        let unavailable = keyring_status_subtitle(fachuan_core::KeyringStatus::Unavailable);
        assert!(!unavailable.contains("将降级"), "不能承诺降级：{unavailable}");
        assert!(unavailable.contains("可能降级"), "应为可能降级：{unavailable}");
        assert!(keyring_status_subtitle(fachuan_core::KeyringStatus::Available)
            .contains("系统密钥环"));
        assert!(keyring_status_subtitle(fachuan_core::KeyringStatus::Locked).contains("已锁定"));
    }

    /// 协议枚举字段只做长度截断：`session_not_found` 这类真实错误码不能被黑名单吃掉。
    #[test]
    fn truncate_error_field_keeps_protocol_codes_and_only_truncates() {
        assert_eq!(truncate_error_field("  session_not_found  "), "session_not_found");
        assert_eq!(truncate_error_field("   "), "");
        let long = "案".repeat(ERROR_DETAIL_MAX_CHARS + 20);
        let cut = truncate_error_field(&long);
        // 截断后恰好 400 字符 + 省略号。
        assert_eq!(cut.chars().count(), ERROR_DETAIL_MAX_CHARS + 1);
        assert!(cut.ends_with('…'));
    }

    /// 发送预览的方式文案与 Apple SendReview.mode 一致（UX-249）。
    #[test]
    fn send_mode_label_matches_apple_review_wording() {
        use fachuan_core::draft::SendMode;
        assert_eq!(send_mode_label(SendMode::Message), "普通发送");
        assert_eq!(send_mode_label(SendMode::Background), "后台任务");
        assert_eq!(send_mode_label(SendMode::Steer), "插话");
        assert_eq!(send_mode_label(SendMode::FollowUp), "结束后追问");
    }
}

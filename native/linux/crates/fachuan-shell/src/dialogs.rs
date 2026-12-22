//! Header menu, settings dialog, confirmation and rename dialogs.

#![allow(deprecated)]

use std::rc::Rc;
use std::sync::Arc;

use gtk4::prelude::*;
use gtk4::{Align, Orientation};

use crate::app::AppContext;
use crate::settings::Appearance;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum HeaderMenuAction {
    OpenSettings,
    OpenTaskCenter,
    OpenSkills,
    OpenUsage,
}

/// Install the header-bar menu button (设置 / 任务中心 / 技能 / 用量).
pub fn install_header_menu(
    header: &libadwaita::HeaderBar,
    on_action: impl Fn(HeaderMenuAction) + 'static,
) {
    let menu_button = gtk4::MenuButton::new();
    menu_button.set_icon_name("open-menu-symbolic");
    menu_button.set_tooltip_text(Some("菜单"));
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
    ] {
        let button = gtk4::Button::with_label(label);
        button.add_css_class("flat");
        button.set_halign(Align::Fill);
        if let Some(inner) = button.child().and_downcast::<gtk4::Label>() {
            inner.set_xalign(0.0);
        }
        let popover_ref = popover.clone();
        let on_action = on_action.clone();
        button.connect_clicked(move |_| {
            popover_ref.popdown();
            on_action(action);
        });
        menu.append(&button);
    }
    popover.set_child(Some(&menu));
    menu_button.set_popover(Some(&popover));
    header.pack_start(&menu_button);
}

/// Settings dialog: server URLs (restart required), appearance, notifications,
/// default backend. Environment overrides are shown read-only.
pub fn open_settings_dialog(
    window: &libadwaita::ApplicationWindow,
    ctx: &Arc<AppContext>,
    on_saved: impl Fn() + 'static,
) {
    let dialog = gtk4::Window::new();
    dialog.set_title(Some("设置"));
    dialog.set_transient_for(Some(window));
    dialog.set_modal(true);
    dialog.set_default_size(540, 520);
    dialog.set_resizable(true);

    let root = gtk4::Box::new(Orientation::Vertical, 10);
    root.set_margin_top(16);
    root.set_margin_bottom(16);
    root.set_margin_start(16);
    root.set_margin_end(16);

    let (api_base, web_url, appearance, notifications, default_backend, api_from_env, web_from_env, stored_api, stored_web) = {
        let settings = ctx.settings.borrow();
        (
            settings.api_base_url.clone(),
            settings.web_url.clone(),
            settings.appearance,
            settings.notifications_enabled,
            settings.default_backend.clone(),
            settings.api_base_from_env,
            settings.web_url_from_env,
            settings.stored_api_base_url().to_string(),
            settings.stored_web_url().to_string(),
        )
    };

    let heading = gtk4::Label::new(Some("设置"));
    heading.add_css_class("title-3");
    heading.set_xalign(0.0);
    root.append(&heading);

    let api_label = gtk4::Label::new(Some("API 地址"));
    api_label.set_xalign(0.0);
    root.append(&api_label);
    let api_entry = gtk4::Entry::new();
    api_entry.set_text(if api_from_env { &api_base } else { &stored_api });
    api_entry.set_hexpand(true);
    api_entry.set_sensitive(!api_from_env);
    root.append(&api_entry);
    if api_from_env {
        let note = gtk4::Label::new(Some("当前由环境变量 FACHUAN_API_BASE_URL 覆盖，应用内不可修改。"));
        note.add_css_class("dim-label");
        note.set_wrap(true);
        note.set_xalign(0.0);
        root.append(&note);
    }

    let web_label = gtk4::Label::new(Some("Web 地址"));
    web_label.set_xalign(0.0);
    root.append(&web_label);
    let web_entry = gtk4::Entry::new();
    web_entry.set_text(if web_from_env { &web_url } else { &stored_web });
    web_entry.set_hexpand(true);
    web_entry.set_sensitive(!web_from_env);
    root.append(&web_entry);
    if web_from_env {
        let note = gtk4::Label::new(Some("当前由环境变量 FACHUAN_WEB_URL 覆盖，应用内不可修改。"));
        note.add_css_class("dim-label");
        note.set_wrap(true);
        note.set_xalign(0.0);
        root.append(&note);
    }

    let appearance_label = gtk4::Label::new(Some("外观"));
    appearance_label.set_xalign(0.0);
    root.append(&appearance_label);
    let appearance_dropdown = gtk4::DropDown::from_strings(&["跟随系统", "浅色", "深色"]);
    appearance_dropdown.set_selected(match appearance {
        Appearance::System => 0,
        Appearance::Light => 1,
        Appearance::Dark => 2,
    });
    root.append(&appearance_dropdown);

    let notifications_check = gtk4::CheckButton::with_label("后台任务完成时发送系统通知");
    notifications_check.set_active(notifications);
    root.append(&notifications_check);

    let backend_label = gtk4::Label::new(Some("默认后端"));
    backend_label.set_xalign(0.0);
    root.append(&backend_label);
    let backend_combo = gtk4::ComboBoxText::new();
    backend_combo.append(Some(""), "自动（后端默认）");
    let backends = ctx.store.backends();
    for backend in &backends {
        let label = if backend.label.is_empty() {
            backend.kind.clone()
        } else {
            backend.label.clone()
        };
        backend_combo.append(Some(&backend.kind), &label);
    }
    if !default_backend.is_empty() && !backends.iter().any(|b| b.kind == default_backend) {
        backend_combo.append(Some(&default_backend), &default_backend);
    }
    backend_combo.set_active_id(Some(if default_backend.is_empty() {
        ""
    } else {
        default_backend.as_str()
    }));
    root.append(&backend_combo);

    let restart_note = gtk4::Label::new(Some("服务器地址修改后需重启应用生效；外观、通知与默认后端立即生效。"));
    restart_note.add_css_class("dim-label");
    restart_note.set_wrap(true);
    restart_note.set_xalign(0.0);
    root.append(&restart_note);

    let button_row = gtk4::Box::new(Orientation::Horizontal, 8);
    button_row.set_halign(Align::End);
    let cancel_button = gtk4::Button::with_label("取消");
    let save_button = gtk4::Button::with_label("保存");
    save_button.add_css_class("suggested-action");
    button_row.append(&cancel_button);
    button_row.append(&save_button);
    root.append(&button_row);

    dialog.set_child(Some(&root));

    {
        let dialog = dialog.clone();
        cancel_button.connect_clicked(move |_| dialog.close());
    }
    {
        let dialog = dialog.clone();
        let ctx = ctx.clone();
        let api_entry = api_entry.clone();
        let web_entry = web_entry.clone();
        let appearance_dropdown = appearance_dropdown.clone();
        let notifications_check = notifications_check.clone();
        let backend_combo = backend_combo.clone();
        save_button.connect_clicked(move |_| {
            {
                let mut settings = ctx.settings.borrow_mut();
                if api_entry.is_sensitive() {
                    settings.set_stored_api_base_url(&api_entry.text());
                }
                if web_entry.is_sensitive() {
                    settings.set_stored_web_url(&web_entry.text());
                }
                settings.appearance = match appearance_dropdown.selected() {
                    1 => Appearance::Light,
                    2 => Appearance::Dark,
                    _ => Appearance::System,
                };
                settings.notifications_enabled = notifications_check.is_active();
                settings.default_backend = backend_combo
                    .active_id()
                    .map(|id| id.to_string())
                    .unwrap_or_default();
                settings.save();
                settings.appearance.apply();
            }
            on_saved();
            dialog.close();
        });
    }

    dialog.present();
}

/// Simple modal confirmation dialog (used for delete / second confirmation).
pub fn confirm_dialog(
    parent: Option<gtk4::Window>,
    title: &str,
    body: &str,
    confirm_label: &str,
    on_confirm: impl Fn() + 'static,
) {
    let dialog = gtk4::Window::new();
    dialog.set_title(Some(title));
    if let Some(parent) = parent.as_ref() {
        dialog.set_transient_for(Some(parent));
    }
    dialog.set_modal(true);
    dialog.set_default_size(420, 200);
    dialog.set_resizable(false);

    let root = gtk4::Box::new(Orientation::Vertical, 10);
    root.set_margin_top(16);
    root.set_margin_bottom(16);
    root.set_margin_start(16);
    root.set_margin_end(16);

    let title_label = gtk4::Label::new(Some(title));
    title_label.add_css_class("heading");
    title_label.set_xalign(0.0);
    root.append(&title_label);

    let body_label = gtk4::Label::new(Some(body));
    body_label.set_wrap(true);
    body_label.set_xalign(0.0);
    body_label.set_vexpand(true);
    root.append(&body_label);

    let button_row = gtk4::Box::new(Orientation::Horizontal, 8);
    button_row.set_halign(Align::End);
    let cancel_button = gtk4::Button::with_label("取消");
    let confirm_button = gtk4::Button::with_label(confirm_label);
    confirm_button.add_css_class("destructive-action");
    button_row.append(&cancel_button);
    button_row.append(&confirm_button);
    root.append(&button_row);

    dialog.set_child(Some(&root));
    {
        let dialog = dialog.clone();
        cancel_button.connect_clicked(move |_| dialog.close());
    }
    {
        let dialog = dialog.clone();
        confirm_button.connect_clicked(move |_| {
            dialog.close();
            on_confirm();
        });
    }
    dialog.present();
}

/// Rename dialog: pre-filled entry, Enter or 保存 confirms.
pub fn rename_dialog(
    window: &libadwaita::ApplicationWindow,
    initial: &str,
    on_rename: impl Fn(String) + 'static,
) {
    let dialog = gtk4::Window::new();
    dialog.set_title(Some("重命名会话"));
    dialog.set_transient_for(Some(window));
    dialog.set_modal(true);
    dialog.set_default_size(420, 160);
    dialog.set_resizable(false);

    let root = gtk4::Box::new(Orientation::Vertical, 10);
    root.set_margin_top(16);
    root.set_margin_bottom(16);
    root.set_margin_start(16);
    root.set_margin_end(16);

    let entry = gtk4::Entry::new();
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

    dialog.set_child(Some(&root));

    let on_rename = Rc::new(on_rename);
    {
        let dialog = dialog.clone();
        cancel_button.connect_clicked(move |_| dialog.close());
    }
    {
        let dialog = dialog.clone();
        let entry = entry.clone();
        let on_rename = on_rename.clone();
        save_button.connect_clicked(move |_| {
            let title = entry.text().trim().to_string();
            dialog.close();
            if !title.is_empty() {
                on_rename(title);
            }
        });
    }
    {
        let dialog = dialog.clone();
        let entry_for_activate = entry.clone();
        let entry = entry.clone();
        let on_rename = on_rename.clone();
        entry_for_activate.connect_activate(move |_| {
            let title = entry.text().trim().to_string();
            dialog.close();
            if !title.is_empty() {
                on_rename(title);
            }
        });
    }
    dialog.present();
    entry.grab_focus();
}

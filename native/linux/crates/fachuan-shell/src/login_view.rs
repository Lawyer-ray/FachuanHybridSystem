//! Login gate view: username / password / error / server address / Web login entry.

use std::rc::Rc;

use gtk4::prelude::*;
use gtk4::{Align, Orientation};

#[derive(Clone)]
pub struct LoginView {
    pub root: gtk4::Box,
    username: gtk4::Entry,
    password: gtk4::Entry,
    login_button: gtk4::Button,
    open_web_button: gtk4::Button,
    spinner: gtk4::Spinner,
    error_label: gtk4::Label,
}

impl LoginView {
    pub fn new(api_base: &str, on_login: impl Fn(String, String) + 'static) -> Self {
        let root = gtk4::Box::new(Orientation::Vertical, 12);
        root.set_halign(Align::Center);
        root.set_valign(Align::Center);
        root.set_width_request(380);
        root.set_margin_top(24);
        root.set_margin_bottom(24);
        root.set_margin_start(24);
        root.set_margin_end(24);

        let title = gtk4::Label::new(Some("法穿SI Copilot"));
        title.add_css_class("title-1");

        let subtitle = gtk4::Label::new(Some("登录后使用原生 Bot 与 Web 工作台"));
        subtitle.add_css_class("dim-label");

        let server_label = gtk4::Label::new(Some(&format!("服务器：{api_base}")));
        server_label.add_css_class("dim-label");
        server_label.set_wrap(true);
        server_label.set_justify(gtk4::Justification::Center);

        let username = gtk4::Entry::new();
        username.set_placeholder_text(Some("用户名"));
        // 本视图无可作 Relation::LabelledBy 目标的可见 Label，先补 a11y 名称（读屏念「用户名」）。
        username.update_property(&[gtk4::accessible::Property::Label("用户名")]);
        username.set_hexpand(true);

        let password = gtk4::Entry::new();
        password.set_placeholder_text(Some("密码"));
        password.update_property(&[gtk4::accessible::Property::Label("密码")]);
        password.set_visibility(false);
        password.set_hexpand(true);

        let login_button = gtk4::Button::with_label("登录");
        login_button.add_css_class("suggested-action");
        login_button.set_hexpand(true);

        let spinner = gtk4::Spinner::new();
        spinner.set_visible(false);

        let error_label = gtk4::Label::new(None);
        error_label.add_css_class("error");
        error_label.set_wrap(true);
        error_label.set_visible(false);

        let open_web_button = gtk4::Button::with_label("打开 Web 登录");
        open_web_button.add_css_class("flat");

        root.append(&title);
        root.append(&subtitle);
        root.append(&server_label);
        root.append(&username);
        root.append(&password);
        root.append(&login_button);
        root.append(&spinner);
        root.append(&error_label);
        root.append(&open_web_button);

        let on_login: Rc<dyn Fn(String, String)> = Rc::new(on_login);
        let submit = {
            let username = username.clone();
            let password = password.clone();
            let login_button = login_button.clone();
            let spinner = spinner.clone();
            let error_label = error_label.clone();
            let on_login = on_login.clone();
            Rc::new(move || {
                let user = username.text().trim().to_string();
                let pass = password.text().to_string();
                if user.is_empty() || pass.is_empty() {
                    error_label.set_text("请输入用户名和密码");
                    error_label.set_visible(true);
                    return;
                }
                error_label.set_text("");
                error_label.set_visible(false);
                login_button.set_sensitive(false);
                spinner.set_visible(true);
                spinner.start();
                on_login(user, pass);
            })
        };

        let submit_button = submit.clone();
        login_button.connect_clicked(move |_| submit_button());
        let submit_password = submit.clone();
        password.connect_activate(move |_| submit_password());

        Self {
            root,
            username,
            password,
            login_button,
            open_web_button,
            spinner,
            error_label,
        }
    }

    pub fn connect_open_web(&self, on_open_web: impl Fn() + 'static) {
        self.open_web_button.connect_clicked(move |_| on_open_web());
    }

    pub fn set_busy(&self, busy: bool) {
        self.login_button.set_sensitive(!busy);
        if busy {
            self.spinner.set_visible(true);
            self.spinner.start();
        } else {
            self.spinner.stop();
            self.spinner.set_visible(false);
        }
    }

    pub fn set_error(&self, message: Option<&str>) {
        match message.filter(|value| !value.is_empty()) {
            Some(message) => {
                self.error_label.set_text(message);
                self.error_label.set_visible(true);
            }
            None => {
                self.error_label.set_text("");
                self.error_label.set_visible(false);
            }
        }
    }

    /// 把键盘焦点放回用户名框（取消恢复后，被点的按钮随加载页一起隐藏，焦点需回位）。
    pub fn focus_first(&self) {
        self.username.grab_focus();
    }

    pub fn clear_inputs(&self) {
        self.username.set_text("");
        self.password.set_text("");
    }
}

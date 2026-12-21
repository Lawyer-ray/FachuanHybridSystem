//! Main window: header bar, Bot/Web stack, login gate and UI polling loop.

use std::cell::{Cell, RefCell};
use std::rc::Rc;
use std::sync::Arc;
use std::time::Duration;

use async_channel::{Receiver, Sender};
use fachuan_core::{AuthManager, CopilotStore, FachuanError, LawyerUser, StoreEvent, TokenPair};
use gtk4::prelude::*;
use libadwaita::prelude::*;
use gtk4::{glib, Align, Orientation};

use crate::bot_tab::BotTab;
use crate::login_view::LoginView;
use crate::web_tab::WebTab;

pub enum UiEvent {
    RestoreDone {
        user: Option<LawyerUser>,
        tokens: Option<TokenPair>,
    },
    LoginDone(Result<LawyerUser, String>),
    TokensChanged(Option<TokenPair>),
}

pub struct AppContext {
    pub runtime: tokio::runtime::Runtime,
    pub auth: Arc<AuthManager>,
    pub store: Arc<CopilotStore>,
    pub store_rx: Receiver<StoreEvent>,
    pub ui_tx: Sender<UiEvent>,
    pub ui_rx: Receiver<UiEvent>,
    pub api_base: String,
    pub web_url: String,
    pub dev_login: Option<(String, String)>,
}

impl AppContext {
    pub fn new(
        runtime: tokio::runtime::Runtime,
        auth: Arc<AuthManager>,
        store: Arc<CopilotStore>,
        store_rx: Receiver<StoreEvent>,
        api_base: String,
        web_url: String,
        dev_login: Option<(String, String)>,
    ) -> Self {
        let (ui_tx, ui_rx) = async_channel::unbounded::<UiEvent>();
        let handler_tx = ui_tx.clone();
        auth.set_token_change_handler(move |tokens| {
            let _ = handler_tx.try_send(UiEvent::TokensChanged(tokens));
        });
        Self {
            runtime,
            auth,
            store,
            store_rx,
            ui_tx,
            ui_rx,
            api_base,
            web_url,
            dev_login,
        }
    }
}

pub fn build_application(ctx: Arc<AppContext>) -> libadwaita::Application {
    let app = libadwaita::Application::builder()
        .application_id("top.xlaw.fachuan.linux")
        .build();
    app.connect_activate(move |app| {
        // A second launch activates the running instance over D-Bus; do not build
        // a second window (two pollers would compete for the same store channel).
        if app.active_window().is_some() {
            if let Some(window) = app.active_window() {
                window.present();
            }
            return;
        }
        build_window(app, ctx.clone());
    });
    app
}

fn map_login_error(error: FachuanError) -> String {
    match error {
        FachuanError::Unauthorized => "用户名或密码错误".to_string(),
        FachuanError::Http { status, .. } => format!("请求失败（HTTP {status}）"),
        FachuanError::Network(_) => "网络错误".to_string(),
        FachuanError::Cancelled => "已取消".to_string(),
        FachuanError::InvalidResponse | FachuanError::Decoding(_) => {
            "服务器返回了无法识别的响应".to_string()
        }
    }
}

struct UiRefs {
    ctx: Arc<AppContext>,
    gate_stack: gtk4::Stack,
    main_stack: gtk4::Stack,
    switcher: gtk4::StackSwitcher,
    login: LoginView,
    bot_tab: BotTab,
    web_holder: gtk4::Box,
    user_label: gtk4::Label,
    latest_tokens: RefCell<Option<TokenPair>>,
    web_tab: RefCell<Option<WebTab>>,
    in_main: Cell<bool>,
    sessions_loaded: Cell<bool>,
}

impl UiRefs {
    fn show_main(&self) {
        self.in_main.set(true);
        self.gate_stack.set_visible_child_name("main");
        self.switcher.set_visible(true);
    }

    fn show_login(&self, error: Option<&str>) {
        self.in_main.set(false);
        self.gate_stack.set_visible_child_name("login");
        self.switcher.set_visible(false);
        self.user_label.set_visible(false);
        self.user_label.set_text("");
        self.login.set_busy(false);
        self.login.set_error(error);
    }

    fn on_logged_out(&self) {
        self.sessions_loaded.set(false);
        self.show_login(None);
        self.login.clear_inputs();
        self.bot_tab.close_dialogs();
        let store = self.ctx.store.clone();
        self.ctx.runtime.spawn(async move {
            store.stop().await;
        });
    }

    fn set_user(&self, user: Option<&LawyerUser>) {
        let Some(user) = user else {
            self.user_label.set_visible(false);
            self.user_label.set_text("");
            return;
        };
        let name = user
            .real_name
            .as_deref()
            .filter(|value| !value.is_empty())
            .unwrap_or(user.username.as_str());
        let display = if name.is_empty() { "已登录" } else { name };
        self.user_label.set_text(display);
        self.user_label.set_visible(true);
    }

    fn ensure_sessions_loaded(&self) {
        if !self.sessions_loaded.replace(true) {
            let store = self.ctx.store.clone();
            self.ctx.runtime.spawn(async move {
                store.load_sessions().await;
            });
        }
    }

    fn ensure_web_tab(&self) {
        if self.web_tab.borrow().is_some() || self.web_holder.first_child().is_some() {
            return;
        }
        let Ok(web_url) = url::Url::parse(&self.ctx.web_url) else {
            let label = gtk4::Label::new(Some("FACHUAN_WEB_URL 无效"));
            label.add_css_class("error");
            label.set_halign(Align::Center);
            label.set_valign(Align::Center);
            self.web_holder.append(&label);
            return;
        };
        let tokens = self.latest_tokens.borrow().clone();
        let web_tab = WebTab::new(
            web_url,
            self.ctx.api_base.clone(),
            self.ctx.auth.clone(),
            self.ctx.runtime.handle().clone(),
            tokens,
        );
        self.web_holder.append(&web_tab.root);
        self.web_tab.replace(Some(web_tab));
    }

    fn apply_web_tokens_if_any(&self) {
        let tokens = self.latest_tokens.borrow().clone();
        if let Some(web_tab) = self.web_tab.borrow().as_ref() {
            web_tab.apply_tokens(tokens);
        }
    }

    fn open_web_login(&self) {
        self.show_main();
        self.main_stack.set_visible_child_name("web");
        self.ensure_web_tab();
    }
}

fn build_window(app: &libadwaita::Application, ctx: Arc<AppContext>) {
    let window = libadwaita::ApplicationWindow::new(app);
    window.set_title(Some("法穿SI Copilot"));
    window.set_default_size(1800, 1120);
    window.set_size_request(900, 600);

    let header = libadwaita::HeaderBar::new();
    let switcher = gtk4::StackSwitcher::new();
    switcher.set_visible(false);

    let user_label = gtk4::Label::new(None);
    user_label.add_css_class("dim-label");
    user_label.set_margin_end(8);
    user_label.set_visible(false);

    let logout_button = gtk4::Button::with_label("退出登录");
    logout_button.add_css_class("flat");
    {
        let auth = ctx.auth.clone();
        let runtime = ctx.runtime.handle().clone();
        logout_button.connect_clicked(move |_| {
            let auth = auth.clone();
            runtime.spawn(async move {
                auth.logout().await;
            });
        });
    }

    header.pack_end(&logout_button);
    header.pack_end(&user_label);
    header.set_title_widget(Some(&switcher));

    let gate_stack = gtk4::Stack::new();
    gate_stack.set_transition_type(gtk4::StackTransitionType::Crossfade);
    gate_stack.set_hexpand(true);
    gate_stack.set_vexpand(true);

    // Loading page.
    let loading_box = gtk4::Box::new(Orientation::Vertical, 12);
    loading_box.set_halign(Align::Center);
    loading_box.set_valign(Align::Center);
    let loading_spinner = gtk4::Spinner::new();
    loading_spinner.start();
    let loading_label = gtk4::Label::new(Some("正在恢复登录状态…"));
    loading_box.append(&loading_spinner);
    loading_box.append(&loading_label);
    gate_stack.add_named(&loading_box, Some("loading"));

    // Login gate.
    let login_view = {
        let runtime = ctx.runtime.handle().clone();
        let auth = ctx.auth.clone();
        let ui_tx = ctx.ui_tx.clone();
        LoginView::new(&ctx.api_base, move |username, password| {
            let auth = auth.clone();
            let ui_tx = ui_tx.clone();
            runtime.spawn(async move {
                let result = auth
                    .login(&username, &password)
                    .await
                    .map_err(map_login_error);
                let _ = ui_tx.send(UiEvent::LoginDone(result)).await;
            });
        })
    };
    gate_stack.add_named(&login_view.root, Some("login"));

    // Main Bot/Web stack.
    let bot_tab = BotTab::new(&window, ctx.clone());
    let main_stack = gtk4::Stack::new();
    main_stack.set_transition_type(gtk4::StackTransitionType::Crossfade);
    main_stack.add_titled(&bot_tab.root, Some("bot"), "Bot");

    let web_holder = gtk4::Box::new(Orientation::Vertical, 0);
    web_holder.set_hexpand(true);
    web_holder.set_vexpand(true);
    main_stack.add_titled(&web_holder, Some("web"), "Web");

    gate_stack.add_named(&main_stack, Some("main"));
    switcher.set_stack(Some(&main_stack));
    // AdwApplicationWindow 的 set_child 由 ApplicationWindowExt 提供（prelude 引入），
    // 用 AdwToolbarView 承载顶栏（AdwApplicationWindow 不支持 gtk_window_set_titlebar）。
    let toolbar_view = libadwaita::ToolbarView::new();
    toolbar_view.add_top_bar(&header);
    toolbar_view.set_content(Some(&gate_stack));
    window.set_content(Some(&toolbar_view));

    let ui = Rc::new(UiRefs {
        ctx: ctx.clone(),
        gate_stack,
        main_stack,
        switcher,
        login: login_view,
        bot_tab,
        web_holder,
        user_label,
        latest_tokens: RefCell::new(None),
        web_tab: RefCell::new(None),
        in_main: Cell::new(false),
        sessions_loaded: Cell::new(false),
    });

    {
        let weak = Rc::downgrade(&ui);
        ui.login.connect_open_web(move || {
            if let Some(ui) = weak.upgrade() {
                ui.open_web_login();
            }
        });
    }
    {
        let weak = Rc::downgrade(&ui);
        ui.main_stack
            .connect_visible_child_name_notify(move |stack| {
                if stack.visible_child_name().as_deref() == Some("web") {
                    if let Some(ui) = weak.upgrade() {
                        ui.ensure_web_tab();
                    }
                }
            });
    }

    ui.gate_stack.set_visible_child_name("loading");
    window.present();

    {
        let ctx_poll = ctx.clone();
        let ui_poll = ui.clone();
        glib::timeout_add_local(Duration::from_millis(50), move || {
            poll(&ctx_poll, &ui_poll);
            glib::ControlFlow::Continue
        });
    }

    if let Some((username, password)) = ctx.dev_login.clone() {
        let auth = ctx.auth.clone();
        let ui_tx = ctx.ui_tx.clone();
        ctx.runtime.spawn(async move {
            let result = auth
                .login(&username, &password)
                .await
                .map_err(map_login_error);
            let _ = ui_tx.send(UiEvent::LoginDone(result)).await;
        });
    } else {
        let auth = ctx.auth.clone();
        let ui_tx = ctx.ui_tx.clone();
        ctx.runtime.spawn(async move {
            let user = auth.restore_session().await;
            let tokens = auth.current_tokens().await;
            let _ = ui_tx.send(UiEvent::RestoreDone { user, tokens }).await;
        });
    }
}

fn poll(ctx: &Arc<AppContext>, ui: &Rc<UiRefs>) {
    let mut messages_dirty = false;
    while let Ok(event) = ctx.store_rx.try_recv() {
        match event {
            StoreEvent::Sessions => ui.bot_tab.reload_sessions(),
            StoreEvent::Messages => messages_dirty = true,
            StoreEvent::Approvals => ui.bot_tab.handle_approvals(),
            StoreEvent::Questions => ui.bot_tab.handle_questions(),
            StoreEvent::StreamStarted
            | StoreEvent::StreamFinished
            | StoreEvent::Error(_) => {}
        }
    }
    if messages_dirty {
        ui.bot_tab.reload_messages();
    }

    while let Ok(event) = ctx.ui_rx.try_recv() {
        match event {
            UiEvent::RestoreDone { user, tokens } => {
                if let Some(tokens) = tokens {
                    ui.latest_tokens.replace(Some(tokens));
                }
                if let Some(user) = user {
                    ui.set_user(Some(&user));
                    ui.show_main();
                    ui.ensure_sessions_loaded();
                    ui.apply_web_tokens_if_any();
                } else {
                    ui.show_login(None);
                }
            }
            UiEvent::LoginDone(result) => match result {
                Ok(user) => {
                    ui.login.set_busy(false);
                    ui.login.set_error(None);
                    ui.login.clear_inputs();
                    ui.set_user(Some(&user));
                    ui.show_main();
                    ui.ensure_sessions_loaded();
                    ui.apply_web_tokens_if_any();
                }
                Err(message) => {
                    ui.login.set_busy(false);
                    if ui.in_main.get() {
                        ui.login.set_error(Some(&message));
                    } else {
                        ui.show_login(Some(&message));
                    }
                }
            },
            UiEvent::TokensChanged(tokens) => {
                let signed_in = tokens
                    .as_ref()
                    .map(|pair| !pair.access.is_empty() || !pair.refresh.is_empty())
                    .unwrap_or(false);
                ui.latest_tokens.replace(tokens);
                if signed_in {
                    ui.login.set_busy(false);
                    ui.login.set_error(None);
                    ui.show_main();
                    ui.ensure_sessions_loaded();
                } else {
                    ui.on_logged_out();
                }
                ui.apply_web_tokens_if_any();
            }
        }
    }

    if let Some(web_tab) = ui.web_tab.borrow().as_ref() {
        web_tab.pump();
    }
    ui.bot_tab.update_state();
}

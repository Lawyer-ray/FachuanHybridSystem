//! Main window: header bar, Bot/Web stack, login gate, banners, shortcuts,
//! task-completion notifications and the UI polling loop.

use std::cell::{Cell, RefCell};
use std::collections::HashMap;
use std::rc::Rc;
use std::sync::Arc;
use std::time::Duration;

use async_channel::{Receiver, Sender};
use fachuan_core::{
    APIClient, AuthManager, CopilotStore, FachuanError, LawyerUser, LiveCopilotAPI, ScopeOption,
    StoreEvent, TokenPair,
};
use gtk4::prelude::*;
use gtk4::{glib, Align, Orientation};
use libadwaita::prelude::*;

use crate::bot_tab::BotTab;
use crate::dialogs;
use crate::login_view::LoginView;
use crate::settings::Settings;
use crate::web_tab::WebTab;

pub enum UiEvent {
    RestoreDone {
        user: Option<LawyerUser>,
        tokens: Option<TokenPair>,
    },
    LoginDone(Result<LawyerUser, String>),
    TokensChanged(Option<TokenPair>),
    ScopeOptions(Vec<ScopeOption>),
    BackendsLoaded,
    Notice(String),
}

pub struct AppContext {
    pub runtime: tokio::runtime::Runtime,
    pub auth: Arc<AuthManager>,
    pub store: Arc<CopilotStore>,
    /// Direct live API for endpoints the store does not expose yet
    /// (scope options, attachments, background).
    pub api: LiveCopilotAPI,
    /// Generic JSON client for endpoints the store does not wrap yet
    /// (folder entries, skills, usage, steer/follow-up, task cancel, global search).
    pub client: APIClient,
    pub store_rx: Receiver<StoreEvent>,
    pub ui_tx: Sender<UiEvent>,
    pub ui_rx: Receiver<UiEvent>,
    pub api_base: String,
    pub web_url: String,
    pub dev_login: Option<(String, String)>,
    pub settings: RefCell<Settings>,
}

impl AppContext {
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        runtime: tokio::runtime::Runtime,
        auth: Arc<AuthManager>,
        store: Arc<CopilotStore>,
        api: LiveCopilotAPI,
        store_rx: Receiver<StoreEvent>,
        api_base: String,
        web_url: String,
        dev_login: Option<(String, String)>,
        settings: Settings,
    ) -> Self {
        let (ui_tx, ui_rx) = async_channel::unbounded::<UiEvent>();
        let handler_tx = ui_tx.clone();
        auth.set_token_change_handler(move |tokens| {
            let _ = handler_tx.try_send(UiEvent::TokensChanged(tokens));
        });
        let client = APIClient::new(&api_base, auth.clone());
        Self {
            runtime,
            auth,
            store,
            api,
            client,
            store_rx,
            ui_tx,
            ui_rx,
            api_base,
            web_url,
            dev_login,
            settings: RefCell::new(settings),
        }
    }

    /// Fire-and-forget UI notice (shown in the action banner).
    #[allow(dead_code)]
    pub fn notify(&self, text: impl Into<String>) {
        let _ = self.ui_tx.try_send(UiEvent::Notice(text.into()));
    }

    /// Refresh contract/case scope options in the background.
    pub fn refresh_scope_options(&self) {
        let api = self.api.clone();
        let ui_tx = self.ui_tx.clone();
        self.runtime.spawn(async move {
            if let Ok(options) = api.fetch_scope_options().await {
                let _ = ui_tx.send(UiEvent::ScopeOptions(options)).await;
            }
        });
    }

    /// Refresh backend options in the background.
    pub fn refresh_backends(&self) {
        let store = self.store.clone();
        let ui_tx = self.ui_tx.clone();
        self.runtime.spawn(async move {
            store.load_backends().await;
            let _ = ui_tx.send(UiEvent::BackendsLoaded).await;
        });
    }
}

pub fn build_application(ctx: Arc<AppContext>) -> libadwaita::Application {
    let app = libadwaita::Application::builder()
        .application_id("top.xlaw.fachuan.linux")
        .build();
    app.connect_activate(move |app| {
        // A second launch activates the running instance over D-Bus; do not build
        // a second window (two pollers would compete for the same store channel).
        if let Some(window) = app.active_window() {
            window.present();
            return;
        }
        crate::theme::install();
        let appearance = ctx.settings.borrow().appearance;
        appearance.apply();
        build_window(app, ctx.clone());
    });
    app
}

/// Display name for a signed-in user (real name, else username, else 已登录).
pub fn user_display(user: &LawyerUser) -> String {
    let name = user
        .real_name
        .as_deref()
        .filter(|value| !value.is_empty())
        .unwrap_or(user.username.as_str());
    if name.is_empty() {
        "已登录".to_string()
    } else {
        name.to_string()
    }
}

pub fn map_login_error(error: FachuanError) -> String {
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
    app: libadwaita::Application,
    window: libadwaita::ApplicationWindow,
    header: libadwaita::HeaderBar,
    gate_stack: gtk4::Stack,
    main_stack: gtk4::Stack,
    switcher: gtk4::StackSwitcher,
    login: LoginView,
    bot_tab: BotTab,
    web_holder: gtk4::Box,
    user_label: gtk4::Label,
    error_banner: libadwaita::Banner,
    action_banner: libadwaita::Banner,
    dismissed_error: RefCell<Option<String>>,
    action_message: RefCell<Option<String>>,
    latest_tokens: RefCell<Option<TokenPair>>,
    web_tab: RefCell<Option<WebTab>>,
    in_main: Cell<bool>,
    sessions_loaded: Cell<bool>,
    current_user: RefCell<Option<LawyerUser>>,
    task_states: RefCell<HashMap<String, String>>,
}

impl UiRefs {
    fn show_main(&self) {
        self.in_main.set(true);
        self.gate_stack.set_visible_child_name("main");
        self.switcher.set_visible(true);
        self.header.set_title_widget(Some(&self.switcher));
    }

    fn show_login(&self, error: Option<&str>) {
        self.in_main.set(false);
        self.gate_stack.set_visible_child_name("login");
        self.switcher.set_visible(false);
        self.header.set_title_widget(None::<&gtk4::Widget>);
        self.user_label.set_visible(false);
        self.user_label.set_text("");
        self.error_banner.set_revealed(false);
        self.action_banner.set_revealed(false);
        self.login.set_busy(false);
        self.login.set_error(error);
    }

    fn on_logged_out(&self) {
        self.sessions_loaded.set(false);
        self.current_user.replace(None);
        self.task_states.borrow_mut().clear();
        self.withdraw_notifications();
        self.show_login(None);
        self.login.clear_inputs();
        self.bot_tab.reset_on_logout();
        if let Some(web_tab) = self.web_tab.borrow().as_ref() {
            web_tab.clear_browser_state();
        }
        let store = self.ctx.store.clone();
        self.ctx.runtime.spawn(async move {
            store.stop().await;
        });
    }

    fn withdraw_notifications(&self) {
        gtk4::gio::prelude::ApplicationExt::withdraw_notification(&self.app, "fachuan-task");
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
            self.ctx.clone(),
            tokens,
            self.window.clone().upcast::<gtk4::Window>(),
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

    fn on_authenticated(&self, user: &LawyerUser) {
        self.current_user.replace(Some(user.clone()));
        self.set_user(Some(user));
        self.show_main();
        self.ensure_sessions_loaded();
        self.apply_web_tokens_if_any();
        self.bot_tab.set_account(&user.username, &user_display(user));
        self.ctx.refresh_scope_options();
        self.ctx.refresh_backends();
        let store = self.ctx.store.clone();
        self.ctx.runtime.spawn(async move {
            store.load_pending().await;
        });
    }

    fn show_action_banner(&self, text: Option<String>) {
        let changed = *self.action_message.borrow() != text;
        if !changed {
            return;
        }
        match text {
            Some(message) if !message.trim().is_empty() => {
                self.action_banner.set_title(message.trim());
                self.action_banner.set_revealed(true);
                self.action_message.replace(Some(message));
            }
            _ => {
                self.action_banner.set_revealed(false);
                self.action_message.replace(None);
            }
        }
    }

    fn refresh_error_banner(&self) {
        let error = self.ctx.store.last_error().filter(|value| !value.is_empty());
        let dismissed = self.dismissed_error.borrow().clone();
        match error {
            Some(message) if Some(&message) != dismissed.as_ref() => {
                self.error_banner.set_title(&message);
                self.error_banner.set_revealed(true);
            }
            _ => {
                if error.is_none() {
                    self.dismissed_error.replace(None);
                }
                self.error_banner.set_revealed(false);
            }
        }
    }

    fn dismiss_error(&self) {
        let current = self.ctx.store.last_error();
        if current.is_some() {
            self.dismissed_error.replace(current);
        }
        self.error_banner.set_revealed(false);
        self.bot_tab.clear_action_message();
    }

    /// Notify when a background task reaches a terminal state. Notifications use
    /// generic text only, never a case name.
    fn observe_task_states(&self) {
        if !self.in_main.get() || !self.ctx.settings.borrow().notifications_enabled {
            self.task_states.borrow_mut().clear();
            return;
        }
        let sessions = self.ctx.store.sessions();
        let mut states = self.task_states.borrow_mut();
        let mut terminal: Option<&'static str> = None;
        for session in &sessions {
            let Some(new_state) = session
                .task_state
                .as_deref()
                .map(str::trim)
                .filter(|value| !value.is_empty())
            else {
                continue;
            };
            let normalized = new_state.to_lowercase();
            let previous = states.get(&session.session_id).cloned();
            let is_terminal = matches!(
                normalized.as_str(),
                "succeeded" | "success" | "completed" | "done" | "failed" | "error" | "cancelled" | "canceled"
            );
            if let Some(previous) = previous {
                let previous_terminal = matches!(
                    previous.as_str(),
                    "succeeded" | "success" | "completed" | "done" | "failed" | "error" | "cancelled" | "canceled"
                );
                if is_terminal && !previous_terminal {
                    terminal = Some(match normalized.as_str() {
                        "succeeded" | "success" | "completed" | "done" => "后台任务已完成",
                        "failed" | "error" => "后台任务失败",
                        _ => "后台任务已取消",
                    });
                }
            }
            states.insert(session.session_id.clone(), normalized);
        }
        drop(states);
        if let Some(title) = terminal {
            self.send_task_notification(title);
        }
    }

    fn send_task_notification(&self, title: &str) {
        let notification = gtk4::gio::Notification::new(title);
        notification.set_body(Some("打开法穿SI Copilot 查看结果"));
        gtk4::gio::prelude::ApplicationExt::send_notification(
            &self.app,
            Some("fachuan-task"),
            &notification,
        );
    }
}

fn open_settings_for_ui(ui: &Rc<UiRefs>) {
    let window = ui.window.clone();
    let ctx = ui.ctx.clone();
    let weak = Rc::downgrade(ui);
    dialogs::open_settings_dialog(&window, &ctx, move || {
        if let Some(ui) = weak.upgrade() {
            ui.bot_tab.refresh_backends();
        }
    });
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

    let error_banner = libadwaita::Banner::new("");
    error_banner.set_button_label(Some("关闭"));
    error_banner.set_revealed(false);

    let action_banner = libadwaita::Banner::new("");
    action_banner.set_button_label(Some("知道了"));
    action_banner.set_revealed(false);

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

    let error_banner_for_ui = error_banner.clone();
    let action_banner_for_ui = action_banner.clone();
    let ui = Rc::new(UiRefs {
        ctx: ctx.clone(),
        app: app.clone(),
        window: window.clone(),
        header: header.clone(),
        gate_stack,
        main_stack,
        switcher,
        login: login_view,
        bot_tab,
        web_holder,
        user_label,
        error_banner: error_banner_for_ui,
        action_banner: action_banner_for_ui,
        dismissed_error: RefCell::new(None),
        action_message: RefCell::new(None),
        latest_tokens: RefCell::new(None),
        web_tab: RefCell::new(None),
        in_main: Cell::new(false),
        sessions_loaded: Cell::new(false),
        current_user: RefCell::new(None),
        task_states: RefCell::new(HashMap::new()),
    });

    // Header buttons: menu (settings / task center / skills / usage) and banners.
    {
        let weak = Rc::downgrade(&ui);
        dialogs::install_header_menu(&header, move |action| {
            let Some(ui) = weak.upgrade() else {
                return;
            };
            match action {
                dialogs::HeaderMenuAction::OpenSettings => {
                    open_settings_for_ui(&ui);
                }
                dialogs::HeaderMenuAction::OpenTaskCenter => {
                    ui.bot_tab.open_task_center();
                }
                dialogs::HeaderMenuAction::OpenSkills => {
                    ui.bot_tab.open_skill_drawer();
                }
                dialogs::HeaderMenuAction::OpenUsage => {
                    ui.bot_tab.open_usage();
                }
            }
        });
    }
    {
        let weak = Rc::downgrade(&ui);
        error_banner.connect_button_clicked(move |_| {
            if let Some(ui) = weak.upgrade() {
                ui.dismiss_error();
            }
        });
    }
    {
        let weak = Rc::downgrade(&ui);
        action_banner.connect_button_clicked(move |_| {
            if let Some(ui) = weak.upgrade() {
                ui.show_action_banner(None);
            }
        });
    }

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

    // Keyboard shortcuts: Ctrl+N new draft, Ctrl+K search, Ctrl+, settings, Ctrl+Q quit.
    {
        let weak = Rc::downgrade(&ui);
        let key_controller = gtk4::EventControllerKey::new();
        key_controller.set_propagation_phase(gtk4::PropagationPhase::Capture);
        key_controller.connect_key_pressed(move |_, key, _, state| {
            let Some(ui) = weak.upgrade() else {
                return glib::Propagation::Proceed;
            };
            if !state.contains(gtk4::gdk::ModifierType::CONTROL_MASK) {
                return glib::Propagation::Proceed;
            }
            if state.contains(gtk4::gdk::ModifierType::ALT_MASK) {
                return glib::Propagation::Proceed;
            }
            match key {
                gtk4::gdk::Key::n | gtk4::gdk::Key::N if ui.in_main.get() => {
                    ui.main_stack.set_visible_child_name("bot");
                    ui.bot_tab.new_draft_in_current_scope();
                    glib::Propagation::Stop
                }
                gtk4::gdk::Key::k | gtk4::gdk::Key::K if ui.in_main.get() => {
                    ui.main_stack.set_visible_child_name("bot");
                    ui.bot_tab.focus_search();
                    glib::Propagation::Stop
                }
                gtk4::gdk::Key::comma => {
                    open_settings_for_ui(&ui);
                    glib::Propagation::Stop
                }
                gtk4::gdk::Key::q | gtk4::gdk::Key::Q => {
                    ui.window.close();
                    glib::Propagation::Stop
                }
                _ => glib::Propagation::Proceed,
            }
        });
        window.add_controller(key_controller);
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
            StoreEvent::StreamStarted | StoreEvent::StreamFinished | StoreEvent::Error(_) => {}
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
                    ui.on_authenticated(&user);
                } else {
                    ui.show_login(None);
                }
            }
            UiEvent::LoginDone(result) => match result {
                Ok(user) => {
                    ui.login.set_busy(false);
                    ui.login.set_error(None);
                    ui.login.clear_inputs();
                    ui.on_authenticated(&user);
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
                    if !ui.in_main.get() {
                        // Tokens just landed (native login in flight or Web login);
                        // the user profile follows via LoginDone / RestoreDone.
                        ui.show_main();
                        ui.ensure_sessions_loaded();
                    }
                } else {
                    ui.on_logged_out();
                }
                ui.apply_web_tokens_if_any();
            }
            UiEvent::ScopeOptions(options) => {
                ui.bot_tab.apply_scope_options(options);
            }
            UiEvent::BackendsLoaded => {
                ui.bot_tab.refresh_backends();
            }
            UiEvent::Notice(message) => {
                ui.show_action_banner(Some(message));
            }
        }
    }

    ui.observe_task_states();
    ui.refresh_error_banner();

    if let Some(web_tab) = ui.web_tab.borrow().as_ref() {
        web_tab.pump();
    }
    ui.bot_tab.update_state();
}

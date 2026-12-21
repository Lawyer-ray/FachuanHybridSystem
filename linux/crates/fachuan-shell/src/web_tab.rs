//! WebKitGTK 6.0 Web tab and the nativeAuth bridge.

use std::cell::{Cell, RefCell};
use std::collections::HashSet;
use std::rc::Rc;
use std::sync::Arc;

use async_channel::{Receiver, Sender};
use fachuan_core::{AuthManager, TokenPair};
use gtk4::prelude::*;
use url::Url;
use webkit6::glib;
use webkit6::prelude::*;
use webkit6::{
    NetworkSession, PolicyDecisionType, UserContentInjectedFrames, UserScript,
    UserScriptInjectionTime, WebView,
};

use crate::web_bridge;

struct RefreshResult {
    id: i64,
    tokens: Option<TokenPair>,
}

pub struct WebTab {
    pub root: gtk4::Box,
    webview: WebView,
    session: NetworkSession,
    web_url: Url,
    api_base: String,
    current_tokens: Rc<RefCell<Option<TokenPair>>>,
    did_reload_for_injected: Rc<Cell<bool>>,
    has_loaded: Rc<Cell<bool>>,
    refresh_rx: Receiver<RefreshResult>,
}

impl WebTab {
    pub fn new(
        web_url: Url,
        api_base: String,
        auth: Arc<AuthManager>,
        runtime: tokio::runtime::Handle,
        initial_tokens: Option<TokenPair>,
    ) -> Self {
        let session = NetworkSession::new_ephemeral();
        let user_content_manager = webkit6::UserContentManager::new();

        let current_tokens: Rc<RefCell<Option<TokenPair>>> =
            Rc::new(RefCell::new(initial_tokens.clone()));
        let did_reload_for_injected = Rc::new(Cell::new(false));
        let has_loaded = Rc::new(Cell::new(false));
        let allowed_origins: Rc<HashSet<String>> =
            Rc::new(web_bridge::allowed_origins(&web_url));

        let (refresh_tx, refresh_rx) = async_channel::unbounded::<RefreshResult>();
        let view_holder: Rc<RefCell<Option<glib::WeakRef<WebView>>>> =
            Rc::new(RefCell::new(None));

        // Message handler must be connected before registering the handler name.
        {
            let auth = auth.clone();
            let runtime = runtime.clone();
            let refresh_tx: Sender<RefreshResult> = refresh_tx.clone();
            let allowed_origins = allowed_origins.clone();
            let view_holder = view_holder.clone();
            user_content_manager.connect_script_message_received(
                Some(web_bridge::MESSAGE_HANDLER_NAME),
                move |_manager, value| {
                    let Some(json) = value.to_json(0) else {
                        return;
                    };
                    let Ok(body) = serde_json::from_str::<serde_json::Value>(json.as_str()) else {
                        return;
                    };
                    let origin_ok = view_holder
                        .borrow()
                        .as_ref()
                        .and_then(|weak| weak.upgrade())
                        .and_then(|view| view.uri())
                        .and_then(|uri| Url::parse(uri.as_str()).ok())
                        .map(|url| web_bridge::is_allowed(&url, &allowed_origins))
                        .unwrap_or(false);
                    if !origin_ok {
                        return;
                    }
                    let Some(kind) = body.get("type").and_then(|value| value.as_str()) else {
                        return;
                    };
                    match kind {
                        "tokenUpdate" => {
                            let access = body
                                .get("access")
                                .and_then(|value| value.as_str())
                                .unwrap_or("");
                            let refresh = body
                                .get("refresh")
                                .and_then(|value| value.as_str())
                                .unwrap_or("");
                            if access.is_empty() || refresh.is_empty() {
                                return;
                            }
                            let pair = TokenPair {
                                access: access.to_string(),
                                refresh: refresh.to_string(),
                            };
                            let auth = auth.clone();
                            runtime.spawn(async move {
                                auth.save_tokens(pair).await;
                            });
                        }
                        "logout" => {
                            let auth = auth.clone();
                            runtime.spawn(async move {
                                auth.logout().await;
                            });
                        }
                        "refresh" => {
                            let Some(id) = body.get("id").and_then(|value| value.as_i64()) else {
                                return;
                            };
                            let auth = auth.clone();
                            let refresh_tx = refresh_tx.clone();
                            runtime.spawn(async move {
                                let tokens = auth.refresh_tokens().await.ok();
                                let _ = refresh_tx.send(RefreshResult { id, tokens }).await;
                            });
                        }
                        _ => {}
                    }
                },
            );
        }
        let _ = user_content_manager
            .register_script_message_handler(web_bridge::MESSAGE_HANDLER_NAME, None);
        let script = UserScript::new(
            &web_bridge::bootstrap_script(&api_base),
            UserContentInjectedFrames::TopFrame,
            UserScriptInjectionTime::Start,
            &[],
            &[],
        );
        user_content_manager.add_script(&script);

        let webview = WebView::builder()
            .network_session(&session)
            .user_content_manager(&user_content_manager)
            .build();
        webview.set_hexpand(true);
        webview.set_vexpand(true);
        view_holder.replace(Some(webview.downgrade()));

        let root = gtk4::Box::new(gtk4::Orientation::Vertical, 0);
        root.set_hexpand(true);
        root.set_vexpand(true);
        root.append(&webview);

        // Policy whitelist: only the configured web origin (+ loopback aliases).
        {
            let allowed_origins = allowed_origins.clone();
            webview.connect_decide_policy(move |view, decision, kind| {
                match kind {
                    PolicyDecisionType::NavigationAction => {
                        let mut allow = false;
                        let mut external: Option<String> = None;
                        if let Some(nav) =
                            decision.downcast_ref::<webkit6::NavigationPolicyDecision>()
                        {
                            if let Some(uri) = nav
                                .navigation_action()
                                .and_then(|action| action.request())
                                .and_then(|request| request.uri())
                            {
                                let uri = uri.to_string();
                                if uri.starts_with("about:") || uri.starts_with("blob:") {
                                    allow = true;
                                } else if let Ok(url) = Url::parse(&uri) {
                                    if web_bridge::is_allowed(&url, &allowed_origins) {
                                        allow = true;
                                    } else if web_bridge::is_http_url(&url) {
                                        external = Some(uri);
                                    }
                                }
                            }
                        }
                        if allow {
                            decision.use_();
                        } else {
                            if let Some(uri) = external {
                                open_externally(&uri);
                            }
                            decision.ignore();
                        }
                        true
                    }
                    PolicyDecisionType::NewWindowAction => {
                        let mut load_in_view: Option<String> = None;
                        let mut external: Option<String> = None;
                        if let Some(nav) =
                            decision.downcast_ref::<webkit6::NavigationPolicyDecision>()
                        {
                            if let Some(uri) = nav
                                .navigation_action()
                                .and_then(|action| action.request())
                                .and_then(|request| request.uri())
                            {
                                let uri = uri.to_string();
                                if let Ok(url) = Url::parse(&uri) {
                                    if web_bridge::is_allowed(&url, &allowed_origins) {
                                        load_in_view = Some(uri);
                                    } else if web_bridge::is_http_url(&url) {
                                        external = Some(uri);
                                    }
                                }
                            }
                        }
                        if let Some(uri) = load_in_view {
                            view.load_uri(&uri);
                        }
                        if let Some(uri) = external {
                            open_externally(&uri);
                        }
                        decision.ignore();
                        true
                    }
                    PolicyDecisionType::Response => {
                        decision.use_();
                        true
                    }
                    _ => {
                        decision.use_();
                        true
                    }
                }
            });
        }

        // Re-apply tokens after each page load; reload once if the SPA booted on /login.
        {
            let tokens = current_tokens.clone();
            let did_reload = did_reload_for_injected.clone();
            let loaded = has_loaded.clone();
            let session = session.clone();
            let web_url = web_url.clone();
            let api_base = api_base.clone();
            webview.connect_load_changed(move |view, event| {
                if event == webkit6::LoadEvent::Finished {
                    loaded.set(true);
                    let current = tokens.borrow().clone();
                    apply_tokens_to_view(view, &session, &web_url, &api_base, current.clone());
                    if let Some(pair) = current.as_ref() {
                        if !pair.access.is_empty() && !did_reload.get() {
                            if let Some(uri) = view.uri() {
                                if let Ok(url) = Url::parse(uri.as_str()) {
                                    if url.path().starts_with("/login") {
                                        did_reload.set(true);
                                        view.reload();
                                    }
                                }
                            }
                        }
                    }
                }
            });
        }

        let tab = Self {
            root,
            webview,
            session,
            web_url,
            api_base,
            current_tokens,
            did_reload_for_injected,
            has_loaded,
            refresh_rx,
        };
        tab.start_load(initial_tokens);
        tab
    }

    fn start_load(&self, tokens: Option<TokenPair>) {
        let Some(host) = self.web_url.host_str().map(|value| value.to_string()) else {
            self.webview.load_uri(self.web_url.as_str());
            return;
        };
        let valid_tokens = tokens
            .as_ref()
            .filter(|pair| !pair.access.is_empty() && !pair.refresh.is_empty());
        if let (Some(manager), Some(pair)) = (self.session.cookie_manager(), valid_tokens) {
            let counter = Rc::new(Cell::new(2usize));
            let secure = self.web_url.scheme() == "https";
            let cookies = [
                (web_bridge::ACCESS_COOKIE_NAME, pair.access.as_str()),
                (web_bridge::REFRESH_COOKIE_NAME, pair.refresh.as_str()),
            ];
            for (name, value) in cookies {
                let mut cookie = webkit6::soup::Cookie::new(name, value, &host, "/", 30 * 24 * 3600);
                if secure {
                    cookie.set_secure(true);
                }
                let counter = counter.clone();
                let view = self.webview.clone();
                let url = self.web_url.to_string();
                manager.add_cookie(
                    &cookie,
                    None::<&webkit6::gio::Cancellable>,
                    move |_| {
                        let left = counter.get().saturating_sub(1);
                        counter.set(left);
                        if left == 0 {
                            view.load_uri(&url);
                        }
                    },
                );
            }
            return;
        }
        self.webview.load_uri(self.web_url.as_str());
    }

    pub fn apply_tokens(&self, tokens: Option<TokenPair>) {
        let was_signed_in = self
            .current_tokens
            .borrow()
            .as_ref()
            .map(|pair| !pair.access.is_empty())
            .unwrap_or(false);
        let now_signed_in = tokens
            .as_ref()
            .map(|pair| !pair.access.is_empty())
            .unwrap_or(false);
        let signed_in_transition = !was_signed_in && now_signed_in;

        self.current_tokens.replace(tokens.clone());
        if !now_signed_in {
            self.did_reload_for_injected.set(false);
        }

        write_cookies(&self.session, &self.web_url, tokens.as_ref());
        let script = build_localstorage_script(tokens.as_ref(), &self.api_base);
        self.webview.evaluate_javascript(
            &script,
            None,
            None,
            None::<&webkit6::gio::Cancellable>,
            |_| {},
        );

        if signed_in_transition
            && self.has_loaded.get()
            && !self.did_reload_for_injected.get()
        {
            let on_login = self
                .webview
                .uri()
                .and_then(|uri| Url::parse(uri.as_str()).ok())
                .map(|url| url.path().starts_with("/login"))
                .unwrap_or(false);
            if on_login {
                self.did_reload_for_injected.set(true);
                self.webview.reload();
            }
        }
    }

    pub fn pump(&self) {
        while let Ok(result) = self.refresh_rx.try_recv() {
            let payload = match result.tokens.as_ref() {
                Some(pair) => serde_json::json!({
                    "access": pair.access,
                    "refresh": pair.refresh,
                })
                .to_string(),
                None => "null".to_string(),
            };
            let script = format!(
                "window.__fachuanResolveRefresh({}, {});",
                result.id, payload
            );
            self.webview.evaluate_javascript(
                &script,
                None,
                None,
                None::<&webkit6::gio::Cancellable>,
                |_| {},
            );
            if let Some(pair) = result.tokens {
                self.apply_tokens(Some(pair));
            }
        }
    }
}

fn build_localstorage_script(tokens: Option<&TokenPair>, api_base: &str) -> String {
    let mut parts = vec![format!(
        "try {{ localStorage.setItem('{}', {}); }} catch (e) {{}}",
        web_bridge::API_BASE_URL_KEY,
        web_bridge::js_string_literal(api_base)
    )];
    match tokens.filter(|pair| !pair.access.is_empty() || !pair.refresh.is_empty()) {
        Some(pair) => {
            parts.push(format!(
                "try {{ localStorage.setItem('{}', {}); localStorage.setItem('{}', {}); }} catch (e) {{}}",
                web_bridge::ACCESS_TOKEN_KEY,
                web_bridge::js_string_literal(&pair.access),
                web_bridge::REFRESH_TOKEN_KEY,
                web_bridge::js_string_literal(&pair.refresh),
            ));
        }
        None => {
            parts.push(
                "try { localStorage.removeItem('access_token'); localStorage.removeItem('refresh_token'); } catch (e) {}"
                    .to_string(),
            );
        }
    }
    parts.join("\n")
}

fn write_cookies(session: &NetworkSession, web_url: &Url, tokens: Option<&TokenPair>) {
    let Some(manager) = session.cookie_manager() else {
        return;
    };
    let Some(host) = web_url.host_str().map(|value| value.to_string()) else {
        return;
    };
    let secure = web_url.scheme() == "https";
    let entries = [
        (
            web_bridge::ACCESS_COOKIE_NAME,
            tokens
                .map(|pair| pair.access.as_str())
                .filter(|value| !value.is_empty()),
        ),
        (
            web_bridge::REFRESH_COOKIE_NAME,
            tokens
                .map(|pair| pair.refresh.as_str())
                .filter(|value| !value.is_empty()),
        ),
    ];
    for (name, value) in entries {
        match value {
            Some(value) => {
                let mut cookie =
                    webkit6::soup::Cookie::new(name, value, &host, "/", 30 * 24 * 3600);
                if secure {
                    cookie.set_secure(true);
                }
                manager.add_cookie(
                    &cookie,
                    None::<&webkit6::gio::Cancellable>,
                    |_| {},
                );
            }
            None => {
                let cookie = webkit6::soup::Cookie::new(name, "", &host, "/", 0);
                manager.delete_cookie(
                    &cookie,
                    None::<&webkit6::gio::Cancellable>,
                    |_| {},
                );
            }
        }
    }
}

fn apply_tokens_to_view(
    view: &WebView,
    session: &NetworkSession,
    web_url: &Url,
    api_base: &str,
    tokens: Option<TokenPair>,
) {
    write_cookies(session, web_url, tokens.as_ref());
    let script = build_localstorage_script(tokens.as_ref(), api_base);
    view.evaluate_javascript(
        &script,
        None,
        None,
        None::<&webkit6::gio::Cancellable>,
        |_| {},
    );
}

fn open_externally(uri: &str) {
    let Ok(url) = Url::parse(uri) else {
        return;
    };
    if !web_bridge::is_http_url(&url) {
        return;
    }
    let launcher = gtk4::UriLauncher::new(uri);
    launcher.launch(
        None::<&gtk4::Window>,
        None::<&gtk4::gio::Cancellable>,
        |_| {},
    );
}

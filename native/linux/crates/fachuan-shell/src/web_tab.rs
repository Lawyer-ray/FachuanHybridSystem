//! WebKitGTK 6.0 Web tab: ephemeral session, `nativeAuth` bridge, origin
//! whitelist, file upload/download, permission denial, crash reload and the
//! Cloudflare Access verification fallback view.

use std::cell::{Cell, RefCell};
use std::collections::HashSet;
use std::rc::Rc;
use std::sync::Arc;

use async_channel::Sender;
use fachuan_core::TokenPair;
use gtk4::prelude::*;
use url::Url;
use webkit6::glib;
use webkit6::prelude::*;
use webkit6::{
    NetworkSession, PolicyDecisionType, UserContentInjectedFrames, UserScript,
    UserScriptInjectionTime, WebProcessTerminationReason, WebView, WebsiteDataTypes,
};

use crate::app::{AppContext, RestoreOrigin, UiEvent};
use crate::web_bridge;

struct RefreshResult {
    id: i64,
    tokens: Option<TokenPair>,
}

pub struct WebTab {
    pub root: gtk4::Box,
    webview: WebView,
    verify_box: gtk4::Box,
    verify_view: WebView,
    session: NetworkSession,
    web_url: Url,
    api_base: String,
    current_tokens: Rc<RefCell<Option<TokenPair>>>,
    did_reload_for_injected: Rc<Cell<bool>>,
    has_loaded: Rc<Cell<bool>>,
    /// 崩溃后是否已自动重载过一次（`LoadEvent::Finished` 时清零）：
    /// 第一次崩溃 reload，第二次才出本地错误页，避免无限重载（UX-209）。
    reloaded_after_crash: Rc<Cell<bool>>,
    /// 桥 nonce 状态：`(当前文档 nonce, 上一枚 nonce)`；`Finished` 时清掉上一枚（UX-208c）。
    bridge_nonce: Rc<RefCell<(String, Option<String>)>>,
    /// FachuanBridge v2 内存状态（MAC-06）：上行 `contextSync` / `onlyOfficeDirty` /
    /// `uiActionAck` / `uiSnapshotReply` 在这里更新，供原生侧读取当前网页上下文。
    bridge_state: Rc<RefCell<web_bridge::WebBridgeState>>,
    /// 独立验证页首次由严格 Access 登录 URL 发现的那一个网关 origin（C-14）。
    verify_gateway: Rc<RefCell<Option<String>>>,
}

impl WebTab {
    pub fn new(
        web_url: Url,
        ctx: Arc<AppContext>,
        initial_tokens: Option<TokenPair>,
        parent: gtk4::Window,
    ) -> Self {
        let session = NetworkSession::new_ephemeral();
        let user_content_manager = webkit6::UserContentManager::new();
        let api_base = ctx.api_base.clone();
        let auth = ctx.auth.clone();
        let runtime = ctx.runtime.handle().clone();
        let ui_tx = ctx.ui_tx.clone();

        let current_tokens: Rc<RefCell<Option<TokenPair>>> =
            Rc::new(RefCell::new(initial_tokens.clone()));
        let did_reload_for_injected = Rc::new(Cell::new(false));
        let has_loaded = Rc::new(Cell::new(false));
        let reloaded_after_crash = Rc::new(Cell::new(false));
        let allowed_origins: Rc<HashSet<String>> =
            Rc::new(web_bridge::allowed_origins(&web_url));
        // 桥消息的 per-document nonce：原生生成、每次主框架导航在 Started 时轮换，
        // 注入 document-start 主框架脚本闭包，消息校验不符即丢弃（UX-208）。
        // (当前文档 nonce, 上一枚 nonce)：`Started` 在新导航起点就触发，此时旧文档的 JS 仍在跑，
        // 其消息带上一枚 nonce；保留上一枚避免导航在途期间丢桥消息（UX-208b）。
        let bridge_nonce: Rc<RefCell<(String, Option<String>)>> =
            Rc::new(RefCell::new((glib::uuid_string_random().to_string(), None)));
        let bridge_state: Rc<RefCell<web_bridge::WebBridgeState>> =
            Rc::new(RefCell::new(web_bridge::WebBridgeState::default()));

        let (refresh_tx, refresh_rx) = async_channel::unbounded::<RefreshResult>();
        let view_holder: Rc<RefCell<Option<glib::WeakRef<WebView>>>> =
            Rc::new(RefCell::new(None));

        // Message handler must be connected before registering the handler name.
        {
            let refresh_tx: Sender<RefreshResult> = refresh_tx.clone();
            let allowed_origins = allowed_origins.clone();
            let view_holder = view_holder.clone();
            let bridge_nonce = bridge_nonce.clone();
            let bridge_state = bridge_state.clone();
            let auth = auth.clone();
            let runtime = runtime.clone();
            let ui_tx = ui_tx.clone();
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
                    // 桥消息必须带当前或上一枚主文档的 nonce（子帧的独立包装对象带不上）（UX-208）。
                    let nonce_ok = {
                        let state = bridge_nonce.borrow();
                        bridge_nonce_accepted(&state.0, state.1.as_deref(), &body)
                    };
                    // 准入门槛（UX-208 + MAC-06）：主框架 + 同源白名单 + per-document nonce
                    // 三项全过才放行，v1 与 v2 一视同仁。WebKitGTK 的脚本消息不暴露帧信息，
                    // 而 `nativeAuth` 脚本只注入主框架（`UserContentInjectedFrames::TopFrame`）、
                    // 子帧的独立包装对象带不上 nonce，故主框架判定由注入范围 + nonce 共同保证。
                    let Some(admission) =
                        web_bridge::admit_bridge_message(&body, true, origin_ok, nonce_ok)
                    else {
                        if !origin_ok {
                            // 非白名单来源：静默丢弃（与既有 v1 行为一致）。
                            return;
                        }
                        warn_rejected_bridge_message_once();
                        return;
                    };
                    // MAC-06：`v: 2` 信封走 FachuanBridge v2 业务分发；非 v2 消息继续走下方
                    // 既有的旧 `nativeAuth` v1 分支（tokenUpdate / logout / refresh）。
                    if let web_bridge::BridgeAdmission::Envelope(envelope) = admission {
                        let message = web_bridge::NativeBridgeMessage::parse(&envelope);
                        if !bridge_state.borrow_mut().apply(message) {
                            tracing::debug!(
                                kind = %envelope.message_type,
                                "nativeAuth bridge v2 message ignored"
                            );
                        }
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
                            let ui_tx = ui_tx.clone();
                            runtime.spawn(async move {
                                auth.save_tokens(pair).await;
                                // Re-confirm identity with /organization/me and let the app
                                // reload sessions/scopes/backends with the shared tokens.
                                let user = auth.restore_session().await;
                                let tokens = auth.current_tokens().await;
                                // 这里的恢复是显式 Web 登录的延续，标记来源为 WebBridge，
                                // 不会被「取消恢复」标志吞掉（UX-216c）。
                                let _ = ui_tx
                                    .send(UiEvent::RestoreDone {
                                        user,
                                        tokens,
                                        origin: RestoreOrigin::WebBridge,
                                    })
                                    .await;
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
        // 初始脚本只在「首次 Started 之前」兜底；每次 Started 会轮换 nonce 并替换为同一模板的新脚本。
        let script = UserScript::new(
            &web_bridge::bootstrap_script(&api_base, &bridge_nonce.borrow().0),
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
        configure_webkit_settings(&webview);
        view_holder.replace(Some(webview.downgrade()));

        // 每次主框架开始新加载：轮换 nonce 并替换 UserScript（探针验证 Started 时替换对新文档生效，UX-208）。
        {
            let manager = user_content_manager.clone();
            let api_base = api_base.clone();
            let bridge_nonce = bridge_nonce.clone();
            webview.connect_load_changed(move |_view, event| {
                if event != webkit6::LoadEvent::Started {
                    return;
                }
                let next = glib::uuid_string_random().to_string();
                let previous = bridge_nonce.borrow().0.clone();
                bridge_nonce.replace((next.clone(), Some(previous)));
                // 目前 UCM 上只有 bootstrap 这一个脚本，全清是 safe 的；将来新增脚本需改为按引用管理。
                manager.remove_all_scripts();
                let script = UserScript::new(
                    &web_bridge::bootstrap_script(&api_base, &next),
                    UserContentInjectedFrames::TopFrame,
                    UserScriptInjectionTime::Start,
                    &[],
                    &[],
                );
                manager.add_script(&script);
            });
        }

        // Access verification view: same cookie session, no nativeAuth bridge.
        let verify_view = WebView::builder().network_session(&session).build();
        verify_view.set_hexpand(true);
        verify_view.set_vexpand(true);
        configure_webkit_settings(&verify_view);
        let verify_box = gtk4::Box::new(gtk4::Orientation::Vertical, 8);
        verify_box.set_visible(false);
        let verify_header = gtk4::Box::new(gtk4::Orientation::Horizontal, 8);
        verify_header.set_margin_top(8);
        verify_header.set_margin_start(12);
        verify_header.set_margin_end(12);
        let verify_label = gtk4::Label::new(Some("需要完成访问验证（Cloudflare Access）"));
        verify_label.add_css_class("heading");
        verify_label.set_xalign(0.0);
        verify_label.set_hexpand(true);
        let verify_done = gtk4::Button::with_label("完成，返回登录");
        verify_done.add_css_class("suggested-action");
        verify_header.append(&verify_label);
        verify_header.append(&verify_done);
        verify_box.append(&verify_header);
        verify_box.append(&verify_view);

        let root = gtk4::Box::new(gtk4::Orientation::Vertical, 0);
        root.set_hexpand(true);
        root.set_vexpand(true);
        root.append(&webview);
        root.append(&verify_box);

        let verify_gateway: Rc<RefCell<Option<String>>> = Rc::new(RefCell::new(None));
        let tab = Self {
            root,
            webview: webview.clone(),
            verify_box,
            verify_view,
            session: session.clone(),
            web_url: web_url.clone(),
            api_base: api_base.clone(),
            current_tokens: current_tokens.clone(),
            did_reload_for_injected: did_reload_for_injected.clone(),
            has_loaded: has_loaded.clone(),
            reloaded_after_crash: reloaded_after_crash.clone(),
            bridge_nonce: bridge_nonce.clone(),
            bridge_state: bridge_state.clone(),
            verify_gateway,
        };
        tab.wire_access_verification(&verify_done);
        tab.wire_policy();
        tab.wire_load_events();
        tab.wire_file_chooser(parent.clone());
        tab.wire_downloads(parent, ui_tx);
        tab.wire_permissions_and_crash();
        tab.start_load(initial_tokens);

        // Event-driven refresh resolution (zero polling).
        let weak_view = webview.downgrade();
        let session_for_refresh = session.clone();
        let web_url_for_refresh = web_url;
        let api_base_for_refresh = api_base;
        let current_tokens_for_refresh = current_tokens;
        glib::spawn_future_local(async move {
            while let Ok(result) = refresh_rx.recv().await {
                let Some(view) = weak_view.upgrade() else {
                    break;
                };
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
                view.evaluate_javascript(
                    &script,
                    None,
                    None,
                    None::<&webkit6::gio::Cancellable>,
                    |_| {},
                );
                if let Some(pair) = result.tokens {
                    current_tokens_for_refresh.replace(Some(pair.clone()));
                    apply_tokens_to_view(
                        &view,
                        &session_for_refresh,
                        &web_url_for_refresh,
                        &api_base_for_refresh,
                        Some(pair),
                    );
                }
            }
        });

        tab
    }

    // MARK: - Wiring

    fn wire_access_verification(&self, verify_done: &gtk4::Button) {
        let webview = self.webview.clone();
        let verify_box = self.verify_box.clone();
        let verify_gateway = self.verify_gateway.clone();
        verify_done.connect_clicked(move |_| {
            // 本轮验证结束：下一轮验证重新按「首次严格登录 URL」发现网关（C-14）。
            verify_gateway.replace(None);
            verify_box.set_visible(false);
            webview.set_visible(true);
            webview.reload();
        });
    }

    fn wire_policy(&self) {
        let allowed_origins = Rc::new(web_bridge::allowed_origins(&self.web_url));
        let site_url = self.web_url.clone();
        let verify_gateway = self.verify_gateway.clone();
        let verify_box = self.verify_box.clone();
        let verify_view = self.verify_view.clone();
        let webview = self.webview.clone();
        webview.connect_decide_policy(move |view, decision, kind| {
            match kind {
                PolicyDecisionType::NavigationAction => {
                    let mut allow = false;
                    let mut external: Option<String> = None;
                    let mut access_login: Option<String> = None;
                    if let Some(nav) = decision.downcast_ref::<webkit6::NavigationPolicyDecision>() {
                        if let Some(action) = nav.navigation_action() {
                            if let Some(uri) = action.request().and_then(|request| request.uri()) {
                                let uri = uri.to_string();
                                if uri.starts_with("about:") || uri.starts_with("blob:") {
                                    allow = true;
                                } else if let Ok(url) = Url::parse(&uri) {
                                    // C-14：仅用户手势/重定向触发的严格 Access 登录 URL 才切验证页，
                                    // 子帧或脚本静默导航不得把同会话验证 WebView 顶出来。
                                    if web_bridge::should_trigger_access_verification(
                                        &url,
                                        &site_url,
                                        action.is_user_gesture(),
                                        action.is_redirect(),
                                    ) {
                                        access_login = Some(uri.clone());
                                    } else if web_bridge::is_allowed(&url, &allowed_origins) {
                                        allow = true;
                                    } else if web_bridge::is_http_url(&url) {
                                        external = Some(uri);
                                    }
                                }
                            }
                        }
                    }
                    if let Some(uri) = access_login {
                        if let Ok(url) = Url::parse(&uri) {
                            let (allowed, gateway) = web_bridge::decide_verification_navigation(
                                &url,
                                &site_url,
                                verify_gateway.borrow().as_deref(),
                            );
                            if allowed {
                                verify_gateway.replace(gateway);
                                verify_box.set_visible(true);
                                view.set_visible(false);
                                verify_view.load_uri(&uri);
                            }
                        }
                        decision.ignore();
                        return true;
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
                    if let Some(nav) = decision.downcast_ref::<webkit6::NavigationPolicyDecision>() {
                        if let Some(uri) = nav
                            .navigation_action()
                            .and_then(|action| action.request())
                            .and_then(|request| request.uri())
                        {
                            let uri = uri.to_string();
                            if uri.starts_with("about:") || uri.starts_with("blob:") {
                                load_in_view = Some(uri);
                            } else if let Ok(url) = Url::parse(&uri) {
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
                    if let Some(response_decision) =
                        decision.downcast_ref::<webkit6::ResponsePolicyDecision>()
                    {
                        let is_attachment = response_decision
                            .response()
                            .and_then(|response| response.http_headers())
                            .and_then(|headers| headers.one("Content-Disposition"))
                            .map(|value| value.to_ascii_lowercase().contains("attachment"))
                            .unwrap_or(false);
                        // Only download explicit attachments or MIME types WebKit
                        // cannot display inline, and only for the main frame's main
                        // resource. Do NOT force-download subframes (e.g. embedded
                        // OnlyOffice / PDF preview iframes).
                        if response_policy_should_download(
                            response_decision.is_main_frame_main_resource(),
                            response_decision.is_mime_type_supported(),
                            is_attachment,
                        ) {
                            decision.download();
                            return true;
                        }
                    }
                    decision.use_();
                    true
                }
                _ => {
                    decision.use_();
                    true
                }
            }
        });

        // C-14：验证页只允许配置站点 HTTPS origin 与首次严格登录 URL 发现的那一个网关 origin
        // （与 Android `CloudflareAccessPolicy.decideVerificationNavigation` 同口径）。
        let verify_site = self.web_url.clone();
        let verify_gateway_for_view = self.verify_gateway.clone();
        self.verify_view.connect_decide_policy(move |_view, decision, kind| {
            match kind {
                PolicyDecisionType::NavigationAction => {
                    let mut allow = false;
                    if let Some(nav) = decision.downcast_ref::<webkit6::NavigationPolicyDecision>() {
                        if let Some(uri) = nav
                            .navigation_action()
                            .and_then(|action| action.request())
                            .and_then(|request| request.uri())
                        {
                            let uri = uri.to_string();
                            if uri.starts_with("about:") {
                                allow = true;
                            } else if let Ok(url) = Url::parse(&uri) {
                                let current = verify_gateway_for_view.borrow();
                                let (decided, gateway) = web_bridge::decide_verification_navigation(
                                    &url,
                                    &verify_site,
                                    current.as_deref(),
                                );
                                let changed = gateway.as_deref() != current.as_deref();
                                drop(current);
                                if changed {
                                    verify_gateway_for_view.replace(gateway);
                                }
                                allow = decided;
                            }
                        }
                    }
                    if allow {
                        decision.use_();
                    } else {
                        decision.ignore();
                    }
                    true
                }
                PolicyDecisionType::NewWindowAction => {
                    decision.ignore();
                    true
                }
                _ => {
                    decision.use_();
                    true
                }
            }
        });
    }

    fn wire_load_events(&self) {
        let tokens = self.current_tokens.clone();
        let did_reload = self.did_reload_for_injected.clone();
        let loaded = self.has_loaded.clone();
        let session = self.session.clone();
        let web_url = self.web_url.clone();
        let api_base = self.api_base.clone();
        // 与崩溃重载共用同一个「已重载」标记：页面加载完成后清零，
        // 下一次再崩溃时就轮到错误页，而不是无限 reload（UX-209）。
        let reloaded_after_crash = self.reloaded_after_crash.clone();
        let bridge_nonce = self.bridge_nonce.clone();
        // 同一次加载失败只展示一次错误页（`load_changed` 与 `load_failed` 可能成对触发）。
        let load_failure_shown = Rc::new(Cell::new(false));
        let load_failure_shown_for_changed = load_failure_shown.clone();
        self.webview.connect_load_changed(move |view, event| {
            if event == webkit6::LoadEvent::Finished {
                loaded.set(true);
                reloaded_after_crash.set(false);
                load_failure_shown_for_changed.set(false);
                // 新文档已完成加载：上一份文档（在途期）的 nonce 不再接受（UX-208c）。
                bridge_nonce.borrow_mut().1 = None;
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
        // 主框架加载失败（断网、服务器地址写错、TLS 失败）→ 本地中文错误页，
        // 给出「下一步怎么办」的出口而不是白屏（UX-209）。
        self.webview
            .connect_load_failed(move |view, event, _uri, error| {
                // `load_failed` 回传的是触发失败的那次 load event：只处理主框架开始加载。
                if event != webkit6::LoadEvent::Started {
                    return false;
                }
                // 非故障中断：策略下载（decision.download()）/ 外链 ignore（decision.ignore()）
                // 以及被新导航或 reload() 取消的在途加载 —— 回到 WebKit 默认处理，不能顶掉页面。
                let interrupted = error
                    .matches(webkit6::PolicyError::FrameLoadInterruptedByPolicyChange);
                let cancelled_or_interrupted =
                    error.matches(webkit6::NetworkError::Cancelled) || interrupted;
                if !should_show_error_page(event, cancelled_or_interrupted) {
                    return false;
                }
                // 同一失败已出过错误页：返回 true 表示「已处理」，不再重复弹。
                if load_failure_shown.replace(true) {
                    return true;
                }
                // 隐私：只记错误对象，不写 URI/query（可能带一次性 token）。
                tracing::warn!(?error, "webview load failed");
                show_local_error_page(
                    view,
                    "无法加载工作台",
                    "请检查网络连接或服务器地址（FACHUAN_WEB_URL / 设置页）。",
                    error.message(),
                );
                true
            });
    }

    fn wire_file_chooser(&self, parent: gtk4::Window) {
        self.webview.connect_run_file_chooser(move |_, request| {
            let multiple = request.selects_multiple();
            let file_dialog = gtk4::FileDialog::new();
            file_dialog.set_title("上传文件");
            if let Some(filter) = request.mime_types_filter() {
                let filters = gtk4::gio::ListStore::new::<gtk4::FileFilter>();
                filters.append(&filter);
                file_dialog.set_filters(Some(&filters));
            }
            let request = request.clone();
            if multiple {
                let parent = parent.clone();
                file_dialog.open_multiple(
                    Some(&parent),
                    None::<&gtk4::gio::Cancellable>,
                    move |result| match result {
                        Ok(files) => {
                            let uris = collect_uris(&files);
                            if uris.is_empty() {
                                request.cancel();
                                return;
                            }
                            let refs: Vec<&str> = uris.iter().map(String::as_str).collect();
                            request.select_files(&refs);
                        }
                        Err(_) => request.cancel(),
                    },
                );
            } else {
                let parent = parent.clone();
                file_dialog.open(
                    Some(&parent),
                    None::<&gtk4::gio::Cancellable>,
                    move |result| match result {
                        Ok(file) => {
                            let uri = file.uri().to_string();
                            request.select_files(&[uri.as_str()]);
                        }
                        Err(_) => request.cancel(),
                    },
                );
            }
            true
        });
    }

    fn wire_downloads(&self, _parent: gtk4::Window, ui_tx: Sender<UiEvent>) {
        // Save downloads under the XDG download directory (deduplicated
        // filename). A native save dialog would need an async round-trip inside
        // the synchronous decide_destination hook; this keeps the download from
        // being lost.
        self.session.connect_download_started(move |_session, download| {
            let download = download.clone();
            // 失败只提示一次：decide_destination 阶段报过的错不再重复弹 toast。
            let reported = Rc::new(Cell::new(false));
            let reported_by_failed = reported.clone();
            let ui_tx_by_decide = ui_tx.clone();
            let ui_tx_by_failed = ui_tx.clone();
            download.connect_decide_destination(move |download, suggested| {
                let raw = if suggested.trim().is_empty() {
                    download
                        .response()
                        .and_then(|response| response.suggested_filename())
                        .map(|name| name.to_string())
                        .filter(|name| !name.trim().is_empty())
                        .unwrap_or_else(|| "download".to_string())
                } else {
                    suggested.to_string()
                };
                let safe = raw.replace(['/', '\\'], "_");
                let Some(base_dir) = download_dir() else {
                    tracing::warn!("无法解析下载目录");
                    reported.set(true);
                    notify_download_failed(&ui_tx_by_decide, &safe);
                    return false;
                };
                if let Err(error) = std::fs::create_dir_all(&base_dir) {
                    // 隐私白名单：日志只记错误类型，不写完整用户目录路径。
                    tracing::warn!("下载目录不可写（{:?}）", error.kind());
                    reported.set(true);
                    notify_download_failed(&ui_tx_by_decide, &safe);
                    return false;
                }
                let destination = unique_destination(&base_dir, &safe);
                download.set_allow_overwrite(false);
                download.set_destination(&destination.to_string_lossy());
                true
            });
            // 用户或页面取消下载（CancelledByUser）不算失败，不提示。
            download.connect_failed(move |download, error| {
                if error.matches(webkit6::DownloadError::CancelledByUser) {
                    return;
                }
                if reported_by_failed.get() {
                    return;
                }
                reported_by_failed.set(true);
                let filename = download
                    .destination()
                    .and_then(|destination| {
                        std::path::Path::new(destination.as_str())
                            .file_name()
                            .and_then(|name| name.to_str())
                            .map(str::to_string)
                    })
                    .or_else(|| {
                        download
                            .response()
                            .and_then(|response| response.suggested_filename())
                            .map(|name| name.to_string())
                    })
                    // 空串/空白名不能落地为「下载失败：无法写入 」，统一回退「下载文件」（UX-106c）。
                    .filter(|name| !name.trim().is_empty())
                    .unwrap_or_else(|| "下载文件".to_string());
                tracing::warn!("下载失败：无法写入目标文件");
                notify_download_failed(&ui_tx_by_failed, &filename);
            });
        });
    }

    fn wire_permissions_and_crash(&self) {
        // Deny every permission request (geolocation, notifications, camera, ...).
        self.webview.connect_permission_request(|_, request| {
            request.deny();
            true
        });
        // 与 `wire_load_events` 共用同一个标记：第一次崩溃自动 reload，
        // 第二次（还没加载成功就又崩）不再静默重载，改出本地错误页（UX-209）。
        let reloaded = self.reloaded_after_crash.clone();
        self.webview
            .connect_web_process_terminated(move |view, reason| {
                if !matches!(
                    reason,
                    WebProcessTerminationReason::Crashed
                        | WebProcessTerminationReason::ExceededMemoryLimit
                ) {
                    return;
                }
                if !reloaded.replace(true) {
                    view.reload();
                    return;
                }
                tracing::warn!(?reason, "web process terminated twice");
                show_local_error_page(
                    view,
                    "Web 页已停止响应",
                    "可点击上方标签或按 Ctrl+R 重新加载；若反复崩溃请尝试重启应用。",
                    &format!("web process terminated: {reason:?}"),
                );
            });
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
                let mut cookie =
                    webkit6::soup::Cookie::new(name, value, &host, "/", 30 * 24 * 3600);
                if secure {
                    cookie.set_secure(true);
                }
                let counter = counter.clone();
                let view = self.webview.clone();
                let url = self.web_url.to_string();
                manager.add_cookie(&cookie, None::<&webkit6::gio::Cancellable>, move |_| {
                    let left = counter.get().saturating_sub(1);
                    counter.set(left);
                    if left == 0 {
                        view.load_uri(&url);
                    }
                });
            }
            return;
        }
        self.webview.load_uri(self.web_url.as_str());
    }

    /// 把一段已转义的脚本交给主 WebView 求值。
    ///
    /// 下发桥命令一律走 [`web_bridge::NativeBridgeCommand::javascript`]（信封 JSON 先经
    /// `js_string_literal` 转义再 `JSON.parse`）：绝不把未转义字符串拼进 JS。
    fn evaluate_javascript(&self, script: &str) {
        self.webview.evaluate_javascript(
            script,
            None,
            None,
            None::<&webkit6::gio::Cancellable>,
            |_| {},
        );
    }

    /// 向 Web 页下发一条 FachuanBridge v2 命令（MAC-06）：`dispatchUiAction` /
    /// `requestUiSnapshot` / `onlyOfficeDirty` 统一经 `window.__fachuanNativeBridge.receive(envelope)`
    /// （未装桥时退回 `fachuan:native-bridge` 事件）。
    #[allow(dead_code)] // 并排工作台的 Bot 指令 / 快照 / 画布脏态下行接线读取（MAC-06）
    pub fn send_bridge_command(&self, command: &web_bridge::NativeBridgeCommand) {
        self.evaluate_javascript(&command.javascript());
    }

    /// 下发 `dispatchUiAction`（MAC-06）：`args_json` 必须是 JSON 对象或空串，
    /// 命令经 v2 信封交 Web 端既有 `runUiAction` 执行器；非法参数只记日志、不下发。
    #[allow(dead_code)] // MAC-06 下行接线：Bot 指令驱动 Web 动作（Linux 壳暂未开放指令入口）
    pub fn dispatch_ui_action(&self, call_id: &str, action: &str, args_json: &str) {
        let Some(command) = dispatch_ui_action_command(call_id, action, args_json) else {
            tracing::warn!(call_id, action, "忽略非法 dispatchUiAction 参数");
            return;
        };
        self.send_bridge_command(&command);
    }

    /// 请求 Web 页状态快照（MAC-06）：Web 收到后用 `uiSnapshotReply` 上行回执。
    #[allow(dead_code)] // MAC-06 下行接线：Bot 读取页面状态（Linux 壳暂未开放指令入口）
    pub fn request_ui_snapshot(&self, request_id: &str) {
        let Some(command) = request_ui_snapshot_command(request_id) else {
            tracing::warn!(request_id, "忽略非法 requestUiSnapshot 请求 id");
            return;
        };
        self.send_bridge_command(&command);
    }

    /// 通知 Web 并排画布：磁盘上的业务文件已领先画布（Bot 写回成功，MAC-06）。
    #[allow(dead_code)] // MAC-06 下行接线：并排工作台写回后刷新画布（Linux 壳暂无并排工作台）
    pub fn notify_only_office_dirty(
        &self,
        owner_kind: &str,
        owner_id: i64,
        subpath: &str,
        dirty: bool,
    ) {
        let Some(event) =
            web_bridge::OnlyOfficeDirtyEvent::new(owner_kind, owner_id, subpath, dirty)
        else {
            tracing::warn!(
                owner_kind,
                owner_id,
                subpath,
                "忽略非法 onlyOfficeDirty 事件"
            );
            return;
        };
        self.send_bridge_command(&web_bridge::NativeBridgeCommand::OnlyOfficeDirty(event));
    }

    /// 当前网页上报的业务上下文（上行 `contextSync`，MAC-06）。
    #[allow(dead_code)] // 桥状态读取入口：主控 / 测试读取当前网页案件上下文
    pub fn active_context(&self) -> Option<web_bridge::WebBridgeActiveContext> {
        self.bridge_state.borrow().active_context.clone()
    }

    /// 桥状态摘要 `(route, scope_kind, title)`：测试可读的当前网页上下文，不暴露内部可变状态。
    #[allow(dead_code)] // 测试读取桥状态；生产侧读 `active_context`
    pub fn bridge_context_summary(&self) -> Option<(String, String, String)> {
        self.active_context()
            .map(|context| (context.route, context.scope_kind, context.title))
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
        self.evaluate_javascript(&script);

        if signed_in_transition && self.has_loaded.get() && !self.did_reload_for_injected.get() {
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

    /// Clear all cookies, localStorage tokens, WebView site data and the loaded page on logout.
    pub fn clear_browser_state(&self) {
        write_cookies(&self.session, &self.web_url, None);
        self.clear_all_cookies();
        let script = build_localstorage_script(None, &self.api_base);
        self.evaluate_javascript(&script);
        self.verify_box.set_visible(false);
        self.webview.set_visible(true);
        self.verify_gateway.replace(None);
        self.verify_view.load_uri("about:blank");
        self.webview.load_uri("about:blank");
        self.clear_website_data();
        self.current_tokens.replace(None);
        self.did_reload_for_injected.set(false);
        self.has_loaded.set(false);
        // 登出后下一个会话不应继承上一个 Web 页的崩溃重载标记（UX-209b）。
        self.reloaded_after_crash.set(false);
        // 同理：上个账号的网页上下文与画布脏态不得跨账号残留（MAC-06）。
        self.bridge_state.replace(web_bridge::WebBridgeState::default());
    }

    /// 登出时清掉本页的 WebKit 站点数据：localStorage 落盘件、IndexedDB、DOM、缓存、
    /// 服务注册与 cookie（UX-207 / C-06）。
    ///
    /// 只动 `self.session`：它是 `new_ephemeral()` 建的临时会话，仅本 WebTab 的两个
    /// WebView 使用，所以「清全会话」等价于「只清本站」，不会波及其他应用数据。
    /// `timespan` 传 0 即清全部（WebKitGTK：`If timespan is 0, all website data will be removed`）。
    ///
    /// 数据掩码见 [`LOGOUT_CLEAR_DATA_TYPES`]：**包含 `COOKIES`**，清除会话内全部
    /// 同源与域 cookie（Django `sessionid` / `csrftoken`、社交登录态、Cloudflare Access
    /// `CF_Authorization` 等）；另由 [`Self::clear_all_cookies`] 按枚举到的精确
    /// domain+path+name 显式删除兜底（C-06）。
    /// `DEVICE_ID_HASH_SALT` / `HSTS_CACHE` / `ITP` 有意保留（与登出清理目标无关）。
    /// `SERVICE_WORKER_CACHES` / `WEBSQL_DATABASES` 在 webkit6 0.6.1 的
    /// `WebsiteDataTypes` 里不存在（WebKitGTK 2.40+ 已移除），故省略。
    fn clear_website_data(&self) {
        let Some(manager) = self.session.website_data_manager() else {
            return;
        };
        manager.clear(
            LOGOUT_CLEAR_DATA_TYPES,
            glib::TimeSpan::from_seconds(0),
            webkit6::gio::Cancellable::NONE,
            |result| {
                if let Err(error) = result {
                    tracing::warn!(%error, "登出清理：删除站点数据失败");
                }
            },
        );
    }

    /// 登出时枚举并删除该 `NetworkSession` 下的全部 cookie（C-06）。
    ///
    /// 只删 `fachuan_access` / `fachuan_refresh` 两个显式名字不够：Web 页同源登录过的
    /// Django `sessionid`、`csrftoken`、社交登录/通行钥回调写入的 cookie，以及
    /// Cloudflare Access 的 `CF_Authorization` 都留在临时会话的 cookie jar 里；下一个
    /// 登录账号的页面会自动带上它们（后端 `JWTOrSessionAuth` 在无 Bearer 时会回退
    /// Session 认证）。这里按 `CookieManager` 枚举到的**真实 domain + path + name**
    /// 逐个 `delete_cookie`，覆盖 host-only 与 `.domain` 两种形式；`clear_website_data()`
    /// 的 `COOKIES` 掩码再兜底扫一遍。`CF_Authorization` 同样删除：它绑定上一账号在
    /// Access 侧的身份，跨账号保留就是授权残留，需要时下个账号重新走 Access 验证。
    fn clear_all_cookies(&self) {
        let Some(manager) = self.session.cookie_manager() else {
            return;
        };
        let manager_for_delete = manager.clone();
        manager.all_cookies(None::<&webkit6::gio::Cancellable>, move |result| {
            let cookies = match result {
                Ok(cookies) => cookies,
                Err(error) => {
                    tracing::warn!(%error, "登出清理：枚举会话 cookie 失败");
                    return;
                }
            };
            for mut cookie in cookies {
                let Some((name, domain, _path)) = cookie_delete_spec(
                    cookie.name().as_deref(),
                    cookie.domain().as_deref(),
                    cookie.path().as_deref(),
                ) else {
                    continue;
                };
                if logout_should_keep_cookie(&name, &domain) {
                    continue;
                }
                // 直接删枚举到的那枚 cookie（WebKit 要求 delete_cookie 用 get_cookies /
                // get_all_cookies 返回的对象），domain/path/secure 原样带走。
                manager_for_delete.delete_cookie(&cookie, None::<&webkit6::gio::Cancellable>, |_| {});
            }
        });
    }

    /// 重新加载当前 Web 页（窗口级 Ctrl + R）。
    ///
    /// 停在本地错误页时 `reload()` 只会再刷一遍 `fachuan://error` 的内联 HTML，
    /// 永远回不到真实入口；此时改为重走 `web_url`（UX-209b）。
    pub fn reload(&self) {
        let on_error_page = self
            .webview
            .uri()
            .map(|uri| is_error_page_uri(uri.as_str()))
            .unwrap_or(false);
        if on_error_page {
            // 重走入口用 `start_load`：与首次加载同一条路径（先写当前令牌 cookie 再导航，UX-209c）。
            let tokens = self.current_tokens.borrow().clone();
            self.start_load(tokens);
            return;
        }
        self.webview.reload();
    }

    /// 后退到上一条浏览历史（窗口级 Alt + ←）；无历史时 WebKit 自身不动作。
    pub fn go_back(&self) {
        self.webview.go_back();
    }

    /// 前进到下一条浏览历史（窗口级 Alt + →）。
    pub fn go_forward(&self) {
        self.webview.go_forward();
    }

    /// Navigate the embedded WebView to a same-origin path (used by deep links).
    pub fn navigate_path(&self, path: &str) {
        if let Ok(target) = self.web_url.join(path) {
            let allowed = web_bridge::allowed_origins(&self.web_url);
            if web_bridge::is_allowed(&target, &allowed) {
                self.webview.load_uri(target.as_str());
            }
        }
    }
}

/// `dispatchUiAction` 命令构造（MAC-06）：`args_json` 为空串按空对象处理，
/// 非对象 / 非法 JSON 一律拒绝（不把坏参数发进 Web 页）。
fn dispatch_ui_action_command(
    call_id: &str,
    action: &str,
    args_json: &str,
) -> Option<web_bridge::NativeBridgeCommand> {
    let payload = if args_json.trim().is_empty() {
        serde_json::Map::new()
    } else {
        serde_json::from_str::<serde_json::Value>(args_json)
            .ok()?
            .as_object()?
            .clone()
    };
    web_bridge::NativeBridgeCommand::dispatch_ui_action(call_id, action, payload)
}

/// `requestUiSnapshot` 命令构造（MAC-06）：`request_id` 校验交给协议层。
fn request_ui_snapshot_command(request_id: &str) -> Option<web_bridge::NativeBridgeCommand> {
    web_bridge::NativeBridgeCommand::request_ui_snapshot(request_id)
}

fn configure_webkit_settings(view: &WebView) {
    if let Some(settings) = webkit6::prelude::WebViewExt::settings(view) {
        let base_ua = settings
            .user_agent()
            .map(|ua| ua.to_string())
            .unwrap_or_default();
        if !base_ua.contains("FachuanLinux/") {
            let suffix = concat!("FachuanLinux/", env!("CARGO_PKG_VERSION"));
            let next_ua = if base_ua.is_empty() {
                suffix.to_string()
            } else {
                format!("{base_ua} {suffix}")
            };
            settings.set_user_agent(Some(&next_ua));
        }
        #[cfg(debug_assertions)]
        if std::env::var("FACHUAN_WEBKIT_DEVTOOLS").as_deref() == Ok("1") {
            settings.set_enable_developer_extras(true);
        }
    }
}

fn collect_uris(files: &gtk4::gio::ListModel) -> Vec<String> {
    let mut uris = Vec::new();
    for index in 0..files.n_items() {
        let Some(file) = files.item(index).and_downcast::<gtk4::gio::File>() else {
            continue;
        };
        if let Some(path) = file.path() {
            uris.push(gtk4::gio::File::for_path(&path).uri().to_string());
        } else {
            let uri = file.uri();
            if !uri.is_empty() {
                uris.push(uri.to_string());
            }
        }
    }
    uris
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
                manager.add_cookie(&cookie, None::<&webkit6::gio::Cancellable>, |_| {});
            }
            None => {
                let cookie = webkit6::soup::Cookie::new(name, "", &host, "/", 0);
                manager.delete_cookie(&cookie, None::<&webkit6::gio::Cancellable>, |_| {});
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

/// 本地错误页的伪造 base URI：`load_alternate_html` 用它顶替失败页面，
/// 也用来判断当前是否停在错误页上（UX-209 / UX-209b）。
const ERROR_PAGE_URI: &str = "fachuan://error";

/// 是否应把这次 load-failed 显示为本地错误页（排除策略中断与取消）。
///
/// 只认主框架开始加载（`Started`）的失败；`Cancelled`（被新导航或 `reload()` 取消）
/// 与 `FrameLoadInterruptedByPolicyChange`（策略下载 / 外链 ignore）都是非故障中断，
/// 应回到 WebKit 默认处理，不能拿错误页顶掉当前内容（UX-209b）。
fn should_show_error_page(event: webkit6::LoadEvent, cancelled_or_interrupted: bool) -> bool {
    event == webkit6::LoadEvent::Started && !cancelled_or_interrupted
}

/// Response 策略判定：只有主框架主资源才允许走「显式附件 / WebKit 不支持的内联 MIME → 下载」，
/// 子帧（OnlyOffice / PDF 预览 iframe 等）与子资源一律 `use_()` 内嵌渲染（审计 P1-5）。
///
/// 返回 `true` 表示应当 `decision.download()`（调用方负责执行）；`false` 表示 `decision.use_()`。
/// `is_main_frame_main_resource` 由 WebKitGTK `ResponsePolicyDecision` 给出；`is_attachment`
/// 来自 `Content-Disposition`；`mime_supported` 来自 `is_mime_type_supported()`。
fn response_policy_should_download(
    is_main_frame_main_resource: bool,
    mime_supported: bool,
    is_attachment: bool,
) -> bool {
    is_main_frame_main_resource && (!mime_supported || is_attachment)
}

/// 桥消息必须携带当前主文档的 per-document nonce（UX-208）。
fn bridge_nonce_matches(expected: &str, body: &serde_json::Value) -> bool {
    !expected.is_empty()
        && body.get("__nonce").and_then(|value| value.as_str()) == Some(expected)
}

/// 桥 nonce 是否匹配当前或上一枚（上一枚仅用于导航在途的旧文档消息，UX-208b）。
fn bridge_nonce_accepted(current: &str, previous: Option<&str>, body: &serde_json::Value) -> bool {
    bridge_nonce_matches(current, body)
        || previous.is_some_and(|prev| bridge_nonce_matches(prev, body))
}

/// 桥 nonce 不匹配时只告警一次：可能是跨源子帧伪造，也可能是 bootstrap wrapper 装不上
/// 导致整条桥静默失效——都需要可观测（不记消息正文，UX-208b）。
fn warn_rejected_bridge_message_once() {
    use std::sync::atomic::{AtomicBool, Ordering};
    static WARNED: AtomicBool = AtomicBool::new(false);
    if !WARNED.swap(true, Ordering::Relaxed) {
        tracing::warn!(
            "nativeAuth bridge message rejected: nonce mismatch (forged subframe or bootstrap wrapper missing?)"
        );
    }
}

/// 当前 URI 是否是本地错误页（`fachuan://error` 或 `fachuan://error/…`，UX-209c/205d）。
fn is_error_page_uri(uri: &str) -> bool {
    uri == ERROR_PAGE_URI
        || uri
            .strip_prefix(ERROR_PAGE_URI)
            .is_some_and(|rest| rest.starts_with('/'))
}

/// Web 加载失败 / 反复崩溃时的本地中文错误页：无外部资源，直接用内联样式，
/// 通过 `load_alternate_html` 顶替已失败的主框架内容（UX-209）。
fn show_local_error_page(view: &WebView, title: &str, hint: &str, detail: &str) {
    let html = format!(
        concat!(
            "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">",
            "<title>{title}</title>",
            "<style>",
            "body{{margin:0;padding:2.5rem 2rem;font-family:system-ui,sans-serif;",
            "color:#1d1d1d;background:#ffffff;line-height:1.6;}}",
            "h2{{margin:0 0 1rem;font-size:1.25rem;}}",
            "p{{margin:0 0 1.5rem;color:#5e5e5e;}}",
            "details{{color:#5e5e5e;font-size:0.9rem;}}",
            "pre{{white-space:pre-wrap;word-break:break-all;}}",
            "</style></head><body>",
            "<h2>{title}</h2><p>{hint}</p>",
            "<details><summary>技术细节</summary><pre>{detail}</pre></details>",
            "</body></html>"
        ),
        title = escape_html(title),
        hint = escape_html(hint),
        detail = escape_html(detail)
    );
    view.load_alternate_html(&html, ERROR_PAGE_URI, None);
}

/// 最小 HTML 转义：错误详情可能含 `<`/`&` 等字符，不能直接拼进 HTML。
fn escape_html(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    for ch in raw.chars() {
        match ch {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            '\'' => out.push_str("&#39;"),
            _ => out.push(ch),
        }
    }
    out
}

fn open_externally(uri: &str) {
    let Ok(url) = Url::parse(uri) else {
        return;
    };
    if !web_bridge::is_http_url(&url) {
        return;
    }
    let launcher = gtk4::UriLauncher::new(uri);
    launcher.launch(None::<&gtk4::Window>, None::<&gtk4::gio::Cancellable>, |_| {});
}

/// 登出清理的站点数据类型掩码：存储/缓存/服务工作线程 **与 COOKIES**（C-06）。
///
/// 登出后不保留任何 Web 页凭据：`CF_Authorization` 绑定上一账号在 Cloudflare Access
/// 侧的身份，跨账号复用属会话残留；需要时由下个账号重新走 Access 验证。
/// `DEVICE_ID_HASH_SALT` / `HSTS_CACHE` / `ITP` 有意保留（与登出清理目标无关）。
const LOGOUT_CLEAR_DATA_TYPES: WebsiteDataTypes = WebsiteDataTypes::LOCAL_STORAGE
    .union(WebsiteDataTypes::INDEXEDDB_DATABASES)
    .union(WebsiteDataTypes::SESSION_STORAGE)
    .union(WebsiteDataTypes::DOM_CACHE)
    .union(WebsiteDataTypes::SERVICE_WORKER_REGISTRATIONS)
    .union(WebsiteDataTypes::MEMORY_CACHE)
    .union(WebsiteDataTypes::DISK_CACHE)
    .union(WebsiteDataTypes::COOKIES);

/// 登出时保留的 cookie 白名单 `(name, domain)`：**为空**（C-06）。
///
/// `CF_Authorization` 不在此列：它绑定上一账号在 Access 侧的身份，跨账号保留等于授权残留。
const LOGOUT_COOKIE_KEEP_ALLOWLIST: &[(&str, &str)] = &[];

/// 登出是否保留某个 cookie（默认全部删除，只有显式登记的 `(name, domain)` 例外）。
fn logout_should_keep_cookie(name: &str, domain: &str) -> bool {
    let name = name.trim();
    let domain = domain.trim().trim_start_matches('.').to_ascii_lowercase();
    LOGOUT_COOKIE_KEEP_ALLOWLIST.iter().any(|(kept_name, kept_domain)| {
        *kept_name == name
            && kept_domain.trim_start_matches('.').to_ascii_lowercase() == domain
    })
}

/// 把 `CookieManager` 枚举到的 cookie 规格化成 `delete_cookie` 需要的
/// `(name, domain, path)`；空名/空域返回 `None`，路径缺省按 `/`（C-06）。
fn cookie_delete_spec(
    name: Option<&str>,
    domain: Option<&str>,
    path: Option<&str>,
) -> Option<(String, String, String)> {
    let name = name.map(str::trim).filter(|value| !value.is_empty())?;
    let domain = domain.map(str::trim).filter(|value| !value.is_empty())?;
    let path = path
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .unwrap_or("/");
    Some((name.to_string(), domain.to_string(), path.to_string()))
}

/// 纯函数挑选下载目录：XDG 下载目录非空则优先，否则 `$HOME/Downloads`，
/// 两路都拿不到返回 `None`（供 `download_dir` 与环境读取解耦后可测）。
fn pick_download_dir(
    xdg: Option<std::path::PathBuf>,
    home: Option<std::path::PathBuf>,
) -> Option<std::path::PathBuf> {
    xdg.filter(|dir| !dir.to_string_lossy().trim().is_empty())
        .or_else(|| {
            // `$HOME` 带首尾空白时先 trim 再拼 `Downloads`，否则会得到无法打开的路径（UX-106c）。
            home.and_then(|home| {
                let raw = home.to_string_lossy();
                let trimmed = raw.trim();
                if trimmed.is_empty() {
                    return None;
                }
                if trimmed.len() == raw.len() {
                    // 无空白可去：保留原始 OsStr 字节，避免非 UTF-8 路径被有损重建（UX-110d）。
                    Some(home.join("Downloads"))
                } else {
                    Some(std::path::PathBuf::from(trimmed).join("Downloads"))
                }
            })
        })
}

/// 解析下载目录：优先 XDG 下载目录（`xdg-user-dirs`，中文 locale 下为
/// `~/下载`），取不到时回退 `$HOME/Downloads`。
fn download_dir() -> Option<std::path::PathBuf> {
    pick_download_dir(
        glib::user_special_dir(glib::UserDirectory::Downloads),
        std::env::var_os("HOME").map(std::path::PathBuf::from),
    )
}

/// 下载失败可见：统一走 toast 通知（文案只含文件名）。
fn notify_download_failed(ui_tx: &Sender<UiEvent>, filename: &str) {
    let _ = ui_tx.try_send(UiEvent::Notice(format!(
        "下载失败：无法写入 {filename}"
    )));
}

fn unique_destination(dir: &std::path::Path, filename: &str) -> std::path::PathBuf {
    let candidate = dir.join(filename);
    if !candidate.exists() {
        return candidate;
    }
    let path = std::path::Path::new(filename);
    let stem = path
        .file_stem()
        .and_then(|value| value.to_str())
        .unwrap_or("download");
    let ext = path.extension().and_then(|value| value.to_str());
    for index in 1..1000 {
        let name = match ext {
            Some(ext) => format!("{stem} ({index}).{ext}"),
            None => format!("{stem} ({index})"),
        };
        let candidate = dir.join(name);
        if !candidate.exists() {
            return candidate;
        }
    }
    dir.join(filename)
}

#[cfg(test)]
mod tests {
    use super::{
        bridge_nonce_accepted, bridge_nonce_matches, cookie_delete_spec,
        dispatch_ui_action_command, escape_html, is_error_page_uri, logout_should_keep_cookie,
        pick_download_dir, request_ui_snapshot_command, response_policy_should_download,
        should_show_error_page, web_bridge, WebsiteDataTypes, LOGOUT_CLEAR_DATA_TYPES,
        LOGOUT_COOKIE_KEEP_ALLOWLIST,
    };
    use serde_json::json;
    use std::path::PathBuf;

    /// 桥消息 nonce 校验：缺失、不匹配、或期望值为空都拒（UX-208）。
    #[test]
    fn bridge_nonce_rejects_missing_or_wrong() {
        assert!(bridge_nonce_matches(
            "n1",
            &json!({"type": "logout", "__nonce": "n1"})
        ));
        assert!(!bridge_nonce_matches("n1", &json!({"type": "logout"})));
        assert!(!bridge_nonce_matches("n1", &json!({"__nonce": "n2"})));
        assert!(!bridge_nonce_matches("", &json!({"__nonce": ""})));
        assert!(!bridge_nonce_matches("n1", &json!({"__nonce": 1})));
        assert!(!bridge_nonce_matches("n1", &json!(["__nonce"])));
    }

    /// 导航在途期间旧文档发来的消息带上一枚 nonce，仍应放行（UX-208b）。
    #[test]
    fn bridge_nonce_accepts_previous_for_inflight_document() {
        let body = json!({"type": "refresh", "id": 1, "__nonce": "old"});
        assert!(bridge_nonce_accepted("new", Some("old"), &body));
        assert!(bridge_nonce_accepted("old", None, &body));
        assert!(!bridge_nonce_accepted("new", Some("older"), &body));
        assert!(!bridge_nonce_accepted("new", None, &json!({"type": "refresh"})));
        // 空串 nonce 与空上一枚一律拒绝；非字符串 `__nonce` 不匹配（UX-208c）。
        assert!(!bridge_nonce_accepted("new", Some(""), &json!({"__nonce": ""})));
        assert!(!bridge_nonce_accepted("new", None, &json!({"__nonce": 1})));
    }

    /// 本地错误页判定：只认根与带 `/` 路径，`fachuan://errorfoo` 不算（UX-209c/205d）。
    #[test]
    fn is_error_page_uri_accepts_root_and_slash_paths_only() {
        assert!(is_error_page_uri("fachuan://error"));
        assert!(is_error_page_uri("fachuan://error/reset"));
        assert!(!is_error_page_uri("fachuan://errorfoo"));
        assert!(!is_error_page_uri("https://example.test/"));
    }

    /// Response 策略：只有主框架主资源才可能触发下载；子帧/子资源即使 MIME 不支持或有
    /// attachment 头也一律 use_() 内嵌渲染（审计 P1-5，注释与实现一致）。
    #[test]
    fn response_policy_downloads_only_main_frame_main_resource() {
        // 主框架主资源：显式 attachment 或 WebKit 不支持的 MIME 才下载。
        assert!(response_policy_should_download(true, false, false));
        assert!(response_policy_should_download(true, true, true));
        assert!(response_policy_should_download(true, false, true));
        // 主框架主资源 + 可内联 MIME + 非 attachment → 不下载（正常渲染页面）。
        assert!(!response_policy_should_download(true, true, false));

        // 子帧（OnlyOffice / PDF iframe）：任何组合都不下载。
        assert!(!response_policy_should_download(false, false, false));
        assert!(!response_policy_should_download(false, true, true));
        assert!(!response_policy_should_download(false, false, true));
        assert!(!response_policy_should_download(false, true, false));
    }

    /// 主框架开始加载且不是非故障中断 → 出错误页；其余一律不出（UX-209b）。
    #[test]
    fn should_show_error_page_only_for_started_non_interrupted() {
        assert!(should_show_error_page(webkit6::LoadEvent::Started, false));
        assert!(!should_show_error_page(webkit6::LoadEvent::Finished, false));
        assert!(!should_show_error_page(webkit6::LoadEvent::Started, true));
    }

    #[test]
    fn pick_download_dir_prefers_xdg() {
        assert_eq!(
            pick_download_dir(
                Some(PathBuf::from("/home/u/下载")),
                Some(PathBuf::from("/home/u")),
            ),
            Some(PathBuf::from("/home/u/下载"))
        );
    }

    #[test]
    fn pick_download_dir_falls_back_to_home() {
        assert_eq!(
            pick_download_dir(None, Some(PathBuf::from("/home/u"))),
            Some(PathBuf::from("/home/u/Downloads"))
        );
    }

    #[test]
    fn pick_download_dir_none_when_both_missing() {
        assert_eq!(pick_download_dir(None, None), None);
    }

    #[test]
    fn pick_download_dir_treats_empty_xdg_as_none() {
        assert_eq!(
            pick_download_dir(Some(PathBuf::new()), Some(PathBuf::from("/home/u"))),
            Some(PathBuf::from("/home/u/Downloads"))
        );
    }

    #[test]
    fn pick_download_dir_trims_home_whitespace() {
        assert_eq!(
            pick_download_dir(None, Some(PathBuf::from(" /home/u "))),
            Some(PathBuf::from("/home/u/Downloads"))
        );
    }

    #[test]
    fn pick_download_dir_treats_blank_home_as_none() {
        assert_eq!(
            pick_download_dir(None, Some(PathBuf::from("   "))),
            None
        );
    }

    /// XDG 与 `$HOME` 两路的首尾空白都要去掉（UX-110d）。
    #[test]
    fn pick_download_dir_trims_home_and_xdg_whitespace() {
        assert_eq!(
            pick_download_dir(None, Some(PathBuf::from(" /home/u "))),
            Some(PathBuf::from("/home/u/Downloads"))
        );
        assert_eq!(
            pick_download_dir(Some(PathBuf::from("   ")), Some(PathBuf::from("/home/u"))),
            Some(PathBuf::from("/home/u/Downloads"))
        );
    }

    /// 非 UTF-8 的 `$HOME`（含非法字节 `\xff`）不得走有损重建，必须原样拼接 `Downloads`（UX-223）。
    #[cfg(unix)]
    #[test]
    fn pick_download_dir_preserves_non_utf8_home() {
        use std::os::unix::ffi::OsStrExt;
        let home = PathBuf::from(std::ffi::OsStr::from_bytes(b"/home/\xff"));
        assert_eq!(
            pick_download_dir(None, Some(home.clone())),
            Some(home.join("Downloads"))
        );
    }

    /// 登出清理掩码必须包含 COOKIES 且覆盖会话存储，但不扩成 ALL（UX-207d / C-06）。
    #[test]
    fn logout_clear_mask_includes_cookies_and_covers_session_storage() {
        assert!(LOGOUT_CLEAR_DATA_TYPES.contains(WebsiteDataTypes::COOKIES));
        assert!(LOGOUT_CLEAR_DATA_TYPES.contains(WebsiteDataTypes::SESSION_STORAGE));
        assert!(LOGOUT_CLEAR_DATA_TYPES.contains(WebsiteDataTypes::LOCAL_STORAGE));
        assert!(LOGOUT_CLEAR_DATA_TYPES.contains(WebsiteDataTypes::INDEXEDDB_DATABASES));
        assert!(LOGOUT_CLEAR_DATA_TYPES.contains(WebsiteDataTypes::SERVICE_WORKER_REGISTRATIONS));
        assert!(!LOGOUT_CLEAR_DATA_TYPES.contains(WebsiteDataTypes::DEVICE_ID_HASH_SALT));
        assert!(!LOGOUT_CLEAR_DATA_TYPES.contains(WebsiteDataTypes::HSTS_CACHE));
        assert!(!LOGOUT_CLEAR_DATA_TYPES.contains(WebsiteDataTypes::ITP));
        assert!(LOGOUT_CLEAR_DATA_TYPES != WebsiteDataTypes::ALL);
    }

    /// 登出删除规格必须覆盖 host-only 与 `.domain` cookie（sessionid / csrftoken / CF）（C-06）。
    #[test]
    fn logout_cookie_delete_spec_covers_host_only_and_domain_cookies() {
        assert_eq!(
            cookie_delete_spec(Some("sessionid"), Some(".app.xlaw.top"), Some("/")),
            Some((
                "sessionid".to_string(),
                ".app.xlaw.top".to_string(),
                "/".to_string()
            ))
        );
        assert_eq!(
            cookie_delete_spec(Some("csrftoken"), Some("app.xlaw.top"), None),
            Some((
                "csrftoken".to_string(),
                "app.xlaw.top".to_string(),
                "/".to_string()
            ))
        );
        assert_eq!(
            cookie_delete_spec(Some("CF_Authorization"), Some("app.xlaw.top"), Some("/api")),
            Some((
                "CF_Authorization".to_string(),
                "app.xlaw.top".to_string(),
                "/api".to_string()
            ))
        );
        // 缺名 / 缺域无法定位要删的 cookie，不能拿空值去误删。
        assert_eq!(cookie_delete_spec(None, Some("app.xlaw.top"), Some("/")), None);
        assert_eq!(cookie_delete_spec(Some("sessionid"), None, Some("/")), None);
        assert_eq!(cookie_delete_spec(Some("  "), Some(".app.xlaw.top"), Some("/")), None);
    }

    /// 登出不保留任何 cookie：`CF_Authorization` 不享受白名单，跨账号必须失效（C-06）。
    #[test]
    fn logout_does_not_keep_any_cookie_including_cloudflare_access() {
        assert!(LOGOUT_COOKIE_KEEP_ALLOWLIST.is_empty());
        assert!(!logout_should_keep_cookie("CF_Authorization", "app.xlaw.top"));
        assert!(!logout_should_keep_cookie("CF_Authorization", ".app.xlaw.top"));
        assert!(!logout_should_keep_cookie("sessionid", ".app.xlaw.top"));
        assert!(!logout_should_keep_cookie("csrftoken", "app.xlaw.top"));
        assert!(!logout_should_keep_cookie("fachuan_access", "app.xlaw.top"));
    }

    /// 错误页详情必须转义：`<`/`&` 等字符不能原样拼进 HTML（UX-209）。
    #[test]
    fn escape_html_neutralizes_markup_in_error_detail() {
        assert_eq!(escape_html("a&b"), "a&amp;b");
        assert_eq!(
            escape_html("<script>alert('x')\"</script>"),
            "&lt;script&gt;alert(&#39;x&#39;)&quot;&lt;/script&gt;"
        );
        // 中文与普通文案原样保留。
        assert_eq!(escape_html("无法加载工作台"), "无法加载工作台");
    }

    /// `dispatchUiAction` 下行 JSON 形状：`{ v: 2, type, payload: { callId, action, payload } }`，
    /// 空 `args_json` 归一化为空对象（MAC-06）。
    #[test]
    fn dispatch_ui_action_command_encodes_v2_envelope() {
        let command = dispatch_ui_action_command("call-1", "open_case", r#"{"caseId":42}"#)
            .expect("合法参数应构造出命令");
        let envelope: serde_json::Value =
            serde_json::from_str(&command.encoded_json()).expect("命令应是合法 JSON");
        assert_eq!(envelope["v"], 2);
        assert_eq!(envelope["type"], "dispatchUiAction");
        assert_eq!(envelope["payload"]["callId"], "call-1");
        assert_eq!(envelope["payload"]["action"], "open_case");
        assert_eq!(envelope["payload"]["payload"], json!({"caseId": 42}));

        // 空 args：payload 是空对象（前端 `isRecord(payload.payload)` 为真，不报 invalid_args）。
        let no_args = dispatch_ui_action_command("call-2", "focus_composer", "  ")
            .expect("空 args 应可用");
        let envelope: serde_json::Value =
            serde_json::from_str(&no_args.encoded_json()).expect("命令应是合法 JSON");
        assert_eq!(envelope["payload"]["payload"], json!({}));
        // 下发的 JS 只走 JSON.parse 字面量，不拼未转义字符串。
        assert!(no_args.javascript().contains("JSON.parse("));
        assert!(no_args.javascript().contains("__fachuanNativeBridge"));
    }

    /// `dispatchUiAction` 非法 `args_json`（非对象 / 非 JSON）与空 id/action 一律不下发。
    #[test]
    fn dispatch_ui_action_command_rejects_invalid_args() {
        assert!(dispatch_ui_action_command("call-1", "open_case", "[]").is_none());
        assert!(dispatch_ui_action_command("call-1", "open_case", "42").is_none());
        assert!(dispatch_ui_action_command("call-1", "open_case", "not-json").is_none());
        assert!(dispatch_ui_action_command("", "open_case", "{}").is_none());
        assert!(dispatch_ui_action_command("call-1", "  ", "{}").is_none());
    }

    /// `requestUiSnapshot` 下行 JSON 形状：`{ v: 2, type, payload: { requestId } }`；
    /// 空 / 过长 requestId 不下发（MAC-06）。
    #[test]
    fn request_ui_snapshot_command_encodes_v2_envelope() {
        let command =
            request_ui_snapshot_command("req-9").expect("合法 requestId 应构造出命令");
        let envelope: serde_json::Value =
            serde_json::from_str(&command.encoded_json()).expect("命令应是合法 JSON");
        assert_eq!(envelope["v"], 2);
        assert_eq!(envelope["type"], "requestUiSnapshot");
        assert_eq!(envelope["payload"], json!({"requestId": "req-9"}));
        assert!(request_ui_snapshot_command("  ").is_none());
        assert!(request_ui_snapshot_command(&"r".repeat(129)).is_none());
    }

    /// `onlyOfficeDirty` 下行 JSON 形状：`{ ownerKind, ownerId, subpath, dirty }`；
    /// 路径穿越 / 非法 owner / 非正数 id 一律拒绝（MAC-06）。
    #[test]
    fn only_office_dirty_command_encodes_v2_envelope() {
        let event = web_bridge::OnlyOfficeDirtyEvent::new("case", 7, "docs/brief.docx", true)
            .expect("合法脏态事件应构造成功");
        let command = web_bridge::NativeBridgeCommand::OnlyOfficeDirty(event);
        let envelope: serde_json::Value =
            serde_json::from_str(&command.encoded_json()).expect("命令应是合法 JSON");
        assert_eq!(envelope["v"], 2);
        assert_eq!(envelope["type"], "onlyOfficeDirty");
        assert_eq!(
            envelope["payload"],
            json!({
                "ownerKind": "case",
                "ownerId": 7,
                "subpath": "docs/brief.docx",
                "dirty": true,
            })
        );
        assert!(web_bridge::OnlyOfficeDirtyEvent::new("case", 7, "../etc/passwd", true).is_none());
        assert!(web_bridge::OnlyOfficeDirtyEvent::new("chat", 7, "docs/a.docx", true).is_none());
        assert!(web_bridge::OnlyOfficeDirtyEvent::new("case", 0, "docs/a.docx", true).is_none());
    }
}

//! Main window: `AdwToolbarView` + `AdwViewStack`/`AdwViewSwitcher` +
//! `AdwToastOverlay`, mounted `AdwBanner`, encrypted draft storage wiring,
//! `fachuan://` deep links, clickable desktop notifications, window geometry
//! persistence, and zero-polling event-driven async loops.

use std::cell::{Cell, RefCell};
use std::collections::HashMap;
use std::rc::Rc;
use std::sync::Arc;

use async_channel::{Receiver, Sender};
use fachuan_core::nudge::{
    NudgeCircuitBreaker, NudgeCircuitBreakerStore, ProactiveNudge, ProactiveNudgeList,
};
use fachuan_core::{
    APIClient, AccountNamespace, AuthManager, CopilotStore, DraftStorage, DraftStorageError,
    EncryptedDraftStorage, FachuanError, FileDraftStorage, LawyerUser, LiveCopilotAPI, ScopeOption,
    StoreEvent, TokenPair,
};
use gtk4::gio::{self, prelude::NetworkMonitorExt};
use gtk4::prelude::*;
use gtk4::{glib, Align, Orientation};
use libadwaita::prelude::*;

use crate::actions;
use crate::bot_tab::BotTab;
use crate::command_palette;
use crate::dialogs;
use crate::login_view::LoginView;
use crate::settings::{Settings, MIN_WINDOW_HEIGHT, MIN_WINDOW_WIDTH};
use crate::web_tab::WebTab;

pub const APP_ID: &str = "top.xlaw.fachuan";

/// Toast 动作按钮对应的本地操作。用数据而非闭包跨通道传递：`UiEvent` 必须
/// `Send`，而撤销要改的 `BotState` 只存在于 GTK 主线程。
pub enum ToastAction {
    TogglePinned(String),
    ToggleArchived(String),
}

/// `RestoreDone` 的来源，决定它能否被「取消恢复」标志吞掉（UX-216c）。
/// 启动恢复可被用户取消；WebView `tokenUpdate` 触发的恢复是显式登录的延续，永不吞。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RestoreOrigin {
    Startup,
    WebBridge,
}

pub enum UiEvent {
    RestoreDone {
        user: Option<LawyerUser>,
        tokens: Option<TokenPair>,
        origin: RestoreOrigin,
    },
    LoginDone(Result<LawyerUser, String>),
    TokensChanged(Option<TokenPair>),
    ScopeOptions(Vec<ScopeOption>),
    BackendsLoaded,
    Notice(String),
    /// 带动作按钮的通知（如「已归档 · 撤销」）。
    NoticeAction {
        message: String,
        button_label: String,
        action: ToastAction,
    },
    FocusSession(String),
    OpenDeepLink(String),
    /// 后台草稿落盘完成（UX-109b）：回到主线程清 in-flight 并决定是否再刷一次。
    DraftFlushFinished { ok: bool },
    /// 一次主动态势提醒拉取的全部条目（主线程再按熔断器挑最高严重度那条展示）。
    Nudges(Vec<ProactiveNudge>),
}

pub struct AppContext {
    pub runtime: tokio::runtime::Runtime,
    pub auth: Arc<AuthManager>,
    pub store: Arc<CopilotStore>,
    pub api: LiveCopilotAPI,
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

    /// Fire-and-forget UI toast notification.
    pub fn notify(&self, text: impl Into<String>) {
        let _ = self.ui_tx.try_send(UiEvent::Notice(text.into()));
    }

    /// 带动作按钮的 toast：点击按钮后由主线程执行 `action`（如归档后的「撤销」）。
    pub fn notify_action(
        &self,
        message: impl Into<String>,
        button_label: impl Into<String>,
        action: ToastAction,
    ) {
        let _ = self.ui_tx.try_send(UiEvent::NoticeAction {
            message: message.into(),
            button_label: button_label.into(),
            action,
        });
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

    /// 拉一次「主动态势提醒」（`GET /insight/nudges`，纯规则零 LLM）。
    ///
    /// 零定时器：登录后会话加载完拉一次，之后只在显式刷新路径上由调用方再拉一次。
    /// 失败只记日志——提醒是锦上添花，不产新的错误横幅。
    pub fn refresh_nudges(&self) {
        let client = self.client.clone();
        let ui_tx = self.ui_tx.clone();
        self.runtime.spawn(async move {
            let params: Vec<(&str, String)> = Vec::new();
            match client.get::<ProactiveNudgeList>("insight/nudges", &params).await {
                Ok(list) => {
                    let _ = ui_tx.send(UiEvent::Nudges(list.items)).await;
                }
                Err(error) => tracing::warn!(error = %error, "主动态势提醒拉取失败"),
            }
        });
    }
}

/// Encrypted draft storage with graceful fallback to `0600` file storage when
/// OS keyring (Secret Service) is unavailable on minimal WMs / headless setups.
struct ResilientDraftStorage {
    encrypted: EncryptedDraftStorage<FileDraftStorage>,
    fallback: FileDraftStorage,
    ui_tx: Sender<UiEvent>,
    warned: std::sync::atomic::AtomicBool,
    /// 密钥环被锁 / 缺密钥的一次性提示；与 `warned` 独立，不互相吞掉。
    warned_locked: std::sync::atomic::AtomicBool,
    /// 草稿存档损坏/不可读的一次性提示（UX-233，rnote #4）。
    warned_corrupt: std::sync::atomic::AtomicBool,
    /// 草稿写入失败的一次性提示（UX-234，review/UX-233 低-3）。
    warned_write_failed: std::sync::atomic::AtomicBool,
}

impl ResilientDraftStorage {
    fn new(ui_tx: Sender<UiEvent>) -> Arc<Self> {
        Arc::new(Self {
            encrypted: EncryptedDraftStorage::system_default(),
            fallback: FileDraftStorage::new(),
            ui_tx,
            warned: std::sync::atomic::AtomicBool::new(false),
            warned_locked: std::sync::atomic::AtomicBool::new(false),
            warned_corrupt: std::sync::atomic::AtomicBool::new(false),
            warned_write_failed: std::sync::atomic::AtomicBool::new(false),
        })
    }

    fn warn_once(&self) {
        if !self
            .warned
            .swap(true, std::sync::atomic::Ordering::Relaxed)
        {
            tracing::warn!("OS keyring unavailable for draft encryption; falling back to 0600 file");
            let _ = self.ui_tx.try_send(UiEvent::Notice(
                "系统密钥环不可用，草稿已降级为仅本用户可读的本地文件".to_string(),
            ));
        }
    }

    /// 密钥环被锁或缺密钥时一次性告知用户：草稿当下仅在内存里，关窗即失。
    /// 日志不带路径与密钥，只说明状态。
    fn notice_once_locked(&self) {
        if !self
            .warned_locked
            .swap(true, std::sync::atomic::Ordering::Relaxed)
        {
            tracing::warn!("draft archive is memory-only: keyring locked or draft key missing");
            let _ = self.ui_tx.try_send(UiEvent::Notice(
                "系统密钥环已锁定或密钥缺失，草稿暂时仅保存在内存中（关闭窗口后将丢失）"
                    .to_string(),
            ));
        }
    }

    /// 草稿存档损坏/不可读时一次性告知用户：此后写入不会覆盖该存档，草稿暂时仅在内存中。
    /// 日志与文案不带路径与密钥（UX-233，rnote #4）。
    fn notice_once_corrupt(&self) {
        if !self
            .warned_corrupt
            .swap(true, std::sync::atomic::Ordering::Relaxed)
        {
            tracing::warn!("draft archive unreadable or corrupt; keeping memory-only");
            let _ = self.ui_tx.try_send(UiEvent::Notice(
                "草稿存档无法读取（已损坏、格式不兼容或暂时无法访问），未改动原文件；本次草稿仅保存在内存中，关闭窗口后将丢失"
                    .to_string(),
            ));
        }
    }

    /// 草稿写入失败（磁盘不可写 / 加密或存档异常）时一次性告知用户：本次草稿仅在内存中。
    /// 日志与文案不带路径与密钥（UX-234，review/UX-233 低-3）。
    fn notice_once_write_failed(&self) {
        if !self
            .warned_write_failed
            .swap(true, std::sync::atomic::Ordering::Relaxed)
        {
            tracing::warn!("draft archive write failed; keeping memory-only");
            let _ = self.ui_tx.try_send(UiEvent::Notice(
                "草稿保存失败（磁盘不可写或存档格式异常），本次草稿仅保存在内存中，关闭窗口后将丢失"
                    .to_string(),
            ));
        }
    }
}

impl DraftStorage for ResilientDraftStorage {
    fn read(&self, account: &AccountNamespace) -> Result<Option<Vec<u8>>, DraftStorageError> {
        match self.encrypted.read(account) {
            Ok(data) => Ok(data),
            Err(err) => {
                // 只有密钥环层面的问题才回落到 0600 明文存档；
                // 篡改/解密失败（Corrupt）与本地 I/O 错误绝不降级。
                let unavailable = matches!(err, DraftStorageError::KeyringUnavailable(_));
                let locked_or_missing = matches!(
                    err,
                    DraftStorageError::KeyringLocked(_) | DraftStorageError::KeyringMissingKey
                );
                if !(unavailable || locked_or_missing) {
                    // 损坏 / I/O 失败：不降级写明文，也要让用户知道此后草稿仅存内存（UX-233）。
                    self.notice_once_corrupt();
                    return Err(err);
                }
                // 只有「密钥环不可用」才是真降级写 0600 明文那一档，才提示降级；
                // 锁定 / 缺密钥不写明文，先报「已降级为本地文件」会与随后的「仅内存」提示自相矛盾（UX-108c）。
                if unavailable {
                    self.warn_once();
                }
                match self.fallback.read(account) {
                    Ok(Some(raw)) if raw.first().copied() == Some(b'{') => Ok(Some(raw)),
                    Ok(None) => Ok(None),
                    // 生产路径：加密根与 fallback 同路径，读回密文（非 '{' 开头）在此处落到 Err；
                    // 仅当两处根不同时才可能读到明文 '{'。
                    _ => {
                        // 读不到可读明文：密钥环被锁 / 缺密钥时提示一次，
                        // 免得 `DraftBook::new` 因 `Err` 把 storage 置空后整会话静默不落盘。
                        if locked_or_missing {
                            self.notice_once_locked();
                        }
                        Err(err)
                    }
                }
            }
        }
    }

    fn write(&self, data: &[u8], account: &AccountNamespace) -> Result<(), DraftStorageError> {
        match self.encrypted.write(data, account) {
            Ok(()) => Ok(()),
            // 密钥环不可用（无默认 store / 不支持）：降级写 0600 明文文件。
            // 提示等写成功后再发，免得「已降级为本地文件」后紧跟「仅保存在内存中」自相矛盾
            // （同类取舍见读路径 UX-108c；review/UX-234 低-1）。
            Err(DraftStorageError::KeyringUnavailable(_)) => {
                let result = self.fallback.write(data, account);
                match &result {
                    Ok(()) => self.warn_once(),
                    Err(DraftStorageError::TemporaryAccount) => {}
                    Err(_) => self.notice_once_write_failed(),
                }
                result
            }
            // 密钥环被锁、密钥缺失原样上报，绝不静默写明文；并给用户一次性提示。
            Err(
                err @ (DraftStorageError::KeyringLocked(_) | DraftStorageError::KeyringMissingKey),
            ) => {
                self.notice_once_locked();
                Err(err)
            }
            // 其余写入失败（磁盘不可写 / 加密或存档异常）：同样告知用户草稿只在内存（UX-234）。
            Err(err @ (DraftStorageError::Corrupt(_) | DraftStorageError::Io(_))) => {
                self.notice_once_write_failed();
                Err(err)
            }
            Err(err) => Err(err),
        }
    }
}

pub fn build_application(ctx: Arc<AppContext>) -> libadwaita::Application {
    let app = libadwaita::Application::builder()
        .application_id(APP_ID)
        .flags(gio::ApplicationFlags::HANDLES_OPEN)
        .build();

    // Action invoked when the user clicks a desktop task notification.
    {
        let ui_tx = ctx.ui_tx.clone();
        let action = gio::SimpleAction::new("focus-session", Some(glib::VariantTy::STRING));
        action.connect_activate(move |_, param| {
            if let Some(session_id) = param.and_then(|v| v.str()) {
                if !session_id.is_empty() {
                    let _ = ui_tx.try_send(UiEvent::FocusSession(session_id.to_string()));
                }
            }
        });
        app.add_action(&action);
    }

    // Single-instance activation.
    {
        let ctx = ctx.clone();
        app.connect_activate(move |app| {
            if let Some(window) = app.active_window() {
                window.present();
                return;
            }
            crate::theme::install_with_scale(ctx.settings.borrow().text_scale);
            let appearance = ctx.settings.borrow().appearance;
            appearance.apply();
            build_window(app, ctx.clone());
        });
    }

    // `fachuan://` deep link handler (`MimeType=x-scheme-handler/fachuan;`).
    {
        let ui_tx = ctx.ui_tx.clone();
        app.connect_open(move |app, files, _| {
            app.activate();
            for file in files {
                let uri = file.uri().to_string();
                // scheme 大小写不敏感（RFC 3986），`Fachuan://` 同样接收。
                let is_fachuan = uri
                    .get(..DEEP_LINK_SCHEME.len())
                    .map(|scheme| scheme.eq_ignore_ascii_case(DEEP_LINK_SCHEME))
                    .unwrap_or(false);
                if is_fachuan {
                    let _ = ui_tx.try_send(UiEvent::OpenDeepLink(uri));
                }
            }
        });
    }

    app
}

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

/// 任务通知的 GNotification id：按会话唯一，避免并发任务的通知互相覆盖；
/// D-Bus 通知 id 只允许字母、数字、`-` 与 `_`，其余字符一律替换为 `_`。
fn task_notification_id(session_id: &str) -> String {
    let sanitized: String = session_id
        .chars()
        .map(|ch| {
            if ch.is_ascii_alphanumeric() || ch == '-' || ch == '_' {
                ch
            } else {
                '_'
            }
        })
        .collect();
    format!("fachuan-task-{sanitized}")
}

/// 合并活跃通知 id 与会话派生 id（去重、保持先出现顺序，UX-104c）。
fn merge_notification_ids(active: &[String], derived: &[String]) -> Vec<String> {
    let mut merged: Vec<String> = active.to_vec();
    for id in derived {
        if !merged.iter().any(|existing| existing == id) {
            merged.push(id.clone());
        }
    }
    merged
}

/// `fachuan://` scheme 前缀（10 字节），匹配时按大小写不敏感处理。
const DEEP_LINK_SCHEME: &str = "fachuan://";

/// 登录/恢复期暂存的深链上限；超出时丢弃最旧的，避免未就绪期无限堆积。
const MAX_PENDING_DEEP_LINKS: usize = 8;

/// 取消自动恢复后的提示文案（错误标签与读屏播报共用一份，避免两处漂移）。
/// 措辞不承诺 token 已清除：取消只切 UI，keyring 内已有 token 仍在。
const CANCEL_RESTORE_MESSAGE: &str = "已取消自动恢复。如需继续使用，请重新登录。";

/// `fachuan://` 深链解析结果。
#[derive(Debug, PartialEq, Eq)]
enum DeepLink {
    /// 跳转到指定会话。
    Session(String),
    /// 跳转到 Web 页内路径（含 query，已规范化为 `/` 开头）。
    Web(String),
}

/// session id 白名单：1..=128 个 ASCII 字母数字、`-` 或 `_`；
/// 因此 `..`、`/`、空白与 `%` 一律被拒绝。
fn is_valid_session_id(id: &str) -> bool {
    (1..=128).contains(&id.chars().count())
        && id
            .chars()
            .all(|ch| ch.is_ascii_alphanumeric() || ch == '-' || ch == '_')
}

/// 解析 `fachuan://` 深链并做白名单校验：`session/<id>` 走 id 白名单，
/// `web/<path>` 保留 query、仅拒绝 path 段的 `..` 路径穿越、反斜杠与 `//`。
fn parse_deep_link(uri: &str) -> Option<DeepLink> {
    // scheme 大小写不敏感（与 Apple 端一致）：`Fachuan://` 也接受。
    uri.get(..DEEP_LINK_SCHEME.len())
        .filter(|scheme| scheme.eq_ignore_ascii_case(DEEP_LINK_SCHEME))?;
    let rest = uri.get(DEEP_LINK_SCHEME.len()..)?;
    if let Some(session_id) = rest.strip_prefix("session/") {
        return is_valid_session_id(session_id).then(|| DeepLink::Session(session_id.to_string()));
    }
    if let Some(path) = rest.strip_prefix("web") {
        // 路径必须紧跟单个 `/`：拒绝协议相对 URL（`//`）、裸 `web` 与反斜杠
        // （与 Apple 端口径一致）。
        if !path.starts_with('/') || path.starts_with("//") || path.contains('\\') {
            return None;
        }
        // 只判 path 段：query/fragment 里的 `..` 不再误拒。
        if path.split(['?', '#']).next().unwrap_or("").contains("..") {
            return None;
        }
        // 单次剥离前导 `/`，避免把多余斜杠静默折叠掉。
        let trimmed = path.strip_prefix('/').unwrap_or(path);
        return Some(DeepLink::Web(format!("/{trimmed}")));
    }
    None
}

/// 合并两段待处理深链：`deferred`（旧）在前、`pending`（新）在后，去重后
/// 截断到 `max` 条并保留最新的（超出上限丢最旧）。
/// 重复项保留先出现的位置（`deferred` 侧优先）。
fn merge_pending_links(deferred: Vec<String>, pending: Vec<String>, max: usize) -> Vec<String> {
    let mut merged: Vec<String> = Vec::with_capacity(deferred.len() + pending.len());
    for uri in deferred.into_iter().chain(pending) {
        if !merged.iter().any(|existing| existing == &uri) {
            merged.push(uri);
        }
    }
    if merged.len() > max {
        merged.drain(..merged.len() - max);
    }
    merged
}

/// 把一条已校验的深链压入待处理队列，超过上限时丢弃最旧的。
/// 重复入队不刷新位置（保先出现）。
fn push_pending_deep_link(pending: &mut Vec<String>, uri: String) {
    let current = std::mem::take(pending);
    *pending = merge_pending_links(current, vec![uri], MAX_PENDING_DEEP_LINKS);
}

struct UiRefs {
    ctx: Arc<AppContext>,
    app: libadwaita::Application,
    window: libadwaita::ApplicationWindow,
    header: libadwaita::HeaderBar,
    toast_overlay: libadwaita::ToastOverlay,
    gate_stack: gtk4::Stack,
    main_stack: libadwaita::ViewStack,
    switcher: libadwaita::ViewSwitcher,
    login: LoginView,
    bot_tab: BotTab,
    web_holder: gtk4::Box,
    user_label: gtk4::Label,
    /// 顶部栏「退出登录」：只在主界面显示，登录页没有会话可退出（UX-218）。
    logout_button: gtk4::Button,
    error_banner: libadwaita::Banner,
    /// 出错时 banner 按钮当前是「详情」还是「关闭」（有结构化错误码/细节时走详情）。
    error_banner_shows_details: Cell<bool>,
    dismissed_error: RefCell<Option<String>>,
    /// 上一次已播报的错误文案，用于「banner 已显示但换成新错误」时仍能播报。
    last_announced_error: RefCell<Option<String>>,
    latest_tokens: RefCell<Option<TokenPair>>,
    web_tab: RefCell<Option<WebTab>>,
    in_main: Cell<bool>,
    /// 用户点过「取消」放弃自动恢复；只吞掉取消后迟到的启动恢复 `RestoreDone`
    /// （WebBridge 来源的永不吞，UX-216c）/ `TokensChanged`，下一次显式登录动作（`show_main`）清掉。
    restore_cancelled: Cell<bool>,
    sessions_loaded: Cell<bool>,
    current_user: RefCell<Option<LawyerUser>>,
    task_states: RefCell<HashMap<String, String>>,
    /// 当前未撤回的任务通知 id（按会话唯一），供登出时逐条撤回。
    active_notifications: RefCell<Vec<String>>,
    /// 登录/会话加载完成前收到的深链（或通知点击）原样排队，就绪后补处理。
    pending_deep_links: RefCell<Vec<String>>,
    draft_storage: Arc<dyn DraftStorage>,
    /// 主动态势提醒提示条（可忽略）：有可展示的 Nudge 才展开。
    nudge_banner: libadwaita::Banner,
    /// 本账号的防骚扰熔断器（墓碑 / 类别静音 / 连续忽略计数）。
    nudge_breaker: RefCell<NudgeCircuitBreaker>,
    /// 熔断器落盘所用的账号键（`NudgeCircuitBreakerStore` 口径）。
    nudge_account_key: RefCell<String>,
    /// 最近一次拉到的全部 Nudge（忽略一条后再从这里挑下一条，不重新请求）。
    nudge_candidates: RefCell<Vec<ProactiveNudge>>,
    /// 提示条当前展示的那条 Nudge（「忽略」按钮据此写墓碑）。
    nudge_shown: RefCell<Option<ProactiveNudge>>,
}

impl UiRefs {
    /// 顶部栏「主界面专属」控件显隐：进入主界面显示切换器与退出登录，
    /// 回登录页全部隐藏（UX-218 / UX-225）。
    fn set_header_chrome(&self, in_main: bool) {
        self.switcher.set_visible(in_main);
        self.logout_button.set_visible(in_main);
        self.header.set_title_widget(in_main.then_some(&self.switcher));
    }

    fn show_main(&self) {
        // 进入主界面即视为已经过显式登录路径（表单登录 / Web 登录 / tokenUpdate），
        // 「取消恢复」语义到此结束，后续事件不再被吞（UX-216b）。
        // 显式登录后标志被清掉，迟到的启动恢复失败结果（`user=None`）由
        // `handle_ui_event` 里的 `in_main` 兜底守卫丢弃（UX-216c）。
        self.restore_cancelled.set(false);
        self.in_main.set(true);
        self.gate_stack.set_visible_child_name("main");
        self.set_header_chrome(true);
        // 进入主界面后补处理登录期间排队的深链（会话未加载完的会留在队列里）。
        drain_pending_deep_links(self);
    }

    /// 启动配置告警（C-03/C-05）：环境变量/历史地址非法被忽略或 Web 地址被 fail-closed 时，
    /// 在登录页显式提示，不静默回落。
    fn startup_issue_message(&self) -> Option<String> {
        let settings = self.ctx.settings.borrow();
        let mut parts: Vec<String> = Vec::new();
        if let Some(issue) = settings.api_base_issue.as_deref() {
            parts.push(format!("{issue}（已使用 {}）", settings.api_base_url));
        }
        if let Some(issue) = settings.web_url_issue.as_deref() {
            parts.push(format!("Web 地址无效：{issue}"));
        }
        (!parts.is_empty()).then(|| parts.join("；"))
    }

    fn show_login(&self, error: Option<&str>) {
        self.in_main.set(false);
        self.gate_stack.set_visible_child_name("login");
        self.set_header_chrome(false);
        self.user_label.set_visible(false);
        self.user_label.set_text("");
        self.error_banner.set_revealed(false);
        self.login.set_busy(false);
        self.login.set_error(error);
    }

    /// 取消登录状态恢复（UX-216）：切回登录页并提示可重新登录。
    ///
    /// 恢复任务无句柄可 abort，迟到的 `RestoreDone` / `TokensChanged` 在 `handle_ui_event` 里
    /// 按显式标志 `restore_cancelled` 丢弃，不会把刚取消的登录状态又拉回来。
    fn cancel_restore(&self) {
        // 先立标志再切页：切页后紧接到达的迟到事件必须被吞。
        self.restore_cancelled.set(true);
        self.show_login(Some(CANCEL_RESTORE_MESSAGE));
        // 取消按钮随 `loading` 页一起被隐藏，键盘焦点会落在窗口上：回落到用户名框。
        self.login.focus_first();
        // 错误标签的文案变化读屏不会主动播报，补一次 Medium 状态播报。
        crate::a11y::announce_status(
            &self.login.root,
            CANCEL_RESTORE_MESSAGE,
            gtk4::AccessibleAnnouncementPriority::Medium,
        );
    }

    fn show_toast(&self, message: &str) {
        let trimmed = message.trim();
        if trimmed.is_empty() {
            return;
        }
        let toast = libadwaita::Toast::new(trimmed);
        toast.set_timeout(4);
        self.toast_overlay.add_toast(toast);
        // Toast 不抢焦点，补一次读屏播报。
        crate::a11y::announce_status(
            &self.toast_overlay,
            trimmed,
            gtk4::AccessibleAnnouncementPriority::Medium,
        );
    }

    /// 带动作按钮的 toast：点击按钮执行 `cb`（如归档后的「撤销」）。
    ///
    /// 播报串只说『可点』，不假定按钮语义是撤销。
    fn show_toast_with_action(&self, message: &str, button_label: &str, cb: impl Fn() + 'static) {
        let trimmed = message.trim();
        if trimmed.is_empty() {
            return;
        }
        let toast = libadwaita::Toast::new(trimmed);
        // 留出 5 秒供用户决定是否撤销。
        toast.set_timeout(5);
        toast.set_button_label(Some(button_label));
        toast.connect_button_clicked(move |_| cb());
        self.toast_overlay.add_toast(toast);
        // Toast 不抢焦点，补一次读屏播报；带动作时要念出按钮，否则读屏用户不知道有动作入口。
        let announcement = format!("{trimmed}，可点「{button_label}」");
        crate::a11y::announce_status(
            &self.toast_overlay,
            &announcement,
            gtk4::AccessibleAnnouncementPriority::Medium,
        );
    }

    fn on_logged_out(&self) {
        self.sessions_loaded.set(false);
        self.current_user.replace(None);
        // 上一个账号的提醒不能留在下个账号的界面上。
        self.nudge_candidates.borrow_mut().clear();
        self.nudge_shown.replace(None);
        self.nudge_breaker.replace(NudgeCircuitBreaker::new());
        self.nudge_account_key.borrow_mut().clear();
        self.nudge_banner.set_revealed(false);
        self.task_states.borrow_mut().clear();
        // 登出后队列里的深链（含上个账号的通知点击）一律作废，避免跨账号跳转。
        self.pending_deep_links.borrow_mut().clear();
        self.withdraw_notifications();
        self.ctx
            .store
            .configure_account(AccountNamespace::temporary(), None);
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

    /// 撤回任务通知：先把 store 里已知会话的通知 id 并入活跃表，
    /// 覆盖上一次进程运行残留（仍在通知中心）的通知，再逐条撤回并清空表。
    ///
    /// 依赖前提：必须在 `store.sessions()` 被清空之前调用（当前唯一清理点
    /// `Store::invalidate()` 尚未接入登出路径，UX-104c）。
    fn withdraw_notifications(&self) {
        // 先 take 出来清空活跃表，避免后续取会话列表时全程持着 RefMut。
        let active_now = std::mem::take(&mut *self.active_notifications.borrow_mut());
        let derived: Vec<String> = self
            .ctx
            .store
            .sessions()
            .iter()
            .map(|session| task_notification_id(&session.session_id))
            .collect();
        let merged = merge_notification_ids(&active_now, &derived);
        for id in &merged {
            gio::prelude::ApplicationExt::withdraw_notification(&self.app, id);
        }
    }

    fn set_user(&self, user: Option<&LawyerUser>) {
        let Some(user) = user else {
            self.user_label.set_visible(false);
            self.user_label.set_text("");
            return;
        };
        let display = user_display(user);
        self.user_label.set_text(&display);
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
        // C-05 fail-closed：启动校验失败的 Web 地址不创建 WebView、不写 token cookie，
        // 只显示原因（与 Apple `WebConfigurationErrorView` 同口径）。
        let web_issue = self.ctx.settings.borrow().web_url_issue.clone();
        if let Some(issue) = web_issue {
            let label = gtk4::Label::new(Some(&format!(
                "Web 地址配置无效：{issue}\n请在设置 → 服务器地址中修正 Web 地址后重启。"
            )));
            label.add_css_class("error");
            label.set_wrap(true);
            label.set_justify(gtk4::Justification::Center);
            label.set_halign(Align::Center);
            label.set_valign(Align::Center);
            self.web_holder.append(&label);
            return;
        }
        let Ok(web_url) = url::Url::parse(&self.ctx.web_url) else {
            let label = gtk4::Label::new(Some("Web 地址配置无效：请在设置 → 服务器地址中修正 Web 地址后重启。"));
            label.add_css_class("error");
            label.set_wrap(true);
            label.set_justify(gtk4::Justification::Center);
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
        tracing::info!(user_id = ?user.id, "authenticated user");
        // Wire encrypted per-account persistent draft storage on login.
        let namespace = AccountNamespace::new(&self.ctx.api_base, user.id, None);
        self.ctx
            .store
            .configure_account(namespace, Some(self.draft_storage.clone()));

        self.current_user.replace(Some(user.clone()));
        self.set_user(Some(user));
        self.show_main();
        self.ensure_sessions_loaded();
        self.apply_web_tokens_if_any();
        self.bot_tab.set_account(&user.username, &user_display(user));
        self.ctx.refresh_scope_options();
        self.ctx.refresh_backends();
        // 主动态势提醒：按账号加载熔断器（上一个账号的墓碑 / 静音不串到新账号），
        // 再拉一次提醒（零定时器：登录 / 恢复 / token 刷新后各拉一次）。
        let account_key = user.username.clone();
        self.nudge_account_key.borrow_mut().clone_from(&account_key);
        self.nudge_breaker
            .replace(load_nudge_breaker(&account_key));
        self.nudge_candidates.borrow_mut().clear();
        self.nudge_shown.replace(None);
        self.nudge_banner.set_revealed(false);
        self.ctx.refresh_nudges();
        let store = self.ctx.store.clone();
        self.ctx.runtime.spawn(async move {
            store.load_pending().await;
            store.load_skills().await;
        });
    }

    // MARK: - 主动态势提醒（MAC-21）

    /// 应用一次提醒拉取结果：记下全部候选，再挑最高严重度那条展开提示条。
    fn apply_nudges(&self, nudges: Vec<ProactiveNudge>) {
        self.nudge_candidates.replace(nudges);
        self.refresh_nudge_banner();
    }

    /// 按当前熔断器选一条可展示的 Nudge 上横幅；一条都不剩时收起。
    fn refresh_nudge_banner(&self) {
        let next = {
            let candidates = self.nudge_candidates.borrow();
            let breaker = self.nudge_breaker.borrow();
            highest_severity_nudge(&candidates, &breaker).cloned()
        };
        self.nudge_shown.replace(next.clone());
        match next {
            Some(nudge) => {
                let text = nudge_banner_text(&nudge);
                if self.nudge_banner.title().as_str() != text.as_str() {
                    self.nudge_banner.set_title(&text);
                }
                self.nudge_banner.set_revealed(true);
            }
            None => self.nudge_banner.set_revealed(false),
        }
    }

    /// 「忽略」：给当前这条写永久墓碑（同类连续 3 次自动静音该类别），落盘后换下一条。
    ///
    /// 不重新请求：还没展示的同批候选就在 `nudge_candidates` 里，直接选下一条。
    fn ignore_current_nudge(&self) {
        let Some(nudge) = self.nudge_shown.borrow().clone() else {
            return;
        };
        let outcome = {
            let mut breaker = self.nudge_breaker.borrow_mut();
            let outcome = breaker.ignore(&nudge);
            persist_nudge_breaker(&self.nudge_account_key.borrow(), &breaker);
            outcome
        };
        if let Some(hint) = outcome.mute_hint_text() {
            self.show_toast(hint);
        }
        self.refresh_nudge_banner();
    }

    fn refresh_error_banner(&self) {
        let error = self.ctx.store.last_error().filter(|value| !value.is_empty());
        let dismissed = self.dismissed_error.borrow().clone();
        // 有结构化错误码/细节时，banner 按钮改成「详情」（弹窗里再关闭）；否则一键关闭。
        let has_details = self.ctx.store.last_error_code().is_some()
            || self.ctx.store.last_error_detail().is_some();
        // 每次 store 事件都会 refresh，只在模式变化时改按钮文案，避免无意义的属性通知。
        if self.error_banner_shows_details.replace(has_details) != has_details {
            self.error_banner
                .set_button_label(Some(if has_details { "详情" } else { "关闭" }));
        }
        match error {
            Some(message) if Some(&message) != dismissed.as_ref() => {
                let was_revealed = self.error_banner.is_revealed();
                self.error_banner.set_title(&message);
                self.error_banner.set_revealed(true);
                // banner 由隐藏变显示，或显示中但错误文案换了新的，都要播报；
                // 同一条错误重复 refresh 不重复打扰。
                let announced = self.last_announced_error.borrow().clone();
                if !was_revealed || announced.as_deref() != Some(message.as_str()) {
                    // 带「详情」按钮时把入口一并念出，读屏用户才知道 Tab 一次就能进详情；
                    // 去重仍按原始文案比对。
                    let spoken = if has_details {
                        format!("{message}，按「详情」查看错误详情")
                    } else {
                        message.clone()
                    };
                    crate::a11y::announce_status(
                        &self.error_banner,
                        &spoken,
                        gtk4::AccessibleAnnouncementPriority::High,
                    );
                    self.last_announced_error.replace(Some(message));
                }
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

    /// 打开错误详情对话框：展示结构化错误码/范围/脱敏细节与日志目录，可复制；
    /// 对话框的「关闭」回调需要回到 `UiRefs` 上关掉 banner，因此收 `&Rc<Self>`。
    fn open_error_details(self: &Rc<Self>) {
        let summary = self
            .ctx
            .store
            .last_error()
            .filter(|value| !value.is_empty())
            .unwrap_or_else(|| "请求失败".to_string());
        // 错误码/范围来自服务端 error frame 的协议枚举值：只做长度截断，
        // 不走敏感词黑名单（否则 `session_not_found` 这类真实码会被整段抹掉）。
        let code = self
            .ctx
            .store
            .last_error_code()
            .map(|value| dialogs::truncate_error_field(&value))
            .filter(|value| !value.is_empty());
        let scope = self
            .ctx
            .store
            .last_error_scope()
            .map(|value| dialogs::truncate_error_field(&value))
            .filter(|value| !value.is_empty());
        // 细节可能是原始 JSON：进 UI 前先截断并剔除敏感字段。
        let detail = self
            .ctx
            .store
            .last_error_detail()
            .map(|value| dialogs::sanitize_error_detail(&value.to_string()))
            .filter(|value| !value.is_empty());
        let logs_dir = crate::logging::state_dir().map(|path| path.to_string_lossy().into_owned());
        let weak = Rc::downgrade(self);
        dialogs::error_details_dialog(
            Some(self.window.clone().upcast::<gtk4::Widget>()),
            &summary,
            code.as_deref(),
            scope.as_deref(),
            detail.as_deref(),
            logs_dir.as_deref(),
            move || {
                if let Some(ui) = weak.upgrade() {
                    ui.dismiss_error();
                }
            },
        );
    }

    /// Notify when a background task reaches a terminal state. Notifications use
    /// generic text only, never a case name, and click through to the session.
    fn observe_task_states(&self) {
        if !self.in_main.get() || !self.ctx.settings.borrow().notifications_enabled {
            self.task_states.borrow_mut().clear();
            return;
        }
        let sessions = self.ctx.store.sessions();
        let mut states = self.task_states.borrow_mut();
        let mut terminal: Option<(&'static str, String, bool)> = None;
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
                "succeeded"
                    | "success"
                    | "completed"
                    | "done"
                    | "failed"
                    | "error"
                    | "cancelled"
                    | "canceled"
            );
            if let Some(previous) = previous {
                let previous_terminal = matches!(
                    previous.as_str(),
                    "succeeded"
                        | "success"
                        | "completed"
                        | "done"
                        | "failed"
                        | "error"
                        | "cancelled"
                        | "canceled"
                );
                if is_terminal && !previous_terminal {
                    // 失败类终态用高优先级，否则保持普通优先级。
                    let (title, high_priority) = match normalized.as_str() {
                        "succeeded" | "success" | "completed" | "done" => ("后台任务已完成", false),
                        "failed" | "error" => ("后台任务失败", true),
                        _ => ("后台任务已取消", false),
                    };
                    terminal = Some((title, session.session_id.clone(), high_priority));
                }
            }
            states.insert(session.session_id.clone(), normalized);
        }
        drop(states);
        if let Some((title, session_id, high_priority)) = terminal {
            self.send_task_notification(title, &session_id, high_priority);
        }
    }

    /// 发送任务终态通知：id 按会话唯一（并发任务互不覆盖），带「查看」按钮，
    /// 失败任务抬高优先级，并登记 id 以便登出时撤回。
    fn send_task_notification(&self, title: &str, session_id: &str, high_priority: bool) {
        let notification = gio::Notification::new(title);
        notification.set_body(Some("点击打开法穿SI Copilot 查看结果"));
        notification.set_default_action_and_target_value(
            "app.focus-session",
            Some(&session_id.to_variant()),
        );
        notification.add_button_with_target_value(
            "查看",
            "app.focus-session",
            Some(&session_id.to_variant()),
        );
        if high_priority {
            notification.set_priority(gio::NotificationPriority::High);
        }
        let id = task_notification_id(session_id);
        {
            let mut active = self.active_notifications.borrow_mut();
            if !active.iter().any(|existing| existing == &id) {
                active.push(id.clone());
            }
        }
        gio::prelude::ApplicationExt::send_notification(&self.app, Some(&id), &notification);
    }

    /// 应用一条已通过白名单校验的深链：呈现窗口并切到目标会话 / Web 路径。
    fn apply_deep_link(&self, link: &DeepLink) {
        self.window.present();
        match link {
            DeepLink::Session(id) => {
                self.main_stack.set_visible_child_name("bot");
                self.bot_tab.select_session_by_id(id);
            }
            DeepLink::Web(path) => {
                self.main_stack.set_visible_child_name("web");
                self.ensure_web_tab();
                if let Some(web_tab) = self.web_tab.borrow().as_ref() {
                    web_tab.navigate_path(path);
                }
            }
        }
    }

    /// 处理 `fachuan://` 深链：校验失败丢弃；主界面未就绪时先排队。
    fn handle_deep_link(&self, uri: &str) {
        let Some(link) = parse_deep_link(uri) else {
            tracing::warn!("忽略无效的 fachuan:// 深链");
            return;
        };
        if !self.in_main.get() {
            push_pending_deep_link(&mut self.pending_deep_links.borrow_mut(), uri.to_string());
            return;
        }
        self.apply_deep_link(&link);
    }
}

/// 在主界面/会话列表就绪后补处理排队深链。会话尚不在列表里的条目留在队列，
/// 等下一次 `StoreEvent::Sessions` 再 drain，避免 `select_session_by_id` 落空。
fn drain_pending_deep_links(ui: &UiRefs) {
    if !ui.in_main.get() {
        return;
    }
    let queued: Vec<String> = ui.pending_deep_links.borrow_mut().drain(..).collect();
    if queued.is_empty() {
        return;
    }
    let sessions = ui.ctx.store.sessions();
    let mut deferred: Vec<String> = Vec::new();
    for uri in queued {
        let Some(link) = parse_deep_link(&uri) else {
            continue;
        };
        if let DeepLink::Session(id) = &link {
            if !sessions.iter().any(|session| &session.session_id == id) {
                deferred.push(uri);
                continue;
            }
        }
        ui.apply_deep_link(&link);
    }
    if !deferred.is_empty() {
        // 尚未就绪的旧条目放回队首；处理期间新入队的条目排在后面（超出上限丢最旧）。
        let mut pending = ui.pending_deep_links.borrow_mut();
        let queued_after = std::mem::take(&mut *pending);
        *pending = merge_pending_links(deferred, queued_after, MAX_PENDING_DEEP_LINKS);
    }
}

/// 打开全局命令面板（Ctrl+P）：输入快照由 Bot 页现算，三个回调只做导航。
fn open_command_palette_for_ui(ui: &Rc<UiRefs>) {
    let inputs = ui.bot_tab.palette_inputs();
    let callbacks = Rc::new(command_palette::PaletteCallbacks {
        on_select_session: {
            let weak = Rc::downgrade(ui);
            Rc::new(move |session_id: String| {
                if let Some(ui) = weak.upgrade() {
                    ui.main_stack.set_visible_child_name("bot");
                    ui.bot_tab.select_session_by_id(&session_id);
                }
            })
        },
        on_pick_scope: {
            let weak = Rc::downgrade(ui);
            Rc::new(move |option: ScopeOption| {
                let Some(ui) = weak.upgrade() else {
                    return;
                };
                // 无法解析成归属的选项不静默吞掉：给一句 toast，面板不替用户猜归属。
                match crate::parity::scope_from_option(&option) {
                    Some(scope) => {
                        ui.main_stack.set_visible_child_name("bot");
                        ui.bot_tab.new_draft_in_scope(scope);
                    }
                    None => ui.show_toast("该条目没有可用的归属，无法新建会话"),
                }
            })
        },
        on_action: {
            let weak = Rc::downgrade(ui);
            Rc::new(move |action: command_palette::PaletteAction| {
                let Some(ui) = weak.upgrade() else {
                    return;
                };
                use command_palette::PaletteAction;
                match action {
                    PaletteAction::NewSessionInScope => {
                        ui.main_stack.set_visible_child_name("bot");
                        ui.bot_tab.new_draft_in_current_scope();
                    }
                    PaletteAction::OpenTaskCenter => ui.bot_tab.open_task_center(),
                    PaletteAction::OpenMaterials => {
                        ui.main_stack.set_visible_child_name("bot");
                        ui.bot_tab.open_materials();
                    }
                    PaletteAction::OpenSettings => open_settings_for_ui(&ui),
                    PaletteAction::ShowShortcuts => dialogs::open_shortcuts_dialog(&ui.window),
                }
            })
        },
    });
    command_palette::open_command_palette(&ui.window, inputs, callbacks);
}

fn open_settings_for_ui(ui: &Rc<UiRefs>) {
    let window = ui.window.clone();
    let ctx = ui.ctx.clone();
    let weak = Rc::downgrade(ui);
    // 「立即重启」前也要先把输入框文本同步进 store（与关窗路径 `bot_tab.flush_drafts()` 一致）。
    let weak_before_restart = Rc::downgrade(ui);
    dialogs::open_settings_dialog(
        &window,
        &ctx,
        move || {
            if let Some(ui) = weak.upgrade() {
                ui.bot_tab.refresh_backends();
            }
        },
        move || {
            if let Some(ui) = weak_before_restart.upgrade() {
                ui.bot_tab.flush_drafts();
            }
        },
    );
}

/// 执行窗口级快捷键动作：键位解析在 `actions`，这里只落到 UI 副作用上。
fn dispatch_action(ui: &Rc<UiRefs>, action: actions::AppAction) {
    use actions::AppAction;
    match action {
        AppAction::NewDraft => {
            ui.main_stack.set_visible_child_name("bot");
            ui.bot_tab.new_draft_in_current_scope();
        }
        AppAction::FocusSearch => {
            ui.main_stack.set_visible_child_name("bot");
            ui.bot_tab.focus_search();
        }
        AppAction::ToggleSidebar => {
            ui.main_stack.set_visible_child_name("bot");
            ui.bot_tab.toggle_sidebar();
        }
        AppAction::ShowBot => {
            ui.main_stack.set_visible_child_name("bot");
        }
        AppAction::ShowWeb => {
            ui.main_stack.set_visible_child_name("web");
            ui.ensure_web_tab();
        }
        AppAction::ReloadWeb => with_web_tab(ui, |web_tab| web_tab.reload()),
        AppAction::WebBack => with_web_tab(ui, |web_tab| web_tab.go_back()),
        AppAction::WebForward => with_web_tab(ui, |web_tab| web_tab.go_forward()),
        AppAction::OpenCommandPalette => open_command_palette_for_ui(ui),
        AppAction::OpenSettings => open_settings_for_ui(ui),
        AppAction::ShowShortcuts => dialogs::open_shortcuts_dialog(&ui.window),
        action @ (AppAction::TextScaleUp | AppAction::TextScaleDown | AppAction::TextScaleReset) => {
            let current = ui.ctx.settings.borrow().text_scale;
            if let Some(next) = text_scale_for_action(action, current) {
                apply_text_scale(ui, next);
            }
        }
        AppAction::Quit => ui.window.close(),
    }
}

/// 字号快捷键 → 目标倍率（纯函数，便于单测）：放大 / 缩小各步进 0.1，恢复默认回到 100%。
///
/// 与设置页 −/+ 按钮共用 `text_scale::stepped`，保证键位与按钮不会各自漂移（对齐 macOS
/// `FachuanCommands` 的 ⌘+ / ⌘− / ⌘0）。非字号动作返回 `None`。
fn text_scale_for_action(action: actions::AppAction, current: f64) -> Option<f64> {
    use crate::settings::text_scale;
    match action {
        actions::AppAction::TextScaleUp => Some(text_scale::stepped(current, text_scale::STEP)),
        actions::AppAction::TextScaleDown => Some(text_scale::stepped(current, -text_scale::STEP)),
        actions::AppAction::TextScaleReset => Some(text_scale::DEFAULT),
        _ => None,
    }
}

/// 把字号快捷键的结果落到全应用（与设置页同一套副作用）：
/// 入界 → 落盘 → 重建样式表（即时生效）→ toast 带上百分比（`show_toast` 同时做读屏播报）。
fn apply_text_scale(ui: &Rc<UiRefs>, requested: f64) {
    use crate::settings::text_scale;
    let next = text_scale::clamped(requested);
    {
        let mut settings = ui.ctx.settings.borrow_mut();
        settings.text_scale = next;
        settings.save();
    }
    crate::theme::install_with_scale(next);
    ui.show_toast(&format!("界面字号 {}%", text_scale::percent(next)));
}

/// 切到 Web 页、按需建好 Web tab，再把动作交给 WebView（刷新 / 后退 / 前进）。
fn with_web_tab(ui: &Rc<UiRefs>, action: impl FnOnce(&WebTab)) {
    ui.main_stack.set_visible_child_name("web");
    ui.ensure_web_tab();
    if let Some(web_tab) = ui.web_tab.borrow().as_ref() {
        action(web_tab);
    }
}

/// 离线提示条文案：标题与 a11y 播报复用同一句，保证读屏听到的与看到的一致。
/// 仓内没有自动重连，故不说「恢复后会自动重连」，只说已输入内容不丢。
const OFFLINE_NOTICE: &str = "网络不可用：已输入的内容不会丢失，恢复后可重新发送";

// MARK: - 主动态势提醒（MAC-21）纯值部分

/// 熔断器落盘文件名：`$XDG_STATE_HOME/top.xlaw.fachuan/nudge_breaker.json`（0600）。
const NUDGE_BREAKER_FILE: &str = "nudge_breaker.json";
/// 提示条正文最多展示的字数（超长截断加省略号）。
const NUDGE_BODY_MAX_CHARS: usize = 48;

/// 选出当前应当展示的最高严重度 Nudge：同等严重度取列表里先出现的那条；
/// 隐私锁 / 已墓碑 key / 已静音类别一律跳过（判断全部交给 `NudgeCircuitBreaker::should_present`）。
fn highest_severity_nudge<'a>(
    nudges: &'a [ProactiveNudge],
    breaker: &NudgeCircuitBreaker,
) -> Option<&'a ProactiveNudge> {
    let mut best: Option<&ProactiveNudge> = None;
    for nudge in nudges {
        if !breaker.should_present(nudge) {
            continue;
        }
        let replace = match best {
            Some(current) => nudge.severity.rank() > current.severity.rank(),
            None => true,
        };
        if replace {
            best = Some(nudge);
        }
    }
    best
}

/// 提示条文案：「[高] 补正材料：缺一份主体资格证明」（严重度 + 标题 + 正文，正文超长截断）。
fn nudge_banner_text(nudge: &ProactiveNudge) -> String {
    let body = nudge.body.trim();
    if body.is_empty() {
        return format!("[{}] {}", nudge.severity.title(), nudge.title);
    }
    let body = if body.chars().count() <= NUDGE_BODY_MAX_CHARS {
        body.to_string()
    } else {
        let mut short: String = body.chars().take(NUDGE_BODY_MAX_CHARS).collect();
        short.push('…');
        short
    };
    format!("[{}] {}：{}", nudge.severity.title(), nudge.title, body)
}

/// 从落盘 JSON 里取出某账号的熔断器：缺条目 / 坏 JSON 一律回落空熔断器，不报错。
fn breaker_from_store_json(json: &str, account_key: &str) -> NudgeCircuitBreaker {
    let store = NudgeCircuitBreakerStore::new(account_key);
    let Ok(map) = serde_json::from_str::<serde_json::Map<String, serde_json::Value>>(json) else {
        return NudgeCircuitBreaker::new();
    };
    match map.get(&store.storage_key()) {
        Some(value) => store.load_json(&value.to_string()),
        None => NudgeCircuitBreaker::new(),
    }
}

/// 把某账号的熔断器合并进落盘 JSON 文本：保留其他账号的条目（跳账号不互盖）。
fn breaker_into_store_json(json: &str, account_key: &str, breaker: &NudgeCircuitBreaker) -> String {
    let store = NudgeCircuitBreakerStore::new(account_key);
    let mut map = serde_json::from_str::<serde_json::Map<String, serde_json::Value>>(json)
        .unwrap_or_default();
    let value = serde_json::from_str::<serde_json::Value>(&store.save_json(breaker))
        .unwrap_or_else(|_| serde_json::Value::Object(serde_json::Map::new()));
    map.insert(store.storage_key(), value);
    serde_json::Value::Object(map).to_string()
}

fn nudge_breaker_path() -> Option<std::path::PathBuf> {
    crate::logging::state_dir().map(|dir| dir.join(NUDGE_BREAKER_FILE))
}

fn load_nudge_breaker(account_key: &str) -> NudgeCircuitBreaker {
    let Some(path) = nudge_breaker_path() else {
        return NudgeCircuitBreaker::new();
    };
    let json = std::fs::read_to_string(path).unwrap_or_default();
    breaker_from_store_json(&json, account_key)
}

/// 落盘熔断器（0600）：内含已忽略的 dedupe key，不能给同机其它用户读。
fn persist_nudge_breaker(account_key: &str, breaker: &NudgeCircuitBreaker) {
    let Some(path) = nudge_breaker_path() else {
        return;
    };
    let existing = std::fs::read_to_string(&path).unwrap_or_default();
    let text = breaker_into_store_json(&existing, account_key, breaker);
    if let Err(error) = write_private_file(&path, &text) {
        tracing::warn!(error = %error, "主动态势提醒熔断器落盘失败");
    }
}

fn write_private_file(path: &std::path::Path, text: &str) -> std::io::Result<()> {
    use std::io::Write;
    use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let mut file = std::fs::OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .mode(0o600)
        .open(path)?;
    // 已存在的文件 `mode(0o600)` 不生效：显式再收一次权限。
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o600))?;
    file.write_all(text.as_bytes())
}

fn build_window(app: &libadwaita::Application, ctx: Arc<AppContext>) {
    let window = libadwaita::ApplicationWindow::new(app);
    window.set_title(Some("法穿SI Copilot"));
    // 会话开始就把「未正常退出」落盘：进程被强杀 / 崩溃时该标记停留在 false。
    {
        let mut settings = ctx.settings.borrow_mut();
        settings.clean_shutdown = false;
        settings.save();
    }
    {
        let settings = ctx.settings.borrow();
        window.set_default_size(settings.window_width, settings.window_height);
        if settings.window_maximized {
            window.maximize();
        }
    }
    window.set_size_request(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT);

    let header = libadwaita::HeaderBar::new();
    let switcher = libadwaita::ViewSwitcher::new();
    switcher.set_policy(libadwaita::ViewSwitcherPolicy::Wide);
    switcher.set_visible(false);

    let user_label = gtk4::Label::new(None);
    user_label.add_css_class("dim-label");
    user_label.set_margin_end(8);
    user_label.set_visible(false);

    let logout_button = gtk4::Button::with_label("退出登录");
    logout_button.add_css_class("flat");
    // 首屏是 loading，随后是 login 或 main：显式先隐藏，避免 loading/login 期间闪出（UX-218）。
    logout_button.set_visible(false);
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

    // 离线提示条：纯展示不阻断发送；无按钮，恢复联网后自动收起。
    let offline_banner = libadwaita::Banner::new(OFFLINE_NOTICE);
    offline_banner.set_revealed(false);
    {
        let monitor = gio::NetworkMonitor::default();
        offline_banner.set_revealed(!monitor.is_network_available());
        // 回调只持弱引用：网络变化信号不该把 banner 拖过窗口的生命周期。
        let weak_banner = offline_banner.downgrade();
        monitor.connect_network_changed(move |_, available| {
            let Some(banner) = weak_banner.upgrade() else {
                return;
            };
            let revealed = !available;
            // 连通性未翻转（如 WiFi A→B）时 banner 显隐不变，不重复播报。
            if banner.is_revealed() == revealed {
                return;
            }
            banner.set_revealed(revealed);
            crate::a11y::announce_status(
                &banner,
                if available {
                    "网络已恢复"
                } else {
                    OFFLINE_NOTICE
                },
                gtk4::AccessibleAnnouncementPriority::Medium,
            );
        });
    }

    // 主动态势提醒提示条：默认收起，只有拉到可展示的 Nudge 才展开；「忽略」写墓碑。
    let nudge_banner = libadwaita::Banner::new("");
    nudge_banner.set_button_label(Some("忽略"));
    nudge_banner.set_revealed(false);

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
    // spinner 保持占位不隐藏，避免 200ms 时 loading 文案跳动；只延迟 start()：
    // 未 start 的 Spinner 在 pause 态不绘制圆弧，占位但视觉空白，快路径仍不闪（UX-217b）。
    let loading_label = gtk4::Label::new(Some("正在恢复登录状态…"));
    // 恢复登录可能卡在慢网络/挂住的 keyring 上，给一个退路（UX-216）。
    let cancel_restore_button = gtk4::Button::with_label("取消");
    cancel_restore_button.add_css_class("flat");
    cancel_restore_button.set_halign(Align::Center);
    // 调试登录（`dev_login`）走 `LoginDone`，取消按钮无意义，只在真实恢复路径上显示。
    cancel_restore_button.set_visible(ctx.dev_login.is_none());
    loading_box.append(&loading_spinner);
    loading_box.append(&loading_label);
    loading_box.append(&cancel_restore_button);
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

    // Main Bot / Web AdwViewStack.
    let bot_tab = BotTab::new(&window, ctx.clone());

    // 窄窗自适应（UX-210）：≤ 700sp 时把 OverlaySplitView 切到 collapsed（侧栏变覆盖层），
    // 不改变 settings.sidebar_visible 偏好。AdwApplicationWindow::add_breakpoint 为 libadwaita 1.4 API
    // （本仓 v1_5 已启用）。
    if let Ok(condition) = libadwaita::BreakpointCondition::parse(&format!(
        "max-width: {}sp",
        crate::settings::NARROW_BREAKPOINT_WIDTH
    )) {
        let breakpoint = libadwaita::Breakpoint::new(condition);
        // `add_setters` 是 libadwaita-rs 对手写 `add_setter(&obj, prop, Some(&value.to_value()))` 的便捷封装。
        breakpoint.add_setters(&[(&bot_tab.root, "collapsed", true)]);
        window.add_breakpoint(breakpoint);
    } else {
        // 常量固定为 `max-width: <N>sp`，正常不会失败；将来改格式写错时在发布构建也能观测（UX-210c）。
        tracing::warn!("NARROW_BREAKPOINT_WIDTH 生成的断点条件不可解析，窄窗自动折叠未启用");
    }
    let main_stack = libadwaita::ViewStack::new();
    main_stack.add_titled_with_icon(
        &bot_tab.root,
        Some("bot"),
        "Bot",
        "chat-message-new-symbolic",
    );

    let web_holder = gtk4::Box::new(Orientation::Vertical, 0);
    web_holder.set_hexpand(true);
    web_holder.set_vexpand(true);
    main_stack.add_titled_with_icon(
        &web_holder,
        Some("web"),
        "Web",
        "web-browser-symbolic",
    );

    gate_stack.add_named(&main_stack, Some("main"));
    switcher.set_stack(Some(&main_stack));

    // Properly mount both the HeaderBar and Error Banner into ToolbarView,
    // wrapped in a ToastOverlay so user notices always appear cleanly.
    let toolbar_view = libadwaita::ToolbarView::new();
    toolbar_view.add_top_bar(&header);
    toolbar_view.add_top_bar(&error_banner);
    toolbar_view.add_top_bar(&offline_banner);
    toolbar_view.add_top_bar(&nudge_banner);
    toolbar_view.set_content(Some(&gate_stack));

    let toast_overlay = libadwaita::ToastOverlay::new();
    toast_overlay.set_child(Some(&toolbar_view));
    window.set_content(Some(&toast_overlay));

    let draft_storage: Arc<dyn DraftStorage> = ResilientDraftStorage::new(ctx.ui_tx.clone());

    let ui = Rc::new(UiRefs {
        ctx: ctx.clone(),
        app: app.clone(),
        window: window.clone(),
        header: header.clone(),
        toast_overlay,
        gate_stack,
        main_stack,
        switcher,
        login: login_view,
        bot_tab,
        web_holder,
        user_label,
        logout_button,
        error_banner: error_banner.clone(),
        error_banner_shows_details: Cell::new(false),
        nudge_banner: nudge_banner.clone(),
        nudge_breaker: RefCell::new(NudgeCircuitBreaker::new()),
        nudge_account_key: RefCell::new(String::new()),
        nudge_candidates: RefCell::new(Vec::new()),
        nudge_shown: RefCell::new(None),
        dismissed_error: RefCell::new(None),
        last_announced_error: RefCell::new(None),
        latest_tokens: RefCell::new(None),
        web_tab: RefCell::new(None),
        in_main: Cell::new(false),
        restore_cancelled: Cell::new(false),
        sessions_loaded: Cell::new(false),
        current_user: RefCell::new(None),
        task_states: RefCell::new(HashMap::new()),
        active_notifications: RefCell::new(Vec::new()),
        pending_deep_links: RefCell::new(Vec::new()),
        draft_storage,
    });

    // Save window size/maximized state and flush drafts cleanly on close.
    {
        let weak = Rc::downgrade(&ui);
        window.connect_close_request(move |win| {
            if let Some(ui) = weak.upgrade() {
                ui.bot_tab.flush_drafts();
                let mut settings = ui.ctx.settings.borrow_mut();
                let maximized = win.is_maximized();
                settings.window_maximized = maximized;
                if !maximized {
                    let (w, h) = win.default_size();
                    if w >= MIN_WINDOW_WIDTH {
                        settings.window_width = w;
                    }
                    if h >= MIN_WINDOW_HEIGHT {
                        settings.window_height = h;
                    }
                }
                // 窗口正常关闭：补上 clean_shutdown 标记后只写一次盘。
                settings.clean_shutdown = true;
                settings.save();
            }
            glib::Propagation::Proceed
        });
    }

    // Header menu actions.
    {
        let weak = Rc::downgrade(&ui);
        dialogs::install_header_menu(&header, move |action| {
            let Some(ui) = weak.upgrade() else {
                return;
            };
            match action {
                dialogs::HeaderMenuAction::OpenSettings => open_settings_for_ui(&ui),
                dialogs::HeaderMenuAction::OpenTaskCenter => ui.bot_tab.open_task_center(),
                dialogs::HeaderMenuAction::OpenSkills => ui.bot_tab.open_skill_drawer(),
                dialogs::HeaderMenuAction::OpenUsage => ui.bot_tab.open_usage(),
                dialogs::HeaderMenuAction::OpenShortcuts => {
                    dialogs::open_shortcuts_dialog(&ui.window)
                }
                dialogs::HeaderMenuAction::OpenLogs => crate::log_view::open_log_dialog(&ui.window),
                dialogs::HeaderMenuAction::OpenAbout => dialogs::open_about_dialog(&ui.window),
            }
        });
    }
    {
        let weak = Rc::downgrade(&ui);
        nudge_banner.connect_button_clicked(move |_| {
            if let Some(ui) = weak.upgrade() {
                ui.ignore_current_nudge();
            }
        });
    }
    {
        let weak = Rc::downgrade(&ui);
        error_banner.connect_button_clicked(move |_| {
            if let Some(ui) = weak.upgrade() {
                // 有结构化错误码/细节时先去详情弹窗（里面再关闭），否则一键关闭。
                if ui.error_banner_shows_details.get() {
                    ui.open_error_details();
                } else {
                    ui.dismiss_error();
                }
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
    // 取消正在进行的登录恢复：切回登录页，迟到的 `RestoreDone` 会被丢弃。
    {
        let weak = Rc::downgrade(&ui);
        cancel_restore_button.connect_clicked(move |_| {
            if let Some(ui) = weak.upgrade() {
                ui.cancel_restore();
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

    // 窗口级快捷键：键位表与解析都在 `actions`（单一真源），这里只做分发。
    {
        let weak = Rc::downgrade(&ui);
        let key_controller = gtk4::EventControllerKey::new();
        key_controller.set_propagation_phase(gtk4::PropagationPhase::Capture);
        key_controller.connect_key_pressed(move |_, key, _, state| {
            let Some(ui) = weak.upgrade() else {
                return glib::Propagation::Proceed;
            };
            // 模态 AdwDialog 打开时抑制窗口级快捷键（对话框内 Esc/关闭仍可用）。
            if ui.window.visible_dialog().is_some() {
                return glib::Propagation::Proceed;
            }
            let Some(action) = actions::dispatch_key(key, state, ui.in_main.get()) else {
                return glib::Propagation::Proceed;
            };
            dispatch_action(&ui, action);
            glib::Propagation::Stop
        });
        window.add_controller(key_controller);
    }

    ui.gate_stack.set_visible_child_name("loading");
    // 200ms 后才开始转动 loading spinner：快路径（<200ms）无闪烁，慢网仍能看到进度（UX-217b）。
    {
        let spinner = loading_spinner.clone();
        glib::timeout_add_local_once(std::time::Duration::from_millis(200), move || {
            spinner.start();
        });
    }
    window.present();

    // Event-driven StoreEvent loop (0 idle wakeups!).
    {
        let store_rx = ctx.store_rx.clone();
        let ui_for_store = ui.clone();
        glib::spawn_future_local(async move {
            while let Ok(first) = store_rx.recv().await {
                let mut sessions_dirty = false;
                let mut messages_dirty = false;
                let mut approvals_dirty = false;
                let mut questions_dirty = false;
                let mut state_dirty = false;

                let mut classify = |ev: StoreEvent| match ev {
                    StoreEvent::Sessions => sessions_dirty = true,
                    StoreEvent::Messages => messages_dirty = true,
                    StoreEvent::Approvals => approvals_dirty = true,
                    StoreEvent::Questions => questions_dirty = true,
                    StoreEvent::StreamStarted | StoreEvent::StreamFinished | StoreEvent::Error(_) => {
                        state_dirty = true;
                    }
                };
                classify(first);
                // Coalesce any burst of already-queued events in one UI pass.
                while let Ok(more) = store_rx.try_recv() {
                    classify(more);
                }

                if sessions_dirty {
                    ui_for_store.bot_tab.reload_sessions();
                    ui_for_store.observe_task_states();
                    // 会话列表已更新：补处理登录/恢复期排队的深链。
                    drain_pending_deep_links(&ui_for_store);
                }
                if approvals_dirty {
                    ui_for_store.bot_tab.handle_approvals();
                }
                if questions_dirty {
                    ui_for_store.bot_tab.handle_questions();
                }
                if messages_dirty || state_dirty {
                    ui_for_store.bot_tab.update_state();
                }
                ui_for_store.refresh_error_banner();
            }
        });
    }

    // Event-driven UiEvent loop (0 idle wakeups!).
    {
        let ui_rx = ctx.ui_rx.clone();
        let ui_for_events = ui.clone();
        glib::spawn_future_local(async move {
            while let Ok(event) = ui_rx.recv().await {
                handle_ui_event(&ui_for_events, event);
            }
        });
    }

    // Kick off session restore or debug dev-login.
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
            let _ = ui_tx
                .send(UiEvent::RestoreDone {
                    user,
                    tokens,
                    origin: RestoreOrigin::Startup,
                })
                .await;
        });
    }
}

/// 判断一条 `RestoreDone` 是否应被丢弃（不改任何状态，便于单测）。
///
/// 两条规则（UX-216c）：
/// 1. 只有被取消的那次**启动**恢复结果可以被吞；WebBridge 的结果不因取消标志被吞。
/// 2. 兜底：已进入主界面后，迟到的失败恢复（`user=None`）不得把已登录用户踢回登录页。
fn restore_done_is_dropped(
    origin: RestoreOrigin,
    cancelled: bool,
    user_present: bool,
    in_main: bool,
) -> bool {
    let cancelled_startup = origin == RestoreOrigin::Startup && cancelled;
    let late_failure = !user_present && in_main;
    cancelled_startup || late_failure
}

fn handle_ui_event(ui: &Rc<UiRefs>, event: UiEvent) {
    match event {
        UiEvent::RestoreDone {
            user,
            tokens,
            origin,
        } => {
            // 用户已取消启动恢复时丢弃迟到的结果（UX-216）。判据必须是显式标志 + 来源，
            // 不能用当前页：WebView `tokenUpdate` 发来的合法 `RestoreDone` 发生在
            // `open_web_login` 之后（gate 已是 `main`），按页判断会把那次身份/会话加载吞掉。
            if restore_done_is_dropped(
                origin,
                ui.restore_cancelled.get(),
                user.is_some(),
                ui.in_main.get(),
            ) {
                // 丢弃路径原先无痕：补一条日志，记下来源与用户当下是否已登录。
                tracing::warn!(?origin, user_present = user.is_some(), "dropping stale RestoreDone");
                // 标志只在吞掉被取消的那条启动恢复结果时复位；WebBridge 结果不影响标志。
                if origin == RestoreOrigin::Startup && ui.restore_cancelled.get() {
                    ui.restore_cancelled.set(false);
                }
                return;
            }
            if let Some(tokens) = tokens {
                ui.latest_tokens.replace(Some(tokens));
            }
            if let Some(user) = user {
                ui.on_authenticated(&user);
            } else {
                let startup_issue = ui.startup_issue_message();
                ui.show_login(startup_issue.as_deref());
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
                // 取消恢复后迟到的签入通知（access 过期刷新成功）不得把用户拉回主界面（UX-216）；
                // 只把 token 交给 Web 页，`restore_cancelled` 留给下一次显式登录动作清。
                // 只需看 `restore_cancelled`：不变量 `restore_cancelled ⇒ !in_main`
                // （`show_main` 清标志并置 `in_main`，`show_login` 清 `in_main`），`!in_main` 是死条件。
                // `restore_cancelled` 唯一置 true 处是 `cancel_restore`，它随后立即 `show_login`。
                if ui.restore_cancelled.get() {
                    ui.apply_web_tokens_if_any();
                    return;
                }
                ui.login.set_busy(false);
                ui.login.set_error(None);
                if !ui.in_main.get() {
                    ui.show_main();
                    ui.ensure_sessions_loaded();
                    // Web 登录 / token 刷新后同样会重新加载会话：提醒也重拉一次。
                    ui.ctx.refresh_nudges();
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
            ui.show_toast(&message);
        }
        UiEvent::NoticeAction {
            message,
            button_label,
            action,
        } => {
            let bot_tab = ui.bot_tab.clone();
            // 按钮信号是 `Fn`：动作只能消费一次，重复点击不重复切换。
            let action = RefCell::new(Some(action));
            ui.show_toast_with_action(&message, &button_label, move || {
                // 先把动作取出来再执行，避免 `RefMut` 跨 `apply_toast_action` 存活。
                let pending = action.borrow_mut().take();
                if let Some(pending_action) = pending {
                    bot_tab.apply_toast_action(pending_action);
                }
            });
        }
        UiEvent::FocusSession(session_id) => {
            // 通知点击与 `fachuan://session/<id>` 深链共用白名单校验与就绪后补处理。
            ui.handle_deep_link(&format!("fachuan://session/{session_id}"));
        }
        UiEvent::OpenDeepLink(uri) => {
            ui.handle_deep_link(&uri);
        }
        UiEvent::Nudges(nudges) => {
            ui.apply_nudges(nudges);
        }
        UiEvent::DraftFlushFinished { ok } => {
            // `ok == false` 含「写盘失败」与「任务 panic」两种（UX-109c）。
            if !ok {
                tracing::warn!("草稿后台落盘失败，将在下次变更时重试");
            }
            ui.bot_tab.on_draft_flush_finished();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn nudge(key: &str, category: &str, severity: &str, body: &str) -> ProactiveNudge {
        ProactiveNudge::new(
            key,
            fachuan_core::nudge::NudgeCategory::new(category),
            fachuan_core::nudge::NudgeSeverity::from_wire_value(severity),
            "样例提醒",
            body,
            "去处理",
        )
    }

    /// 只展示最高严重度那条；同等严重度取先出现的；隐私锁 / 已静音 / 已墓碑都跳过。
    #[test]
    fn highest_severity_nudge_picks_top_presenting_item() {
        let breaker = NudgeCircuitBreaker::new();
        let list = vec![
            nudge("low", "repeated_action", "low", "低"),
            nudge("high-first", "filing_correction", "high", "高一条"),
            nudge("high-second", "reminder_due", "high", "高二条"),
            nudge("medium", "reminder_conflict", "medium", "中"),
        ];
        let picked = highest_severity_nudge(&list, &breaker).expect("应有可展示提醒");
        assert_eq!(picked.id(), "high-first");

        // 已墓碑的那条不再展示，顺位到同严重度的下一条。
        let mut tombstoned = NudgeCircuitBreaker::new();
        tombstoned.ignore(&list[1]);
        assert_eq!(
            highest_severity_nudge(&list, &tombstoned).map(|item| item.id()),
            Some("high-second")
        );

        // 隐私锁：一律不展示。
        let mut shielded = NudgeCircuitBreaker::new();
        shielded.set_privacy_shielded(true);
        assert!(highest_severity_nudge(&list, &shielded).is_none());
        assert!(highest_severity_nudge(&[], &breaker).is_none());
    }

    /// 「同类连续 3 次忽略自动静音」在选条上也成立：静音后该类别不再被选中。
    #[test]
    fn muted_category_stops_being_selected_after_three_ignores() {
        let mut breaker = NudgeCircuitBreaker::new();
        let first = nudge("k1", "reminder_due", "high", "一");
        let second = nudge("k2", "reminder_due", "high", "二");
        let third = nudge("k3", "reminder_due", "high", "三");
        for item in [&first, &second, &third] {
            breaker.ignore(item);
        }
        assert!(breaker
            .muted_categories()
            .contains(&fachuan_core::nudge::NudgeCategory::reminder_due()));
        let list = vec![
            nudge("k4", "reminder_due", "high", "四"),
            nudge("k5", "repeated_action", "low", "五"),
        ];
        assert_eq!(
            highest_severity_nudge(&list, &breaker).map(|item| item.id()),
            Some("k5")
        );
    }

    /// 提示条文案：严重度 + 标题 + 正文；正文为空不拖个冒号，超长截断加省略号。
    #[test]
    fn nudge_banner_text_includes_severity_title_and_truncates_body() {
        assert_eq!(
            nudge_banner_text(&nudge("k", "reminder_due", "high", "缺一份主体资格证明")),
            "[高] 样例提醒：缺一份主体资格证明"
        );
        assert_eq!(
            nudge_banner_text(&nudge("k", "reminder_due", "low", "   ")),
            "[低] 样例提醒"
        );
        let long = "很长的正文".repeat(20);
        let text = nudge_banner_text(&nudge("k", "reminder_due", "medium", &long));
        assert!(text.ends_with('…'), "超长正文应截断：{text}");
        assert!(text.chars().count() < long.chars().count());
    }

    /// 落盘 JSON 按账号隔离：两个账号各写各的，互不覆盖；坏 JSON 回落空熔断器。
    #[test]
    fn breaker_store_json_is_keyed_by_account() {
        let mut alice = NudgeCircuitBreaker::new();
        alice.ignore(&nudge("a1", "repeated_action", "low", "a"));
        let mut bob = NudgeCircuitBreaker::new();
        bob.ignore(&nudge("b1", "reminder_due", "low", "b"));

        let text = breaker_into_store_json("", "alice", &alice);
        let text = breaker_into_store_json(&text, "bob", &bob);

        assert_eq!(breaker_from_store_json(&text, "alice"), alice);
        assert_eq!(breaker_from_store_json(&text, "bob"), bob);
        // 没存过的账号回落空熔断器，不把别人的墓碑读进来。
        assert_eq!(
            breaker_from_store_json(&text, "carol"),
            NudgeCircuitBreaker::new()
        );
        assert_eq!(
            breaker_from_store_json("not json", "alice"),
            NudgeCircuitBreaker::new()
        );
        assert_eq!(
            breaker_from_store_json("", "alice"),
            NudgeCircuitBreaker::new()
        );
    }

    /// `RestoreDone` 丢弃判据（UX-216c）：取消后迟到的启动恢复结果被吞；
    /// WebBridge 的永不因取消标志被吞；已进主界面后迟到的失败结果一律丢弃。
    #[test]
    fn restore_done_is_dropped_only_for_cancelled_startup_or_late_failure() {
        // 取消后的启动恢复结果：成与败都被吞。
        assert!(restore_done_is_dropped(RestoreOrigin::Startup, true, false, false));
        assert!(restore_done_is_dropped(RestoreOrigin::Startup, true, true, false));
        // 未取消的启动恢复：放行。
        assert!(!restore_done_is_dropped(RestoreOrigin::Startup, false, false, false));
        assert!(!restore_done_is_dropped(RestoreOrigin::Startup, false, true, false));
        // Web 桥的恢复不因取消标志被吞（它紧跟在显式 Web 登录之后）。
        assert!(!restore_done_is_dropped(RestoreOrigin::WebBridge, true, true, false));
        // 已进主界面后迟到的失败恢复（user=None）：两个来源都丢弃，不踢回登录页。
        assert!(restore_done_is_dropped(RestoreOrigin::Startup, false, false, true));
        assert!(restore_done_is_dropped(RestoreOrigin::WebBridge, false, false, true));
        // 已进主界面且带 user：放行（重复 on_authenticated 幂等）。
        assert!(!restore_done_is_dropped(RestoreOrigin::Startup, false, true, true));
        assert!(!restore_done_is_dropped(RestoreOrigin::WebBridge, false, true, true));
    }

    #[test]
    fn task_notification_id_is_unique_per_session_and_sanitized() {
        let first = task_notification_id("6f1c1a52-9c1b-4f0a-9d3e-2f5a7c0a1b2c");
        let second = task_notification_id("a0b1c2d3-e4f5-4a6b-8c9d-0e1f2a3b4c5d");
        assert_eq!(first, "fachuan-task-6f1c1a52-9c1b-4f0a-9d3e-2f5a7c0a1b2c");
        assert_ne!(first, second);
        // 非 alnum/-/_ 的字符（路径分隔符、空白、中文）一律降为 `_`。
        assert_eq!(task_notification_id("a/b c案"), "fachuan-task-a_b_c_");
    }

    /// 登出撤回通知时，会话派生 id 并入活跃表要去重且保持先出现顺序（UX-104c）。
    #[test]
    fn merge_notification_ids_dedups_preserving_order() {
        let active = vec!["fachuan-task-a".to_string()];
        let derived = vec![
            "fachuan-task-a".to_string(),
            "fachuan-task-b".to_string(),
        ];
        assert_eq!(
            merge_notification_ids(&active, &derived),
            vec!["fachuan-task-a".to_string(), "fachuan-task-b".to_string()]
        );
        assert!(merge_notification_ids(&[], &[]).is_empty());
    }

    #[test]
    fn parse_deep_link_rejects_invalid_session_ids() {
        assert_eq!(parse_deep_link("fachuan://session/../x"), None);
        assert_eq!(parse_deep_link("fachuan://session/"), None);
        assert_eq!(parse_deep_link("fachuan://session/a b"), None);
        assert_eq!(parse_deep_link("fachuan://session/a/b"), None);
        assert_eq!(parse_deep_link("fachuan://session/%2e%2e"), None);
        let too_long = "a".repeat(129);
        assert_eq!(
            parse_deep_link(&format!("fachuan://session/{too_long}")),
            None
        );
        assert_eq!(parse_deep_link("fachuan://web/../admin"), None);
        assert_eq!(parse_deep_link("fachuan://web//evil.example"), None);
        assert_eq!(parse_deep_link("fachuan://unknown/x"), None);
        // `web` 路径必须紧跟单个 `/`：反斜杠、裸 `web`、缺一斜杠的 scheme 均拒绝（UX-104c）。
        assert_eq!(parse_deep_link("fachuan://web/a\\b"), None);
        assert_eq!(parse_deep_link("fachuan://web"), None);
        assert_eq!(parse_deep_link("fachuan:/web/x"), None);
    }

    #[test]
    fn parse_deep_link_accepts_session_and_web_paths() {
        assert_eq!(
            parse_deep_link("fachuan://session/abc-123_x"),
            Some(DeepLink::Session("abc-123_x".to_string()))
        );
        // scheme 大小写不敏感：`Fachuan://` 与 Apple 端口径一致。
        assert_eq!(
            parse_deep_link("Fachuan://session/abc-123_x"),
            Some(DeepLink::Session("abc-123_x".to_string()))
        );
        // web 路径保留 query，并规范化为 `/` 开头。
        assert_eq!(
            parse_deep_link("fachuan://web/cases?x=1"),
            Some(DeepLink::Web("/cases?x=1".to_string()))
        );
        // query 里的 `..` 不误拒（只判 path 段）。
        assert_eq!(
            parse_deep_link("fachuan://web/search?q=a..b"),
            Some(DeepLink::Web("/search?q=a..b".to_string()))
        );
        // fragment 一并保留（与 query 同等对待，UX-104c）。
        assert_eq!(
            parse_deep_link("fachuan://web/search?q=a#b"),
            Some(DeepLink::Web("/search?q=a#b".to_string()))
        );
        // 空路径规范化为根路径 `/`（review/UX-110c 低-4）。
        assert_eq!(
            parse_deep_link("fachuan://web/"),
            Some(DeepLink::Web("/".to_string()))
        );
        let max_id = "a".repeat(128);
        assert_eq!(
            parse_deep_link(&format!("fachuan://session/{max_id}")),
            Some(DeepLink::Session(max_id))
        );
    }

    #[test]
    fn pending_deep_link_queue_drops_oldest_over_cap() {
        let mut pending = Vec::new();
        for index in 0..MAX_PENDING_DEEP_LINKS + 3 {
            push_pending_deep_link(&mut pending, format!("fachuan://session/s{index}"));
        }
        assert_eq!(pending.len(), MAX_PENDING_DEEP_LINKS);
        assert_eq!(pending[0], "fachuan://session/s3");
        assert_eq!(
            pending[MAX_PENDING_DEEP_LINKS - 1],
            "fachuan://session/s10"
        );
    }

    #[test]
    fn merge_pending_links_keeps_deferred_first_dedups_and_caps() {
        let deferred = vec![
            "fachuan://session/a".to_string(),
            "fachuan://session/b".to_string(),
        ];
        let pending = vec![
            "fachuan://session/b".to_string(),
            "fachuan://session/c".to_string(),
        ];
        assert_eq!(
            merge_pending_links(deferred, pending, MAX_PENDING_DEEP_LINKS),
            vec![
                "fachuan://session/a".to_string(),
                "fachuan://session/b".to_string(),
                "fachuan://session/c".to_string(),
            ]
        );
        // 超出上限时保留最新的，丢最旧。
        let older: Vec<String> = (0..6).map(|i| format!("fachuan://session/d{i}")).collect();
        let newer: Vec<String> = (0..6).map(|i| format!("fachuan://session/n{i}")).collect();
        let merged = merge_pending_links(older, newer, MAX_PENDING_DEEP_LINKS);
        assert_eq!(merged.len(), MAX_PENDING_DEEP_LINKS);
        assert_eq!(merged[0], "fachuan://session/d4");
        assert_eq!(merged[MAX_PENDING_DEEP_LINKS - 1], "fachuan://session/n5");
    }

    /// 测试用密钥 provider：把密钥存在内存里（保证加解密往返成立），
    /// 并可注入指定的类型化错误以驱动降级判定。
    struct FixedKeys {
        error: Option<DraftStorageError>,
        key: std::sync::Mutex<Option<[u8; 32]>>,
    }

    impl FixedKeys {
        fn new(error: Option<DraftStorageError>) -> Arc<Self> {
            Arc::new(Self {
                error,
                key: std::sync::Mutex::new(None),
            })
        }
    }

    impl fachuan_core::draft_storage::DraftKeyProvider for FixedKeys {
        fn load_key(
            &self,
            _account: &AccountNamespace,
        ) -> Result<Option<[u8; 32]>, DraftStorageError> {
            if let Some(error) = &self.error {
                return Err(error.clone());
            }
            Ok(*self.key.lock().unwrap())
        }

        fn save_key(
            &self,
            _account: &AccountNamespace,
            key: &[u8; 32],
        ) -> Result<(), DraftStorageError> {
            if let Some(error) = &self.error {
                return Err(error.clone());
            }
            *self.key.lock().unwrap() = Some(*key);
            Ok(())
        }
    }

    /// 每次调用一个唯一的临时根目录（shell 不依赖 `uuid`）。
    fn resilient_temp_root(tag: &str) -> std::path::PathBuf {
        let nanos = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .expect("clock")
            .as_nanos();
        std::env::temp_dir().join(format!(
            "fachuan-resilient-{tag}-{}-{nanos}",
            std::process::id()
        ))
    }

    /// 指向临时目录的 `ResilientDraftStorage`，并把 UI 事件接收端交回给用例。
    /// 与生产一致：加密层内部存储与明文 fallback 共用同一个目录（`FileDraftStorage::new()`）。
    fn resilient_storage(
        root: &std::path::Path,
        error: Option<DraftStorageError>,
    ) -> (ResilientDraftStorage, Receiver<UiEvent>) {
        let (ui_tx, ui_rx) = async_channel::bounded::<UiEvent>(4);
        let storage = ResilientDraftStorage {
            encrypted: EncryptedDraftStorage::new(
                FileDraftStorage::with_root(root.to_path_buf()),
                FixedKeys::new(error),
            ),
            fallback: FileDraftStorage::with_root(root.to_path_buf()),
            ui_tx,
            warned: std::sync::atomic::AtomicBool::new(false),
            warned_locked: std::sync::atomic::AtomicBool::new(false),
            warned_corrupt: std::sync::atomic::AtomicBool::new(false),
            warned_write_failed: std::sync::atomic::AtomicBool::new(false),
        };
        (storage, ui_rx)
    }

    /// 取出当前已发出的全部 `UiEvent::Notice` 文案。
    fn drain_notices(rx: &Receiver<UiEvent>) -> Vec<String> {
        let mut notices = Vec::new();
        while let Ok(event) = rx.try_recv() {
            if let UiEvent::Notice(text) = event {
                notices.push(text);
            }
        }
        notices
    }

    #[test]
    fn resilient_storage_never_degrades_corrupt_or_locked_archive_to_plaintext() {
        let account = AccountNamespace::new("https://demo.example.test/api/v1", Some(21), None);

        // 1. 密文被篡改：报 `Corrupt`，不回落明文，且一次性提示用户草稿仅存内存（UX-233）。
        let root = resilient_temp_root("corrupt");
        let (storage, ui_rx) = resilient_storage(&root, None);
        storage
            .write(br#"{"drafts":[]}"#, &account)
            .expect("encrypted write");
        let archive_path = storage.fallback.path_for(&account);
        let mut raw = std::fs::read(&archive_path).expect("read ciphertext");
        let last = raw.len() - 1;
        raw[last] ^= 0xff;
        std::fs::write(&archive_path, &raw).expect("write tampered");

        for _ in 0..2 {
            let error = storage
                .read(&account)
                .expect_err("tampered archive must not fall back");
            assert!(matches!(error, DraftStorageError::Corrupt(_)));
        }
        assert_eq!(
            std::fs::read(&archive_path).expect("still on disk"),
            raw,
            "a corrupt archive must never be replaced by plaintext"
        );
        let notices = drain_notices(&ui_rx);
        assert_eq!(
            notices
                .iter()
                .filter(|text| text.contains("草稿存档无法读取"))
                .count(),
            1,
            "corrupt archive must notify once: {notices:?}"
        );
        assert!(
            !notices.iter().any(|text| text.contains("降级")),
            "corrupt archive must not claim plaintext fallback: {notices:?}"
        );
        let _ = std::fs::remove_dir_all(&root);

        // 2. 密钥环被锁：写入不得静默落明文。
        let root = resilient_temp_root("locked");
        let (storage, _ui_rx) = resilient_storage(
            &root,
            Some(DraftStorageError::KeyringLocked(
                "系统密钥环已锁定或未授权：用户取消解锁".to_string(),
            )),
        );
        let error = storage
            .write(br#"{"drafts":[]}"#, &account)
            .expect_err("locked keyring must not write plaintext");
        assert!(matches!(error, DraftStorageError::KeyringLocked(_)));
        assert!(
            !storage.fallback.path_for(&account).exists(),
            "no plaintext archive may be created while the keyring is locked"
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn resilient_storage_still_degrades_when_keyring_is_unavailable() {
        let account = AccountNamespace::new("https://demo.example.test/api/v1", Some(22), None);
        const UNAVAILABLE: &str = "系统密钥环不可用";
        let root = resilient_temp_root("unavailable");
        let (storage, ui_rx) = resilient_storage(
            &root,
            Some(DraftStorageError::KeyringUnavailable(
                "初始化系统密钥环失败：无默认密钥环".to_string(),
            )),
        );

        storage
            .write(br#"{"drafts":[]}"#, &account)
            .expect("unavailable keyring degrades to 0600 plaintext");
        assert!(storage.fallback.path_for(&account).exists());
        // legacy 明文可直接读回（不再经过密钥环）；读两次以验证提示不会重复。
        for _ in 0..2 {
            assert_eq!(
                storage.read(&account).expect("legacy plaintext read"),
                Some(br#"{"drafts":[]}"#.to_vec())
            );
        }
        // 正向断言（UX-108d）：降级档只提示一次「系统密钥环不可用」，且不掺 locked 档的「仅内存」文案。
        let notices = drain_notices(&ui_rx);
        assert_eq!(
            notices
                .iter()
                .filter(|text| text.contains(UNAVAILABLE))
                .count(),
            1,
            "unexpected notices: {notices:?}"
        );
        assert!(
            !notices.iter().any(|text| text.contains("仅保存在内存")),
            "unexpected memory-only notice: {notices:?}"
        );
        let _ = std::fs::remove_dir_all(&root);

        // 读路径：磁盘上是加密存档且密钥环不可用 —— 同样只提示一次，
        // fallback 同路径读回的是密文（非 '{' 开头），故读结果原样上报而非明文。
        let root = resilient_temp_root("unavailable-read");
        let (writer, _writer_rx) = resilient_storage(&root, None);
        writer
            .write(br#"{"drafts":[]}"#, &account)
            .expect("encrypted write");
        let (reader, reader_rx) = resilient_storage(
            &root,
            Some(DraftStorageError::KeyringUnavailable(
                "初始化系统密钥环失败：无默认密钥环".to_string(),
            )),
        );
        for _ in 0..2 {
            assert!(matches!(
                reader.read(&account),
                Err(DraftStorageError::KeyringUnavailable(_))
            ));
        }
        let notices = drain_notices(&reader_rx);
        assert_eq!(
            notices
                .iter()
                .filter(|text| text.contains(UNAVAILABLE))
                .count(),
            1,
            "unexpected notices: {notices:?}"
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    /// 密钥环被锁 / 缺密钥：写与读都不静默，且「草稿仅在内存」只提示一次。
    #[test]
    fn resilient_storage_notifies_once_when_draft_key_is_locked_or_missing() {
        let account = AccountNamespace::new("https://demo.example.test/api/v1", Some(23), None);
        const MEMORY_ONLY: &str = "草稿暂时仅保存在内存中";

        // 1. 写路径：连写两次只出一条提示，且不落明文。
        let root = resilient_temp_root("locked-notice");
        let (storage, ui_rx) = resilient_storage(
            &root,
            Some(DraftStorageError::KeyringLocked(
                "系统密钥环已锁定或未授权：用户取消解锁".to_string(),
            )),
        );
        for _ in 0..2 {
            assert!(matches!(
                storage.write(br#"{"drafts":[]}"#, &account),
                Err(DraftStorageError::KeyringLocked(_))
            ));
        }
        let notices = drain_notices(&ui_rx);
        assert_eq!(notices.len(), 1, "unexpected notices: {notices:?}");
        assert!(notices[0].contains(MEMORY_ONLY), "{}", notices[0]);
        assert!(!storage.fallback.path_for(&account).exists());
        let _ = std::fs::remove_dir_all(&root);

        // 2. 读路径：磁盘已有密文但密钥缺失（启动期），同样提示一次。
        let root = resilient_temp_root("missing-key-notice");
        let (writer, _writer_rx) = resilient_storage(&root, None);
        writer
            .write(br#"{"drafts":[]}"#, &account)
            .expect("encrypted write");
        let (reader, reader_rx) =
            resilient_storage(&root, Some(DraftStorageError::KeyringMissingKey));
        assert!(matches!(
            reader.read(&account),
            Err(DraftStorageError::KeyringMissingKey)
        ));
        let notices = drain_notices(&reader_rx);
        assert_eq!(
            notices
                .iter()
                .filter(|text| text.contains(MEMORY_ONLY))
                .count(),
            1,
            "unexpected notices: {notices:?}"
        );
        // 锁定 / 缺密钥不降级写明文，不该同时弹出「已降级为本地文件」的相反提示（UX-108c）。
        assert!(
            !notices.iter().any(|text| text.contains("降级")),
            "unexpected degradation notice: {notices:?}"
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    /// 写路径遇 I/O 失败：一次性提示「仅保存在内存」，且不写任何文件（UX-234）。
    #[test]
    fn resilient_storage_notifies_once_when_draft_write_fails() {
        let account = AccountNamespace::new("https://demo.example.test/api/v1", Some(24), None);
        let root = resilient_temp_root("write-failed-notice");
        let (storage, ui_rx) = resilient_storage(
            &root,
            Some(DraftStorageError::Io("磁盘不可写".to_string())),
        );
        for _ in 0..2 {
            assert!(matches!(
                storage.write(br#"{"drafts":[]}"#, &account),
                Err(DraftStorageError::Io(_))
            ));
        }
        let notices = drain_notices(&ui_rx);
        assert_eq!(notices.len(), 1, "unexpected notices: {notices:?}");
        assert!(notices[0].contains("草稿保存失败"), "{}", notices[0]);
        assert!(notices[0].contains("仅保存在内存中"), "{}", notices[0]);
        assert!(!storage.fallback.path_for(&account).exists());
        let _ = std::fs::remove_dir_all(&root);

        // 密钥环不可用 + fallback 也写不进去（root 被同名文件占住）：只出「仅内存」一条，
        // 不得先「已降级为本地文件」再「仅保存在内存中」（review/UX-234 低-1/低-3）。
        let blocker = resilient_temp_root("fallback-blocker");
        std::fs::write(&blocker, b"x").expect("write blocker file");
        let blocked_root = blocker.join("sub");
        let (blocked, blocked_rx) = resilient_storage(
            &blocked_root,
            Some(DraftStorageError::KeyringUnavailable(
                "初始化系统密钥环失败：无默认密钥环".to_string(),
            )),
        );
        for _ in 0..2 {
            assert!(matches!(
                blocked.write(br#"{"drafts":[]}"#, &account),
                Err(DraftStorageError::Io(_))
            ));
        }
        let notices = drain_notices(&blocked_rx);
        assert_eq!(notices.len(), 1, "unexpected notices: {notices:?}");
        assert!(notices[0].contains("草稿保存失败"), "{}", notices[0]);
        assert!(
            !notices.iter().any(|text| text.contains("降级")),
            "must not claim plaintext fallback when the fallback write failed: {notices:?}"
        );
        let _ = std::fs::remove_file(&blocker);
    }

    /// 字号快捷键纯函数：放大/缩小各 0.1 步进并在 0.9..1.6 内停住，恢复默认回到 100%，
    /// 其余动作不产字号变更（不误伤设置页之外的键）。
    #[test]
    fn text_scale_for_action_steps_and_resets_like_settings_dialog() {
        use crate::settings::text_scale;
        let close = |actual: Option<f64>, expected: f64| {
            let actual = actual.expect("字号动作应产出目标倍率");
            assert!(
                (actual - expected).abs() < 1e-9,
                "倍率 {actual} 与期望 {expected} 不符"
            );
        };
        close(
            text_scale_for_action(actions::AppAction::TextScaleUp, 1.0),
            1.1,
        );
        // 到上下限停住，不越出用户可调区间。
        close(
            text_scale_for_action(actions::AppAction::TextScaleUp, 1.6),
            text_scale::MAX,
        );
        close(
            text_scale_for_action(actions::AppAction::TextScaleDown, 1.1),
            1.0,
        );
        close(
            text_scale_for_action(actions::AppAction::TextScaleDown, 0.9),
            text_scale::MIN,
        );
        close(
            text_scale_for_action(actions::AppAction::TextScaleReset, 1.6),
            text_scale::DEFAULT,
        );
        // 逐次步进必然落在 0.1 网格上（与设置页 −/+ 同一份算术）。
        close(
            text_scale_for_action(actions::AppAction::TextScaleUp, 1.3),
            1.4,
        );
        close(
            text_scale_for_action(actions::AppAction::TextScaleDown, 1.3),
            1.2,
        );
        // 非字号动作不产生字号变更。
        for action in [
            actions::AppAction::OpenSettings,
            actions::AppAction::ShowShortcuts,
            actions::AppAction::Quit,
        ] {
            assert_eq!(text_scale_for_action(action, 1.2), None, "{action:?}");
        }
    }
}

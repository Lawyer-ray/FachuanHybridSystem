//! Task center dialog (`AdwDialog`: cross-session pending approvals/questions +
//! background task categories, cancellation, 微信来件段) and the 30-day usage dialog
//! (汇总 + 按天趋势).
//! Pure event-driven updates via `glib::spawn_future_local`.

use std::cell::{Cell, RefCell};
use std::collections::HashSet;
use std::rc::Rc;
use std::sync::Arc;

use fachuan_core::AgentSession;
use gtk4::prelude::*;
use gtk4::{glib, Orientation};
use libadwaita::prelude::*;
use serde_json::Value;

use crate::app::AppContext;
use crate::parity;

const TERMINAL_OK: [&str; 4] = ["succeeded", "success", "completed", "done"];
const TERMINAL_FAILED: [&str; 2] = ["failed", "error"];
const TERMINAL_CANCELLED: [&str; 2] = ["cancelled", "canceled"];

/// 微信来件台账一次取最近多少条（对齐 Apple `fetchWeChatIntakeRecords(limit: 20)`）。
const INTAKE_LIMIT: &str = "20";
/// 用量趋势窗口天数（`GET agent/usage/daily?days=30`）。
const USAGE_TREND_DAYS: i32 = 30;
/// 趋势列表只放最近这些天（窗口是 30 天，全铺开太高）。
const TREND_VISIBLE_DAYS: usize = 14;
/// 文本条的格数（以窗口内单日峰值为满格）。
const TREND_BAR_WIDTH: usize = 12;
/// 上海时区偏移（紧跟后端日历口径；不引入日期库）。
const SHANGHAI_OFFSET_SECONDS: i64 = 8 * 3600;

enum Category {
    Running,
    Pending,
    Done,
    Failed,
    Cancelled,
}

impl Category {
    fn title(&self) -> &'static str {
        match self {
            Category::Running => "进行中",
            Category::Pending => "待处理",
            Category::Done => "已完成",
            Category::Failed => "失败",
            Category::Cancelled => "已取消",
        }
    }
}

fn category_of(session: &AgentSession, pending_ids: &HashSet<String>) -> Option<Category> {
    let state = session
        .task_state
        .as_deref()
        .unwrap_or("")
        .trim()
        .to_lowercase();
    if state.is_empty() {
        if pending_ids.contains(&session.session_id) {
            return Some(Category::Pending);
        }
        return None;
    }
    if state == "running" {
        return Some(Category::Running);
    }
    if fachuan_core::session_filter::SessionFilter::is_pending(session, pending_ids)
        && state != "running"
    {
        return Some(Category::Pending);
    }
    if TERMINAL_OK.contains(&state.as_str()) {
        return Some(Category::Done);
    }
    if TERMINAL_FAILED.contains(&state.as_str()) {
        return Some(Category::Failed);
    }
    if TERMINAL_CANCELLED.contains(&state.as_str()) {
        return Some(Category::Cancelled);
    }
    None
}

/// Open the task center; selecting a session closes the dialog and selects it.
pub fn open_task_center(
    window: &libadwaita::ApplicationWindow,
    ctx: Arc<AppContext>,
    on_open_session: Rc<dyn Fn(String)>,
) {
    let dialog = libadwaita::Dialog::new();
    dialog.set_title("任务中心");
    dialog.set_content_width(760);
    dialog.set_content_height(660);

    let toolbar = libadwaita::ToolbarView::new();
    let header = libadwaita::HeaderBar::new();
    let sync_button = gtk4::Button::from_icon_name("view-refresh-symbolic");
    sync_button.set_tooltip_text(Some("同步任务与待办"));
    // 图标按钮无可见文字：补 a11y 名称，沿用 tooltip 文案。
    sync_button.update_property(&[gtk4::accessible::Property::Label("同步任务与待办")]);
    header.pack_end(&sync_button);
    toolbar.add_top_bar(&header);

    let list_box = gtk4::Box::new(Orientation::Vertical, 8);
    list_box.set_margin_top(12);
    list_box.set_margin_bottom(8);
    list_box.set_margin_start(16);
    list_box.set_margin_end(16);

    // 微信来件段独立于任务列表：`rebuild` 每次清空 `list_box`，两段互不影响。
    let intake_box = gtk4::Box::new(Orientation::Vertical, 8);
    intake_box.set_margin_bottom(16);
    intake_box.set_margin_start(16);
    intake_box.set_margin_end(16);

    let content = gtk4::Box::new(Orientation::Vertical, 8);
    content.append(&list_box);
    content.append(&intake_box);

    let scroll = gtk4::ScrolledWindow::new();
    scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
    scroll.set_vexpand(true);
    scroll.set_hexpand(true);
    scroll.set_child(Some(&content));
    toolbar.set_content(Some(&scroll));
    dialog.set_child(Some(&toolbar));

    let (refresh_tx, refresh_rx) = async_channel::unbounded::<()>();

    let rebuild: Rc<dyn Fn()> = {
        let list_box = list_box.clone();
        let ctx = ctx.clone();
        let on_open_session = on_open_session.clone();
        let dialog = dialog.clone();
        let refresh_tx = refresh_tx.clone();
        Rc::new(move || {
            while let Some(child) = list_box.first_child() {
                list_box.remove(&child);
            }
            let sessions = ctx.store.sessions();
            let active = ctx.store.active_session_id();
            let mut pending_ids: HashSet<String> = HashSet::new();
            for approval in ctx.store.approvals() {
                if let Some(session_id) = approval.session_id {
                    pending_ids.insert(session_id);
                }
            }
            for question in ctx.store.questions() {
                if !question.session_id.is_empty() {
                    pending_ids.insert(question.session_id);
                }
            }
            if let Some(active) = active.as_deref() {
                if ctx.store.is_streaming() {
                    pending_ids.insert(active.to_string());
                }
            }
            let session_title = |session_id: &str| -> String {
                sessions
                    .iter()
                    .find(|session| session.session_id == session_id)
                    .map(parity::display_title)
                    .unwrap_or_else(|| "未知会话".to_string())
            };

            let approvals = ctx.store.approvals();
            if !approvals.is_empty() {
                append_group(&list_box, &format!("待审批（{}）", approvals.len()));
                for approval in approvals.iter().cloned() {
                    let title = format!(
                        "{} · {}",
                        approval_session_title(&approval.session_id, &sessions),
                        if approval.tool_name.is_empty() {
                            "工具".to_string()
                        } else {
                            approval.tool_name.clone()
                        }
                    );
                    let row = task_row(
                        &title,
                        approval.risk_level.as_deref().unwrap_or(""),
                        None,
                        approval.session_id.clone(),
                        &on_open_session,
                        &dialog,
                        &ctx,
                        &refresh_tx,
                    );
                    list_box.append(&row);
                }
            }
            let questions = ctx.store.questions();
            if !questions.is_empty() {
                append_group(&list_box, &format!("待确认问题（{}）", questions.len()));
                for question in questions.iter().cloned() {
                    let title = format!("{} · 需要确认", session_title(&question.session_id));
                    let session_id = if question.session_id.is_empty() {
                        None
                    } else {
                        Some(question.session_id.clone())
                    };
                    let row = task_row(
                        &title,
                        &format!("{} 个问题", question.questions.len()),
                        None,
                        session_id,
                        &on_open_session,
                        &dialog,
                        &ctx,
                        &refresh_tx,
                    );
                    list_box.append(&row);
                }
            }

            let categories = [
                Category::Running,
                Category::Pending,
                Category::Done,
                Category::Failed,
                Category::Cancelled,
            ];
            let mut grouped: Vec<(Category, Vec<AgentSession>)> = Vec::new();
            for category in categories {
                let rows: Vec<AgentSession> = sessions
                    .iter()
                    .filter(|session| {
                        category_of(session, &pending_ids)
                            .map(|value| {
                                std::mem::discriminant(&value) == std::mem::discriminant(&category)
                            })
                            .unwrap_or(false)
                    })
                    .cloned()
                    .collect();
                if !rows.is_empty() {
                    grouped.push((category, rows));
                }
            }
            if grouped.is_empty() && approvals.is_empty() && questions.is_empty() {
                let label = gtk4::Label::new(Some("暂无任务"));
                label.add_css_class("dim-label");
                label.set_margin_top(24);
                list_box.append(&label);
            }
            for (category, rows) in grouped {
                append_group(&list_box, &format!("{}（{}）", category.title(), rows.len()));
                for session in rows {
                    let subtitle = parity::scope_subtitle(&session);
                    let title = if subtitle.is_empty() {
                        parity::display_title(&session)
                    } else {
                        format!("{} · {}", parity::display_title(&session), subtitle)
                    };
                    let state = session
                        .task_state
                        .clone()
                        .filter(|value| !value.trim().is_empty())
                        .unwrap_or_else(|| category.title().to_string());
                    let can_cancel = matches!(category, Category::Running | Category::Pending);
                    let cancel = if can_cancel {
                        Some(session.session_id.clone())
                    } else {
                        None
                    };
                    let row = task_row(
                        &title,
                        &state,
                        cancel,
                        Some(session.session_id.clone()),
                        &on_open_session,
                        &dialog,
                        &ctx,
                        &refresh_tx,
                    );
                    list_box.append(&row);
                }
            }
        })
    };

    rebuild();

    // Event-driven refresh when sync or cancellation completes.
    {
        let weak_dialog = dialog.downgrade();
        let rebuild = rebuild.clone();
        glib::spawn_future_local(async move {
            while refresh_rx.recv().await.is_ok() {
                if weak_dialog.upgrade().is_none() {
                    break;
                }
                rebuild();
            }
        });
    }

    {
        let ctx = ctx.clone();
        let refresh_tx = refresh_tx.clone();
        sync_button.connect_clicked(move |_| {
            let store = ctx.store.clone();
            let tx = refresh_tx.clone();
            ctx.runtime.spawn(async move {
                store.load_sessions().await;
                store.load_pending().await;
                let _ = tx.send(()).await;
            });
        });
    }

    // Trigger an initial background refresh when opened.
    {
        let store = ctx.store.clone();
        let tx = refresh_tx.clone();
        ctx.runtime.spawn(async move {
            store.load_sessions().await;
            store.load_pending().await;
            let _ = tx.send(()).await;
        });
    }

    wire_intake_section(&dialog, &ctx, &intake_box);

    dialog.present(Some(window));
}

fn approval_session_title(session_id: &Option<String>, sessions: &[AgentSession]) -> String {
    match session_id {
        Some(id) => sessions
            .iter()
            .find(|session| session.session_id == *id)
            .map(parity::display_title)
            .unwrap_or_else(|| "当前会话".to_string()),
        None => "当前会话".to_string(),
    }
}

fn append_group(list_box: &gtk4::Box, title: &str) {
    let label = gtk4::Label::new(Some(title));
    label.add_css_class("heading");
    label.set_xalign(0.0);
    label.set_margin_top(8);
    list_box.append(&label);
}

#[allow(clippy::too_many_arguments)]
fn task_row(
    title: &str,
    state: &str,
    cancel_session_id: Option<String>,
    session_id: Option<String>,
    on_open_session: &Rc<dyn Fn(String)>,
    dialog: &libadwaita::Dialog,
    ctx: &Arc<AppContext>,
    refresh_tx: &async_channel::Sender<()>,
) -> gtk4::Widget {
    let row = gtk4::Box::new(Orientation::Horizontal, 6);
    row.add_css_class("bubble-tool");

    let text_box = gtk4::Box::new(Orientation::Vertical, 1);
    text_box.set_hexpand(true);
    let title_label = gtk4::Label::new(Some(title));
    title_label.set_xalign(0.0);
    title_label.set_ellipsize(gtk4::pango::EllipsizeMode::End);
    text_box.append(&title_label);
    if !state.trim().is_empty() {
        let state_label = gtk4::Label::new(Some(state));
        state_label.add_css_class("dim-label");
        state_label.set_xalign(0.0);
        text_box.append(&state_label);
    }
    row.append(&text_box);

    if let Some(session_id) = session_id {
        let open = gtk4::Button::with_label("打开");
        open.add_css_class("flat");
        let on_open_session = on_open_session.clone();
        let dialog = dialog.clone();
        open.connect_clicked(move |_| {
            dialog.close();
            on_open_session(session_id.clone());
        });
        row.append(&open);
    }
    if let Some(session_id) = cancel_session_id {
        let cancel = gtk4::Button::with_label("取消任务");
        cancel.add_css_class("flat");
        cancel.add_css_class("destructive-action");
        let dialog = dialog.clone();
        let ctx = ctx.clone();
        let refresh_tx = refresh_tx.clone();
        cancel.connect_clicked(move |_| {
            let session_id = session_id.clone();
            let ctx = ctx.clone();
            let refresh_tx = refresh_tx.clone();
            crate::dialogs::confirm_dialog(
                Some(dialog.clone().upcast::<gtk4::Widget>()),
                "取消后台任务",
                "确定取消该后台任务？已生成的部分内容会保留在会话中。",
                "取消任务",
                move || {
                    let client = ctx.client.clone();
                    let session_id = session_id.clone();
                    let store = ctx.store.clone();
                    let ui_tx = ctx.ui_tx.clone();
                    let refresh_tx = refresh_tx.clone();
                    ctx.runtime.spawn(async move {
                        let message = match client
                            .delete::<Value>(&format!("agent/tasks/{session_id}"))
                            .await
                        {
                            Ok(_) => "已请求取消任务".to_string(),
                            Err(_) => "取消任务失败".to_string(),
                        };
                        let _ = ui_tx.send(crate::app::UiEvent::Notice(message)).await;
                        store.load_sessions().await;
                        let _ = refresh_tx.send(()).await;
                    });
                },
            );
        });
        row.append(&cancel);
    }
    row.upcast()
}

// MARK: - 微信来件自动入卷段

/// `wechat-intake/records` 的分组筛选：后端 `status` 只接单个状态值，分组在前端做。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum IntakeFilter {
    All,
    Pending,
    Handled,
}

/// 未定案（需人工/重试）的来件状态；其余状态归「已处理」。
const INTAKE_PENDING_STATUSES: [&str; 4] =
    ["pending", "unmatched_client", "no_contract", "no_binding"];

impl IntakeFilter {
    /// 下拉项序号：全部 / 待处理 / 已处理。
    fn from_dropdown(index: u32) -> Self {
        match index {
            1 => IntakeFilter::Pending,
            2 => IntakeFilter::Handled,
            _ => IntakeFilter::All,
        }
    }

    fn matches(&self, raw_status: &str) -> bool {
        let normalized = raw_status.trim().to_lowercase();
        let pending = INTAKE_PENDING_STATUSES.contains(&normalized.as_str());
        match self {
            IntakeFilter::All => true,
            IntakeFilter::Pending => pending,
            IntakeFilter::Handled => !pending,
        }
    }
}

/// 一条来件在任务中心用的纯值快照（只码与界面相关的字段）。
#[derive(Debug, Clone, PartialEq, Eq)]
struct IntakeRecordView {
    file_title: String,
    contract_name: String,
    client_name: String,
    status_raw: String,
    status_label: String,
    time_text: String,
    error_message: String,
}

/// 一页来件：`total` 是台账总数（服务端给），`records` 是本次取到的行。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
struct IntakePage {
    total: Option<i64>,
    records: Vec<IntakeRecordView>,
}

/// 状态中文化（与 Apple `TaskCenterView.intakeStatusPresentation` 逐项对齐）。
fn intake_status_label(raw_status: &str) -> String {
    match raw_status.trim().to_lowercase().as_str() {
        "pending" => "待处理".to_string(),
        "unmatched_client" => "未匹配客户".to_string(),
        "no_contract" => "未匹配项目".to_string(),
        "no_binding" => "未绑定文件夹".to_string(),
        "filed" => "已入卷".to_string(),
        "review_created" => "已入卷 · 已建审查".to_string(),
        "review_skipped" => "已入卷 · 未建审查".to_string(),
        "failed" => "处理失败".to_string(),
        "skipped" => "已跳过".to_string(),
        "" => "未知状态".to_string(),
        _ => raw_status.trim().to_string(),
    }
}

/// 状态徐章的 CSS 类：失败红、待定类黄、其余中性（对齐 Apple 语义色）。
fn intake_status_chip_class(raw_status: &str) -> &'static str {
    match raw_status.trim().to_lowercase().as_str() {
        "failed" => "chip-error",
        "" => "chip-meta",
        other if IntakeFilter::Pending.matches(other) => "chip-warn",
        _ => "chip-meta",
    }
}

/// 公历日序号 → (月, 日)（Howard Hinnant 的 civil-from-days 算法）。
fn civil_month_day(days_since_epoch: i64) -> (i64, i64) {
    let shifted = days_since_epoch + 719_468;
    let era = shifted.div_euclid(146_097);
    let day_of_era = shifted - era * 146_097;
    let year_of_era =
        (day_of_era - day_of_era / 1460 + day_of_era / 36_524 - day_of_era / 146_096) / 365;
    let day_of_year = day_of_era - (365 * year_of_era + year_of_era / 4 - year_of_era / 100);
    let month_index = (5 * day_of_year + 2) / 153;
    let day = day_of_year - (153 * month_index + 2) / 5 + 1;
    let month = if month_index < 10 {
        month_index + 3
    } else {
        month_index - 9
    };
    (month, day)
}

/// Unix 秒 → 上海时区 `MM-DD HH:MM`（微信消息时间戳列；壳层无日期库，只算到分钟）。
fn shanghai_minute_text(unix_seconds: i64) -> String {
    let local = unix_seconds + SHANGHAI_OFFSET_SECONDS;
    let (month, day) = civil_month_day(local.div_euclid(86_400));
    let second_of_day = local.rem_euclid(86_400);
    format!(
        "{month:02}-{day:02} {:02}:{:02}",
        second_of_day / 3600,
        (second_of_day % 3600) / 60
    )
}

/// 来件时间：优先入库时间 `created_at`（裁剪口径同会话列表），缺失时退回微信消息时间戳；
/// 两者都没有就明说未知，不猜。
fn intake_time_text(created_at: &str, message_timestamp: i64) -> String {
    let created = parity::short_timestamp(created_at);
    if !created.is_empty() {
        return created;
    }
    if message_timestamp > 0 {
        return shanghai_minute_text(message_timestamp);
    }
    "时间未知".to_string()
}

/// 容错解析一条来件：字段缺失 / 类型不对一律回落默认值，不丢整行；非对象直接跳过。
fn intake_record_from_value(value: &Value) -> Option<IntakeRecordView> {
    let object = value.as_object()?;
    let text = |key: &str| -> String {
        object
            .get(key)
            .map(|field| match field {
                Value::String(text) => text.trim().to_string(),
                Value::Null => String::new(),
                other => other.to_string(),
            })
            .unwrap_or_default()
    };
    let status_raw = text("status");
    let timestamp = object.get("message_timestamp").and_then(Value::as_i64);
    Some(IntakeRecordView {
        file_title: text("file_title"),
        contract_name: text("contract_name"),
        client_name: text("client_name"),
        status_label: intake_status_label(&status_raw),
        status_raw,
        time_text: intake_time_text(&text("created_at"), timestamp.unwrap_or(0)),
        error_message: text("error_message"),
    })
}

/// 容错解析 `wechat-intake/records` 响应：`{total, items}` 为主，也接裸数组；
/// 非对象行跳过（后端改形状也不崩）。
fn intake_page(value: &Value) -> IntakePage {
    let items: &[Value] = match value {
        Value::Array(items) => items.as_slice(),
        other => other
            .get("items")
            .and_then(Value::as_array)
            .map(Vec::as_slice)
            .unwrap_or(&[]),
    };
    IntakePage {
        total: value.get("total").and_then(Value::as_i64),
        records: items.iter().filter_map(intake_record_from_value).collect(),
    }
}

/// 汇总文案（与 Apple `wechatIntakeSummaryText` 同口径）。
fn intake_summary_text(loaded: usize, total: Option<i64>) -> String {
    match total {
        Some(total) if total >= 0 && total as usize >= loaded => {
            if total as usize == loaded {
                format!("共 {total} 条")
            } else {
                format!("共 {total} 条 · 已加载最近 {loaded} 条")
            }
        }
        _ => format!("已加载最近 {loaded} 条"),
    }
}

/// 按分组筛选，保持后端返回的顺序。
fn filter_intake_records(
    records: &[IntakeRecordView],
    filter: IntakeFilter,
) -> Vec<IntakeRecordView> {
    records
        .iter()
        .filter(|record| filter.matches(&record.status_raw))
        .cloned()
        .collect()
}

/// 单行裁剪：超出 `max_chars` 个字符就截断并补省略号（中文按字符计）。
fn clip_text(raw: &str, max_chars: usize) -> String {
    let trimmed = raw.trim();
    if trimmed.chars().count() <= max_chars {
        return trimmed.to_string();
    }
    let mut clipped: String = trimmed.chars().take(max_chars.saturating_sub(1)).collect();
    clipped.push('…');
    clipped
}

fn intake_row_title(record: &IntakeRecordView) -> String {
    if record.file_title.is_empty() {
        "未命名来件".to_string()
    } else {
        clip_text(&record.file_title, 48)
    }
}

/// 行副标题：项目名优先，否则客户名，最后拼时间（对齐 Apple `intakeRow`）。
fn intake_row_subtitle(record: &IntakeRecordView) -> String {
    let mut parts: Vec<&str> = Vec::new();
    if !record.contract_name.is_empty() {
        parts.push(&record.contract_name);
    } else if !record.client_name.is_empty() {
        parts.push(&record.client_name);
    }
    if !record.time_text.is_empty() {
        parts.push(&record.time_text);
    }
    parts.join(" · ")
}

/// 「微信来件」段：拉 `wechat-intake/records?limit=20`，下拉筛选 + 刷新按钮，
/// 先建一个空的异步通道，结果到了再渲染（不开轮询）。
fn wire_intake_section(
    dialog: &libadwaita::Dialog,
    ctx: &Arc<AppContext>,
    container: &gtk4::Box,
) {
    let header = gtk4::Box::new(Orientation::Horizontal, 8);
    let title = gtk4::Label::new(Some("微信来件"));
    title.add_css_class("heading");
    title.set_xalign(0.0);
    header.append(&title);

    let summary = gtk4::Label::new(Some(""));
    summary.add_css_class("dim-label");
    summary.set_xalign(0.0);
    summary.set_hexpand(true);
    header.append(&summary);

    let filters = gtk4::StringList::new(&["全部", "待处理", "已处理"]);
    let filter_dropdown = gtk4::DropDown::new(Some(filters), gtk4::Expression::NONE);
    filter_dropdown.set_tooltip_text(Some("按处理状态筛选微信来件"));
    filter_dropdown.update_property(&[gtk4::accessible::Property::Label("微信来件状态筛选")]);
    header.append(&filter_dropdown);

    let refresh_button = gtk4::Button::from_icon_name("view-refresh-symbolic");
    refresh_button.set_tooltip_text(Some("刷新微信来件"));
    refresh_button.update_property(&[gtk4::accessible::Property::Label("刷新微信来件")]);
    header.append(&refresh_button);
    container.append(&header);

    let rows_box = gtk4::Box::new(Orientation::Vertical, 6);
    container.append(&rows_box);

    let page = Rc::new(RefCell::new(IntakePage::default()));
    let error: Rc<RefCell<Option<String>>> = Rc::new(RefCell::new(None));
    let loaded = Rc::new(Cell::new(false));

    let render: Rc<dyn Fn()> = {
        let rows_box = rows_box.clone();
        let summary = summary.clone();
        let page = page.clone();
        let error = error.clone();
        let loaded = loaded.clone();
        let filter_dropdown = filter_dropdown.clone();
        Rc::new(move || {
            while let Some(child) = rows_box.first_child() {
                rows_box.remove(&child);
            }
            let page_snapshot = page.borrow().clone();
            summary.set_text(&intake_summary_text(
                page_snapshot.records.len(),
                page_snapshot.total,
            ));
            if let Some(message) = error.borrow().as_deref() {
                let label = gtk4::Label::new(Some(&format!("加载微信来件失败：{message}")));
                label.add_css_class("tone-error");
                label.set_wrap(true);
                label.set_xalign(0.0);
                rows_box.append(&label);
                return;
            }
            if !loaded.get() {
                let label = gtk4::Label::new(Some("正在加载微信来件…"));
                label.add_css_class("dim-label");
                label.set_xalign(0.0);
                rows_box.append(&label);
                return;
            }
            let filter = IntakeFilter::from_dropdown(filter_dropdown.selected());
            let visible = filter_intake_records(&page_snapshot.records, filter);
            if visible.is_empty() {
                let label = gtk4::Label::new(Some("暂无微信来件"));
                label.add_css_class("dim-label");
                label.set_xalign(0.0);
                rows_box.append(&label);
                return;
            }
            for record in &visible {
                rows_box.append(&intake_row(record));
            }
        })
    };

    let (tx, rx) = async_channel::unbounded::<Result<Value, String>>();
    spawn_intake_fetch(ctx, &tx);

    {
        let weak_dialog = dialog.downgrade();
        let page = page.clone();
        let error = error.clone();
        let loaded = loaded.clone();
        let render = render.clone();
        glib::spawn_future_local(async move {
            while let Ok(result) = rx.recv().await {
                if weak_dialog.upgrade().is_none() {
                    break;
                }
                match result {
                    Ok(value) => {
                        *page.borrow_mut() = intake_page(&value);
                        *error.borrow_mut() = None;
                    }
                    Err(message) => *error.borrow_mut() = Some(message),
                }
                loaded.set(true);
                render();
            }
        });
    }

    {
        let ctx = ctx.clone();
        let tx = tx.clone();
        refresh_button.connect_clicked(move |_| spawn_intake_fetch(&ctx, &tx));
    }
    {
        let render = render.clone();
        filter_dropdown.connect_selected_notify(move |_| render());
    }

    render();
}

/// 后台拉一页微信来件（`ctx.runtime.spawn` + async_channel，不阻塞 UI）。
fn spawn_intake_fetch(ctx: &Arc<AppContext>, tx: &async_channel::Sender<Result<Value, String>>) {
    let client = ctx.client.clone();
    let tx = tx.clone();
    ctx.runtime.spawn(async move {
        let result = client
            .get::<Value>("wechat-intake/records", &[("limit", INTAKE_LIMIT.to_string())])
            .await
            .map_err(|error| error.to_string());
        let _ = tx.send(result).await;
    });
}

fn intake_row(record: &IntakeRecordView) -> gtk4::Widget {
    let row = gtk4::Box::new(Orientation::Horizontal, 8);
    row.add_css_class("bubble-tool");

    let text_box = gtk4::Box::new(Orientation::Vertical, 1);
    text_box.set_hexpand(true);
    let title = gtk4::Label::new(Some(&intake_row_title(record)));
    title.set_xalign(0.0);
    title.set_ellipsize(gtk4::pango::EllipsizeMode::End);
    text_box.append(&title);
    let subtitle_text = intake_row_subtitle(record);
    if !subtitle_text.is_empty() {
        let subtitle = gtk4::Label::new(Some(&subtitle_text));
        subtitle.add_css_class("dim-label");
        subtitle.set_xalign(0.0);
        subtitle.set_ellipsize(gtk4::pango::EllipsizeMode::End);
        text_box.append(&subtitle);
    }
    if !record.error_message.is_empty() {
        let failure = gtk4::Label::new(Some(&clip_text(&record.error_message, 60)));
        failure.add_css_class("tone-error");
        failure.set_xalign(0.0);
        failure.set_ellipsize(gtk4::pango::EllipsizeMode::End);
        text_box.append(&failure);
    }
    row.append(&text_box);

    let badge = gtk4::Label::new(Some(&record.status_label));
    badge.add_css_class("chip");
    badge.add_css_class(intake_status_chip_class(&record.status_raw));
    badge.set_valign(gtk4::Align::Center);
    row.append(&badge);
    row.upcast()
}

// MARK: - Usage trend (pure)

/// 趋势表的一天：日期（服务端 ISO 日）+ 运行次数 + 当日 token 合计。
#[derive(Debug, Clone, PartialEq, Eq)]
struct DailyUsageRow {
    day: String,
    runs: i64,
    total_tokens: i64,
}

/// 容错解析 `agent/usage/daily`：非数组→空，无日期的行跳过，数字按 f64 读兼容整数/小数。
fn parse_usage_daily(value: &Value) -> Vec<DailyUsageRow> {
    let Some(items) = value.as_array() else {
        return Vec::new();
    };
    items
        .iter()
        .filter_map(|item| {
            let object = item.as_object()?;
            let day = object
                .get("day")
                .and_then(Value::as_str)
                .unwrap_or_default()
                .trim()
                .to_string();
            if day.is_empty() {
                return None;
            }
            let number = |key: &str| -> i64 {
                object.get(key).and_then(Value::as_f64).unwrap_or(0.0) as i64
            };
            Some(DailyUsageRow {
                day,
                runs: number("runs"),
                total_tokens: number("input_tokens") + number("output_tokens"),
            })
        })
        .collect()
}

/// 窗口内单日峰值（兼做除零保护：至少 1）。
fn usage_trend_max_tokens(rows: &[DailyUsageRow]) -> i64 {
    rows.iter()
        .map(|row| row.total_tokens)
        .max()
        .unwrap_or(0)
        .max(1)
}

/// 文本条：按窗口内单日峰值归一化成 `width` 格（有耗用至少 1 格，无耗用全空）。
fn usage_bar_blocks(tokens: i64, max_tokens: i64, width: usize) -> String {
    let filled = if max_tokens <= 0 || tokens <= 0 || width == 0 {
        0
    } else {
        ((tokens as f64 / max_tokens as f64) * width as f64)
            .round()
            .clamp(1.0, width as f64) as usize
    };
    format!(
        "{}{}",
        "█".repeat(filled),
        "░".repeat(width.saturating_sub(filled))
    )
}

/// 单日一行文案：`01-02 · 3 轮 · 1200 tokens █████░░░░░░░`。
fn usage_daily_bar_text(row: &DailyUsageRow, max_tokens: i64) -> String {
    format!(
        "{} · {} 轮 · {} tokens {}",
        trend_day_label(&row.day),
        row.runs,
        row.total_tokens,
        usage_bar_blocks(row.total_tokens, max_tokens, TREND_BAR_WIDTH)
    )
}

/// 日号裁剪：`2026-01-02` → `01-02`（与 `parity::short_timestamp` 同口径）。
fn trend_day_label(day: &str) -> String {
    let short = parity::short_timestamp(day);
    if short.is_empty() {
        "日期未知".to_string()
    } else {
        short
    }
}

/// 趋势段汇总：无记录明说没有，有记录报天数 / 轮次 / token 合计。
fn usage_trend_summary(rows: &[DailyUsageRow]) -> String {
    if rows.is_empty() {
        return format!("近 {USAGE_TREND_DAYS} 天暂无用量记录");
    }
    let runs: i64 = rows.iter().map(|row| row.runs).sum();
    let tokens: i64 = rows.iter().map(|row| row.total_tokens).sum();
    format!("{} 天有记录 · {} 轮 · 合计 {} tokens", rows.len(), runs, tokens)
}

/// 只保留最近 `limit` 天（后端按日期升序返回）。
fn usage_trend_recent(rows: &[DailyUsageRow], limit: usize) -> &[DailyUsageRow] {
    if rows.len() <= limit {
        rows
    } else {
        &rows[rows.len() - limit..]
    }
}

/// 进度条比例：当日 token / 窗口内峰值，夹到 [0, 1]。
fn usage_bar_fraction(tokens: i64, max_tokens: i64) -> f64 {
    if max_tokens <= 0 {
        return 0.0;
    }
    (tokens as f64 / max_tokens as f64).clamp(0.0, 1.0)
}

/// Usage dialog (`AdwDialog`): 30-day runs / tokens / cache hit rate / budget bar
/// + 按天用量趋势（近 30 天）。
pub fn open_usage_dialog(window: &libadwaita::ApplicationWindow, ctx: Arc<AppContext>) {
    let dialog = libadwaita::Dialog::new();
    dialog.set_title("最近 30 天用量");
    dialog.set_content_width(520);
    // 趋势段多占一块：高度调到两段加起来不被截断。
    dialog.set_content_height(620);

    let toolbar = libadwaita::ToolbarView::new();
    toolbar.add_top_bar(&libadwaita::HeaderBar::new());

    let body = gtk4::Box::new(Orientation::Vertical, 16);
    body.set_margin_top(16);
    body.set_margin_bottom(16);
    body.set_margin_start(16);
    body.set_margin_end(16);

    // 汇总与趋势各自一个容器：两份响应到达顺序任意，互不清掉对方的控件。
    let usage_box = gtk4::Box::new(Orientation::Vertical, 10);
    let trend_box = gtk4::Box::new(Orientation::Vertical, 6);
    body.append(&usage_box);
    body.append(&trend_box);

    let loading = gtk4::Label::new(Some("正在加载用量…"));
    loading.add_css_class("dim-label");
    loading.set_xalign(0.0);
    usage_box.append(&loading);

    toolbar.set_content(Some(&body));
    dialog.set_child(Some(&toolbar));

    let (tx, rx) = async_channel::bounded::<Result<Value, String>>(1);
    {
        let client = ctx.client.clone();
        ctx.runtime.spawn(async move {
            let result = client
                .get::<Value>("agent/usage", &[("days", "30".to_string())])
                .await
                .map_err(|error| error.to_string());
            let _ = tx.send(result).await;
        });
    }

    let (trend_tx, trend_rx) = async_channel::bounded::<Result<Value, String>>(1);
    {
        let client = ctx.client.clone();
        ctx.runtime.spawn(async move {
            let result = client
                .get::<Value>(
                    "agent/usage/daily",
                    &[("days", USAGE_TREND_DAYS.to_string())],
                )
                .await
                .map_err(|error| error.to_string());
            let _ = trend_tx.send(result).await;
        });
    }

    let weak_usage_box = usage_box.downgrade();
    let weak_dialog = dialog.downgrade();
    glib::spawn_future_local(async move {
        let Ok(result) = rx.recv().await else {
            return;
        };
        if weak_dialog.upgrade().is_none() {
            return;
        }
        let Some(usage_box) = weak_usage_box.upgrade() else {
            return;
        };
        while let Some(child) = usage_box.first_child() {
            usage_box.remove(&child);
        }
        match result {
            Ok(value) => fill_usage(&usage_box, &value),
            Err(error) => {
                let label = gtk4::Label::new(Some(&format!("加载用量失败：{error}")));
                label.add_css_class("tone-error");
                label.set_wrap(true);
                label.set_xalign(0.0);
                usage_box.append(&label);
            }
        }
    });

    let weak_trend_box = trend_box.downgrade();
    let weak_dialog = dialog.downgrade();
    glib::spawn_future_local(async move {
        let Ok(result) = trend_rx.recv().await else {
            return;
        };
        if weak_dialog.upgrade().is_none() {
            return;
        }
        let Some(trend_box) = weak_trend_box.upgrade() else {
            return;
        };
        while let Some(child) = trend_box.first_child() {
            trend_box.remove(&child);
        }
        match result {
            Ok(value) => fill_usage_trend(&trend_box, &value),
            Err(error) => {
                let label = gtk4::Label::new(Some(&format!("加载用量趋势失败：{error}")));
                label.add_css_class("tone-error");
                label.set_wrap(true);
                label.set_xalign(0.0);
                trend_box.append(&label);
            }
        }
    });

    dialog.present(Some(window));
}

/// 用量趋势段：把 `agent/usage/daily` 的天行渲染成「日期 · 轮次 · token + 文本条」。
fn fill_usage_trend(body: &gtk4::Box, value: &Value) {
    let rows = parse_usage_daily(value);
    let title = gtk4::Label::new(Some(&format!("用量趋势（近 {USAGE_TREND_DAYS} 天）")));
    title.add_css_class("heading");
    title.set_xalign(0.0);
    body.append(&title);

    let summary = gtk4::Label::new(Some(&usage_trend_summary(&rows)));
    summary.add_css_class("dim-label");
    summary.set_xalign(0.0);
    body.append(&summary);

    if rows.is_empty() {
        return;
    }
    let max_tokens = usage_trend_max_tokens(&rows);
    let rows_box = gtk4::Box::new(Orientation::Vertical, 4);
    for row in usage_trend_recent(&rows, TREND_VISIBLE_DAYS) {
        let line = gtk4::Label::new(Some(&usage_daily_bar_text(row, max_tokens)));
        line.set_xalign(0.0);
        line.set_ellipsize(gtk4::pango::EllipsizeMode::End);
        rows_box.append(&line);
        let bar = gtk4::ProgressBar::new();
        bar.set_fraction(usage_bar_fraction(row.total_tokens, max_tokens));
        rows_box.append(&bar);
    }
    let scroll = gtk4::ScrolledWindow::new();
    scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
    scroll.set_max_content_height(240);
    scroll.set_propagate_natural_height(true);
    scroll.set_child(Some(&rows_box));
    body.append(&scroll);
}

fn number(value: &Value, key: &str) -> f64 {
    value.get(key).and_then(Value::as_f64).unwrap_or(0.0)
}

fn fill_usage(body: &gtk4::Box, value: &Value) {
    let runs = number(value, "runs") as i64;
    let ok_runs = number(value, "ok_runs") as i64;
    let error_runs = number(value, "error_runs") as i64;
    let cancelled_runs = number(value, "cancelled_runs") as i64;
    let input_tokens = number(value, "input_tokens") as i64;
    let output_tokens = number(value, "output_tokens") as i64;
    let total_tokens = number(value, "total_tokens") as i64;
    let cache_read = number(value, "cache_read_tokens") as i64;
    let cache_hit_rate = number(value, "cache_hit_rate");
    let tool_calls = number(value, "tool_calls") as i64;
    let avg_duration_ms = number(value, "avg_duration_ms");
    let month_tokens = number(value, "month_tokens") as i64;
    let budget_tokens = number(value, "budget_tokens") as i64;
    let budget_warn = value
        .get("budget_warn")
        .and_then(Value::as_bool)
        .unwrap_or(false);

    let group = libadwaita::PreferencesGroup::new();
    let entries = [
        (
            "运行次数",
            format!("{runs}（成功 {ok_runs} · 失败 {error_runs} · 取消 {cancelled_runs}）"),
        ),
        (
            "Token 消耗",
            format!("输入 {input_tokens} · 输出 {output_tokens} · 合计 {total_tokens}"),
        ),
        (
            "缓存命中",
            format!("{:.1}% · 命中读取 {cache_read}", cache_hit_rate * 100.0),
        ),
        (
            "工具与耗时",
            format!("{tool_calls} 次工具调用 · 平均 {avg_duration_ms:.0} ms"),
        ),
        (
            "本月累计",
            if budget_tokens > 0 {
                format!("{month_tokens} / 预算 {budget_tokens}")
            } else {
                format!("{month_tokens}")
            },
        ),
    ];
    for (title, subtitle) in entries {
        let row = libadwaita::ActionRow::new();
        row.set_title(title);
        row.set_subtitle(&subtitle);
        group.add(&row);
    }
    body.append(&group);

    if budget_tokens > 0 {
        let fraction = (month_tokens as f64 / budget_tokens as f64).clamp(0.0, 1.0);
        let bar = gtk4::ProgressBar::new();
        bar.set_fraction(fraction);
        bar.set_show_text(true);
        if budget_warn || fraction >= 0.9 {
            bar.add_css_class("tone-error");
            let warn = gtk4::Label::new(Some("本月用量已接近或超过预算"));
            warn.add_css_class("tone-error");
            warn.set_xalign(0.0);
            body.append(&warn);
        }
        body.append(&bar);
    }
}

#[cfg(test)]
mod tests {
    use super::{
        clip_text, filter_intake_records, intake_page, intake_record_from_value,
        intake_row_subtitle, intake_row_title, intake_status_chip_class, intake_status_label,
        intake_summary_text, intake_time_text, parse_usage_daily, shanghai_minute_text,
        usage_bar_blocks, usage_bar_fraction, usage_daily_bar_text, usage_trend_max_tokens,
        usage_trend_recent, usage_trend_summary, DailyUsageRow, IntakeFilter, IntakeRecordView,
    };
    use serde_json::json;

    fn record_with_status(status: &str) -> IntakeRecordView {
        IntakeRecordView {
            file_title: "判决书.pdf".to_string(),
            contract_name: String::new(),
            client_name: String::new(),
            status_raw: status.to_string(),
            status_label: intake_status_label(status),
            time_text: "01-02 03:04".to_string(),
            error_message: String::new(),
        }
    }

    /// 状态中文化与 Apple `intakeStatusPresentation` 逐项对齐；大小写/空白不影响映射，未知状态原样展示。
    #[test]
    fn intake_status_label_maps_backend_statuses() {
        assert_eq!(intake_status_label("pending"), "待处理");
        assert_eq!(intake_status_label(" Pending "), "待处理");
        assert_eq!(intake_status_label("unmatched_client"), "未匹配客户");
        assert_eq!(intake_status_label("no_contract"), "未匹配项目");
        assert_eq!(intake_status_label("no_binding"), "未绑定文件夹");
        assert_eq!(intake_status_label("filed"), "已入卷");
        assert_eq!(intake_status_label("review_created"), "已入卷 · 已建审查");
        assert_eq!(intake_status_label("review_skipped"), "已入卷 · 未建审查");
        assert_eq!(intake_status_label("failed"), "处理失败");
        assert_eq!(intake_status_label("skipped"), "已跳过");
        assert_eq!(intake_status_label(""), "未知状态");
        assert_eq!(intake_status_label("brand_new_state"), "brand_new_state");
        assert_eq!(intake_status_chip_class("failed"), "chip-error");
        assert_eq!(intake_status_chip_class("pending"), "chip-warn");
        assert_eq!(intake_status_chip_class("filed"), "chip-meta");
    }

    /// 字段缺失 / 类型不对时回落默认值，绝不整行丢弃；非对象直接跳过。
    #[test]
    fn intake_record_from_value_tolerates_missing_and_odd_fields() {
        let view = intake_record_from_value(&json!({
            "file_title": " 起诉状.docx ",
            "status": "filed",
            "created_at": "2026-01-02T03:04:05+08:00",
            "error_message": null,
            "contract_name": 42
        }))
        .expect("对象行必须解析成功");
        assert_eq!(view.file_title, "起诉状.docx");
        assert_eq!(view.status_label, "已入卷");
        assert_eq!(view.time_text, "01-02 03:04");
        assert_eq!(view.error_message, "");
        assert_eq!(view.contract_name, "42");
        assert_eq!(view.client_name, "");

        assert!(intake_record_from_value(&json!("not-an-object")).is_none());
        assert!(intake_record_from_value(&json!(null)).is_none());
    }

    /// 微信消息时间戳回退：无 `created_at` 时用上海时区 `MM-DD HH:MM`，两者都无则明说未知。
    #[test]
    fn intake_time_text_falls_back_to_message_timestamp() {
        assert_eq!(
            intake_time_text("", 1_767_294_240),
            "01-02 03:04",
            "无 created_at 时用消息时间戳"
        );
        assert_eq!(shanghai_minute_text(0), "01-01 08:00");
        assert_eq!(intake_time_text("", 0), "时间未知");
        assert_eq!(
            intake_time_text("2026-01-02T03:04:05+08:00", 1_767_294_240),
            "01-02 03:04",
            "created_at 优先"
        );
    }

    /// 分组筛选：待处理只留未定案四种状态，已处理是补集，全部不过滤。
    #[test]
    fn intake_filter_groups_pending_and_handled_records() {
        let records = vec![
            record_with_status("pending"),
            record_with_status("filed"),
            record_with_status("no_binding"),
            record_with_status("failed"),
        ];
        let all = filter_intake_records(&records, IntakeFilter::All);
        assert_eq!(all.len(), 4);
        let pending = filter_intake_records(&records, IntakeFilter::Pending);
        let pending_statuses: Vec<&str> = pending
            .iter()
            .map(|record| record.status_raw.as_str())
            .collect();
        assert_eq!(pending_statuses, vec!["pending", "no_binding"]);
        let handled = filter_intake_records(&records, IntakeFilter::Handled);
        let handled_statuses: Vec<&str> = handled
            .iter()
            .map(|record| record.status_raw.as_str())
            .collect();
        assert_eq!(handled_statuses, vec!["filed", "failed"]);
        assert_eq!(IntakeFilter::from_dropdown(0), IntakeFilter::All);
        assert_eq!(IntakeFilter::from_dropdown(1), IntakeFilter::Pending);
        assert_eq!(IntakeFilter::from_dropdown(2), IntakeFilter::Handled);
        assert_eq!(IntakeFilter::from_dropdown(9), IntakeFilter::All);
    }

    /// 响应形状容错：`{total, items}` 为主，裸数组也接，乱形状落到空页；汇总文案对齐 Apple。
    #[test]
    fn intake_page_accepts_object_and_bare_array() {
        let page = intake_page(&json!({
            "total": 37,
            "items": [
                {"file_title": "a.pdf", "status": "pending"},
                "垃圾行",
                {"file_title": "b.docx", "status": "filed"}
            ]
        }));
        assert_eq!(page.total, Some(37));
        assert_eq!(page.records.len(), 2);
        assert_eq!(intake_summary_text(page.records.len(), page.total), "共 37 条 · 已加载最近 2 条");

        let bare = intake_page(&json!([{"file_title": "c.pdf", "status": "pending"}]));
        assert_eq!(bare.total, None);
        assert_eq!(bare.records.len(), 1);
        assert!(intake_page(&json!({"detail": "boom"})).records.is_empty());
        assert!(intake_page(&json!("boom")).records.is_empty());

        assert_eq!(intake_summary_text(20, Some(20)), "共 20 条");
        assert_eq!(intake_summary_text(20, None), "已加载最近 20 条");
        assert_eq!(intake_summary_text(0, Some(0)), "共 0 条");
    }

    /// 行文案：标题空回落「未命名来件」，副标题按「项目 → 客户 → 时间」拼接。
    #[test]
    fn intake_row_text_falls_back_when_fields_missing() {
        let mut record = record_with_status("pending");
        record.file_title = String::new();
        record.client_name = "张三".to_string();
        assert_eq!(intake_row_title(&record), "未命名来件");
        assert_eq!(intake_row_subtitle(&record), "张三 · 01-02 03:04");

        record.contract_name = "某合同".to_string();
        assert_eq!(
            intake_row_subtitle(&record),
            "某合同 · 01-02 03:04",
            "项目名存在时不再重复客户名"
        );

        assert_eq!(clip_text("一二三四五六", 4), "一二三…");
        assert_eq!(clip_text("短", 4), "短");
    }

    /// 趋势解析：非数组→空，无日期行跳过，整数/小数 token 都认。
    #[test]
    fn parse_usage_daily_tolerates_shapes() {
        let rows = parse_usage_daily(&json!([
            {"day": "2026-01-02", "runs": 3, "input_tokens": 1000, "output_tokens": 200},
            {"day": "", "runs": 9, "input_tokens": 1, "output_tokens": 1},
            "垃圾行",
            {"day": "2026-01-03", "runs": 1.0, "input_tokens": 100.5, "output_tokens": 0}
        ]));
        assert_eq!(rows.len(), 2);
        assert_eq!(rows[0].total_tokens, 1200);
        assert_eq!(rows[1].total_tokens, 100);
        assert_eq!(rows[1].runs, 1);
        assert!(parse_usage_daily(&json!({"days": []})).is_empty());
        assert!(parse_usage_daily(&json!(null)).is_empty());
    }

    /// 单日文案：日期裁剪到 `MM-DD`，文本条按窗口内峰值归一化（有耗用至少 1 格）。
    #[test]
    fn usage_daily_bar_text_formats_runs_tokens_and_blocks() {
        let rows = vec![
            DailyUsageRow {
                day: "2026-01-02".to_string(),
                runs: 3,
                total_tokens: 1200,
            },
            DailyUsageRow {
                day: "2026-01-03".to_string(),
                runs: 0,
                total_tokens: 120,
            },
        ];
        let max = usage_trend_max_tokens(&rows);
        assert_eq!(max, 1200);
        assert_eq!(
            usage_daily_bar_text(&rows[0], max),
            "01-02 · 3 轮 · 1200 tokens ████████████"
        );
        assert_eq!(
            usage_daily_bar_text(&rows[1], max),
            "01-03 · 0 轮 · 120 tokens █░░░░░░░░░░░"
        );
        assert_eq!(usage_bar_blocks(0, max, 12), "░░░░░░░░░░░░");
        // 峰值全 0 时不除零、不留负格数。
        assert_eq!(usage_trend_max_tokens(&rows[..0]), 1);
        assert_eq!(usage_bar_fraction(600, 1200), 0.5);
        assert_eq!(usage_bar_fraction(5, 0), 0.0);
        assert_eq!(usage_bar_fraction(9_999, 1200), 1.0);
    }

    /// 趋势汇总：空窗口明说没有记录；有记录报天数 / 轮次 / token 合计；只展示最近 N 天。
    #[test]
    fn usage_trend_summary_reports_empty_and_totals() {
        assert!(usage_trend_summary(&[]).contains("暂无用量记录"));
        let rows = vec![
            DailyUsageRow {
                day: "2026-01-01".to_string(),
                runs: 2,
                total_tokens: 800,
            },
            DailyUsageRow {
                day: "2026-01-02".to_string(),
                runs: 1,
                total_tokens: 400,
            },
        ];
        assert_eq!(usage_trend_summary(&rows), "2 天有记录 · 3 轮 · 合计 1200 tokens");
        assert_eq!(usage_trend_recent(&rows, 14).len(), 2);
        let recent = usage_trend_recent(&rows, 1);
        assert_eq!(recent.len(), 1);
        assert_eq!(recent[0].day, "2026-01-02");
    }
}

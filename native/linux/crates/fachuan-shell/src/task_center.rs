//! Task center dialog (`AdwDialog`: cross-session pending approvals/questions +
//! background task categories and cancellation) and the 30-day usage dialog.
//! Pure event-driven updates via `glib::spawn_future_local`.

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
    list_box.set_margin_bottom(16);
    list_box.set_margin_start(16);
    list_box.set_margin_end(16);

    let scroll = gtk4::ScrolledWindow::new();
    scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
    scroll.set_vexpand(true);
    scroll.set_hexpand(true);
    scroll.set_child(Some(&list_box));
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

/// Usage dialog (`AdwDialog`): 30-day runs / tokens / cache hit rate / budget bar.
pub fn open_usage_dialog(window: &libadwaita::ApplicationWindow, ctx: Arc<AppContext>) {
    let dialog = libadwaita::Dialog::new();
    dialog.set_title("最近 30 天用量");
    dialog.set_content_width(520);
    dialog.set_content_height(420);

    let toolbar = libadwaita::ToolbarView::new();
    toolbar.add_top_bar(&libadwaita::HeaderBar::new());

    let body = gtk4::Box::new(Orientation::Vertical, 10);
    body.set_margin_top(16);
    body.set_margin_bottom(16);
    body.set_margin_start(16);
    body.set_margin_end(16);

    let loading = gtk4::Label::new(Some("正在加载用量…"));
    loading.add_css_class("dim-label");
    loading.set_xalign(0.0);
    body.append(&loading);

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

    let weak_body = body.downgrade();
    let weak_dialog = dialog.downgrade();
    glib::spawn_future_local(async move {
        let Ok(result) = rx.recv().await else {
            return;
        };
        if weak_dialog.upgrade().is_none() {
            return;
        }
        let Some(body) = weak_body.upgrade() else {
            return;
        };
        while let Some(child) = body.first_child() {
            body.remove(&child);
        }
        match result {
            Ok(value) => fill_usage(&body, &value),
            Err(error) => {
                let label = gtk4::Label::new(Some(&format!("加载用量失败：{error}")));
                label.add_css_class("tone-error");
                label.set_wrap(true);
                label.set_xalign(0.0);
                body.append(&label);
            }
        }
    });

    dialog.present(Some(window));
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

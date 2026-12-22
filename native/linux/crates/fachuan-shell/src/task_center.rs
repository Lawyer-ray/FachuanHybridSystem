//! Task center dialog (cross-session pending approvals/questions + background
//! task categories and cancellation) and the usage dialog.

use std::cell::{Cell, RefCell};
use std::collections::HashSet;
use std::rc::Rc;
use std::sync::Arc;
use std::time::Duration;

use fachuan_core::AgentSession;
use gtk4::prelude::*;
use gtk4::{glib, Orientation};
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
    if fachuan_core::session_filter::SessionFilter::is_pending(session, pending_ids) && state != "running" {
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
    let dialog = gtk4::Window::new();
    dialog.set_title(Some("任务中心"));
    dialog.set_transient_for(Some(window));
    dialog.set_modal(true);
    dialog.set_default_size(760, 680);
    dialog.set_resizable(true);

    let root = gtk4::Box::new(Orientation::Vertical, 8);
    root.set_margin_top(16);
    root.set_margin_bottom(16);
    root.set_margin_start(16);
    root.set_margin_end(16);

    let header_row = gtk4::Box::new(Orientation::Horizontal, 8);
    let heading = gtk4::Label::new(Some("任务中心"));
    heading.add_css_class("title-3");
    heading.set_xalign(0.0);
    heading.set_hexpand(true);
    let sync_button = gtk4::Button::with_label("同步");
    sync_button.add_css_class("flat");
    header_row.append(&heading);
    header_row.append(&sync_button);
    root.append(&header_row);

    let list_box = gtk4::Box::new(Orientation::Vertical, 4);
    let scroll = gtk4::ScrolledWindow::new();
    scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
    scroll.set_vexpand(true);
    scroll.set_hexpand(true);
    scroll.set_child(Some(&list_box));
    root.append(&scroll);
    dialog.set_child(Some(&root));

    let closed = Rc::new(Cell::new(false));
    {
        let closed = closed.clone();
        dialog.connect_close_request(move |_| {
            closed.set(true);
            glib::Propagation::Proceed
        });
    }

    let rebuild: Rc<dyn Fn()> = {
        let list_box = list_box.clone();
        let ctx = ctx.clone();
        let on_open_session = on_open_session.clone();
        let dialog = dialog.clone();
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

            // Pending approvals across sessions.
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
                    );
                    list_box.append(&row);
                }
            }
            // Pending questions across sessions.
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
                    );
                    list_box.append(&row);
                }
            }

            // Background tasks by category.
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
                            .map(|value| std::mem::discriminant(&value) == std::mem::discriminant(&category))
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
                label.set_margin_top(16);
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
                    );
                    list_box.append(&row);
                }
            }
        })
    };

    rebuild();
    {
        let ctx = ctx.clone();
        let rebuild = rebuild.clone();
        sync_button.connect_clicked(move |_| {
            let store = ctx.store.clone();
            ctx.runtime.spawn(async move {
                store.load_sessions().await;
                store.load_pending().await;
            });
            let rebuild = rebuild.clone();
            glib::timeout_add_local_once(Duration::from_millis(500), move || rebuild());
        });
    }

    // Refresh the list when the store notifies (polled at low frequency).
    {
        let rebuild = rebuild.clone();
        let closed = closed.clone();
        let ctx = ctx.clone();
        let last = Rc::new(RefCell::new(String::new()));
        glib::timeout_add_local(Duration::from_millis(500), move || {
            if closed.get() {
                return glib::ControlFlow::Break;
            }
            let snapshot = format!(
                "{}|{}|{}|{}",
                ctx.store.sessions().len(),
                ctx.store.approvals().len(),
                ctx.store.questions().len(),
                ctx.store.is_streaming()
            );
            if *last.borrow() != snapshot {
                last.replace(snapshot);
                rebuild();
            }
            glib::ControlFlow::Continue
        });
    }

    dialog.present();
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

fn task_row(
    title: &str,
    state: &str,
    cancel_session_id: Option<String>,
    session_id: Option<String>,
    on_open_session: &Rc<dyn Fn(String)>,
    dialog: &gtk4::Window,
    ctx: &Arc<AppContext>,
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
        cancel.connect_clicked(move |_| {
            let session_id = session_id.clone();
            let ctx = ctx.clone();
            crate::dialogs::confirm_dialog(
                Some(dialog.clone()),
                "取消后台任务",
                "确定取消该后台任务？已生成的部分内容会保留在会话中。",
                "取消任务",
                move || {
                    let client = ctx.client.clone();
                    let session_id = session_id.clone();
                    let store = ctx.store.clone();
                    let ui_tx = ctx.ui_tx.clone();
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
                    });
                },
            );
        });
        row.append(&cancel);
    }
    row.upcast()
}

/// Usage dialog: 30-day runs / tokens / cache hit rate / monthly budget bar.
pub fn open_usage_dialog(window: &libadwaita::ApplicationWindow, ctx: Arc<AppContext>) {
    let dialog = gtk4::Window::new();
    dialog.set_title(Some("用量"));
    dialog.set_transient_for(Some(window));
    dialog.set_modal(true);
    dialog.set_default_size(520, 460);
    dialog.set_resizable(true);

    let root = gtk4::Box::new(Orientation::Vertical, 10);
    root.set_margin_top(16);
    root.set_margin_bottom(16);
    root.set_margin_start(16);
    root.set_margin_end(16);

    let heading = gtk4::Label::new(Some("最近 30 天用量"));
    heading.add_css_class("title-3");
    heading.set_xalign(0.0);
    root.append(&heading);

    let body = gtk4::Box::new(Orientation::Vertical, 6);
    root.append(&body);
    dialog.set_child(Some(&root));

    let (tx, rx) = async_channel::unbounded::<Result<Value, String>>();
    let closed = Rc::new(Cell::new(false));
    {
        let closed = closed.clone();
        dialog.connect_close_request(move |_| {
            closed.set(true);
            glib::Propagation::Proceed
        });
    }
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

    let loading = gtk4::Label::new(Some("正在加载用量…"));
    loading.add_css_class("dim-label");
    loading.set_xalign(0.0);
    body.append(&loading);

    {
        let closed = closed.clone();
        glib::timeout_add_local(Duration::from_millis(50), move || {
            if closed.get() {
                return glib::ControlFlow::Break;
            }
            while let Ok(result) = rx.try_recv() {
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
            }
            glib::ControlFlow::Continue
        });
    }

    dialog.present();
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

    let mut rows: Vec<String> = vec![
        format!("运行次数：{runs}（成功 {ok_runs} · 失败 {error_runs} · 取消 {cancelled_runs}）"),
        format!("Token：输入 {input_tokens} · 输出 {output_tokens} · 合计 {total_tokens}"),
        format!("缓存：命中率 {:.1}% · 命中读取 {cache_read}", cache_hit_rate * 100.0),
        format!("工具调用：{tool_calls} 次 · 平均耗时 {:.0} ms", avg_duration_ms),
    ];
    if budget_tokens > 0 {
        rows.push(format!("本月 Token：{month_tokens} / 预算 {budget_tokens}"));
    } else {
        rows.push(format!("本月 Token：{month_tokens}"));
    }
    for (index, text) in rows.iter().enumerate() {
        let label = gtk4::Label::new(Some(text));
        label.set_xalign(0.0);
        label.set_wrap(true);
        if index == 0 {
            label.add_css_class("heading");
        }
        body.append(&label);
    }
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

//! Application stylesheet layered on top of Libadwaita using modern CSS
//! custom properties (`var(--...)` + `color-mix()`), supporting light, dark
//! and high-contrast themes cleanly.

const CSS: &str = r#"
.sidebar-root {
  background-color: color-mix(in srgb, var(--window-fg-color) 3%, transparent);
}
.session-row {
  border-radius: 8px;
  padding: 6px 8px;
  min-height: 24px;
}
.session-row.active {
  background-color: color-mix(in srgb, var(--accent-bg-color) 20%, transparent);
}
.session-row:hover {
  background-color: color-mix(in srgb, var(--window-fg-color) 6%, transparent);
}
.group-header {
  padding: 4px 6px;
  border-radius: 6px;
}
.group-header:hover {
  background-color: color-mix(in srgb, var(--window-fg-color) 5%, transparent);
}
.bubble-user {
  background-color: color-mix(in srgb, var(--accent-bg-color) 15%, transparent);
  border-radius: 12px;
  padding: 10px 14px;
}
.bubble-assistant {
  background-color: color-mix(in srgb, var(--window-fg-color) 4%, transparent);
  border: 1px solid color-mix(in srgb, var(--window-fg-color) 8%, transparent);
  border-radius: 12px;
  padding: 10px 14px;
}
.bubble-tool {
  background-color: color-mix(in srgb, var(--window-fg-color) 3%, transparent);
  border: 1px solid color-mix(in srgb, var(--window-fg-color) 10%, transparent);
  border-radius: 8px;
  padding: 6px 10px;
}
.bubble-card-pending {
  background-color: color-mix(in srgb, var(--warning-bg-color) 14%, transparent);
  border: 1px solid color-mix(in srgb, var(--warning-bg-color) 45%, transparent);
  border-radius: 10px;
  padding: 10px 12px;
}
.composer-box {
  background-color: color-mix(in srgb, var(--window-fg-color) 4%, transparent);
  border: 1px solid color-mix(in srgb, var(--window-fg-color) 12%, transparent);
  border-radius: 12px;
  padding: 6px;
}
.composer-box.drop-active {
  border-color: var(--accent-bg-color);
  background-color: color-mix(in srgb, var(--accent-bg-color) 8%, transparent);
}
.composer-text {
  background-color: transparent;
}
.chip {
  border-radius: 6px;
  padding: 2px 6px;
  font-size: 0.85em;
}
.chip-cite {
  background-color: color-mix(in srgb, var(--accent-bg-color) 16%, transparent);
  color: var(--accent-color);
}
.chip-meta {
  background-color: color-mix(in srgb, var(--window-fg-color) 8%, transparent);
}
.chip-warn {
  background-color: color-mix(in srgb, var(--warning-bg-color) 22%, transparent);
}
.chip-error {
  background-color: color-mix(in srgb, var(--error-bg-color) 22%, transparent);
  color: var(--error-color);
}
.tone-muted { color: color-mix(in srgb, var(--window-fg-color) 55%, transparent); }
.tone-ok { color: var(--success-color); }
.tone-warn { color: var(--warning-color); }
.tone-error { color: var(--error-color); }
.diff-add {
  color: var(--success-color);
  font-family: monospace;
}
.diff-del {
  color: var(--error-color);
  font-family: monospace;
}
.diff-eq {
  font-family: monospace;
  color: color-mix(in srgb, var(--window-fg-color) 70%, transparent);
}
.code-label {
  font-family: monospace;
  background-color: color-mix(in srgb, var(--window-fg-color) 6%, transparent);
  border-radius: 6px;
  padding: 6px 8px;
}
.md-h1 {
  font-size: 1.35em;
  font-weight: 700;
  margin-top: 6px;
  margin-bottom: 2px;
}
.md-h2 {
  font-size: 1.2em;
  font-weight: 700;
  margin-top: 6px;
  margin-bottom: 2px;
}
.md-h3 {
  font-size: 1.08em;
  font-weight: 700;
  margin-top: 4px;
}
.md-h4 {
  font-size: 1.0em;
  font-weight: 700;
  margin-top: 2px;
}
.md-code-block {
  background-color: color-mix(in srgb, var(--window-fg-color) 6%, transparent);
  border: 1px solid color-mix(in srgb, var(--window-fg-color) 10%, transparent);
  border-radius: 8px;
}
.md-code-header {
  background-color: color-mix(in srgb, var(--window-fg-color) 5%, transparent);
  border-bottom: 1px solid color-mix(in srgb, var(--window-fg-color) 8%, transparent);
  padding: 3px 8px;
  border-top-left-radius: 8px;
  border-top-right-radius: 8px;
}
.md-code-body {
  font-family: monospace;
  padding: 8px 10px;
}
.md-quote {
  border-left: 3px solid color-mix(in srgb, var(--accent-bg-color) 70%, transparent);
  padding: 4px 10px;
  background-color: color-mix(in srgb, var(--window-fg-color) 3%, transparent);
  border-radius: 0 6px 6px 0;
}
.md-table-wrap {
  border: 1px solid color-mix(in srgb, var(--window-fg-color) 14%, transparent);
  border-radius: 8px;
  background-color: color-mix(in srgb, var(--window-fg-color) 2%, transparent);
}
.md-table-header {
  font-weight: 700;
  padding: 6px 10px;
  background-color: color-mix(in srgb, var(--window-fg-color) 6%, transparent);
  border-bottom: 1px solid color-mix(in srgb, var(--window-fg-color) 12%, transparent);
}
.md-table-cell {
  padding: 5px 10px;
  border-bottom: 1px solid color-mix(in srgb, var(--window-fg-color) 7%, transparent);
}
.thinking-text {
  color: color-mix(in srgb, var(--window-fg-color) 62%, transparent);
  font-size: 0.92em;
}
.badge-dot {
  border-radius: 6px;
  padding: 0 6px;
  font-size: 0.8em;
}
.badge-running {
  background-color: color-mix(in srgb, var(--accent-bg-color) 20%, transparent);
  color: var(--accent-color);
}
.badge-pending {
  background-color: color-mix(in srgb, var(--warning-bg-color) 28%, transparent);
}
.quick-chip:checked {
  background-color: color-mix(in srgb, var(--accent-bg-color) 25%, transparent);
}
.quote-bar {
  border-left: 3px solid color-mix(in srgb, var(--accent-bg-color) 70%, transparent);
  padding-left: 8px;
}
.empty-state {
  color: color-mix(in srgb, var(--window-fg-color) 55%, transparent);
  font-size: 1.15em;
}
.scroll-bottom-fab {
  border-radius: 999px;
  padding: 4px 12px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.22);
}
/* 键盘焦点可见环：仅键盘/读屏导航触发，鼠标点击不画轮廓。
   GTK 的 :focus-visible 沿祖先链传播（焦点控件的所有祖先都会命中），
   必须与 :focus 组合，把描边限定在焦点控件自身（同 libadwaita _drawing.scss）。 */
:focus:focus-visible {
  outline: 2px solid var(--accent-color);
  outline-offset: 2px;
}
"#;

pub fn install() {
    let provider = gtk4::CssProvider::new();
    provider.load_from_string(CSS);
    if let Some(display) = gtk4::gdk::Display::default() {
        gtk4::style_context_add_provider_for_display(
            &display,
            &provider,
            gtk4::STYLE_PROVIDER_PRIORITY_APPLICATION,
        );
    }
}

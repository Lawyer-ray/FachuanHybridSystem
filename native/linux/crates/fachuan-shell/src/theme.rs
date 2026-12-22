//! Small application stylesheet layered on top of Adwaita: bubble radii,
//! citation chips, diff line colours, status tone labels and sidebar rows.

const CSS: &str = r#"
.sidebar-root {
  background-color: alpha(@window_fg_color, 0.03);
}
.session-row {
  border-radius: 8px;
  padding: 6px 8px;
  min-height: 22px;
}
.session-row.active {
  background-color: alpha(@accent_bg_color, 0.22);
}
.session-row:hover {
  background-color: alpha(@window_fg_color, 0.06);
}
.group-header {
  padding: 4px 6px;
  border-radius: 6px;
}
.group-header:hover {
  background-color: alpha(@window_fg_color, 0.05);
}
.bubble-user {
  background-color: alpha(@accent_bg_color, 0.16);
  border-radius: 12px;
  padding: 8px 12px;
}
.bubble-assistant {
  background-color: alpha(@window_fg_color, 0.05);
  border-radius: 12px;
  padding: 8px 12px;
}
.bubble-tool {
  background-color: alpha(@window_fg_color, 0.03);
  border: 1px solid alpha(@window_fg_color, 0.10);
  border-radius: 8px;
  padding: 6px 10px;
}
.bubble-card-pending {
  background-color: alpha(@warning_bg_color, 0.14);
  border: 1px solid alpha(@warning_bg_color, 0.45);
  border-radius: 8px;
  padding: 10px 12px;
}
.composer-box {
  background-color: alpha(@window_fg_color, 0.04);
  border: 1px solid alpha(@window_fg_color, 0.12);
  border-radius: 12px;
  padding: 6px;
}
.composer-text {
  background-color: transparent;
}
.chip {
  border-radius: 6px;
  padding: 1px 6px;
  font-size: 0.85em;
}
.chip-cite {
  background-color: alpha(@accent_bg_color, 0.16);
  color: @accent_color;
}
.chip-meta {
  background-color: alpha(@window_fg_color, 0.08);
}
.chip-warn {
  background-color: alpha(@warning_bg_color, 0.22);
}
.chip-error {
  background-color: alpha(@error_bg_color, 0.22);
  color: @error_color;
}
.tone-muted { color: alpha(@window_fg_color, 0.55); }
.tone-ok { color: @success_color; }
.tone-warn { color: @warning_color; }
.tone-error { color: @error_color; }
.diff-add {
  color: @success_color;
  font-family: monospace;
}
.diff-del {
  color: @error_color;
  font-family: monospace;
}
.diff-eq {
  font-family: monospace;
  color: alpha(@window_fg_color, 0.7);
}
.code-label {
  font-family: monospace;
  background-color: alpha(@window_fg_color, 0.06);
  border-radius: 6px;
  padding: 6px 8px;
}
.thinking-text {
  color: alpha(@window_fg_color, 0.6);
  font-size: 0.92em;
}
.badge-dot {
  border-radius: 6px;
  padding: 0 6px;
  font-size: 0.8em;
}
.badge-running {
  background-color: alpha(@accent_bg_color, 0.2);
  color: @accent_color;
}
.badge-pending {
  background-color: alpha(@warning_bg_color, 0.28);
}
.quick-chip:checked {
  background-color: alpha(@accent_bg_color, 0.25);
}
.quote-bar {
  border-left: 3px solid alpha(@accent_bg_color, 0.7);
  padding-left: 8px;
}
.empty-state {
  color: alpha(@window_fg_color, 0.55);
  font-size: 1.15em;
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

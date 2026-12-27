//! Application stylesheet layered on top of Libadwaita using modern CSS
//! custom properties (`var(--...)` + `color-mix()`), supporting light, dark
//! and high-contrast themes cleanly.
//!
//! 辅助文字（`.dim-label` / `.tone-muted` / `.thinking-text` / `.empty-state` / `.diff-eq`）
//! 的对比度：libadwaita 默认 `.dim-label` 用 `opacity: var(--dim-opacity)`（浅色 55%）叠加在
//! 本身 80% 的 `--window-fg-color` 上，浅色底只剩 ~2.9:1，低于 WCAG AA 4.5:1（R1 P1②）。
//! 这里统一改为显式 `color-mix(..., 72%, transparent)`（有效 alpha ≈ 0.58）并取消整层
//! opacity，浅色底 ≈ 5.1:1、深色底 ≈ 8.2:1，视觉上仍比正文淡一档。改百分比前先过
//! `tests::dim_tokens_meet_wcag_aa_in_light_and_dark`。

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
/* 辅助文字：libadwaita 的 .dim-label 是整层 opacity 55%，浅色底只有 ~2.9:1（R1 P1②）。
   这里显式设色（同 currentColor 72% 混色，自动跟随所在容器前景）并把 opacity 拉回 1，
   禁用态才保留更淡。 */
.dim-label {
  opacity: 1;
  color: color-mix(in srgb, currentColor 72%, transparent);
}
.dim-label:disabled {
  opacity: 0.6;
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
.tone-muted { color: color-mix(in srgb, var(--window-fg-color) 72%, transparent); }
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
  color: color-mix(in srgb, var(--window-fg-color) 72%, transparent);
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
  color: color-mix(in srgb, var(--window-fg-color) 72%, transparent);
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
  color: color-mix(in srgb, var(--window-fg-color) 72%, transparent);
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

#[cfg(test)]
mod tests {
    use super::CSS;

    /// `--dim-label` 等辅助文字实际使用的混色百分比。
    const DIM_MIX_PERCENT: f64 = 72.0;

    fn srgb_to_linear(channel: f64) -> f64 {
        if channel <= 0.04045 {
            channel / 12.92
        } else {
            ((channel + 0.055) / 1.055).powf(2.4)
        }
    }

    /// WCAG 2.x 相对亮度（输入 sRGB 0-255）。
    fn luminance((r, g, b): (f64, f64, f64)) -> f64 {
        0.2126 * srgb_to_linear(r / 255.0)
            + 0.7152 * srgb_to_linear(g / 255.0)
            + 0.0722 * srgb_to_linear(b / 255.0)
    }

    fn contrast(a: (f64, f64, f64), b: (f64, f64, f64)) -> f64 {
        let (la, lb) = (luminance(a), luminance(b));
        let (light, dark) = if la >= lb { (la, lb) } else { (lb, la) };
        (light + 0.05) / (dark + 0.05)
    }

    /// 把 `color-mix(in srgb, fg <percent>%, transparent)` 再叠上 opacity 后合成到 bg 上。
    /// `fg` 与 `bg` 是 libadwaita 的 sRGB 0-255；`fg_alpha` 是前景自身的 alpha（window_fg_color 为 0.8）。
    fn composite(
        fg: (f64, f64, f64),
        fg_alpha: f64,
        mix_percent: f64,
        opacity: f64,
        bg: (f64, f64, f64),
    ) -> (f64, f64, f64) {
        let alpha = (fg_alpha * mix_percent / 100.0 * opacity).clamp(0.0, 1.0);
        (
            fg.0 * alpha + bg.0 * (1.0 - alpha),
            fg.1 * alpha + bg.1 * (1.0 - alpha),
            fg.2 * alpha + bg.2 * (1.0 - alpha),
        )
    }

    /// libadwaita 浅/深两套调色板里与本规则相关的常量（取自 libadwaita 1.9 gtk.css）。
    const LIGHT_BG: (f64, f64, f64) = (250.0, 250.0, 251.0);
    const LIGHT_FG: (f64, f64, f64) = (0.0, 0.0, 6.0);
    const LIGHT_FG_ALPHA: f64 = 0.8;
    const DARK_BG: (f64, f64, f64) = (34.0, 34.0, 38.0);
    const DARK_FG: (f64, f64, f64) = (255.0, 255.0, 255.0);
    const DARK_FG_ALPHA: f64 = 1.0;

    /// R1 P1②：浅色底上辅助文字必须 ≥ 4.5:1（深色底同样），且要比正文淡（< 正文对比度）。
    #[test]
    fn dim_tokens_meet_wcag_aa_in_light_and_dark() {
        let light_dim = composite(LIGHT_FG, LIGHT_FG_ALPHA, DIM_MIX_PERCENT, 1.0, LIGHT_BG);
        let light_ratio = contrast(light_dim, LIGHT_BG);
        assert!(
            light_ratio >= 4.5,
            "浅色底辅助文字对比度 {light_ratio:.2}:1 未达 AA 4.5:1（合成色 {light_dim:?}）"
        );
        let light_body = composite(LIGHT_FG, LIGHT_FG_ALPHA, 100.0, 1.0, LIGHT_BG);
        assert!(
            light_ratio < contrast(light_body, LIGHT_BG),
            "辅助文字必须仍比正文淡一档"
        );

        let dark_dim = composite(DARK_FG, DARK_FG_ALPHA, DIM_MIX_PERCENT, 1.0, DARK_BG);
        let dark_ratio = contrast(dark_dim, DARK_BG);
        assert!(
            dark_ratio >= 4.5,
            "深色底辅助文字对比度 {dark_ratio:.2}:1 未达 AA 4.5:1（合成色 {dark_dim:?}）"
        );

        // 反例自证：旧口径（55% 混色 / libadwaita .dim-label 的 opacity 55%）在浅色底确实不达标。
        let old_mix = composite(LIGHT_FG, LIGHT_FG_ALPHA, 55.0, 1.0, LIGHT_BG);
        assert!(contrast(old_mix, LIGHT_BG) < 4.5);
        let old_opacity = composite(LIGHT_FG, LIGHT_FG_ALPHA, 100.0, 0.55, LIGHT_BG);
        assert!(contrast(old_opacity, LIGHT_BG) < 4.5);
    }

    /// CSS 里不能再回退到旧的低对比度写法，`.dim-label` 必须显式设色并关掉整层 opacity。
    #[test]
    fn stylesheet_pins_accessible_dim_colors() {
        assert!(
            CSS.contains(".dim-label {\n  opacity: 1;\n  color: color-mix(in srgb, currentColor 72%, transparent);\n}"),
            "缺少 .dim-label 显式设色规则"
        );
        for legacy in [
            "var(--window-fg-color) 55%",
            "var(--window-fg-color) 62%",
            "var(--window-fg-color) 70%",
        ] {
            assert!(!CSS.contains(legacy), "CSS 又出现了低对比度混色：{legacy}");
        }
        for token in [".tone-muted {", ".thinking-text {", ".empty-state {", ".diff-eq {"] {
            let start = CSS.find(token).unwrap_or_else(|| panic!("缺少 {token}"));
            let block = &CSS[start..start + CSS[start..].find('}').unwrap_or(0)];
            assert!(
                block.contains("72%"),
                "{token} 应统一用 72% 混色以保证 AA：{block}"
            );
        }
    }
}

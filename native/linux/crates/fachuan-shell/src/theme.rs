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

// MARK: - 界面字号倍率（对齐 macOS FachuanChromeScale / FachuanMetadataScale / FachuanReadingTypography）

/// 界面铬件域（侧栏行 / 顶栏 / 操作按钮）阻尼：默认 0.25，封顶 1.15、下限 0.95。
pub fn chrome_scale(text_scale: f64) -> f64 {
    damped_scale(text_scale, 0.25, 0.95, 1.15)
}

/// 微弱元数据域（未读徽标 / 元信息 chip）阻尼：默认 0.15，封顶 1.08、下限 0.97。
pub fn metadata_scale(text_scale: f64) -> f64 {
    damped_scale(text_scale, 0.15, 0.97, 1.08)
}

/// 三域共用的阻尼曲线：倍率入 clamp → 默认倍率附近严格返回 1.0 → `1 + (applied - 1) * damping` 再入界。
fn damped_scale(text_scale: f64, damping: f64, minimum: f64, maximum: f64) -> f64 {
    let applied = crate::settings::text_scale::clamped(text_scale);
    if (applied - 1.0).abs() < 0.0001 {
        return 1.0;
    }
    (1.0 + (applied - 1.0) * damping).clamp(minimum, maximum)
}

/// 正文行距（13pt → 4pt 基线；18pt → 8pt；21pt → 9pt，维持 ~1.5x 中文呼吸感）。
#[allow(dead_code)] // 对齐 Apple `FachuanReadingTypography` 的纯函数；GTK 行距由 CSS 控制，留作后续接线与单测核对
pub fn line_spacing(body_size: f64) -> f64 {
    if !body_size.is_finite() || body_size <= 13.5 {
        return 4.0;
    }
    (body_size * 0.42).round().max(4.0)
}

/// 正文段距（13pt → 6pt 基线）。
#[allow(dead_code)] // 同上：纯函数对齐 Apple，供后续排版接线
pub fn paragraph_spacing(body_size: f64) -> f64 {
    if !body_size.is_finite() || body_size <= 13.5 {
        return 6.0;
    }
    (body_size * 0.55).round().max(6.0)
}

/// 正文列最大阅读宽（1.0 保持基准；1.4 约 +18%，封顶 960）。
#[allow(dead_code)] // 同上：纯函数对齐 Apple，供后续把 clamp 最大宽度按字号放宽时接线
pub fn reading_column_width(base: f64, text_scale: f64) -> f64 {
    if !base.is_finite() {
        return base;
    }
    let applied = crate::settings::text_scale::clamped(text_scale);
    if applied <= 1.0 {
        return base;
    }
    (base * (1.0 + (applied - 1.0) * 0.45)).round().min(960.0)
}

// MARK: - 分域字号表（基线倍数与 `CSS` 里的原始 `font-size` 一致）

/// 内容/可读性域（聊天正文、输入框、Markdown、气泡、空态、chip）：按完整倍率放大。
const CONTENT_FONT_BASELINES: &[(&str, f64)] = &[
    (".composer-text", 1.0),
    (".md-h1", 1.35),
    (".md-h2", 1.2),
    (".md-h3", 1.08),
    (".md-h4", 1.0),
    (".md-code-body", 1.0),
    (".md-quote", 1.0),
    (".md-table-cell", 1.0),
    (".bubble-assistant", 1.0),
    (".bubble-user", 1.0),
    (".empty-state", 1.15),
    (".chip", 0.85),
    // 引用 chip 总是与 `.chip` 同时挂上；单独列一行保证只挂 `chip-cite` 的宿主也跟着内容域。
    (".chip-cite", 0.85),
    // 引文条（`.quote-bar`）本身只设边框/内边距，字号由内容域统一接管。
    (".quote-bar", 1.0),
    (".thinking-text", 0.92),
    (".dim-label", 1.0),
];

/// 铬件域（侧栏行 / 分组头 / 滚动到底按钮）：走 [`chrome_scale`] 阻尼。
const CHROME_FONT_BASELINES: &[(&str, f64)] = &[
    (".session-row", 1.0),
    (".group-header", 1.0),
    (".scroll-bottom-fab", 1.0),
];

/// 元数据域（未读徽标 / 元信息 chip）：走 [`metadata_scale`] 阻尼。
const METADATA_FONT_BASELINES: &[(&str, f64)] = &[(".badge-dot", 0.8), (".chip-meta", 1.0)];

/// `CSS` 里写死像素的铬件尺寸（`(选择器, 属性, 基线像素)`）：倍率非 1.0 时按
/// [`chrome_scale`] 追加覆盖，让行高跟侧栏文字一起长，但同样受 0.95..1.15 阻尼约束。
const CHROME_LENGTH_BASELINES: &[(&str, &str, f64)] = &[(".session-row", "min-height", 24.0)];

/// 把 em 倍数格式化成 CSS 长度：最多 3 位小数、去尾零（`2.16em` / `1em`）。
fn em(value: f64) -> String {
    let rounded = (value * 1000.0).round() / 1000.0;
    let mut text = format!("{rounded:.3}");
    while text.ends_with('0') {
        text.pop();
    }
    if text.ends_with('.') {
        text.pop();
    }
    format!("{text}em")
}

/// 把像素长度格式化成 CSS 长度：最多 2 位小数、去尾零（`27.6px` / `24px`）。
///
/// 保留小数是刻意的：取整到整像素会让行高倍率跑出 [`chrome_scale`] 的阻尼区间
/// （24 × 1.15 = 27.6 取整成 28 已是 1.167×）。GTK4 的 CSS 长度按浮点解析，收小数。
fn px(value: f64) -> String {
    let rounded = (value * 100.0).round() / 100.0;
    let mut text = format!("{rounded:.2}");
    while text.ends_with('0') {
        text.pop();
    }
    if text.ends_with('.') {
        text.pop();
    }
    format!("{text}px")
}

/// 按界面字号倍率生成完整样式表：`CSS`（配色 / 对比度规则）原样保留，
/// 仅当倍率不是默认 1.0 时在末尾追加覆盖块（同优先级后写覆盖前写）：三域 `font-size`，
/// 外加固定像素铬件尺寸（如 `.session-row` 的 `min-height`）。
pub fn stylesheet(text_scale: f64) -> String {
    let content = crate::settings::text_scale::clamped(text_scale);
    if crate::settings::text_scale::is_default(content) {
        return CSS.to_string();
    }
    let mut sheet = String::from(CSS);
    sheet.push_str("/* 界面字号倍率：内容域完整放大，铬件/元数据域阻尼。 */\n");
    push_font_sizes(&mut sheet, CONTENT_FONT_BASELINES, content);
    push_font_sizes(&mut sheet, CHROME_FONT_BASELINES, chrome_scale(content));
    push_font_sizes(&mut sheet, METADATA_FONT_BASELINES, metadata_scale(content));
    push_chrome_lengths(&mut sheet, chrome_scale(content));
    sheet
}

fn push_font_sizes(sheet: &mut String, baselines: &[(&str, f64)], factor: f64) {
    for (selector, baseline) in baselines {
        sheet.push_str(&format!("{selector} {{ font-size: {}; }}\n", em(baseline * factor)));
    }
}

fn push_chrome_lengths(sheet: &mut String, factor: f64) {
    for (selector, property, baseline) in CHROME_LENGTH_BASELINES {
        sheet.push_str(&format!(
            "{selector} {{ {property}: {}; }}\n",
            px(baseline * factor)
        ));
    }
}

thread_local! {
    /// 当前生效的 provider：改字号时复用同一个 `CssProvider` 重新加载，
    /// 不再往 display 上叠加一层优先级相同的新 provider。
    static PROVIDER: std::cell::RefCell<Option<gtk4::CssProvider>> = const { std::cell::RefCell::new(None) };
}

/// 安装按 `text_scale` 缩放的样式表（默认倍率下与 [`install`] 等价）。
pub fn install_with_scale(text_scale: f64) {
    let sheet = stylesheet(text_scale);
    PROVIDER.with(|slot| {
        let existing = slot.borrow().clone();
        if let Some(provider) = existing {
            provider.load_from_string(&sheet);
            return;
        }
        let Some(display) = gtk4::gdk::Display::default() else {
            return;
        };
        let provider = gtk4::CssProvider::new();
        provider.load_from_string(&sheet);
        gtk4::style_context_add_provider_for_display(
            &display,
            &provider,
            gtk4::STYLE_PROVIDER_PRIORITY_APPLICATION,
        );
        slot.replace(Some(provider));
    });
}

/// 默认倍率入口（等价于 `install_with_scale(1.0)`）。启动路径现在由 `app.rs` 直接传
/// 用户字号，这里保留旧入口（bin crate 内暂无调用点）。
#[allow(dead_code)]
pub fn install() {
    install_with_scale(crate::settings::text_scale::DEFAULT);
}

#[cfg(test)]
mod tests {
    use super::*;

    /// `--dim-label` 等辅助文字实际使用的混色百分比。
    const DIM_MIX_PERCENT: f64 = 72.0;

    fn assert_close(actual: f64, expected: f64) {
        assert!(
            (actual - expected).abs() < 1e-6,
            "字号倍数 {actual} 与期望 {expected} 不符"
        );
    }

    /// 从生成样式表里读出某个选择器的 `font-size`（em）。
    fn generated_font_size(sheet: &str, selector: &str) -> f64 {
        let needle = format!("{selector} {{ font-size: ");
        let start = sheet
            .rfind(&needle)
            .unwrap_or_else(|| panic!("样式表里没有 {selector} 的 font-size 规则"))
            + needle.len();
        let end = sheet[start..]
            .find("em;")
            .unwrap_or_else(|| panic!("{selector} 的 font-size 缺少 em 单位"));
        sheet[start..start + end]
            .parse()
            .unwrap_or_else(|_| panic!("{selector} 的 font-size 不是数字"))
    }

    /// 从覆盖块里读出某个选择器的像素长度（如 `.session-row` 的 `min-height`）。
    fn generated_chrome_length(sheet: &str, selector: &str, property: &str) -> f64 {
        let needle = format!("{selector} {{ {property}: ");
        let start = sheet
            .rfind(&needle)
            .unwrap_or_else(|| panic!("样式表里没有 {selector} 的 {property} 规则"))
            + needle.len();
        let end = sheet[start..]
            .find("px;")
            .unwrap_or_else(|| panic!("{selector} 的 {property} 缺少 px 单位"));
        sheet[start..start + end]
            .parse()
            .unwrap_or_else(|_| panic!("{selector} 的 {property} 不是数字"))
    }

    /// 从 `CSS` 基线样式里读出某个选择器的 `font-size`（em）；未声明则为 `None`。
    fn baseline_font_size(selector: &str) -> Option<f64> {
        let start = CSS.find(&format!("{selector} {{"))?;
        let end = start + CSS[start..].find('}')?;
        let block = &CSS[start..end];
        let value_start = block.find("font-size: ")? + "font-size: ".len();
        let value_end = value_start + block[value_start..].find("em")?;
        block[value_start..value_end].trim().parse().ok()
    }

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

    /// 默认倍率 1.0 下生成的样式表与基线 `CSS` 完全一致（不追加任何 font-size 覆盖）。
    #[test]
    fn stylesheet_at_default_scale_equals_baseline() {
        assert_eq!(stylesheet(1.0), CSS);
        // 防御性 clamp 内的近默认值也视为默认（与 Apple clamp 后 isDefault 同义）。
        assert_eq!(stylesheet(f64::NAN), CSS);
    }

    /// 基线倍数表与 `CSS` 里已声明的 font-size 逐项一致，避免两处漂移。
    #[test]
    fn font_size_baselines_match_stylesheet_declarations() {
        for (selector, baseline) in CONTENT_FONT_BASELINES
            .iter()
            .chain(CHROME_FONT_BASELINES)
            .chain(METADATA_FONT_BASELINES)
        {
            if let Some(declared) = baseline_font_size(selector) {
                assert_close(*baseline, declared);
            }
        }
        // 抽检几处 CSS 确实写了的基线值。
        assert_eq!(baseline_font_size(".md-h1"), Some(1.35));
        assert_eq!(baseline_font_size(".chip"), Some(0.85));
        assert_eq!(baseline_font_size(".empty-state"), Some(1.15));
        assert_eq!(baseline_font_size(".thinking-text"), Some(0.92));
        assert_eq!(baseline_font_size(".badge-dot"), Some(0.8));
    }

    /// 160%：内容域标题整倍放大（h1 恰好 ×1.6），固定像素的侧栏行高只走铬件阻尼，
    /// 因子落在 [0.95, 1.15]；上一轮没覆盖到的 `.chip-cite` / `.quote-bar` 也在表内。
    #[test]
    fn stylesheet_at_160_percent_grows_content_and_holds_chrome_row_height() {
        let sheet = stylesheet(1.6);

        // 内容域：Markdown 标题按完整倍率长（2.16em / 1.92em / 1.728em / 1.6em）。
        let h1_baseline = baseline_font_size(".md-h1").expect("基线 CSS 应声明 .md-h1");
        assert_close(generated_font_size(&sheet, ".md-h1") / h1_baseline, 1.6);
        assert_close(generated_font_size(&sheet, ".md-h2"), 1.2 * 1.6);
        assert_close(generated_font_size(&sheet, ".md-h4"), 1.6);

        // 已声明但之前没有缩放覆盖的宿主：引用 chip 与引文条。
        assert!(CSS.contains(".chip-cite {"), "基线 CSS 应有 .chip-cite");
        assert!(CSS.contains(".quote-bar {"), "基线 CSS 应有 .quote-bar");
        assert_close(generated_font_size(&sheet, ".chip-cite"), 0.85 * 1.6);
        assert_close(generated_font_size(&sheet, ".quote-bar"), 1.6);

        // 元数据徽标与铬件 FAB 各归其域（缩放后仍能在表里读到）。
        assert_close(generated_font_size(&sheet, ".badge-dot"), 0.8 * 1.08);
        assert_close(generated_font_size(&sheet, ".scroll-bottom-fab"), 1.15);

        // 侧栏行高：24px × chrome_scale(1.6) = 27.6px，因子不越 [0.95, 1.15]。
        const ROW_MIN_HEIGHT_BASELINE: f64 = 24.0;
        let row_height = generated_chrome_length(&sheet, ".session-row", "min-height");
        let factor = row_height / ROW_MIN_HEIGHT_BASELINE;
        // 27.6 / 24.0 = 1.1500000000000001，浮点误差允许 1e-9 容差。
        assert!(
            factor >= 0.95 - 1e-9 && factor <= 1.15 + 1e-9,
            "160% 下侧栏行高因子 {factor} 越出 [0.95, 1.15]（{row_height}px）"
        );
        assert_close(factor, chrome_scale(1.6));
        // 取整到整像素会跑出阻尼区间（28/24 = 1.167），所以这里必须保留小数。
        assert!(sheet.contains(".session-row { min-height: 27.6px; }"));
    }

    /// 全部可调档位下侧栏行高因子都留在 [0.95, 1.15]；默认 100% 不追加任何覆盖块。
    #[test]
    fn chrome_row_height_factor_stays_within_damping_bounds() {
        const ROW_MIN_HEIGHT_BASELINE: f64 = 24.0;
        // 用户可调档位 0.9..1.6（步进 0.1）+ 防御性 clamp 边界 0.85 / 1.65。
        let scales = [0.85, 0.9, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.65];
        for scale in scales {
            let sheet = stylesheet(scale);
            let factor = generated_chrome_length(&sheet, ".session-row", "min-height")
                / ROW_MIN_HEIGHT_BASELINE;
            assert!(
                factor >= 0.95 - 1e-9 && factor <= 1.15 + 1e-9,
                "倍率 {scale} 下行高因子 {factor} 越出 [0.95, 1.15]"
            );
        }
        // 默认 100%：仍是基线 `CSS`（行高保底 24px，不追加覆盖）。
        assert_eq!(stylesheet(1.0), CSS);
        assert!(CSS.contains(".session-row {\n  border-radius: 8px;\n  padding: 6px 8px;\n  min-height: 24px;\n}"));
    }

    /// 1.6 倍率：内容域完整 ×1.6，铬件域阻尼后 ≤ 1.15，元数据域阻尼后 ≤ 1.08。
    #[test]
    fn stylesheet_scales_content_fully_and_damps_chrome_and_metadata() {
        let sheet = stylesheet(1.6);
        assert!(sheet.starts_with(CSS), "放大后的样式表必须保留基线 CSS");

        // 内容/可读性域：基线倍数 × 1.6。
        assert_close(generated_font_size(&sheet, ".composer-text"), 1.6);
        assert_close(generated_font_size(&sheet, ".md-h1"), 1.35 * 1.6);
        assert_close(generated_font_size(&sheet, ".md-h2"), 1.2 * 1.6);
        assert_close(generated_font_size(&sheet, ".md-h3"), 1.08 * 1.6);
        assert_close(generated_font_size(&sheet, ".empty-state"), 1.15 * 1.6);
        assert_close(generated_font_size(&sheet, ".chip"), 0.85 * 1.6);
        assert_close(generated_font_size(&sheet, ".thinking-text"), 0.92 * 1.6);
        assert_close(generated_font_size(&sheet, ".bubble-assistant"), 1.6);
        assert_close(generated_font_size(&sheet, ".bubble-user"), 1.6);
        assert_close(generated_font_size(&sheet, ".dim-label"), 1.6);

        // 铬件域：0.25 阻尼 → 1.6 时封顶 1.15。
        assert_close(generated_font_size(&sheet, ".session-row"), 1.15);
        assert!(generated_font_size(&sheet, ".session-row") <= 1.15 + 1e-6);
        assert_close(generated_font_size(&sheet, ".group-header"), 1.15);

        // 元数据域：0.15 阻尼 → 1.6 时封顶 1.08。
        assert_close(generated_font_size(&sheet, ".badge-dot"), 0.8 * 1.08);
        assert_close(generated_font_size(&sheet, ".chip-meta"), 1.08);
        assert!(generated_font_size(&sheet, ".chip-meta") <= 1.08 + 1e-6);

        // 全表校验：铬件 ≤1.15×基线、元数据 ≤1.08×基线。
        for (selector, baseline) in CHROME_FONT_BASELINES {
            assert!(generated_font_size(&sheet, selector) <= baseline * 1.15 + 1e-6);
        }
        for (selector, baseline) in METADATA_FONT_BASELINES {
            assert!(generated_font_size(&sheet, selector) <= baseline * 1.08 + 1e-6);
        }
    }

    /// 缩小时同样生效：内容域 0.9、铬件/元数据阻尼后分别不低于 0.95 / 0.97。
    #[test]
    fn stylesheet_shrinks_content_but_holds_chrome_and_metadata_floors() {
        let sheet = stylesheet(0.9);
        assert_close(generated_font_size(&sheet, ".composer-text"), 0.9);
        assert_close(generated_font_size(&sheet, ".md-h1"), 1.35 * 0.9);
        assert_close(chrome_scale(0.9), 0.975);
        assert_close(generated_font_size(&sheet, ".session-row"), 0.975);
        assert_close(metadata_scale(0.9), 0.985);
        assert_close(generated_font_size(&sheet, ".chip-meta"), 0.985);
        // 防御性 clamp 下限 0.85：铬件 0.9625（> 0.95）、元数据 0.9775（> 0.97）。
        assert_close(chrome_scale(0.85), 0.9625);
        assert_close(metadata_scale(0.85), 0.9775);
        assert_close(chrome_scale(0.5), 0.9625);
    }

    /// 阻尼与阅读排版纯函数逐项对齐 Apple `FachuanChromeScale` / `FachuanMetadataScale` /
    /// `FachuanReadingTypography`。
    #[test]
    fn damping_and_reading_typography_match_apple() {
        // 默认倍率附近严格返回 1.0。
        assert_eq!(chrome_scale(1.0), 1.0);
        assert_eq!(metadata_scale(1.0), 1.0);
        assert_eq!(chrome_scale(1.00005), 1.0);
        // 1.6 → 铬件 1 + 0.6*0.25 = 1.15（恰好封顶）、元数据 1.09 → 封顶 1.08。
        assert_close(chrome_scale(1.6), 1.15);
        assert_close(metadata_scale(1.6), 1.08);
        // 中间档不封顶：1.4 → 1.1 / 1.06。
        assert_close(chrome_scale(1.4), 1.1);
        assert_close(metadata_scale(1.4), 1.06);
        // 越界持久化值先入 clamp（1.65）：铬件 1.1625 → 1.15，元数据 1.0975 → 1.08。
        assert_close(chrome_scale(9.0), 1.15);
        assert_close(metadata_scale(9.0), 1.08);
        // 非有限值回落默认倍率。
        assert_eq!(chrome_scale(f64::NAN), 1.0);
        assert_eq!(metadata_scale(f64::NAN), 1.0);

        // 行距 / 段距：13pt 保底 4 / 6，18pt → 8 / 10，21pt → 9 / 12。
        assert_close(line_spacing(13.0), 4.0);
        assert_close(line_spacing(13.5), 4.0);
        assert_close(line_spacing(14.0), 6.0);
        assert_close(line_spacing(18.0), 8.0);
        assert_close(line_spacing(21.0), 9.0);
        assert_close(line_spacing(f64::NAN), 4.0);
        assert_close(paragraph_spacing(13.0), 6.0);
        assert_close(paragraph_spacing(18.0), 10.0);
        assert_close(paragraph_spacing(21.0), 12.0);
        assert_close(paragraph_spacing(f64::INFINITY), 6.0);

        // 阅读列宽：1.0 及以下保持基准；1.4 约 +18%；封顶 960。
        assert_close(reading_column_width(720.0, 1.0), 720.0);
        assert_close(reading_column_width(720.0, 0.9), 720.0);
        assert_close(reading_column_width(720.0, 1.4), 850.0);
        assert_close(reading_column_width(720.0, 1.6), 914.0);
        assert_close(reading_column_width(800.0, 1.6), 960.0);
    }
}

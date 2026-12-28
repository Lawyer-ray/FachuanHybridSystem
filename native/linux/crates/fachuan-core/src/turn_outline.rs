//! Parity module `turn_outline` (ported from native/apple FachuanKit).
//!
//! 轮次大纲 + 本轮输出速度/用量格式化（对齐 Apple `TurnOutline.swift`；语义权威是 Web 的
//! `frontend/src/features/copilot/domain/outline.ts`、`usage.ts`、`tokens.ts`）。
//! 边界：大纲基于**已加载窗口**——翻到更早历史后重新 build 即可，与 Web 同口径。
//! 时刻统一用 [`SystemTime`]（口径同 `models::CopilotMessage::tool_started_at`），换算成 Unix 毫秒。
use crate::draft::DraftKey;
use crate::models::{CopilotMessage, MessageRole};
use std::collections::{HashMap, HashSet};
use std::time::{SystemTime, UNIX_EPOCH};
/// 时间戳 → Unix 毫秒；Epoch 之前的时间按「无时间戳」处理（`None`）。
fn to_ms(time: Option<SystemTime>) -> Option<f64> {
    time.and_then(|value| value.duration_since(UNIX_EPOCH).ok())
        .map(|delta| delta.as_secs_f64() * 1000.0)
}

// MARK: - 轮次大纲
/// 大纲一项（对齐 Web `TurnOutline` / `TurnRail` 的数据源）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TurnOutlineItem {
    /// 1 起的轮号（按已加载窗口内顺序）。
    pub turn: usize,
    /// 该轮用户提问的消息 id —— 点击跳转的锚点，也是稳定标识。
    pub prompt_id: String,
    /// 该轮第一条有内容（非 failed 空回答）的回答 id；整轮失败 / 只有工具时缺省。
    pub answer_id: Option<String>,
    /// 用户问题前 40 字（换行归一为空格）。
    pub preview: String,
    /// 本轮实际产出的 agent（按首次出现顺序；旧数据按 pi）。
    pub agents: Vec<String>,
    /// 提问时刻；无时间戳的历史行为 `None`。
    pub at: Option<SystemTime>,
}
pub struct TurnOutline;
/// `build` 的中间草稿。
struct OutlineDraft {
    turn: usize,
    prompt_id: String,
    answer_id: Option<String>,
    preview: String,
    agents: Vec<String>,
    at: Option<SystemTime>,
}
impl TurnOutline {
    /// 预览长度上限（超出补省略号），与 Web `PREVIEW_MAX` 同值。
    pub const PREVIEW_MAX: usize = 40;
    /// 缺 `agentKind` 的旧消息归 `pi`（与 Web `DEFAULT_AGENT_KIND` 同值）。
    pub const DEFAULT_AGENT_KIND: &'static str = "pi";
    /// 综合结论不是某一栏的回答：不进 agents、不当 answer_id（与 Web `SYNTHESIS_AGENT_KIND` 同值）。
    pub const SYNTHESIS_AGENT_KIND: &'static str = "synthesis";
    /// 用户问题 → 单行预览：空白归一为单空格并去首尾空白；超过上限按 code point 截断并补 `…`。恰好等于上限时不补省略号。
    pub fn preview(content: &str, max_length: usize) -> String {
        let normalized = content.split_whitespace().collect::<Vec<_>>().join(" ");
        if normalized.chars().count() <= max_length { return normalized; }
        let head: String = normalized.chars().take(max_length).collect();
        format!("{head}…")
    }
    /// 把转录切成「一轮 = 一条提问 + 其后的回答」（长会话导航的数据源）。- 每条 `user` 开启一轮，`preview` 取该提问正文；`user` 之后的 `assistant` / `tool` 都属于该轮；- 窗口起点落在轮次中间时的前导 `assistant` / `tool` 没有可跳的提问，忽略；- `agent_kind == "synthesis"` 不进 `agents`、不当 `answer_id`；- `answer_id` 指向该轮第一条「非 failed 空回答」的 assistant；- `agents` 按首次出现顺序去重（缺 `agent_kind` 或空串按 `pi`）。与 Apple 的差异：`models::CopilotMessage` 没有 `createdAt`，因此 `at` 恒为 `None`。
    pub fn build(messages: &[CopilotMessage]) -> Vec<TurnOutlineItem> {
        let mut drafts: Vec<OutlineDraft> = Vec::new();
        for message in messages {
            if message.role == MessageRole::User {
                drafts.push(OutlineDraft {
                    turn: drafts.len() + 1,
                    prompt_id: message.id.clone(),
                    answer_id: None,
                    preview: Self::preview(&message.content, Self::PREVIEW_MAX),
                    agents: Vec::new(),
                    at: None,
                });
                continue;
            }
            // 窗口起点落在轮次中间：前面那几条没有可跳的提问，忽略。
            if drafts.is_empty() || message.role != MessageRole::Assistant { continue; }
            // 综合结论不是某一栏的回答，也未必落在它所属的那一轮之后：只跳过、不终止本轮。
            if message.agent_kind.as_deref() == Some(Self::SYNTHESIS_AGENT_KIND) { continue; }
            let index = drafts.len() - 1;
            let failed_empty = message.failed && message.content.trim().is_empty();
            if drafts[index].answer_id.is_none() && !failed_empty { drafts[index].answer_id = Some(message.id.clone()); }
            let agent = match message.agent_kind.as_deref() {
                Some(kind) if !kind.is_empty() => kind.to_string(),
                _ => Self::DEFAULT_AGENT_KIND.to_string(),
            };
            if !drafts[index].agents.contains(&agent) { drafts[index].agents.push(agent); }
        }
        drafts
            .into_iter()
            .map(|draft| TurnOutlineItem {
                turn: draft.turn,
                prompt_id: draft.prompt_id,
                answer_id: draft.answer_id,
                preview: draft.preview,
                agents: draft.agents,
                at: draft.at,
            })
            .collect()
    }
    /// 提问时刻的 `HH:mm`（对齐 Web `formatClock`）；`None` 入参返回 `None`。`utc_offset_minutes` 由壳层给出（例如上海为 `480`），避免本层依赖时区库。
    pub fn clock_text(at: Option<SystemTime>, utc_offset_minutes: i32) -> Option<String> {
        let ms = to_ms(at)?;
        let local = (ms / 1000.0) as i64 + i64::from(utc_offset_minutes) * 60;
        let hour = local.div_euclid(3600).rem_euclid(24);
        let minute = local.div_euclid(60).rem_euclid(60);
        Some(format!("{hour:02}:{minute:02}"))
    }
}

// MARK: - 轮次大纲的显示门槛与当前轮选择
/// 轮次大纲的显示门槛（纯逻辑）：上翻超过 60pt 且至少 4 轮才显示入口。
pub struct TurnOutlineVisibility;
impl TurnOutlineVisibility {
    /// 上翻阈值（pt）：与 Web `el.scrollTop > 60` 同值。
    pub const SCROLLED_UP_THRESHOLD: f64 = 60.0;
    /// 最少轮数：与 Web `turns.length >= 4` 同值。
    pub const MINIMUM_TURNS: usize = 4;
    /// 判当前轮的视口顶部偏移（pt）：与 Web `containerTop + 80` 同值。
    pub const ACTIVE_TOP_OFFSET: f64 = 80.0;
    /// 是否已上翻超过阈值（`scroll_top > 60`）。
    pub fn is_scrolled_up(scroll_top: f64) -> bool {
        scroll_top.is_finite() && scroll_top > Self::SCROLLED_UP_THRESHOLD
    }
    /// 是否显示轮次大纲入口。
    pub fn should_show(turns_count: usize, scrolled_up: bool) -> bool {
        turns_count >= Self::MINIMUM_TURNS && scrolled_up
    }
}
/// 当前轮高亮选择：按文档顺序取**最后一个**已到达视口顶部 +80pt 阅读线的提问锚点；没有任何锚点到达阅读线（或锚点尚未测量）时回退到 `fallback`（最后一条 user 消息）。
pub struct TurnOutlineActiveSelection;
impl TurnOutlineActiveSelection {
    /// - `visible_prompt_ids`：已到达阅读线（top <= 80pt）的提问消息 id；- `ordered`：当前大纲里提问 id 的文档顺序；`fallback`：可见集为空时的回退 promptId。
    pub fn resolve(visible_prompt_ids: &[String], ordered: &[String], fallback: Option<&str>) -> Option<String> {
        if visible_prompt_ids.is_empty() { return fallback.map(str::to_string); }
        let visible: HashSet<&String> = visible_prompt_ids.iter().collect();
        let mut resolved: Option<&String> = None;
        for id in ordered {
            if visible.contains(id) { resolved = Some(id); }
        }
        resolved.map(|id| id.clone()).or_else(|| fallback.map(str::to_string))
    }
}

// MARK: - 本轮输出统计格式化
/// 流式速度采样点（`at_ms` 相对某个单调起点的毫秒数，`tokens` 为累计估算 token）。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TurnStatsSample {
    pub at_ms: f64,
    pub tokens: f64,
}
impl TurnStatsSample {
    pub fn new(at_ms: f64, tokens: f64) -> Self { Self { at_ms, tokens } }
}
/// 分栏栏头徽标的展示结果（徽标一行文字 + 悬停明细）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LaneUsageChipPresentation {
    pub badge: String,
    pub detail: String,
}
/// 一栏用量的展示形状：实时账（[`TurnLaneStats`]）归一到这里，UI 只认这一个形状。**字段一律 `None` = 没这个数**（缺失与 0 是两件事）；`estimated == true` 时整行只加一个 `≈` 前缀。
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct LaneUsage {
    /// 输出 token（生成速度的分母）。
    pub output_tokens: Option<i32>,
    /// 输入 token（未命中缓存部分）。
    pub input_tokens: Option<i32>,
    pub cache_read_tokens: Option<i32>,
    pub cache_write_tokens: Option<i32>,
    /// 首字耗时（ms）；实时路径取不到，恒 `None`。
    pub ttft_ms: Option<f64>,
    /// 总耗时（ms）：实时 = 首字→结束。
    pub duration_ms: Option<f64>,
    /// 数值来自字符启发式估算（不是 provider 上报）：UI 必须加 `≈`。
    pub estimated: bool,
}
/// 单个 agent 栏（lane）的实时/完成统计；`exact_output_tokens == None` 表示尚未收到 `usage` 事件。
#[derive(Debug, Clone, PartialEq, Default)]
pub struct TurnLaneStats {
    pub first_delta_at: Option<SystemTime>,
    pub last_delta_at: Option<SystemTime>,
    pub done_at: Option<SystemTime>,
    pub estimated_tokens: i32,
    pub exact_output_tokens: Option<i32>,
    pub input_tokens: Option<i32>,
    pub cache_read_tokens: Option<i32>,
    pub cache_write_tokens: Option<i32>,
}
impl TurnLaneStats {
    fn bounds(&self) -> (Option<f64>, Option<f64>, Option<f64>) {
        (to_ms(self.first_delta_at), to_ms(self.last_delta_at), to_ms(self.done_at))
    }
    /// 该栏输出 token（精确值优先，未上报时用字符启发式估算）。
    pub fn output_tokens(&self) -> i32 { self.exact_output_tokens.unwrap_or(self.estimated_tokens) }
    /// 输出 token 是否为字符估算（UI 需加 `≈`）。
    pub fn is_estimated(&self) -> bool { self.exact_output_tokens.is_none() }
    /// 该栏生成耗时（首字 → 该栏 done / 最近 delta；缺首字为 0）。
    pub fn duration_ms(&self) -> f64 {
        let (first, last, done) = self.bounds();
        TurnStatsFormatting::elapsed_ms(first, last, done)
    }
}
/// 一轮对话的实时/完成统计；收到 `usage` 后只累加**输出** token（生成速度的分母）。
#[derive(Debug, Clone, PartialEq, Default)]
pub struct TurnRunStats {
    /// 所属草稿/会话键（切会话后按 key 隔离；本地稿建会话绑定后会更新为真实会话键）。
    pub draft_key: Option<DraftKey>,
    /// 首个正文 delta 到达时间（thinking 不计）。
    pub first_delta_at: Option<SystemTime>,
    /// 最近一次正文 delta 时间（流未结束时的参考终点）。
    pub last_delta_at: Option<SystemTime>,
    /// 流收尾时间（最后一栏 done 帧或 release 兜底；只落一次）。
    pub done_at: Option<SystemTime>,
    /// 字符启发式累计估算输出 token。
    pub estimated_tokens: i32,
    /// `usage` 事件的精确累计输出 token（未收到为 `None`）。
    pub exact_output_tokens: Option<i32>,
    /// 最近 4 秒的采样点 `[绝对毫秒, 累计估算 token]`。
    pub samples: Vec<TurnStatsSample>,
}
impl TurnRunStats {
    fn bounds(&self) -> (Option<f64>, Option<f64>, Option<f64>) {
        (to_ms(self.first_delta_at), to_ms(self.last_delta_at), to_ms(self.done_at))
    }
    /// 输出 token（精确值优先，未上报时用字符启发式估算）。
    pub fn output_tokens(&self) -> i32 { self.exact_output_tokens.unwrap_or(self.estimated_tokens) }
    /// 输出 token 是否为字符估算（UI 需加 `≈`）。
    pub fn is_estimated(&self) -> bool { self.exact_output_tokens.is_none() }
    /// 流式期间耗时（首字 → 最近 delta）。
    pub fn streaming_elapsed_ms(&self) -> f64 {
        let (first, last, _) = self.bounds();
        TurnStatsFormatting::elapsed_ms(first, last, None)
    }
    /// 完成后的生成耗时（首字 → 结束；缺 first_delta_at 时为 0）。
    pub fn duration_ms(&self) -> f64 {
        let (first, last, done) = self.bounds();
        TurnStatsFormatting::elapsed_ms(first, last, done)
    }
}
pub struct TurnStatsFormatting;
impl TurnStatsFormatting {
    /// 采样窗口：只留最近 4 秒（流式速度用 2s 窗口，更早的采样没有读者）。
    pub const SAMPLE_WINDOW_MS: f64 = 4000.0;
    /// 流式速度滑动窗口。
    pub const RATE_WINDOW_MS: f64 = 2000.0;

    // MARK: 字符启发式与速度
    /// 字符数 → token 估算：CJK ≈ 0.7 token/字，其余 ≈ 4 字符/token；区间与 Web `estimateTokens` 一致。
    pub fn estimate_tokens(text: &str) -> i32 {
        let mut cjk = 0u32;
        let mut other = 0u32;
        for ch in text.chars() {
            let value = ch as u32;
            if (0x3400..=0x9FFF).contains(&value)
                || (0xF900..=0xFAFF).contains(&value)
                || (0x3000..=0x303F).contains(&value)
                || (0xFF00..=0xFFEF).contains(&value)
            {
                cjk += 1;
            } else {
                other += 1;
            }
        }
        (f64::from(cjk) * 0.7 + f64::from(other) / 4.0).round() as i32
    }
    /// 采样追加后的裁剪（4 秒窗口）：边界 `t == now - window` 保留。
    pub fn trimmed_samples(samples: &[TurnStatsSample], now_ms: f64, window_ms: f64) -> Vec<TurnStatsSample> {
        let cutoff = now_ms - window_ms;
        match samples.iter().position(|sample| sample.at_ms >= cutoff) {
            Some(start) => samples[start..].to_vec(),
            None => samples.to_vec(),
        }
    }
    /// 滑动窗口内按采样斜率计算 tok/s；样本不足 / 时钟回拨 / 窗口内只剩最后一个采样时为 0。
    pub fn tokens_per_second(samples: &[TurnStatsSample], now_ms: f64, window_ms: f64) -> f64 {
        if samples.len() < 2 { return 0.0; }
        let Some(last) = samples.last() else { return 0.0 };
        if now_ms < last.at_ms { return 0.0; }
        let window_start = now_ms - window_ms;
        let Some(baseline_index) = samples.iter().position(|sample| sample.at_ms >= window_start) else {
            return 0.0;
        };
        if baseline_index == samples.len() - 1 { return 0.0; }
        let baseline = samples[baseline_index];
        let elapsed = (last.at_ms - baseline.at_ms) / 1000.0;
        if elapsed > 0.0 {
            (last.tokens - baseline.tokens) / elapsed
        } else {
            0.0
        }
    }
    /// 流式期间的实时速度：精确 `output_tokens > 0` 时按 `output_tokens / elapsed`；否则走采样窗口斜率；窗口内只有一个采样点时退回 `estimated_tokens / elapsed`。
    pub fn live_tokens_per_second(output_tokens: i32, estimated_tokens: i32, samples: &[TurnStatsSample], now_ms: f64, elapsed_ms: f64) -> f64 {
        if output_tokens > 0 { return if elapsed_ms > 0.0 { f64::from(output_tokens) / (elapsed_ms / 1000.0) } else { 0.0 }; }
        let windowed = Self::tokens_per_second(samples, now_ms, Self::RATE_WINDOW_MS);
        if windowed > 0.0 { return windowed; }
        if elapsed_ms <= 0.0 || estimated_tokens <= 0 { return 0.0; }
        f64::from(estimated_tokens) / (elapsed_ms / 1000.0)
    }
    /// 生成耗时（首字 → 结束；流未结束用最近一次 delta 兜底）。
    pub fn elapsed_ms(first_delta_ms: Option<f64>, last_delta_ms: Option<f64>, done_ms: Option<f64>) -> f64 {
        let Some(first) = first_delta_ms else { return 0.0 };
        let end = done_ms.or(last_delta_ms).unwrap_or(first);
        (end - first).max(0.0)
    }
    /// 生成速度（输出 token / 秒）；缺输出或缺耗时、或不足 0.1s 时返回 `None`（不显示，避免爆表）。
    pub fn lane_usage_speed(output_tokens: Option<i32>, duration_ms: Option<f64>) -> Option<f64> {
        let (Some(output_tokens), Some(duration_ms)) = (output_tokens, duration_ms) else {
            return None;
        };
        let seconds = duration_ms / 1000.0;
        // 不足 0.1s 不除：否则 3 个 token 能算出 3000 tok/s
        if seconds < 0.1 { return None; }
        Some(f64::from(output_tokens) / seconds)
    }

    // MARK: 人读格式
    /// token 数的人读格式：998 / 1.2k / 12k / 1.2M（对齐 Web `formatTokenCount`）。
    pub fn format_token_count(n: f64) -> String {
        if !n.is_finite() { return "0".to_string(); }
        let value = n.max(0.0).round();
        if value < 1000.0 { return format!("{}", value as i64); }
        if value < 10_000.0 { return format!("{}k", fixed(value / 1000.0, 1)); }
        if value < 1_000_000.0 { return format!("{}k", (value / 1000.0).round() as i64); }
        format!("{}M", fixed(value / 1_000_000.0, 1))
    }
    /// 速度人读格式：`<10` 两位小数、`10..<100` 一位、`>=100` 零位；非有限或 <=0 归 `0`。
    pub fn format_speed(tokens_per_second: f64) -> String {
        if !tokens_per_second.is_finite() || tokens_per_second <= 0.0 { return "0".to_string(); }
        if tokens_per_second >= 100.0 { return fixed(tokens_per_second, 0); }
        if tokens_per_second >= 10.0 { return fixed(tokens_per_second, 1); }
        fixed(tokens_per_second, 2)
    }
    /// 时长人读格式（跨分钟）：820ms / 3.4s / 1m12s。
    pub fn format_duration(ms: f64) -> String {
        if !ms.is_finite() || ms <= 0.0 { return "0s".to_string(); }
        if ms < 1000.0 { return format!("{}ms", ms.round() as i64); }
        let seconds = ms / 1000.0;
        if seconds < 10.0 { return format!("{}s", fixed(seconds, 1)); }
        if seconds < 60.0 { return format!("{}s", seconds.round() as i64); }
        let minutes = (seconds / 60.0).floor() as i64;
        let remainder = (seconds - minutes as f64 * 60.0).round() as i64;
        format!("{minutes}m{remainder:02}s")
    }
    /// 密集版秒数格式（不跨分钟）：`0.8s` / `3.0s` / `200s`；0ms 下限 0.1s。
    pub fn format_short_seconds(ms: f64) -> String {
        let seconds = (ms / 1000.0).max(0.1);
        if seconds < 100.0 {
            format!("{}s", fixed(seconds, 1))
        } else {
            format!("{}s", seconds.round() as i64)
        }
    }

    // MARK: TurnStatsView 文案
    /// 流式期间显示：`≈ N tok/s`；速率与估算都为 0 时隐藏（返回 `None`）。
    pub fn streaming_text(rate: f64, estimated_tokens: i32) -> Option<String> {
        if rate <= 0.0 && estimated_tokens == 0 { return None; }
        Some(format!("≈ {} tok/s", Self::format_speed(rate)))
    }
    /// 结束后显示：`[≈] N tokens · 平均 M tok/s · 用时 Ss`；速度不足 0.1s 时按 0 显示，不虚构数字。
    pub fn completed_text(output_tokens: i32, estimated: bool, duration_ms: f64) -> String {
        let approx = if estimated { "≈ " } else { "" };
        let speed = Self::lane_usage_speed(Some(output_tokens), Some(duration_ms)).unwrap_or(0.0);
        let tokens = Self::format_token_count(f64::from(output_tokens));
        let seconds = Self::format_short_seconds(duration_ms);
        format!("{approx}{tokens} tokens · 平均 {} tok/s · {seconds}", Self::format_speed(speed))
    }
    /// 流式期间文案（`TurnRunStats` 分支）：无首字或速率与估算都为零时整段隐藏。
    pub fn streaming_text_for(stats: &TurnRunStats, now: SystemTime) -> Option<String> {
        stats.first_delta_at?;
        let elapsed = stats.streaming_elapsed_ms();
        let now_ms = to_ms(Some(now))?;
        let rate = Self::live_tokens_per_second(
            stats.exact_output_tokens.unwrap_or(0),
            stats.estimated_tokens,
            &stats.samples,
            now_ms,
            elapsed,
        );
        Self::streaming_text(rate, stats.estimated_tokens)
    }
    /// 结束后文案（`TurnRunStats` 分支）：缺首字或 doneAt 时返回 `None`。
    pub fn completed_text_for(stats: &TurnRunStats) -> Option<String> {
        if stats.first_delta_at.is_none() || stats.done_at.is_none() { return None; }
        let estimated = stats.is_estimated();
        Some(Self::completed_text(stats.output_tokens(), estimated, stats.duration_ms()))
    }

    // MARK: 分栏用量
    /// 百分比：0.6234 → 62%。
    pub fn format_percent(ratio: f64) -> String {
        if !ratio.is_finite() { return "0%".to_string(); }
        format!("{}%", (ratio.clamp(0.0, 1.0) * 100.0).round() as i64)
    }
    /// 四桶之和（缺的桶按 0）。
    pub fn lane_usage_total(usage: &LaneUsage) -> i32 {
        let bucket = |value: Option<i32>| value.unwrap_or(0);
        bucket(usage.output_tokens)
            + bucket(usage.input_tokens)
            + bucket(usage.cache_read_tokens)
            + bucket(usage.cache_write_tokens)
    }
    /// 分栏缓存命中率（0~1）；分母含 cache 读与 cache 写——只除输入会把「全命中」算成 0%。
    pub fn lane_usage_cache_hit_rate(usage: &LaneUsage) -> Option<f64> {
        let read = usage.cache_read_tokens.unwrap_or(0);
        let denom = usage.input_tokens.unwrap_or(0) + read + usage.cache_write_tokens.unwrap_or(0);
        if denom <= 0 { return None; }
        Some(f64::from(read) / f64::from(denom))
    }
    /// 分栏生成速度（输出 token / 秒）；缺输出或缺耗时时 `None`。
    pub fn lane_usage_speed_of(usage: &LaneUsage) -> Option<f64> {
        Self::lane_usage_speed(usage.output_tokens, usage.duration_ms)
    }
    /// 分栏实时账 → 展示形状（首字耗时取不到，恒 `None`）。
    pub fn lane_usage_from_stats(stats: &TurnLaneStats) -> LaneUsage {
        LaneUsage {
            output_tokens: stats.exact_output_tokens,
            input_tokens: stats.input_tokens,
            cache_read_tokens: stats.cache_read_tokens,
            cache_write_tokens: stats.cache_write_tokens,
            ttft_ms: None,
            duration_ms: Some(stats.duration_ms()),
            estimated: stats.is_estimated(),
        }
    }
    /// 分栏徽标一行文字：`≈48.0 tok/s · 12k tok · 缓存 62%`（缺的段整段省略，估算只加一个 ≈ 前缀）。
    pub fn lane_usage_badge(usage: &LaneUsage) -> String {
        let approx = if usage.estimated { "≈" } else { "" };
        let mut parts: Vec<String> = Vec::new();
        if let Some(speed) = Self::lane_usage_speed_of(usage) {
            if speed > 0.0 { parts.push(format!("{} tok/s", Self::format_speed(speed))); }
        }
        let total = Self::lane_usage_total(usage);
        if total > 0 { parts.push(format!("{} tok", Self::format_token_count(f64::from(total)))); }
        if let Some(hit) = Self::lane_usage_cache_hit_rate(usage) { parts.push(format!("缓存 {}", Self::format_percent(hit))); }
        if parts.is_empty() { return String::new(); }
        format!("{approx}{}", parts.join(" · "))
    }
    /// 悬停明细：模型名 + 四桶 + 首字耗时 + 总耗时（缺的段整段省略；不含金额）。
    pub fn lane_usage_detail(usage: &LaneUsage, model: Option<&str>) -> String {
        let approx = if usage.estimated { "≈" } else { "" };
        let mut parts: Vec<String> = Vec::new();
        if let Some(model) = model.filter(|model| !model.is_empty()) { parts.push(format!("模型 {model}")); }
        let buckets = [
            ("输入", usage.input_tokens),
            ("输出", usage.output_tokens),
            ("缓存读", usage.cache_read_tokens),
            ("缓存写", usage.cache_write_tokens),
        ];
        for (label, value) in buckets {
            if let Some(value) = value.filter(|value| *value > 0) {
                let count = Self::format_token_count(f64::from(value));
                parts.push(format!("{label} {approx}{count} tok"));
            }
        }
        if let Some(ttft_ms) = usage.ttft_ms.filter(|ms| *ms > 0.0) { parts.push(format!("首字 {}", Self::format_duration(ttft_ms))); }
        if let Some(duration_ms) = usage.duration_ms.filter(|ms| *ms > 0.0) { parts.push(format!("总耗时 {}", Self::format_duration(duration_ms))); }
        parts.join(" · ")
    }
    /// 多答栏头用量徽标：给出一行徽标文字 + 悬停明细；无数字时返回 `None`。`require_done == true`（原生多答栏头只展示完成态静态数字）时该栏未 done 也隐藏。
    pub fn lane_usage_chip(stats: &TurnLaneStats, model: Option<&str>, require_done: bool) -> Option<LaneUsageChipPresentation> {
        if require_done && stats.done_at.is_none() { return None; }
        let usage = Self::lane_usage_from_stats(stats);
        if Self::lane_usage_total(&usage) <= 0 { return None; }
        let badge = Self::lane_usage_badge(&usage);
        if badge.is_empty() { return None; }
        Some(LaneUsageChipPresentation {
            badge,
            detail: Self::lane_usage_detail(&usage, model),
        })
    }
}
/// 固定小数位（对齐 JS `Number.prototype.toFixed`：对二进制原值按首位被舍数字 half-up 舍入）。不能直接用 `format!("{:.1}", …)`：Rust 用 round-half-to-even，`2.5` 会得到 `2`，而浏览器是 `3`；也不能先乘 `10^d` 再取整：`9.95 * 10` 恰好落在 `99.5`，会把浏览器的 `9.9` 算成 `10.0`。
pub(crate) fn fixed(value: f64, digits: usize) -> String {
    if !value.is_finite() { return "0".to_string(); }
    // 精确十进制展开（多留 30 位）后再按首位被舍数字 half-up。
    let text = format!("{:.*}", digits + 30, value.abs());
    let (whole, fraction) = text.split_once('.').unwrap_or((text.as_str(), ""));
    let (kept, dropped) = fraction.split_at(digits);
    let mut buffer: Vec<u8> = Vec::with_capacity(whole.len() + kept.len() + 1);
    buffer.extend_from_slice(whole.as_bytes());
    buffer.extend_from_slice(kept.as_bytes());
    if dropped.as_bytes().first().map(|digit| *digit >= b'5').unwrap_or(false) {
        let mut index = buffer.len();
        while index > 0 && buffer[index - 1] == b'9' {
            buffer[index - 1] = b'0';
            index -= 1;
        }
        if index == 0 { buffer.insert(0, b'1'); } else { buffer[index - 1] += 1; }
    }
    let split = buffer.len() - digits;
    let integer = std::str::from_utf8(&buffer[..split]).unwrap_or("0");
    let frac = std::str::from_utf8(&buffer[split..]).unwrap_or("");
    let zeroed = integer == "0" && frac.bytes().all(|byte| byte == b'0');
    let sign = if value < 0.0 && !zeroed { "-" } else { "" };
    if digits == 0 { format!("{sign}{integer}") } else { format!("{sign}{integer}.{frac}") }
}
/// 一轮统计的内存账（保留最近若干轮，只存不透明 id、时间与计数，不存正文）。与 Apple 的差异：Apple 是 `@MainActor` 单例 `.shared`；本层是纯值对象，由壳层持有一份，容量同样有界（只保留最近 [`TurnStatsLedger::CAPACITY`] 轮）。
#[derive(Debug, Clone, Default)]
pub struct TurnStatsLedger {
    stats_by_turn: HashMap<String, TurnRunStats>,
    /// 按 `(turn_id, lane)` 记录的分栏账（lane = agent kind；空串 = 单栏/未标注）。
    lane_stats_by_turn: HashMap<String, HashMap<String, TurnLaneStats>>,
    order: Vec<String>,
    bubble_to_turn: HashMap<String, String>,
    user_to_turn: HashMap<String, String>,
}
impl TurnStatsLedger {
    pub const CAPACITY: usize = 64;
    pub fn new() -> Self {
        Self::default()
    }
    /// 登记一轮：建立气泡 / 用户消息到轮次统计的映射。
    pub fn register(&mut self, turn_id: &str, user_id: Option<&str>, bubble_ids: &[String], draft_key: Option<&DraftKey>) {
        let stats = self.stats_by_turn.entry(turn_id.to_string()).or_default();
        stats.draft_key = draft_key.cloned();
        if !self.order.iter().any(|existing| existing == turn_id) { self.order.push(turn_id.to_string()); }
        for id in bubble_ids.iter().filter(|id| !id.is_empty()) {
            self.bubble_to_turn.insert(id.clone(), turn_id.to_string());
        }
        if let Some(user_id) = user_id.filter(|id| !id.is_empty()) { self.user_to_turn.insert(user_id.to_string(), turn_id.to_string()); }
        self.trim_overflow();
    }
    /// 本地稿建会话绑定后更新归属键。
    pub fn update_draft_key(&mut self, turn_id: Option<&str>, key: &DraftKey) {
        let Some(stats) = turn_id.and_then(|turn_id| self.stats_by_turn.get_mut(turn_id)) else {
            return;
        };
        if stats.draft_key.as_ref() != Some(key) { stats.draft_key = Some(key.clone()); }
    }
    /// 记录正文增量：累计估算 token、首/末 delta 时间与 4 秒采样窗口。`lane` 非 `None` 时同步写入该栏的账（整轮账与分栏账各一份）。
    pub fn record_delta(&mut self, turn_id: &str, lane: Option<&str>, chunks: &[String], at: SystemTime) {
        if chunks.is_empty() || !self.stats_by_turn.contains_key(turn_id) { return; }
        let added = estimate_chunks(chunks);
        let stats = self.stats_by_turn.get_mut(turn_id).expect("checked above");
        if stats.first_delta_at.is_none() { stats.first_delta_at = Some(at); }
        stats.last_delta_at = Some(at);
        stats.estimated_tokens += added;
        let now_ms = to_ms(Some(at)).unwrap_or(0.0);
        let mut samples = stats.samples.clone();
        samples.push(TurnStatsSample::new(now_ms, f64::from(stats.estimated_tokens)));
        stats.samples = TurnStatsFormatting::trimmed_samples(&samples, now_ms, TurnStatsFormatting::SAMPLE_WINDOW_MS);
        if let Some(lane) = lane { self.record_lane_delta(turn_id, lane, chunks, at); }
    }
    /// 只累加某一栏的分栏账（不触碰整轮账；多栏 flush 时整轮账由 `record_delta` 单独写入）。
    pub fn record_lane_delta(&mut self, turn_id: &str, lane: &str, chunks: &[String], at: SystemTime) {
        if chunks.is_empty() || !self.stats_by_turn.contains_key(turn_id) { return; }
        let added = estimate_chunks(chunks);
        let lane_stats = self.lane_stats_mut(turn_id, lane);
        if lane_stats.first_delta_at.is_none() { lane_stats.first_delta_at = Some(at); }
        lane_stats.last_delta_at = Some(at);
        lane_stats.estimated_tokens += added;
    }
    /// 记录 `usage` 事件（精确输出 token 累加；收到即标记 exact 存在，即使只报了输入侧）。`lane` 非 `None` 时同步累加该栏的四桶（`None` = 本次事件未上报该桶，不写 0）。
    pub fn record_usage(&mut self, turn_id: &str, lane: Option<&str>, output: i32, input: Option<i32>, cache_read: Option<i32>, cache_write: Option<i32>) {
        let Some(stats) = self.stats_by_turn.get_mut(turn_id) else { return };
        stats.exact_output_tokens = Some(stats.exact_output_tokens.unwrap_or(0) + output.max(0));
        if let Some(lane) = lane { self.record_lane_usage(turn_id, lane, output, input, cache_read, cache_write); }
    }
    /// 只累加某一栏的 `usage` 四桶（不触碰整轮账）。
    pub fn record_lane_usage(&mut self, turn_id: &str, lane: &str, output: i32, input: Option<i32>, cache_read: Option<i32>, cache_write: Option<i32>) {
        if !self.stats_by_turn.contains_key(turn_id) { return; }
        let lane_stats = self.lane_stats_mut(turn_id, lane);
        let accumulate = |current: Option<i32>, delta: Option<i32>| match delta {
            Some(delta) => Some(current.unwrap_or(0) + delta.max(0)),
            None => current,
        };
        lane_stats.exact_output_tokens =
            Some(lane_stats.exact_output_tokens.unwrap_or(0) + output.max(0));
        lane_stats.input_tokens = accumulate(lane_stats.input_tokens, input);
        lane_stats.cache_read_tokens = accumulate(lane_stats.cache_read_tokens, cache_read);
        lane_stats.cache_write_tokens = accumulate(lane_stats.cache_write_tokens, cache_write);
    }
    /// 记录结束（只落第一次，后续重复调用不覆盖）。- `lane == None`：整轮收尾；`lane != None`：该栏 done（先跑完的栏先落，不影响整轮 `done_at`）。
    pub fn record_done(&mut self, turn_id: &str, lane: Option<&str>, at: SystemTime) {
        if !self.stats_by_turn.contains_key(turn_id) { return; }
        if let Some(lane) = lane {
            let lane_stats = self.lane_stats_mut(turn_id, lane);
            if lane_stats.done_at.is_none() { lane_stats.done_at = Some(at); }
            return;
        }
        let stats = self.stats_by_turn.get_mut(turn_id).expect("checked above");
        if stats.done_at.is_none() { stats.done_at = Some(at); }
    }
    /// 按轮次与栏查该栏统计（多答栏头徽标用）。
    pub fn lane_stats(&self, turn_id: &str, lane: &str) -> Option<&TurnLaneStats> {
        self.lane_stats_by_turn.get(turn_id)?.get(lane)
    }
    /// 按气泡 id 反查所属轮次，再按栏查该栏统计。
    pub fn lane_stats_for_bubble(&self, bubble_id: &str, lane: &str) -> Option<&TurnLaneStats> {
        self.lane_stats(self.bubble_to_turn.get(bubble_id)?, lane)
    }
    /// 按用户消息 id 反查所属轮次，再按栏查该栏统计。
    pub fn lane_stats_for_user(&self, user_id: &str, lane: &str) -> Option<&TurnLaneStats> {
        self.lane_stats(self.user_to_turn.get(user_id)?, lane)
    }
    /// 按气泡 id 查该轮统计（多栏各气泡共享同一轮）。
    pub fn stats_for_bubble(&self, bubble_id: &str) -> Option<&TurnRunStats> {
        self.stats_by_turn.get(self.bubble_to_turn.get(bubble_id)?)
    }
    /// 按用户消息 id 查该轮统计。
    pub fn stats_for_user(&self, user_id: &str) -> Option<&TurnRunStats> {
        self.stats_by_turn.get(self.user_to_turn.get(user_id)?)
    }
    /// 按草稿键取最近一轮统计（切到从未跑过的新会话时返回 `None`）。
    pub fn latest_stats(&self, key: &DraftKey) -> Option<&TurnRunStats> {
        self.order
            .iter()
            .rev()
            .filter_map(|turn_id| self.stats_by_turn.get(turn_id))
            .find(|stats| stats.draft_key.as_ref() == Some(key))
    }
    /// 移除一轮（会话删除/登出清退）。
    pub fn forget(&mut self, turn_id: &str) {
        self.stats_by_turn.remove(turn_id);
        self.lane_stats_by_turn.remove(turn_id);
        self.order.retain(|existing| existing != turn_id);
        self.bubble_to_turn.retain(|_, value| value.as_str() != turn_id);
        self.user_to_turn.retain(|_, value| value.as_str() != turn_id);
    }
    /// 清空全部（测试隔离用）。
    pub fn reset(&mut self) {
        self.stats_by_turn.clear();
        self.lane_stats_by_turn.clear();
        self.order.clear();
        self.bubble_to_turn.clear();
        self.user_to_turn.clear();
    }
    fn lane_stats_mut(&mut self, turn_id: &str, lane: &str) -> &mut TurnLaneStats {
        self.lane_stats_by_turn
            .entry(turn_id.to_string())
            .or_default()
            .entry(lane.to_string())
            .or_default()
    }
    fn trim_overflow(&mut self) {
        while self.order.len() > Self::CAPACITY {
            let oldest = self.order.remove(0);
            self.stats_by_turn.remove(&oldest);
            self.lane_stats_by_turn.remove(&oldest);
            self.bubble_to_turn.retain(|_, value| value.as_str() != oldest);
            self.user_to_turn.retain(|_, value| value.as_str() != oldest);
        }
    }
}
fn estimate_chunks(chunks: &[String]) -> i32 {
    chunks
        .iter()
        .map(|chunk| TurnStatsFormatting::estimate_tokens(chunk))
        .sum()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::draft::DraftDestination;
    use crate::draft_storage::AccountNamespace;
    use crate::models::ScopeKind;
    use std::time::Duration;
    fn message(role: MessageRole, id: &str, content: &str) -> CopilotMessage {
        CopilotMessage { id: id.to_string(), role, content: content.to_string(), ..Default::default() }
    }
    fn assistant(id: &str, content: &str, agent_kind: Option<&str>) -> CopilotMessage {
        CopilotMessage { agent_kind: agent_kind.map(str::to_string), ..message(MessageRole::Assistant, id, content) }
    }
    fn ids(values: &[&str]) -> Vec<String> {
        values.iter().map(|value| value.to_string()).collect()
    }
    fn at(ms: u64) -> SystemTime {
        UNIX_EPOCH + Duration::from_millis(ms)
    }
    fn draft_key(session: &str) -> DraftKey {
        DraftKey {
            account: AccountNamespace::temporary(),
            destination: DraftDestination::Session(session.to_string()),
            kind: Some(ScopeKind::Chat),
            ref_id: None,
        }
    }
    #[test]
    fn preview_and_clock_text() {
        assert_eq!(TurnOutline::preview("  样例\n问题\t正文  ", 40), "样例 问题 正文");
        let exact = "字".repeat(TurnOutline::PREVIEW_MAX);
        assert_eq!(TurnOutline::preview(&exact, TurnOutline::PREVIEW_MAX), exact, "恰好等于上限不补省略号");
        let preview = TurnOutline::preview(&"字".repeat(TurnOutline::PREVIEW_MAX + 5), TurnOutline::PREVIEW_MAX);
        assert_eq!(preview.chars().count(), TurnOutline::PREVIEW_MAX + 1);
        assert!(preview.ends_with('…'));
        // 2026-12-23T02:05:00Z = 上海 10:05。
        let instant = at(1_797_991_500_000);
        assert_eq!(TurnOutline::clock_text(Some(instant), 480).as_deref(), Some("10:05"));
        assert_eq!(TurnOutline::clock_text(Some(instant), 0).as_deref(), Some("02:05"));
        assert_eq!(TurnOutline::clock_text(None, 480), None);
    }
    #[test]
    fn build_groups_turns_and_skips_synthesis() {
        let mut failed_empty = assistant("a-failed", "   ", Some("case"));
        failed_empty.failed = true;
        let messages = vec![
            assistant("orphan", "前一轮的回答", Some("case")), // 窗口起点落在轮次中间 → 忽略
            message(MessageRole::User, "u1", "第一个问题"),
            failed_empty,
            assistant("a1", "回答一", Some("case")),
            assistant("a2", "回答二", Some("contract")),
            assistant("a3", "另一栏回答", Some("case")),
            assistant("s1", "综合结论", Some(TurnOutline::SYNTHESIS_AGENT_KIND)),
            message(MessageRole::User, "u2", "第二个问题"),
            assistant("a4", "回答三", None),
        ];
        let outline = TurnOutline::build(&messages);
        assert_eq!(outline.len(), 2);
        assert_eq!(outline[0].turn, 1);
        assert_eq!(outline[0].prompt_id, "u1");
        assert_eq!(outline[0].answer_id.as_deref(), Some("a1"), "failed 空回答不当 answer");
        assert_eq!(outline[0].preview, "第一个问题");
        assert_eq!(outline[0].agents, ids(&["case", "contract"]), "synthesis 不进 agents 且按首次出现去重");
        assert!(outline[0].at.is_none());
        assert_eq!(outline[1].prompt_id, "u2");
        assert_eq!(outline[1].answer_id.as_deref(), Some("a4"));
        assert_eq!(outline[1].agents, ids(&[TurnOutline::DEFAULT_AGENT_KIND]));
        assert!(TurnOutline::build(&[]).is_empty());
    }
    #[test]
    fn visibility_thresholds_and_active_selection() {
        assert!(!TurnOutlineVisibility::is_scrolled_up(60.0));
        assert!(TurnOutlineVisibility::is_scrolled_up(60.1));
        assert!(!TurnOutlineVisibility::is_scrolled_up(f64::NAN));
        assert!(TurnOutlineVisibility::should_show(4, true));
        assert!(!TurnOutlineVisibility::should_show(4, false));
        assert!(!TurnOutlineVisibility::should_show(3, true));
        let ordered = ids(&["u1", "u2", "u3"]);
        assert_eq!(TurnOutlineActiveSelection::resolve(&ids(&["u1", "u3"]), &ordered, Some("u3")).as_deref(), Some("u3"));
        assert_eq!(TurnOutlineActiveSelection::resolve(&ids(&["ux"]), &ordered, Some("u3")).as_deref(), Some("u3"));
        assert_eq!(TurnOutlineActiveSelection::resolve(&[], &ordered, Some("u2")).as_deref(), Some("u2"));
        assert_eq!(TurnOutlineActiveSelection::resolve(&[], &ordered, None), None);
    }
    #[test]
    fn estimate_tokens_and_sliding_window_rate() {
        assert_eq!(TurnStatsFormatting::estimate_tokens(""), 0);
        assert_eq!(TurnStatsFormatting::estimate_tokens("样例文本样例文本样例"), 7);
        assert_eq!(TurnStatsFormatting::estimate_tokens("abcdefghij"), 3);
        assert_eq!(TurnStatsFormatting::estimate_tokens("，。"), 1);
        let samples = vec![
            TurnStatsSample::new(1000.0, 10.0),
            TurnStatsSample::new(2000.0, 20.0),
            TurnStatsSample::new(3000.0, 40.0),
        ];
        assert_eq!(TurnStatsFormatting::trimmed_samples(&samples, 4000.0, 4000.0).len(), 3, "边界保留");
        let trimmed = TurnStatsFormatting::trimmed_samples(&samples, 6500.0, 4000.0);
        assert_eq!(trimmed.len(), 1);
        assert_eq!(trimmed[0].at_ms, 3000.0);
        assert_eq!(TurnStatsFormatting::trimmed_samples(&samples, 1000.0, 100.0).len(), 3, "无采样越过 cutoff 时原样返回");
        // baseline 落在 t=2000（20 token），last 在 t=3000（40 token）→ 20 tok/s。
        let rate = TurnStatsFormatting::tokens_per_second(&samples, 4000.0, 2000.0);
        assert!((rate - 20.0).abs() < 1e-9, "rate={rate}");
        assert_eq!(TurnStatsFormatting::tokens_per_second(&samples, 5000.0, 2000.0), 0.0, "窗口内只剩最后一个采样");
        assert_eq!(TurnStatsFormatting::tokens_per_second(&samples, 500.0, 2000.0), 0.0, "时钟回拨");
        assert_eq!(TurnStatsFormatting::tokens_per_second(&samples[..1], 4000.0, 2000.0), 0.0);
        // 精确 outputTokens 优先，其次窗口斜率，再次估算 / elapsed。
        assert_eq!(TurnStatsFormatting::live_tokens_per_second(40, 99, &samples, 3000.0, 2000.0), 20.0);
        assert!(TurnStatsFormatting::live_tokens_per_second(0, 99, &samples, 3000.0, 2000.0) > 0.0);
        let single = vec![TurnStatsSample::new(2000.0, 30.0)];
        assert_eq!(TurnStatsFormatting::live_tokens_per_second(0, 20, &single, 2000.0, 2000.0), 10.0);
        assert_eq!(TurnStatsFormatting::live_tokens_per_second(40, 0, &samples, 3000.0, 0.0), 0.0);
    }
    #[test]
    fn elapsed_and_speed_guards_short_durations() {
        assert_eq!(TurnStatsFormatting::elapsed_ms(None, Some(100.0), Some(200.0)), 0.0);
        assert_eq!(TurnStatsFormatting::elapsed_ms(Some(100.0), Some(900.0), None), 800.0, "流未结束用最近 delta");
        assert_eq!(TurnStatsFormatting::elapsed_ms(Some(100.0), Some(900.0), Some(1200.0)), 1100.0);
        assert_eq!(TurnStatsFormatting::elapsed_ms(Some(1000.0), Some(900.0), Some(900.0)), 0.0, "时钟回拨按 0");
        assert_eq!(TurnStatsFormatting::lane_usage_speed(Some(30), Some(2000.0)), Some(15.0));
        assert_eq!(TurnStatsFormatting::lane_usage_speed(Some(3), Some(99.0)), None, "不足 0.1s 不算速度");
        assert_eq!(TurnStatsFormatting::lane_usage_speed(None, Some(2000.0)), None);
        assert_eq!(TurnStatsFormatting::lane_usage_speed(Some(30), None), None);
    }
    #[test]
    fn human_readable_formats_match_web() {
        assert_eq!(TurnStatsFormatting::format_token_count(998.0), "998");
        assert_eq!(TurnStatsFormatting::format_token_count(1240.0), "1.2k");
        assert_eq!(TurnStatsFormatting::format_token_count(12_340.0), "12k");
        assert_eq!(TurnStatsFormatting::format_token_count(1_240_000.0), "1.2M");
        assert_eq!(TurnStatsFormatting::format_token_count(f64::NAN), "0");
        assert_eq!(TurnStatsFormatting::format_speed(0.0), "0");
        assert_eq!(TurnStatsFormatting::format_speed(4.5), "4.50");
        assert_eq!(TurnStatsFormatting::format_speed(12.34), "12.3");
        assert_eq!(TurnStatsFormatting::format_speed(123.6), "124");
        assert_eq!(fixed(2.5, 0), "3", "JS toFixed 是 half-up，Rust 默认格式会给 2");
        assert_eq!(fixed(9.95, 1), "9.9", "不能先乘 10^1 再取整");
        assert_eq!(TurnStatsFormatting::format_duration(0.0), "0s");
        assert_eq!(TurnStatsFormatting::format_duration(820.0), "820ms");
        assert_eq!(TurnStatsFormatting::format_duration(3400.0), "3.4s");
        assert_eq!(TurnStatsFormatting::format_duration(12_400.0), "12s");
        assert_eq!(TurnStatsFormatting::format_duration(72_000.0), "1m12s");
        assert_eq!(TurnStatsFormatting::format_short_seconds(0.0), "0.1s");
        assert_eq!(TurnStatsFormatting::format_short_seconds(800.0), "0.8s");
        assert_eq!(TurnStatsFormatting::format_short_seconds(200_000.0), "200s");
    }
    #[test]
    fn streaming_completed_and_lane_usage_texts() {
        assert_eq!(TurnStatsFormatting::streaming_text(0.0, 0), None, "速率与估算都为 0 时整段隐藏");
        assert_eq!(TurnStatsFormatting::streaming_text(0.0, 12).as_deref(), Some("≈ 0 tok/s"));
        assert_eq!(TurnStatsFormatting::streaming_text(48.0, 0).as_deref(), Some("≈ 48.0 tok/s"));
        assert_eq!(TurnStatsFormatting::completed_text(1200, false, 2000.0), "1.2k tokens · 平均 600 tok/s · 2.0s");
        assert_eq!(TurnStatsFormatting::completed_text(3, true, 50.0), "≈ 3 tokens · 平均 0 tok/s · 0.1s");
        let streaming = TurnRunStats {
            first_delta_at: Some(at(1000)), last_delta_at: Some(at(3000)), estimated_tokens: 40,
            samples: vec![TurnStatsSample::new(1000.0, 10.0), TurnStatsSample::new(3000.0, 40.0)],
            ..TurnRunStats::default()
        };
        let text = TurnStatsFormatting::streaming_text_for(&streaming, at(3000)).expect("streaming text");
        assert!(text.starts_with("≈ "), "{text}");
        assert!(TurnStatsFormatting::streaming_text_for(&TurnRunStats::default(), at(3000)).is_none());
        assert!(TurnStatsFormatting::completed_text_for(&streaming).is_none(), "未 done 没有完成态文案");
        let done = TurnRunStats { done_at: Some(at(5000)), exact_output_tokens: Some(1200), ..streaming };
        assert_eq!(TurnStatsFormatting::completed_text_for(&done).as_deref(), Some("1.2k tokens · 平均 300 tok/s · 4.0s"));
        let usage = LaneUsage {
            output_tokens: Some(600), input_tokens: Some(380), cache_read_tokens: Some(1000),
            cache_write_tokens: Some(20), ttft_ms: None, duration_ms: Some(12_500.0), estimated: false,
        };
        assert_eq!(TurnStatsFormatting::lane_usage_total(&usage), 2000);
        assert_eq!(TurnStatsFormatting::format_percent(TurnStatsFormatting::lane_usage_cache_hit_rate(&usage).unwrap()), "71%");
        assert_eq!(TurnStatsFormatting::lane_usage_badge(&usage), "48.0 tok/s · 2.0k tok · 缓存 71%");
        assert_eq!(TurnStatsFormatting::lane_usage_detail(&usage, Some("样例模型")),
            "模型 样例模型 · 输入 380 tok · 输出 600 tok · 缓存读 1.0k tok · 缓存写 20 tok · 总耗时 13s");
        let estimated = LaneUsage { output_tokens: Some(0), input_tokens: Some(10), estimated: true, ..LaneUsage::default() };
        assert_eq!(TurnStatsFormatting::lane_usage_badge(&estimated), "≈10 tok · 缓存 0%");
        assert_eq!(TurnStatsFormatting::lane_usage_badge(&LaneUsage::default()), "");
        assert_eq!(TurnStatsFormatting::lane_usage_detail(&LaneUsage::default(), Some("")), "");
        let lane = TurnLaneStats {
            first_delta_at: Some(at(1000)), last_delta_at: Some(at(2000)),
            exact_output_tokens: Some(240), input_tokens: Some(100), ..TurnLaneStats::default()
        };
        assert_eq!(lane.output_tokens(), 240);
        assert!(!lane.is_estimated());
        assert_eq!(lane.duration_ms(), 1000.0);
        assert!(TurnStatsFormatting::lane_usage_chip(&lane, None, true).is_none(), "未 done 时栏头徽标隐藏");
        let chip = TurnStatsFormatting::lane_usage_chip(&TurnLaneStats { done_at: Some(at(2000)), ..lane }, Some("样例模型"), true)
            .expect("chip");
        assert_eq!(chip.badge, "240 tok/s · 340 tok · 缓存 0%");
        assert!(chip.detail.starts_with("模型 样例模型 · "));
        assert!(TurnStatsFormatting::lane_usage_chip(&TurnLaneStats::default(), None, false).is_none());
    }
    #[test]
    fn ledger_tracks_turn_and_lane_stats_by_id() {
        let mut ledger = TurnStatsLedger::new();
        let key = draft_key("s1");
        ledger.register("turn-1", Some("u1"), &ids(&["b1", "b2"]), Some(&key));
        ledger.record_delta("turn-1", Some("case"), &ids(&["样例回答"]), at(1000));
        ledger.record_delta("turn-1", Some("contract"), &ids(&["另一栏"]), at(1500));
        ledger.record_usage("turn-1", Some("case"), 120, Some(100), Some(500), Some(10));
        ledger.record_done("turn-1", Some("case"), at(2000));
        ledger.record_done("turn-1", None, at(2500));
        ledger.record_done("turn-1", None, at(9000)); // 重复 done 不覆盖
        let stats = ledger.stats_for_user("u1").expect("turn stats");
        assert_eq!(stats.done_at, Some(at(2500)));
        assert_eq!(stats.exact_output_tokens, Some(120));
        assert_eq!(stats.first_delta_at, Some(at(1000)));
        assert!(!stats.samples.is_empty(), "整轮账留采样点");
        assert_eq!(ledger.stats_for_bubble("b2").map(|item| item.done_at), Some(Some(at(2500))));
        let case_lane = ledger.lane_stats_for_bubble("b1", "case").expect("case lane");
        assert_eq!(case_lane.exact_output_tokens, Some(120));
        assert_eq!(case_lane.input_tokens, Some(100));
        assert_eq!(case_lane.cache_read_tokens, Some(500));
        assert_eq!(case_lane.done_at, Some(at(2000)));
        assert!(case_lane.estimated_tokens > 0, "分栏账同时累计估算 token");
        let contract_lane = ledger.lane_stats("turn-1", "contract").expect("contract lane");
        assert_eq!(contract_lane.exact_output_tokens, None);
        assert!(contract_lane.is_estimated());
        assert!(contract_lane.done_at.is_none());
        assert_eq!(ledger.lane_stats_for_user("u1", "case").map(|item| item.input_tokens), Some(Some(100)));
        assert_eq!(ledger.latest_stats(&key).map(|item| item.output_tokens()), Some(120));
        assert!(ledger.latest_stats(&draft_key("s2")).is_none());
        assert!(ledger.lane_stats("turn-1", "missing").is_none());
        assert!(ledger.stats_for_bubble("missing").is_none());
        // 绑定会话后归属键更新，按新 key 可查到。
        let bound = draft_key("session-9");
        ledger.update_draft_key(Some("turn-1"), &bound);
        assert!(ledger.latest_stats(&bound).is_some());
        assert!(ledger.latest_stats(&key).is_none());
        // 未登记的轮次：写入被静默忽略，不建假账。
        ledger.record_delta("ghost", Some("case"), &ids(&["样例"]), at(1000));
        ledger.record_usage("ghost", None, 50, None, None, None);
        assert!(ledger.lane_stats("ghost", "case").is_none());
        ledger.forget("turn-1");
        assert!(ledger.stats_for_user("u1").is_none());
        assert!(ledger.stats_for_bubble("b1").is_none());
        ledger.reset();
        assert!(ledger.latest_stats(&bound).is_none());
    }
    #[test]
    fn ledger_capacity_drops_oldest_turn() {
        let mut ledger = TurnStatsLedger::new();
        for index in 0..(TurnStatsLedger::CAPACITY + 2) {
            let turn_id = format!("turn-{index}");
            ledger.register(&turn_id, Some(&turn_id), &[turn_id.clone()], None);
        }
        assert!(ledger.stats_for_bubble("turn-0").is_none(), "超出容量的最早一轮被淘汰");
        assert!(ledger.stats_for_bubble("turn-1").is_none());
        assert!(ledger.stats_for_bubble("turn-2").is_some());
        assert!(ledger.stats_for_bubble(&format!("turn-{}", TurnStatsLedger::CAPACITY + 1)).is_some());
    }
}
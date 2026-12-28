using System.Globalization;
using System.Text;

namespace Fachuan.Core;

// 轮次大纲 + 本轮输出速度/用量格式化（纯模型，无 IO）。
//
// 语义权威是 Web，Mac 端 `native/apple/FachuanKit/Sources/FachuanKit/TurnOutline.swift` 已逐条对齐，
// 本文件是它的 C# 移植：
// - `frontend/src/features/copilot/domain/outline.ts` 的 `buildTurnOutline` / `previewOf`
//   （以及 `outline.test.ts` 的全部用例）；
// - `frontend/src/features/copilot/domain/usage.ts` 的 `formatTokenCount` / `formatSpeed` /
//   `formatShortSeconds` / `formatDuration` / `elapsedMs` / `laneUsageSpeed`；
// - `frontend/src/features/copilot/domain/tokens.ts` 的 `estimateTokens` / `tokensPerSecond`；
// - `frontend/src/features/copilot/components/TurnStatsView.tsx` 的流式/结束两态文案。
//
// 边界：大纲基于**已加载窗口**——翻到更早历史后重新 build 即可，与 Web 同口径。

// MARK: - 轮次大纲

/// <summary>大纲一项（对齐 Web <c>TurnOutline</c> / <c>TurnRail</c> 的数据源）。</summary>
public sealed class TurnOutlineItem
{
    /// <summary>1 起的轮号（按已加载窗口内顺序）。</summary>
    public int Turn { get; init; }
    /// <summary>该轮用户提问的消息 id —— 点击跳转的锚点。</summary>
    public string PromptId { get; init; } = "";
    /// <summary>该轮第一条有内容（非 failed 空回答）的回答 id；整轮失败 / 只有工具时缺省。</summary>
    public string? AnswerId { get; init; }
    /// <summary>用户问题前 40 字（换行归一为空格）。</summary>
    public string Preview { get; init; } = "";
    /// <summary>本轮实际产出的 agent（按首次出现顺序；旧数据按 pi）。</summary>
    public IReadOnlyList<string> Agents { get; init; } = Array.Empty<string>();
    /// <summary>提问时刻；无时间戳的历史行为 null。</summary>
    public DateTimeOffset? At { get; init; }

    /// <summary>稳定标识：用 PromptId（该轮用户消息 id 不随重新构建漂移）。</summary>
    public string Id => PromptId;
}

public static class TurnOutline
{
    /// <summary>预览长度上限（超出补省略号），与 Web <c>PREVIEW_MAX</c> 同值。</summary>
    public const int PreviewMax = 40;
    /// <summary>缺 <c>AgentKind</c> 的旧消息归 <c>pi</c>（与 Web <c>DEFAULT_AGENT_KIND</c> 同值）。</summary>
    public const string DefaultAgentKind = "pi";
    /// <summary>综合结论不是某一栏的回答：不进 agents、不当 answerId（与 Web <c>SYNTHESIS_AGENT_KIND</c> 同值）。</summary>
    public const string SynthesisAgentKind = "synthesis";

    /// <summary>
    /// 用户问题 → 单行预览：空白归一为单空格并去首尾空白；超过上限按 Unicode scalar 截断并补 <c>…</c>。
    ///
    /// 与 Web <c>previewOf</c> 同语义：<c>content.replace(/\s+/g, ' ').trim()</c> 后按 code point 数截断，
    /// 恰好等于上限时不补省略号（按 UTF-16 <c>Length</c> 截会把 emoji 代理对劈开）。
    /// </summary>
    public static string Preview(string? content, int maxLength = PreviewMax)
    {
        var normalized = string.Join(' ', (content ?? "").Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries));
        if (maxLength < 0) return normalized;
        var scalars = 0;
        foreach (var _ in normalized.EnumerateRunes()) scalars++;
        if (scalars <= maxLength) return normalized;
        var builder = new StringBuilder();
        var taken = 0;
        foreach (var rune in normalized.EnumerateRunes())
        {
            if (taken == maxLength) break;
            builder.Append(rune.ToString());
            taken++;
        }
        return builder.Append('…').ToString();
    }

    /// <summary>
    /// 把转录切成「一轮 = 一条提问 + 其后的回答」（长会话导航的数据源）。
    ///
    /// 逐条对齐 Web <c>buildTurnOutline</c>：
    /// - 每条 <c>user</c> 开启一轮，<c>Preview</c> 取该提问正文，<c>At</c> 取 <c>CreatedAt</c>；
    /// - <c>user</c> 之后的 <c>assistant</c> / <c>tool</c> 都属于该轮（多答归一轮）；
    /// - 窗口起点落在轮次中间时的前导 <c>assistant</c> / <c>tool</c> 没有可跳的提问，忽略；
    /// - <c>AgentKind == "synthesis"</c> 的消息不进 <c>Agents</c>、不当 <c>AnswerId</c>；
    /// - <c>AnswerId</c> 指向该轮第一条「非 failed 空回答」的 assistant（failed 且正文 trim 后为空跳过）；
    /// - <c>Agents</c> 按首次出现顺序去重（缺 <c>AgentKind</c> 或空串按 <c>pi</c>）。
    /// </summary>
    public static IReadOnlyList<TurnOutlineItem> Build(IEnumerable<CopilotMessage> messages)
    {
        var drafts = new List<Draft>();
        foreach (var message in messages)
        {
            if (message.Role == MessageRole.User)
            {
                drafts.Add(new Draft
                {
                    Turn = drafts.Count + 1,
                    PromptId = message.Id,
                    Preview = Preview(message.Content),
                    At = Instant(message.CreatedAt),
                });
                continue;
            }
            // 窗口起点落在轮次中间：前面那几条没有可跳的提问，忽略。
            if (drafts.Count == 0 || message.Role != MessageRole.Assistant) continue;
            // 综合结论不是某一栏的回答，也未必落在它所属的那一轮之后：只跳过、不终止本轮。
            if (message.AgentKind == SynthesisAgentKind) continue;
            var draft = drafts[^1];
            var failedEmpty = message.Failed && string.IsNullOrWhiteSpace(message.Content);
            if (draft.AnswerId == null && !failedEmpty) draft.AnswerId = message.Id;
            var agent = string.IsNullOrEmpty(message.AgentKind) ? DefaultAgentKind : message.AgentKind;
            if (!draft.Agents.Contains(agent)) draft.Agents.Add(agent);
        }
        var outline = new List<TurnOutlineItem>(drafts.Count);
        foreach (var draft in drafts)
        {
            outline.Add(new TurnOutlineItem
            {
                Turn = draft.Turn,
                PromptId = draft.PromptId,
                AnswerId = draft.AnswerId,
                Preview = draft.Preview,
                Agents = draft.Agents,
                At = draft.At,
            });
        }
        return outline;
    }

    /// <summary>
    /// 提问时刻的 <c>HH:mm</c>（对齐 Web <c>formatClock</c>）；<c>at</c> 为 null 时返回 null。
    /// <c>timeZone</c> 注入以便测试；缺省用本机时区。
    /// </summary>
    public static string? ClockText(DateTimeOffset? at, TimeZoneInfo? timeZone = null)
    {
        if (at is not { } instant) return null;
        var zone = timeZone ?? TimeZoneInfo.Local;
        var local = TimeZoneInfo.ConvertTime(instant, zone);
        return local.ToString("HH:mm", CultureInfo.InvariantCulture);
    }

    // CopilotMessage.CreatedAt 是 DateTime（CopilotStore 用 DateTime.Now，历史行用 TimeText.ParseIso
    // 转成的 LocalDateTime）；DateTimeOffset(DateTime) 对 Local/Unspecified 按本机时区、对 Utc 按 UTC 解释。
    private static DateTimeOffset? Instant(DateTime? value) => value is { } dt ? new DateTimeOffset(dt) : null;

    private sealed class Draft
    {
        public int Turn { get; init; }
        public string PromptId { get; init; } = "";
        public string? AnswerId { get; set; }
        public string Preview { get; init; } = "";
        public List<string> Agents { get; } = new();
        public DateTimeOffset? At { get; init; }
    }
}

// MARK: - 轮次大纲的显示门槛与当前轮选择（对齐 Web MessageList.tsx / TurnRail.tsx）

/// <summary>
/// 轮次大纲的显示门槛（纯逻辑）：对齐 Web <c>MessageList.tsx</c> 的
/// <c>scrollTop &gt; 60 &amp;&amp; turns.length &gt;= 4</c>——上翻超过 60pt 且至少 4 轮才显示入口。
/// 短会话给一条竖条只是噪声；贴顶（未上翻）时不显示。
/// </summary>
public static class TurnOutlineVisibility
{
    /// <summary>上翻阈值（pt）：与 Web <c>el.scrollTop &gt; 60</c> 同值。</summary>
    public const double ScrolledUpThreshold = 60;
    /// <summary>最少轮数：与 Web <c>turns.length &gt;= 4</c> 同值。</summary>
    public const int MinimumTurns = 4;
    /// <summary>判当前轮的视口顶部偏移（pt）：与 Web <c>containerTop + 80</c> 同值。</summary>
    public const double ActiveTopOffset = 80;

    /// <summary>是否已上翻超过阈值（<c>scrollTop &gt; 60</c>，对齐 Web；非有限值视为未上翻）。</summary>
    public static bool IsScrolledUp(double scrollTop) => double.IsFinite(scrollTop) && scrollTop > ScrolledUpThreshold;

    /// <summary>是否显示轮次大纲入口。</summary>
    public static bool ShouldShow(int turnsCount, bool scrolledUp) => turnsCount >= MinimumTurns && scrolledUp;
}

/// <summary>
/// 当前轮高亮选择（纯逻辑）：对齐 Web <c>MessageList.tsx</c> 的滚动测法——
/// 按文档顺序取**最后一个**已到达视口顶部 +80pt 阅读线的提问锚点；
/// 没有任何锚点到达阅读线（或锚点尚未测量）时回退到 <c>fallback</c>（最后一条 user 消息）。
/// </summary>
public static class TurnOutlineActiveSelection
{
    /// <param name="visiblePromptIds">已到达阅读线（top &lt;= <see cref="TurnOutlineVisibility.ActiveTopOffset"/>）的提问消息 id。</param>
    /// <param name="ordered">当前大纲里提问 id 的文档顺序（<see cref="TurnOutline.Build"/> 产出的顺序）。</param>
    /// <param name="fallback">可见集为空时回退的 promptId（通常为最后一条 user 消息）。</param>
    public static string? Resolve(
        IReadOnlyCollection<string> visiblePromptIds,
        IReadOnlyList<string> ordered,
        string? fallback = null)
    {
        if (visiblePromptIds.Count == 0) return fallback;
        var visible = new HashSet<string>(visiblePromptIds, StringComparer.Ordinal);
        string? resolved = null;
        foreach (var id in ordered)
        {
            if (visible.Contains(id)) resolved = id;
        }
        return resolved ?? fallback;
    }
}

/// <summary>当前轮高亮快照：入口是否显示 + 当前轮 promptId（未显示时为 null）。</summary>
public readonly record struct TurnOutlineScrollState(bool Visible, string? ActivePromptId);

/// <summary>
/// 滚动测法的纯核心（Mac <c>TurnOutlineScrollTracker.resolveState</c> 的等价物）。
/// Shell 侧滚动跟踪器把测到的各提问锚点 <c>minY</c> 传进来即可，与本文件其余口径同源。
/// </summary>
public static class TurnOutlineScrollSelection
{
    /// <param name="scrollTop">列表滚动位置（pt）。</param>
    /// <param name="promptMinY">提问锚点在视口坐标系里的 top；未测量的 id 缺省。</param>
    /// <param name="orderedPromptIds">当前大纲的提问 id 文档顺序。</param>
    /// <param name="fallbackPromptId">可见集为空时的回退 promptId。</param>
    public static TurnOutlineScrollState Resolve(
        double scrollTop,
        IReadOnlyDictionary<string, double> promptMinY,
        IReadOnlyList<string> orderedPromptIds,
        string? fallbackPromptId = null)
    {
        if (!TurnOutlineVisibility.ShouldShow(orderedPromptIds.Count, TurnOutlineVisibility.IsScrolledUp(scrollTop)))
        {
            return new TurnOutlineScrollState(false, null);
        }
        // 按文档顺序筛出已到达阅读线的锚点；不在大纲里的 id 与非有限值（未测量）一并忽略。
        var reached = new List<string>();
        foreach (var id in orderedPromptIds)
        {
            if (promptMinY.TryGetValue(id, out var top)
                && double.IsFinite(top)
                && top <= TurnOutlineVisibility.ActiveTopOffset)
            {
                reached.Add(id);
            }
        }
        return new TurnOutlineScrollState(
            true,
            TurnOutlineActiveSelection.Resolve(reached, orderedPromptIds, fallbackPromptId));
    }
}

// MARK: - 本轮输出统计格式化

/// <summary>流式速度采样点（<c>AtMs</c> 相对某个单调起点的毫秒数，<c>Tokens</c> 为累计估算 token）。</summary>
public readonly record struct TurnStatsSample(double AtMs, double Tokens);

/// <summary>
/// 输出速度 / 用量的纯格式化与计算（对齐 Web <c>domain/usage.ts</c> + <c>domain/tokens.ts</c>）。
///
/// 口径与 Web 一致：
/// - 流式中刷新 <c>≈ N tok/s</c>（有精确 OutputTokens 时用 <c>outputTokens / elapsed</c>，
///   否则用字符启发式累计 + 2s 滑动窗口斜率）；
/// - 结束后一行 <c>[≈] N tokens · 平均 M tok/s · 用时 Ss</c>；
/// - 耗时 = 首字 → 结束（不足 0.1s 不算速度，避免 3 个 token 算出 3000 tok/s）；
/// - 缺数据时由调用方整段隐藏，不虚构数字。
/// </summary>
public static class TurnStatsFormatting
{
    /// <summary>采样窗口：只留最近 4 秒（流式速度用 2s 窗口，更早的采样没有读者）。</summary>
    public const double SampleWindowMs = 4000;
    /// <summary>流式速度滑动窗口。</summary>
    public const double RateWindowMs = 2000;

    // MARK: 字符启发式与速度

    /// <summary>
    /// 字符数 → token 估算：CJK ≈ 0.7 token/字（中文优化分词器的常见区间），其余 ≈ 4 字符/token。
    ///
    /// 与 Web <c>estimateTokens</c> 同一段区间：<c>[\u3400-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef]</c>；
    /// 舍入为半值远离零（Swift <c>.rounded()</c> / JS <c>Math.round</c>），不是 C# 默认的银行家舍入。
    /// </summary>
    public static int EstimateTokens(string? text)
    {
        if (string.IsNullOrEmpty(text)) return 0;
        var cjk = 0;
        var other = 0;
        foreach (var rune in text.EnumerateRunes())
        {
            var value = rune.Value;
            if ((value >= 0x3400 && value <= 0x9FFF)
                || (value >= 0xF900 && value <= 0xFAFF)
                || (value >= 0x3000 && value <= 0x303F)
                || (value >= 0xFF00 && value <= 0xFFEF))
            {
                cjk++;
            }
            else
            {
                other++;
            }
        }
        return (int)Math.Round(cjk * 0.7 + other / 4.0, MidpointRounding.AwayFromZero);
    }

    /// <summary>采样追加后的裁剪（对齐 Web <c>withDeltaSample</c> 的 4 秒窗口）：边界 <c>t == now - windowMs</c> 保留。</summary>
    public static IReadOnlyList<TurnStatsSample> TrimmedSamples(
        IReadOnlyList<TurnStatsSample> samples,
        double nowMs,
        double windowMs = SampleWindowMs)
    {
        var cutoff = nowMs - windowMs;
        for (var i = 0; i < samples.Count; i++)
        {
            if (samples[i].AtMs < cutoff) continue;
            if (i == 0) return samples;
            var kept = new TurnStatsSample[samples.Count - i];
            for (var j = 0; j < kept.Length; j++) kept[j] = samples[i + j];
            return kept;
        }
        // 全部采样都早于窗口起点（时钟回拨等异常）：原样返回，不丢样本也不造空窗。
        return samples;
    }

    /// <summary>
    /// 滑动窗口内按采样斜率计算 tok/s（对齐 Web <c>tokensPerSecond</c>）。
    ///
    /// 样本不足 / 时钟回拨（<c>now</c> 早于最后一个采样）/ 窗口内只剩最后一个采样时为 0。
    /// </summary>
    public static double TokensPerSecond(
        IReadOnlyList<TurnStatsSample> samples,
        double nowMs,
        double windowMs = RateWindowMs)
    {
        if (samples.Count < 2) return 0;
        var last = samples[^1];
        if (nowMs < last.AtMs) return 0;
        var windowStart = nowMs - windowMs;
        var baselineIndex = -1;
        for (var i = 0; i < samples.Count; i++)
        {
            if (samples[i].AtMs >= windowStart)
            {
                baselineIndex = i;
                break;
            }
        }
        if (baselineIndex < 0 || baselineIndex == samples.Count - 1) return 0;
        var baseline = samples[baselineIndex];
        var elapsed = (last.AtMs - baseline.AtMs) / 1000.0;
        return elapsed > 0 ? (last.Tokens - baseline.Tokens) / elapsed : 0;
    }

    /// <summary>
    /// 流式期间的实时速度：
    /// - 精确 <c>outputTokens &gt; 0</c> 时按 <c>outputTokens / elapsed</c>；
    /// - 否则走采样窗口斜率（Web <c>tokensPerSecond</c>）；
    /// - 窗口内只有一个采样点时退回 <c>estimatedTokens / elapsed</c>（仍带 ≈ 估算前缀）。
    /// </summary>
    public static double LiveTokensPerSecond(
        int outputTokens,
        int estimatedTokens,
        IReadOnlyList<TurnStatsSample> samples,
        double nowMs,
        double elapsedMs)
    {
        if (outputTokens > 0)
        {
            return elapsedMs > 0 ? outputTokens / (elapsedMs / 1000.0) : 0;
        }
        var windowed = TokensPerSecond(samples, nowMs);
        if (windowed > 0) return windowed;
        if (elapsedMs <= 0 || estimatedTokens <= 0) return 0;
        return estimatedTokens / (elapsedMs / 1000.0);
    }

    // MARK: 耗时与速度口径

    /// <summary>时刻 → 相对 Unix epoch 的毫秒数（缺失即 null）；<see cref="ElapsedMs"/> 的输入口径。</summary>
    internal static double? Ms(DateTimeOffset? at) => at is { } value ? value.ToUnixTimeMilliseconds() : null;

    /// <summary>生成耗时（首字 → 结束；流未结束用最近一次 delta 兜底），对齐 Web <c>elapsedMs</c>。</summary>
    public static double ElapsedMs(double? firstDeltaMs, double? lastDeltaMs, double? doneMs)
    {
        if (firstDeltaMs is not { } first) return 0;
        var end = doneMs ?? lastDeltaMs ?? first;
        return Math.Max(0, end - first);
    }

    /// <summary>生成速度（输出 token / 秒）；缺输出或缺耗时、或不足 0.1s 时返回 null（不显示，避免爆表）。</summary>
    public static double? LaneUsageSpeed(int? outputTokens, double? durationMs)
    {
        if (outputTokens is not { } tokens || durationMs is not { } duration) return null;
        var seconds = duration / 1000.0;
        // 不足 0.1s 不除：否则 3 个 token 能算出 3000 tok/s
        if (seconds < 0.1) return null;
        return tokens / seconds;
    }

    // MARK: 人读格式

    /// <summary>token 数的人读格式：998 / 1.2k / 12k / 1.2M（对齐 Web <c>formatTokenCount</c>）。</summary>
    public static string FormatTokenCount(double n)
    {
        if (!double.IsFinite(n)) return "0";
        var v = Math.Round(Math.Max(0, n), MidpointRounding.AwayFromZero);
        if (v < 1000) return ((int)v).ToString(CultureInfo.InvariantCulture);
        if (v < 10_000) return Fixed(v / 1000.0, 1) + "k";
        if (v < 1_000_000) return ((int)Math.Round(v / 1000.0, MidpointRounding.AwayFromZero)).ToString(CultureInfo.InvariantCulture) + "k";
        return Fixed(v / 1_000_000.0, 1) + "M";
    }

    /// <summary>速度人读格式：<c>&lt;10</c> 两位小数、<c>10..&lt;100</c> 一位、<c>&gt;=100</c> 零位；非有限或 &lt;=0 归 <c>0</c>。</summary>
    public static string FormatSpeed(double tokensPerSecond)
    {
        if (!double.IsFinite(tokensPerSecond) || tokensPerSecond <= 0) return "0";
        if (tokensPerSecond >= 100) return Fixed(tokensPerSecond, 0);
        if (tokensPerSecond >= 10) return Fixed(tokensPerSecond, 1);
        return Fixed(tokensPerSecond, 2);
    }

    /// <summary>时长人读格式（跨分钟）：820ms / 3.4s / 1m12s（对齐 Web <c>formatDuration</c>）。</summary>
    public static string FormatDuration(double ms)
    {
        if (!double.IsFinite(ms) || ms <= 0) return "0s";
        if (ms < 1000) return ((int)Math.Round(ms, MidpointRounding.AwayFromZero)).ToString(CultureInfo.InvariantCulture) + "ms";
        var seconds = ms / 1000.0;
        if (seconds < 10) return Fixed(seconds, 1) + "s";
        if (seconds < 60) return ((int)Math.Round(seconds, MidpointRounding.AwayFromZero)).ToString(CultureInfo.InvariantCulture) + "s";
        var minutes = (int)Math.Floor(seconds / 60.0);
        var remainder = (int)Math.Round(seconds - minutes * 60.0, MidpointRounding.AwayFromZero);
        var remainderText = remainder < 10
            ? "0" + remainder.ToString(CultureInfo.InvariantCulture)
            : remainder.ToString(CultureInfo.InvariantCulture);
        return $"{minutes.ToString(CultureInfo.InvariantCulture)}m{remainderText}s";
    }

    /// <summary>密集版秒数格式（不跨分钟）：<c>0.8s</c> / <c>3.0s</c> / <c>200s</c>；0ms 下限 0.1s。</summary>
    public static string FormatShortSeconds(double ms)
    {
        if (!double.IsFinite(ms)) return "0.1s";
        var seconds = Math.Max(0.1, ms / 1000.0);
        return seconds < 100
            ? Fixed(seconds, 1) + "s"
            : ((int)Math.Round(seconds, MidpointRounding.AwayFromZero)).ToString(CultureInfo.InvariantCulture) + "s";
    }

    // MARK: TurnStatsView 文案（对齐 Web TurnStatsView.tsx）

    /// <summary>流式期间显示：<c>≈ N tok/s</c>；速率与估算都为 0 时隐藏（返回 null）。</summary>
    public static string? StreamingText(double rate, int estimatedTokens)
    {
        if (rate <= 0 && estimatedTokens == 0) return null;
        return $"≈ {FormatSpeed(rate)} tok/s";
    }

    /// <summary>
    /// 结束后显示：<c>[≈] N tokens · 平均 M tok/s · 用时 Ss</c>。
    ///
    /// <paramref name="estimated"/> 为 true 时整行前置一个 <c>≈ </c>（估算值）；速度缺耗时或不足 0.1s 时按 Web
    /// 口径显示 <c>0</c>（<c>laneUsageSpeed ?? 0</c>），不虚构一个更高的数。
    /// </summary>
    public static string CompletedText(int outputTokens, bool estimated, double durationMs)
    {
        var approx = estimated ? "≈ " : "";
        var speed = LaneUsageSpeed(outputTokens, durationMs) ?? 0;
        return $"{approx}{FormatTokenCount(outputTokens)} tokens · 平均 {FormatSpeed(speed)} tok/s · {FormatShortSeconds(durationMs)}";
    }

    // MARK: TurnRunStats 两态文案（流式 / 结束）

    /// <summary>
    /// 流式期间文案（对应 Web <c>TurnStatsView</c> 的 streaming 分支）。
    /// 无首字（<c>FirstDeltaAt == null</c>）或速率与估算都为零时返回 null（整段隐藏）。
    /// </summary>
    public static string? StreamingText(TurnRunStats stats, DateTimeOffset now)
    {
        if (stats.FirstDeltaAt == null) return null;
        var elapsed = stats.StreamingElapsedMs;
        var rate = LiveTokensPerSecond(
            stats.ExactOutputTokens ?? 0,
            stats.EstimatedTokens,
            stats.Samples,
            now.ToUnixTimeMilliseconds(),
            elapsed);
        return StreamingText(rate, stats.EstimatedTokens);
    }

    /// <summary>结束后文案（对应 Web <c>TurnStatsView</c> 的完成分支）：缺首字或 DoneAt 时返回 null。</summary>
    public static string? CompletedText(TurnRunStats stats)
    {
        if (stats.FirstDeltaAt == null || stats.DoneAt == null) return null;
        return CompletedText(stats.OutputTokens, stats.IsEstimated, stats.DurationMs);
    }

    // MARK: 分栏用量（对齐 Web domain/usage.ts 的 laneUsage*）

    /// <summary>百分比：0.6234 → 62%（对齐 Web <c>formatPercent</c>）。</summary>
    public static string FormatPercent(double ratio)
    {
        if (!double.IsFinite(ratio)) return "0%";
        var clamped = Math.Min(Math.Max(ratio, 0), 1);
        return ((int)Math.Round(clamped * 100, MidpointRounding.AwayFromZero)).ToString(CultureInfo.InvariantCulture) + "%";
    }

    /// <summary>四桶之和（缺的桶按 0；用于「这一栏花了多少」与「有没有东西可显示」）。</summary>
    public static int LaneUsageTotal(LaneUsage usage) =>
        (usage.OutputTokens ?? 0)
        + (usage.InputTokens ?? 0)
        + (usage.CacheReadTokens ?? 0)
        + (usage.CacheWriteTokens ?? 0);

    /// <summary>
    /// 分栏缓存命中率（0~1）；分母含 cache 读与 cache 写——只除输入会把「全命中」算成 0%。
    /// 没有可除的数时返回 null（不显示该段）。
    /// </summary>
    public static double? LaneUsageCacheHitRate(LaneUsage usage)
    {
        var read = usage.CacheReadTokens ?? 0;
        var denom = (usage.InputTokens ?? 0) + read + (usage.CacheWriteTokens ?? 0);
        if (denom <= 0) return null;
        return (double)read / denom;
    }

    /// <summary>分栏生成速度（输出 token / 秒）；缺输出或缺耗时时 null（不显示）。</summary>
    public static double? LaneUsageSpeed(LaneUsage usage) => LaneUsageSpeed(usage.OutputTokens, usage.DurationMs);

    /// <summary>分栏实时账 → 展示形状（对齐 Web <c>laneUsageFromStats</c>：首字耗时取不到，恒 null）。</summary>
    public static LaneUsage LaneUsageFromStats(TurnLaneStats stats) => new()
    {
        OutputTokens = stats.OutputTokens,
        InputTokens = stats.InputTokens,
        CacheReadTokens = stats.CacheReadTokens,
        CacheWriteTokens = stats.CacheWriteTokens,
        TtftMs = null,
        DurationMs = stats.DurationMs,
        Estimated = stats.IsEstimated,
    };

    /// <summary>
    /// 分栏徽标一行文字：<c>≈48 tok/s · 12k tok · 缓存 62%</c>（缺的段整段省略，估算只加一个 ≈ 前缀）。
    /// 对齐 Web <c>laneUsageBadge</c>。
    /// </summary>
    public static string LaneUsageBadge(LaneUsage usage)
    {
        var approx = usage.Estimated ? "≈" : "";
        var parts = new List<string>();
        if (LaneUsageSpeed(usage) is { } speed && speed > 0)
        {
            parts.Add($"{FormatSpeed(speed)} tok/s");
        }
        var total = LaneUsageTotal(usage);
        if (total > 0) parts.Add($"{FormatTokenCount(total)} tok");
        if (LaneUsageCacheHitRate(usage) is { } hit) parts.Add($"缓存 {FormatPercent(hit)}");
        return parts.Count == 0 ? "" : approx + string.Join(" · ", parts);
    }

    /// <summary>
    /// 悬停明细（Web <c>title</c>）：模型名 + 四桶 + 首字耗时 + 总耗时（缺的段整段省略；不含金额）。
    /// 对齐 Web <c>laneUsageDetail</c>。
    /// </summary>
    public static string LaneUsageDetail(LaneUsage usage, string? model = null)
    {
        var approx = usage.Estimated ? "≈" : "";
        var parts = new List<string>();
        if (!string.IsNullOrEmpty(model)) parts.Add($"模型 {model}");
        AddBucket(parts, approx, "输入", usage.InputTokens);
        AddBucket(parts, approx, "输出", usage.OutputTokens);
        AddBucket(parts, approx, "缓存读", usage.CacheReadTokens);
        AddBucket(parts, approx, "缓存写", usage.CacheWriteTokens);
        if (usage.TtftMs is { } ttft && ttft > 0) parts.Add($"首字 {FormatDuration(ttft)}");
        if (usage.DurationMs is { } duration && duration > 0) parts.Add($"总耗时 {FormatDuration(duration)}");
        return string.Join(" · ", parts);

        static void AddBucket(List<string> parts, string approx, string label, int? value)
        {
            if (value is { } tokens && tokens > 0) parts.Add($"{label} {approx}{FormatTokenCount(tokens)} tok");
        }
    }

    /// <summary>
    /// 多答栏头用量徽标：数据归一后给出一行徽标文字 + 悬停明细；无数字时返回 null（整块不渲染）。
    /// <paramref name="requireDone"/>（默认 true）为 true 时该栏未 done 也隐藏。
    /// </summary>
    public static LaneUsageChipPresentation? LaneUsageChip(
        TurnLaneStats stats,
        string? model = null,
        bool requireDone = true)
    {
        if (requireDone && stats.DoneAt == null) return null;
        var usage = LaneUsageFromStats(stats);
        if (LaneUsageTotal(usage) <= 0) return null;
        var badge = LaneUsageBadge(usage);
        if (badge.Length == 0) return null;
        return new LaneUsageChipPresentation(badge, LaneUsageDetail(usage, model));
    }

    // MARK: 固定小数位（JS `Number.prototype.toFixed` 口径）

    /// <summary>
    /// 模拟 JS <c>toFixed</c>：先把 <see cref="double"/> 的精确二进制展开（<c>G17</c>，无 locale）解析成
    /// <see cref="decimal"/>，再按 half-up（远离零）舍入。直接用 <c>"F1"</c> 会在二进制边界上与浏览器
    /// 展示不一致（如 <c>9.95</c> 在 JS 是 <c>"9.9"</c>，<c>"F1"</c> 给 <c>"10.0"</c>）。
    /// </summary>
    internal static string Fixed(double value, int digits)
    {
        if (!double.IsFinite(value)) return "0";
        // 注意不能带 locale：带 locale 的数值格式会退化成最短表示（"9.95" 而不是
        // "9.9499999999999993"），后续舍入就会跑出 JS 口径。
        var repr = value.ToString("G17", CultureInfo.InvariantCulture);
        if (!decimal.TryParse(repr, NumberStyles.Float, CultureInfo.InvariantCulture, out var parsed))
        {
            // 超出 decimal 范围（|value| > 7.9e28）：没有二进制边界问题，直接按定点位数展开。
            return value.ToString(digits > 0 ? "F" + digits.ToString(CultureInfo.InvariantCulture) : "F0", CultureInfo.InvariantCulture);
        }
        var rounded = Math.Round(parsed, digits, MidpointRounding.AwayFromZero);
        var text = rounded.ToString(CultureInfo.InvariantCulture);
        if (digits == 0) return text == "-0" ? "0" : text;
        var negative = text.StartsWith('-');
        if (negative) text = text[1..];
        var dot = text.IndexOf('.');
        var whole = dot < 0 ? text : text[..dot];
        if (whole.Length == 0) whole = "0";
        var fraction = dot < 0 ? "" : text[(dot + 1)..];
        if (fraction.Length < digits) fraction += new string('0', digits - fraction.Length);
        if (fraction.Length > digits) fraction = fraction[..digits];
        // 负零归零（Mac/Web 都不展示 "-0.00"）。
        if (negative && whole == "0" && fraction.All(c => c == '0')) negative = false;
        return (negative ? "-" : "") + whole + "." + fraction;
    }
}

// MARK: - 分栏用量的展示形状（对齐 Web domain/usage.ts · LaneUsage）

/// <summary>
/// 一栏用量的展示形状：实时账（<see cref="TurnLaneStats"/>）归一到这里，UI 只认这一个形状。
///
/// **字段一律可空 = 没这个数**（缺失与 0 是两件事）：UI 遇到 null 整段不渲染；
/// <c>Estimated == true</c> 时整行只加一个 <c>≈</c> 前缀。
/// </summary>
public sealed record LaneUsage
{
    /// <summary>输出 token（生成速度的分母）。</summary>
    public int? OutputTokens { get; init; }
    /// <summary>输入 token（未命中缓存部分）。</summary>
    public int? InputTokens { get; init; }
    /// <summary>缓存读 token。</summary>
    public int? CacheReadTokens { get; init; }
    /// <summary>缓存写 token。</summary>
    public int? CacheWriteTokens { get; init; }
    /// <summary>首字耗时（ms）；实时路径取不到，恒 null（Web 同口径，不编数）。</summary>
    public double? TtftMs { get; init; }
    /// <summary>总耗时（ms）：实时 = 首字→结束（与 Web <c>elapsedMs</c> 同口径）。</summary>
    public double? DurationMs { get; init; }
    /// <summary>数值来自字符启发式估算（不是 provider 上报）：UI 必须加 <c>≈</c>。</summary>
    public bool Estimated { get; init; }
}

/// <summary>
/// 单个 agent 栏（lane）的实时/完成统计（对照 Web <c>turnStatsByLane[kind]</c> 的 <c>TurnStats</c>）。
///
/// 与整轮 <see cref="TurnRunStats"/> 同口径，额外记四桶以支撑栏头的「总量 / 缓存命中率 / 速度」；
/// <c>ExactOutputTokens == null</c> 表示该栏尚未收到 <c>usage</c> 事件（输出 token 是字符估算，UI 带 ≈）。
/// </summary>
public sealed class TurnLaneStats
{
    public DateTimeOffset? FirstDeltaAt { get; set; }
    public DateTimeOffset? LastDeltaAt { get; set; }
    public DateTimeOffset? DoneAt { get; set; }
    public int EstimatedTokens { get; set; }
    public int? ExactOutputTokens { get; set; }
    public int? InputTokens { get; set; }
    public int? CacheReadTokens { get; set; }
    public int? CacheWriteTokens { get; set; }

    /// <summary>该栏输出 token（精确值优先，未上报时用字符启发式估算）。</summary>
    public int OutputTokens => ExactOutputTokens ?? EstimatedTokens;

    /// <summary>输出 token 是否为字符估算（UI 需加 ≈）。</summary>
    public bool IsEstimated => ExactOutputTokens == null;

    /// <summary>该栏生成耗时（首字 → 该栏 done / 最近 delta；缺首字为 0，对齐 Web <c>elapsedMs</c>）。</summary>
    public double DurationMs => TurnStatsFormatting.ElapsedMs(
        TurnStatsFormatting.Ms(FirstDeltaAt),
        TurnStatsFormatting.Ms(LastDeltaAt),
        TurnStatsFormatting.Ms(DoneAt));
}

// MARK: - 一轮输出的运行时统计（内存账）

/// <summary>
/// 一轮对话的实时/完成统计（对照 Web <c>TurnStats</c>）。
///
/// <c>ExactOutputTokens == null</c> 表示尚未收到 <c>usage</c> 事件（输出 token 是字符启发式估算，
/// UI 必须带 ≈）；收到后只累加**输出** token（生成速度的分母，不混入输入侧）。
/// </summary>
public sealed class TurnRunStats
{
    /// <summary>所属草稿/会话键（切会话后按 key 隔离；本地稿建会话绑定后会更新为真实会话键）。</summary>
    public string? DraftKey { get; set; }
    /// <summary>首个正文 delta 到达时间（thinking 不计）。</summary>
    public DateTimeOffset? FirstDeltaAt { get; set; }
    /// <summary>最近一次正文 delta 时间（流未结束时的参考终点）。</summary>
    public DateTimeOffset? LastDeltaAt { get; set; }
    /// <summary>流收尾时间（最后一栏 done 帧或 release 兜底；只落一次）。</summary>
    public DateTimeOffset? DoneAt { get; set; }
    /// <summary>字符启发式累计估算输出 token。</summary>
    public int EstimatedTokens { get; set; }
    /// <summary><c>usage</c> 事件的精确累计输出 token（未收到为 null）。</summary>
    public int? ExactOutputTokens { get; set; }
    /// <summary>最近 4 秒的采样点（绝对毫秒, 累计估算 token）。</summary>
    public IReadOnlyList<TurnStatsSample> Samples { get; set; } = Array.Empty<TurnStatsSample>();

    /// <summary>输出 token（精确值优先，未上报时用字符启发式估算）。</summary>
    public int OutputTokens => ExactOutputTokens ?? EstimatedTokens;

    /// <summary>输出 token 是否为字符估算（UI 需加 ≈）。</summary>
    public bool IsEstimated => ExactOutputTokens == null;

    /// <summary>流式期间耗时（首字 → 最近 delta；与 Web <c>elapsedMs</c> 流式分支同口径）。</summary>
    public double StreamingElapsedMs => TurnStatsFormatting.ElapsedMs(
        TurnStatsFormatting.Ms(FirstDeltaAt),
        TurnStatsFormatting.Ms(LastDeltaAt),
        null);

    /// <summary>完成后的生成耗时（首字 → 结束；缺 FirstDeltaAt 时为 0）。</summary>
    public double DurationMs => TurnStatsFormatting.ElapsedMs(
        TurnStatsFormatting.Ms(FirstDeltaAt),
        TurnStatsFormatting.Ms(LastDeltaAt),
        TurnStatsFormatting.Ms(DoneAt));
}

/// <summary>
/// 一轮统计的内存账（跨视图生命周期保留最近若干轮，供聊天视图读取）。
///
/// 为什么需要它：Windows <see cref="CopilotStore"/> 只暴露 <c>TurnUsage</c>（精确输出），不提供
/// 首字/done 时刻；接入时由 store 在 begin / 流事件 / release 三处把运行时事实写进来，UI 通过
/// 气泡 id / 用户消息 id / 草稿键查找。只存不透明 id、时间与计数，不存正文；容量有界
/// （只保留最近 <see cref="Capacity"/> 轮）。
///
/// 与 Mac <c>@MainActor TurnStatsLedger</c> 同为**调用方串行化**（本身不加锁）。
/// </summary>
public sealed class TurnStatsLedger
{
    public const int Capacity = 64;

    private readonly Dictionary<Guid, TurnRunStats> _statsByTurn = new();
    /// <summary>按 <c>(turnId, lane)</c> 记录的分栏账（lane = agent kind，多答时每栏一份；空串 = 单栏/未标注）。</summary>
    private readonly Dictionary<Guid, Dictionary<string, TurnLaneStats>> _laneStatsByTurn = new();
    private readonly List<Guid> _order = new();
    private readonly Dictionary<string, Guid> _bubbleToTurn = new(StringComparer.Ordinal);
    private readonly Dictionary<string, Guid> _userToTurn = new(StringComparer.Ordinal);

    /// <summary>登记一轮（begin 调用）：建立气泡 / 用户消息到轮次统计的映射。</summary>
    public void Register(Guid turnId, string? userId, IEnumerable<string> bubbleIds, string? draftKey)
    {
        if (!_statsByTurn.TryGetValue(turnId, out var stats))
        {
            stats = new TurnRunStats();
            _statsByTurn[turnId] = stats;
        }
        stats.DraftKey = draftKey;
        if (!_order.Contains(turnId)) _order.Add(turnId);
        foreach (var id in bubbleIds)
        {
            if (!string.IsNullOrEmpty(id)) _bubbleToTurn[id] = turnId;
        }
        if (!string.IsNullOrEmpty(userId)) _userToTurn[userId] = turnId;
        TrimOverflow();
    }

    /// <summary>本地稿建会话绑定后更新归属键（bind 调用）。</summary>
    public void UpdateDraftKey(Guid? turnId, string draftKey)
    {
        if (turnId is not { } id || !_statsByTurn.TryGetValue(id, out var stats)) return;
        stats.DraftKey = draftKey;
    }

    /// <summary>
    /// 记录正文增量：累计估算 token、首/末 delta 时间与 4 秒采样窗口。
    /// <paramref name="lane"/> 非 null 时同步写入该栏的账（累计估算、首/末 delta 时间），整轮账与分栏账各一份。
    /// </summary>
    public void RecordDelta(Guid turnId, string? lane, IReadOnlyList<string> chunks, DateTimeOffset? at = null)
    {
        var when = at ?? DateTimeOffset.UtcNow;
        if (!_statsByTurn.TryGetValue(turnId, out var stats)) return;
        var delta = EstimateChunks(chunks, out var empty);
        if (empty) return;
        stats.FirstDeltaAt ??= when;
        stats.LastDeltaAt = when;
        stats.EstimatedTokens += delta;
        var nowMs = when.ToUnixTimeMilliseconds();
        var samples = new List<TurnStatsSample>(stats.Samples) { new(nowMs, stats.EstimatedTokens) };
        stats.Samples = TurnStatsFormatting.TrimmedSamples(samples, nowMs);
        if (lane != null) RecordLaneDelta(turnId, lane, chunks, when);
    }

    /// <summary>
    /// 只累加某一栏的分栏账（不触碰整轮账；多栏 flush 时整轮账已由 <see cref="RecordDelta"/> 单独写入，
    /// 这样整轮采样窗口的频次与引入分栏前逐字一致）。
    /// </summary>
    public void RecordLaneDelta(Guid turnId, string lane, IReadOnlyList<string> chunks, DateTimeOffset? at = null)
    {
        var when = at ?? DateTimeOffset.UtcNow;
        if (!_statsByTurn.ContainsKey(turnId)) return;
        var delta = EstimateChunks(chunks, out var empty);
        if (empty) return;
        var laneStats = GetLaneStats(turnId, lane);
        laneStats.FirstDeltaAt ??= when;
        laneStats.LastDeltaAt = when;
        laneStats.EstimatedTokens += delta;
    }

    /// <summary>
    /// 记录 <c>usage</c> 事件（精确输出 token 累加；收到即标记 exact 存在，即使只报了输入侧）。
    /// <paramref name="lane"/> 非 null 时同步累加该栏的四桶（input/cache 为 null = 本次事件未上报该桶，不写 0）。
    /// </summary>
    public void RecordUsage(
        Guid turnId,
        string? lane,
        int output,
        int? input = null,
        int? cacheRead = null,
        int? cacheWrite = null)
    {
        if (!_statsByTurn.TryGetValue(turnId, out var stats)) return;
        stats.ExactOutputTokens = (stats.ExactOutputTokens ?? 0) + Math.Max(0, output);
        if (lane != null) RecordLaneUsage(turnId, lane, output, input, cacheRead, cacheWrite);
    }

    /// <summary>只累加某一栏的 <c>usage</c> 四桶（不触碰整轮账；多栏时由调用方同时写整轮账与分栏账）。</summary>
    public void RecordLaneUsage(
        Guid turnId,
        string lane,
        int output,
        int? input = null,
        int? cacheRead = null,
        int? cacheWrite = null)
    {
        if (!_statsByTurn.ContainsKey(turnId)) return;
        var laneStats = GetLaneStats(turnId, lane);
        laneStats.ExactOutputTokens = (laneStats.ExactOutputTokens ?? 0) + Math.Max(0, output);
        if (input is { } inputTokens) laneStats.InputTokens = (laneStats.InputTokens ?? 0) + Math.Max(0, inputTokens);
        if (cacheRead is { } readTokens) laneStats.CacheReadTokens = (laneStats.CacheReadTokens ?? 0) + Math.Max(0, readTokens);
        if (cacheWrite is { } writeTokens) laneStats.CacheWriteTokens = (laneStats.CacheWriteTokens ?? 0) + Math.Max(0, writeTokens);
    }

    /// <summary>
    /// 记录结束（只落第一次，后续重复调用不覆盖）。
    /// <paramref name="lane"/> == null：整轮收尾；!= null：该栏 done（多答每栏各一份，先跑完的栏先落，
    /// 不影响整轮 <c>DoneAt</c>）。
    /// </summary>
    public void RecordDone(Guid turnId, string? lane = null, DateTimeOffset? at = null)
    {
        var when = at ?? DateTimeOffset.UtcNow;
        if (!_statsByTurn.ContainsKey(turnId)) return;
        if (lane != null)
        {
            var laneStats = GetLaneStats(turnId, lane);
            laneStats.DoneAt ??= when;
            return;
        }
        _statsByTurn[turnId].DoneAt ??= when;
    }

    /// <summary>按轮次与栏查该栏统计（多答栏头徽标用）。</summary>
    public TurnLaneStats? LaneStats(Guid turnId, string lane) =>
        _laneStatsByTurn.TryGetValue(turnId, out var lanes) && lanes.TryGetValue(lane, out var stats) ? stats : null;

    /// <summary>按气泡 id 反查所属轮次，再按栏查该栏统计（多答各栏气泡各自映射到同一轮）。</summary>
    public TurnLaneStats? LaneStatsForBubble(string bubbleId, string lane) =>
        _bubbleToTurn.TryGetValue(bubbleId, out var turnId) ? LaneStats(turnId, lane) : null;

    /// <summary>按用户消息 id 反查所属轮次，再按栏查该栏统计。</summary>
    public TurnLaneStats? LaneStatsForUser(string userId, string lane) =>
        _userToTurn.TryGetValue(userId, out var turnId) ? LaneStats(turnId, lane) : null;

    /// <summary>按气泡 id 查该轮统计（多栏各气泡共享同一轮）。返回的是账本里的活对象，调用方只读。</summary>
    public TurnRunStats? StatsForBubble(string bubbleId) =>
        _bubbleToTurn.TryGetValue(bubbleId, out var turnId) && _statsByTurn.TryGetValue(turnId, out var stats) ? stats : null;

    /// <summary>按用户消息 id 查该轮统计。</summary>
    public TurnRunStats? StatsForUser(string userId) =>
        _userToTurn.TryGetValue(userId, out var turnId) && _statsByTurn.TryGetValue(turnId, out var stats) ? stats : null;

    /// <summary>按草稿键取最近一轮统计（仅供当前会话/本地稿；切到从未跑过的新会话时返回 null）。</summary>
    public TurnRunStats? LatestStats(string draftKey)
    {
        for (var i = _order.Count - 1; i >= 0; i--)
        {
            if (_statsByTurn.TryGetValue(_order[i], out var stats) && stats.DraftKey == draftKey) return stats;
        }
        return null;
    }

    /// <summary>移除一轮（会话删除/登出清退）。</summary>
    public void Forget(Guid turnId)
    {
        _statsByTurn.Remove(turnId);
        _laneStatsByTurn.Remove(turnId);
        _order.RemoveAll(id => id == turnId);
        RemoveMappedTo(_bubbleToTurn, turnId);
        RemoveMappedTo(_userToTurn, turnId);
    }

    private TurnLaneStats GetLaneStats(Guid turnId, string lane)
    {
        if (!_laneStatsByTurn.TryGetValue(turnId, out var lanes))
        {
            lanes = new Dictionary<string, TurnLaneStats>(StringComparer.Ordinal);
            _laneStatsByTurn[turnId] = lanes;
        }
        if (!lanes.TryGetValue(lane, out var stats))
        {
            stats = new TurnLaneStats();
            lanes[lane] = stats;
        }
        return stats;
    }

    private static int EstimateChunks(IReadOnlyList<string> chunks, out bool empty)
    {
        var total = 0;
        empty = true;
        foreach (var chunk in chunks)
        {
            empty = false;
            total += TurnStatsFormatting.EstimateTokens(chunk);
        }
        return total;
    }

    private void TrimOverflow()
    {
        while (_order.Count > Capacity)
        {
            var oldest = _order[0];
            _order.RemoveAt(0);
            _statsByTurn.Remove(oldest);
            _laneStatsByTurn.Remove(oldest);
            RemoveMappedTo(_bubbleToTurn, oldest);
            RemoveMappedTo(_userToTurn, oldest);
        }
    }

    private static void RemoveMappedTo(Dictionary<string, Guid> map, Guid turnId)
    {
        var stale = new List<string>();
        foreach (var pair in map)
        {
            if (pair.Value == turnId) stale.Add(pair.Key);
        }
        foreach (var key in stale) map.Remove(key);
    }
}

/// <summary>分栏栏头徽标的展示结果（徽标一行文字 + 悬停明细）。</summary>
public sealed record LaneUsageChipPresentation(string Badge, string Detail);

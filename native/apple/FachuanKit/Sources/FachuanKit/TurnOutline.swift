// 轮次大纲 + 本轮输出速度/用量格式化（纯模型，无 SwiftUI / IO）。
//
// 语义权威是 Web：
// - `frontend/src/features/copilot/domain/outline.ts` 的 `buildTurnOutline` / `previewOf`
//   （以及 `outline.test.ts` 的全部用例）；
// - `frontend/src/features/copilot/domain/usage.ts` 的 `formatTokenCount` / `formatSpeed` /
//   `formatShortSeconds` / `formatDuration` / `elapsedMs` / `laneUsageSpeed`；
// - `frontend/src/features/copilot/domain/tokens.ts` 的 `estimateTokens` / `tokensPerSecond`；
// - `frontend/src/features/copilot/components/TurnStatsView.tsx` 的流式/结束两态文案。
//
// 边界：大纲基于**已加载窗口**——翻到更早历史后重新 build 即可，与 Web 同口径。
import Foundation

// MARK: - 轮次大纲

/// 大纲一项（对齐 Web `TurnOutline` / `TurnRail` 的数据源）。
public struct TurnOutlineItem: Equatable, Sendable, Identifiable {
    /// 1 起的轮号（按已加载窗口内顺序）
    public let turn: Int
    /// 该轮用户提问的消息 id —— 点击跳转的锚点
    public let promptId: String
    /// 该轮第一条有内容（非 failed 空回答）的回答 id；整轮失败 / 只有工具时缺省
    public let answerId: String?
    /// 用户问题前 40 字（换行归一为空格）
    public let preview: String
    /// 本轮实际产出的 agent（按首次出现顺序；旧数据按 pi）
    public let agents: [String]
    /// 提问时刻；无时间戳的历史行为 nil
    public let at: Date?

    /// 稳定标识：用 promptId（该轮用户消息 id 不随重新构建漂移）。
    public var id: String { promptId }

    public init(
        turn: Int,
        promptId: String,
        answerId: String? = nil,
        preview: String,
        agents: [String] = [],
        at: Date? = nil
    ) {
        self.turn = turn
        self.promptId = promptId
        self.answerId = answerId
        self.preview = preview
        self.agents = agents
        self.at = at
    }
}

public enum TurnOutline {
    /// 预览长度上限（超出补省略号），与 Web `PREVIEW_MAX` 同值。
    public static let previewMax = 40
    /// 缺 `agentKind` 的旧消息归 `pi`（与 Web `DEFAULT_AGENT_KIND` 同值）。
    public static let defaultAgentKind = "pi"
    /// 综合结论不是某一栏的回答：不进 agents、不当 answerId（与 Web `SYNTHESIS_AGENT_KIND` 同值）。
    public static let synthesisAgentKind = "synthesis"

    /// 用户问题 → 单行预览：空白归一为单空格并去首尾空白；超过上限按 Unicode scalar 截断并补 `…`。
    ///
    /// 与 Web `previewOf` 同语义：`content.replace(/\s+/g, ' ').trim()` 后按 code point 数截断，
    /// 恰好等于上限时不补省略号。
    public static func preview(of content: String, maxLength: Int = previewMax) -> String {
        let normalized = content.split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
        let scalars = Array(normalized.unicodeScalars)
        guard maxLength >= 0, scalars.count > maxLength else { return normalized }
        var view = String.UnicodeScalarView()
        view.append(contentsOf: scalars.prefix(maxLength))
        return String(view) + "…"
    }

    /// 把转录切成「一轮 = 一条提问 + 其后的回答」（长会话导航的数据源）。
    ///
    /// 逐条对齐 Web `buildTurnOutline`：
    /// - 每条 `user` 开启一轮，`preview` 取该提问正文，`at` 取 `createdAt`；
    /// - `user` 之后的 `assistant` / `tool` 都属于该轮（多答归一轮）；
    /// - 窗口起点落在轮次中间时的前导 `assistant` / `tool` 没有可跳的提问，忽略；
    /// - `agentKind == "synthesis"` 的消息不进 `agents`、不当 `answerId`；
    /// - `answerId` 指向该轮第一条「非 failed 空回答」的 assistant（failed 且正文 trim 后为空跳过）；
    /// - `agents` 按首次出现顺序去重（缺 `agentKind` 或空串按 `pi`）。
    public static func build(from messages: [CopilotMessage]) -> [TurnOutlineItem] {
        struct Draft {
            var turn: Int
            var promptId: String
            var answerId: String?
            var preview: String
            var agents: [String]
            var at: Date?
        }
        var drafts: [Draft] = []
        for message in messages {
            if message.role == .user {
                drafts.append(Draft(
                    turn: drafts.count + 1,
                    promptId: message.id,
                    answerId: nil,
                    preview: preview(of: message.content),
                    agents: [],
                    at: message.createdAt
                ))
                continue
            }
            // 窗口起点落在轮次中间：前面那几条没有可跳的提问，忽略。
            guard !drafts.isEmpty, message.role == .assistant else { continue }
            // 综合结论不是某一栏的回答，也未必落在它所属的那一轮之后：只跳过、不终止本轮。
            if message.agentKind == synthesisAgentKind { continue }
            let index = drafts.count - 1
            let failedEmpty = message.failed
                && message.content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            if drafts[index].answerId == nil && !failedEmpty {
                drafts[index].answerId = message.id
            }
            let agent: String
            if let kind = message.agentKind, !kind.isEmpty {
                agent = kind
            } else {
                agent = defaultAgentKind
            }
            if !drafts[index].agents.contains(agent) {
                drafts[index].agents.append(agent)
            }
        }
        return drafts.map {
            TurnOutlineItem(
                turn: $0.turn,
                promptId: $0.promptId,
                answerId: $0.answerId,
                preview: $0.preview,
                agents: $0.agents,
                at: $0.at
            )
        }
    }

    /// 提问时刻的 `HH:mm`（对齐 Web `formatClock`）；`date` 为 nil 时返回 nil。
    public static func clockText(for date: Date?, timeZone: TimeZone = .current) -> String? {
        guard let date else { return nil }
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        let parts = calendar.dateComponents([.hour, .minute], from: date)
        guard let hour = parts.hour, let minute = parts.minute else { return nil }
        let hh = hour < 10 ? "0\(hour)" : "\(hour)"
        let mm = minute < 10 ? "0\(minute)" : "\(minute)"
        return "\(hh):\(mm)"
    }
}

// MARK: - 轮次大纲的显示门槛与当前轮选择（对齐 Web MessageList.tsx / TurnRail.tsx）

/// 轮次大纲的显示门槛（纯逻辑）：对齐 Web `MessageList.tsx` 的
/// `scrollTop > 60 && turns.length >= 4`——上翻超过 60pt 且至少 4 轮才显示入口。
/// 短会话给一条竖条只是噪声；贴顶（未上翻）时不显示。
public enum TurnOutlineVisibility {
    /// 上翻阈值（pt）：与 Web `el.scrollTop > 60` 同值。
    public static let scrolledUpThreshold: Double = 60
    /// 最少轮数：与 Web `turns.length >= 4` 同值。
    public static let minimumTurns = 4
    /// 判当前轮的视口顶部偏移（pt）：与 Web `containerTop + 80` 同值。
    public static let activeTopOffset: Double = 80

    /// 是否已上翻超过阈值（`scrollTop > 60`，对齐 Web）。
    public static func isScrolledUp(scrollTop: Double) -> Bool {
        scrollTop.isFinite && scrollTop > scrolledUpThreshold
    }

    /// 是否显示轮次大纲入口。
    public static func shouldShow(turnsCount: Int, scrolledUp: Bool) -> Bool {
        turnsCount >= minimumTurns && scrolledUp
    }
}

/// 当前轮高亮选择（纯逻辑）：对齐 Web `MessageList.tsx` 的滚动测法——
/// 按文档顺序取**最后一个**已到达视口顶部 +80pt 阅读线的提问锚点；
/// 没有任何锚点到达阅读线（或锚点尚未测量）时回退到 `fallback`（最后一条 user 消息）。
public enum TurnOutlineActiveSelection {
    /// - Parameters:
    ///   - visiblePromptIds: 已到达阅读线（top <= `activeTopOffset`）的提问消息 id。
    ///   - ordered: 当前大纲里提问 id 的文档顺序（`TurnOutline.build` 产出的顺序）。
    ///   - fallback: 可见集为空时回退的 promptId（通常为最后一条 user 消息）。
    public static func resolve(
        visiblePromptIds: [String],
        ordered: [String],
        fallback: String? = nil
    ) -> String? {
        guard !visiblePromptIds.isEmpty else { return fallback }
        let visible = Set(visiblePromptIds)
        var resolved: String?
        for id in ordered where visible.contains(id) {
            resolved = id
        }
        return resolved ?? fallback
    }
}

// MARK: - 本轮输出统计格式化

/// 流式速度采样点（`atMs` 相对某个单调起点的毫秒数，`tokens` 为累计估算 token）。
public struct TurnStatsSample: Equatable, Sendable {
    public let atMs: Double
    public let tokens: Double

    public init(atMs: Double, tokens: Double) {
        self.atMs = atMs
        self.tokens = tokens
    }
}

/// 输出速度 / 用量的纯格式化与计算（对齐 Web `domain/usage.ts` + `domain/tokens.ts`）。
///
/// 口径与 Web 一致：
/// - 流式中刷新 `≈ N tok/s`（有精确 outputTokens 时用 `outputTokens / elapsed`，
///   否则用字符启发式累计 + 2s 滑动窗口斜率）；
/// - 结束后一行 `[≈] N tokens · 平均 M tok/s · 用时 Ss`；
/// - 耗时 = 首字 → 结束（不足 0.1s 不算速度，避免 3 个 token 算出 3000 tok/s）；
/// - 缺数据时由调用方整段隐藏，不虚构数字。
public enum TurnStatsFormatting {
    /// 采样窗口：只留最近 4 秒（流式速度用 2s 窗口，更早的采样没有读者）。
    public static let sampleWindowMs: Double = 4000
    /// 流式速度滑动窗口。
    public static let rateWindowMs: Double = 2000

    private static let posixLocale = Locale(identifier: "en_US_POSIX")

    // MARK: 字符启发式与速度

    /// 字符数 → token 估算：CJK ≈ 0.7 token/字（中文优化分词器的常见区间），其余 ≈ 4 字符/token。
    ///
    /// 与 Web `estimateTokens` 同一段区间：`[\u3400-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef]`。
    public static func estimateTokens(_ text: String) -> Int {
        var cjk = 0
        var other = 0
        for scalar in text.unicodeScalars {
            let value = scalar.value
            if (0x3400...0x9FFF).contains(value)
                || (0xF900...0xFAFF).contains(value)
                || (0x3000...0x303F).contains(value)
                || (0xFF00...0xFFEF).contains(value) {
                cjk += 1
            } else {
                other += 1
            }
        }
        return Int((Double(cjk) * 0.7 + Double(other) / 4.0).rounded())
    }

    /// 采样追加后的裁剪（对齐 Web `withDeltaSample` 的 4 秒窗口）：边界 `t == now - windowMs` 保留。
    public static func trimmedSamples(
        _ samples: [TurnStatsSample],
        nowMs: Double,
        windowMs: Double = sampleWindowMs
    ) -> [TurnStatsSample] {
        let cutoff = nowMs - windowMs
        guard let start = samples.firstIndex(where: { $0.atMs >= cutoff }) else { return samples }
        return start > 0 ? Array(samples[start...]) : samples
    }

    /// 滑动窗口内按采样斜率计算 tok/s（对齐 Web `tokensPerSecond`）。
    ///
    /// 样本不足 / 时钟回拨（`now` 早于最后一个采样）/ 窗口内只剩最后一个采样时为 0。
    public static func tokensPerSecond(
        samples: [TurnStatsSample],
        nowMs: Double,
        windowMs: Double = rateWindowMs
    ) -> Double {
        guard samples.count >= 2, let last = samples.last, nowMs >= last.atMs else { return 0 }
        let windowStart = nowMs - windowMs
        guard let baselineIndex = samples.firstIndex(where: { $0.atMs >= windowStart }),
              baselineIndex != samples.count - 1 else { return 0 }
        let baseline = samples[baselineIndex]
        let elapsed = (last.atMs - baseline.atMs) / 1000.0
        return elapsed > 0 ? (last.tokens - baseline.tokens) / elapsed : 0
    }

    /// 流式期间的实时速度：
    /// - 精确 `outputTokens > 0` 时按 `outputTokens / elapsed`；
    /// - 否则走采样窗口斜率（Web `tokensPerSecond`）；
    /// - 窗口内只有一个采样点时退回 `estimatedTokens / elapsed`（仍带 ≈ 估算前缀）。
    public static func liveTokensPerSecond(
        outputTokens: Int,
        estimatedTokens: Int,
        samples: [TurnStatsSample],
        nowMs: Double,
        elapsedMs: Double
    ) -> Double {
        if outputTokens > 0 {
            guard elapsedMs > 0 else { return 0 }
            return Double(outputTokens) / (elapsedMs / 1000.0)
        }
        let windowed = tokensPerSecond(samples: samples, nowMs: nowMs)
        if windowed > 0 { return windowed }
        guard elapsedMs > 0, estimatedTokens > 0 else { return 0 }
        return Double(estimatedTokens) / (elapsedMs / 1000.0)
    }

    // MARK: 耗时与速度口径

    /// 生成耗时（首字 → 结束；流未结束用最近一次 delta 兜底），对齐 Web `elapsedMs`。
    public static func elapsedMs(firstDeltaMs: Double?, lastDeltaMs: Double?, doneMs: Double?) -> Double {
        guard let first = firstDeltaMs else { return 0 }
        let end = doneMs ?? lastDeltaMs ?? first
        return max(0, end - first)
    }

    /// 生成速度（输出 token / 秒）；缺输出或缺耗时、或不足 0.1s 时返回 nil（不显示，避免爆表）。
    public static func laneUsageSpeed(outputTokens: Int?, durationMs: Double?) -> Double? {
        guard let outputTokens, let durationMs else { return nil }
        let seconds = durationMs / 1000.0
        // 不足 0.1s 不除：否则 3 个 token 能算出 3000 tok/s
        if seconds < 0.1 { return nil }
        return Double(outputTokens) / seconds
    }

    // MARK: 人读格式

    /// token 数的人读格式：998 / 1.2k / 12k / 1.2M（对齐 Web `formatTokenCount`）。
    public static func formatTokenCount(_ n: Double) -> String {
        guard n.isFinite else { return "0" }
        let v = max(0, n.rounded())
        if v < 1000 { return String(Int(v)) }
        if v < 10_000 { return fixed(v / 1000.0, 1) + "k" }
        if v < 1_000_000 { return String(Int((v / 1000.0).rounded())) + "k" }
        return fixed(v / 1_000_000.0, 1) + "M"
    }

    /// 速度人读格式：`<10` 两位小数、`10..<100` 一位、`>=100` 零位；非有限或 <=0 归 `0`。
    public static func formatSpeed(_ tokensPerSecond: Double) -> String {
        guard tokensPerSecond.isFinite, tokensPerSecond > 0 else { return "0" }
        if tokensPerSecond >= 100 { return fixed(tokensPerSecond, 0) }
        if tokensPerSecond >= 10 { return fixed(tokensPerSecond, 1) }
        return fixed(tokensPerSecond, 2)
    }

    /// 时长人读格式（跨分钟）：820ms / 3.4s / 1m12s（对齐 Web `formatDuration`）。
    public static func formatDuration(_ ms: Double) -> String {
        guard ms.isFinite, ms > 0 else { return "0s" }
        if ms < 1000 { return "\(Int(ms.rounded()))ms" }
        let seconds = ms / 1000.0
        if seconds < 10 { return fixed(seconds, 1) + "s" }
        if seconds < 60 { return "\(Int(seconds.rounded()))s" }
        let minutes = Int((seconds / 60.0).rounded(.down))
        let remainder = Int((seconds - Double(minutes) * 60.0).rounded())
        let remainderText = remainder < 10 ? "0\(remainder)" : "\(remainder)"
        return "\(minutes)m\(remainderText)s"
    }

    /// 密集版秒数格式（不跨分钟）：`0.8s` / `3.0s` / `200s`；0ms 下限 0.1s。
    public static func formatShortSeconds(_ ms: Double) -> String {
        let seconds = max(0.1, ms / 1000.0)
        return seconds < 100 ? fixed(seconds, 1) + "s" : "\(Int(seconds.rounded()))s"
    }

    // MARK: TurnStatsView 文案（对齐 Web TurnStatsView.tsx）

    /// 流式期间显示：`≈ N tok/s`；速率与估算都为 0 时隐藏（返回 nil）。
    public static func streamingText(rate: Double, estimatedTokens: Int) -> String? {
        if rate <= 0 && estimatedTokens == 0 { return nil }
        return "≈ \(formatSpeed(rate)) tok/s"
    }

    /// 结束后显示：`[≈] N tokens · 平均 M tok/s · 用时 Ss`。
    ///
    /// `estimated == true` 时整行前置一个 `≈ `（估算值）；速度缺耗时或不足 0.1s 时按 Web
    /// 口径显示 `0`（`laneUsageSpeed ?? 0`），不虚构一个更高的数。
    public static func completedText(outputTokens: Int, estimated: Bool, durationMs: Double) -> String {
        let approx = estimated ? "≈ " : ""
        let speed = laneUsageSpeed(outputTokens: outputTokens, durationMs: durationMs) ?? 0
        return "\(approx)\(formatTokenCount(Double(outputTokens))) tokens · 平均 \(formatSpeed(speed)) tok/s · \(formatShortSeconds(durationMs))"
    }

    // MARK: TurnRunStats 两态文案（流式 / 结束）

    /// 流式期间文案（对应 Web `TurnStatsView` 的 streaming 分支）。
    /// 无首字（`firstDeltaAt == nil`）或速率与估算都为零时返回 nil（整段隐藏）。
    public static func streamingText(for stats: TurnRunStats, now: Date) -> String? {
        guard stats.firstDeltaAt != nil else { return nil }
        let elapsed = stats.streamingElapsedMs
        let rate = liveTokensPerSecond(
            outputTokens: stats.exactOutputTokens ?? 0,
            estimatedTokens: stats.estimatedTokens,
            samples: stats.samples,
            nowMs: now.timeIntervalSince1970 * 1000,
            elapsedMs: elapsed
        )
        return streamingText(rate: rate, estimatedTokens: stats.estimatedTokens)
    }

    /// 结束后文案（对应 Web `TurnStatsView` 的完成分支）：缺首字或 doneAt 时返回 nil。
    public static func completedText(for stats: TurnRunStats) -> String? {
        guard stats.firstDeltaAt != nil, stats.doneAt != nil else { return nil }
        return completedText(
            outputTokens: stats.outputTokens,
            estimated: stats.isEstimated,
            durationMs: stats.durationMs
        )
    }

    // MARK: 分栏用量（对齐 Web domain/usage.ts 的 laneUsage*）

    /// 百分比：0.6234 → 62%（对齐 Web `formatPercent`）。
    public static func formatPercent(_ ratio: Double) -> String {
        guard ratio.isFinite else { return "0%" }
        let clamped = min(max(ratio, 0), 1)
        return "\(Int((clamped * 100).rounded()))%"
    }

    /// 四桶之和（缺的桶按 0；用于「这一栏花了多少」与「有没有东西可显示」）。
    public static func laneUsageTotal(_ usage: LaneUsage) -> Int {
        (usage.outputTokens ?? 0)
            + (usage.inputTokens ?? 0)
            + (usage.cacheReadTokens ?? 0)
            + (usage.cacheWriteTokens ?? 0)
    }

    /// 分栏缓存命中率（0~1）；分母含 cache 读与 cache 写——只除输入会把「全命中」算成 0%。
    public static func laneUsageCacheHitRate(_ usage: LaneUsage) -> Double? {
        let read = usage.cacheReadTokens ?? 0
        let denom = (usage.inputTokens ?? 0) + read + (usage.cacheWriteTokens ?? 0)
        guard denom > 0 else { return nil }
        return Double(read) / Double(denom)
    }

    /// 分栏生成速度（输出 token / 秒）；缺输出或缺耗时时 nil（不显示）。
    public static func laneUsageSpeed(_ usage: LaneUsage) -> Double? {
        guard let outputTokens = usage.outputTokens, let durationMs = usage.durationMs else { return nil }
        return laneUsageSpeed(outputTokens: outputTokens, durationMs: durationMs)
    }

    /// 分栏实时账 → 展示形状（对齐 Web `laneUsageFromStats`：首字耗时取不到，恒 nil）。
    public static func laneUsageFromStats(_ stats: TurnLaneStats) -> LaneUsage {
        LaneUsage(
            outputTokens: stats.outputTokens,
            inputTokens: stats.inputTokens,
            cacheReadTokens: stats.cacheReadTokens,
            cacheWriteTokens: stats.cacheWriteTokens,
            ttftMs: nil,
            durationMs: stats.durationMs,
            estimated: stats.isEstimated
        )
    }

    /// 分栏徽标一行文字：`≈48 tok/s · 12k tok · 缓存 62%`（缺的段整段省略，估算只加一个 ≈ 前缀）。
    /// 对齐 Web `laneUsageBadge`。
    public static func laneUsageBadge(_ usage: LaneUsage) -> String {
        let approx = usage.estimated ? "≈" : ""
        var parts: [String] = []
        if let speed = laneUsageSpeed(usage), speed > 0 {
            parts.append("\(formatSpeed(speed)) tok/s")
        }
        let total = laneUsageTotal(usage)
        if total > 0 {
            parts.append("\(formatTokenCount(Double(total))) tok")
        }
        if let hit = laneUsageCacheHitRate(usage) {
            parts.append("缓存 \(formatPercent(hit))")
        }
        guard !parts.isEmpty else { return "" }
        return approx + parts.joined(separator: " · ")
    }

    /// 悬停明细（Web `title`）：模型名 + 四桶 + 首字耗时 + 总耗时（缺的段整段省略；不含金额）。
    /// 对齐 Web `laneUsageDetail`。
    public static func laneUsageDetail(_ usage: LaneUsage, model: String? = nil) -> String {
        let approx = usage.estimated ? "≈" : ""
        func bucket(_ label: String, _ value: Int?) -> String {
            guard let value, value > 0 else { return "" }
            return "\(label) \(approx)\(formatTokenCount(Double(value))) tok"
        }
        var parts: [String] = []
        if let model, !model.isEmpty { parts.append("模型 \(model)") }
        let buckets: [(String, Int?)] = [
            ("输入", usage.inputTokens),
            ("输出", usage.outputTokens),
            ("缓存读", usage.cacheReadTokens),
            ("缓存写", usage.cacheWriteTokens),
        ]
        for (label, value) in buckets {
            let text = bucket(label, value)
            if !text.isEmpty { parts.append(text) }
        }
        if let ttftMs = usage.ttftMs, ttftMs > 0 {
            parts.append("首字 \(formatDuration(ttftMs))")
        }
        if let durationMs = usage.durationMs, durationMs > 0 {
            parts.append("总耗时 \(formatDuration(durationMs))")
        }
        return parts.joined(separator: " · ")
    }

    /// 分栏栏头徽标的展示结果（徽标一行文字 + 悬停明细）。
    public struct LaneUsageChipPresentation: Equatable, Sendable {
        public let badge: String
        public let detail: String

        public init(badge: String, detail: String) {
            self.badge = badge
            self.detail = detail
        }
    }

    /// 多答栏头用量徽标：数据归一后给出一行徽标文字 + 悬停明细；无数字时返回 nil（整块不渲染）。
    /// `requireDone == true`（默认，原生多答栏头只展示完成态静态数字）时该栏未 done 也隐藏。
    public static func laneUsageChip(
        _ stats: TurnLaneStats,
        model: String? = nil,
        requireDone: Bool = true
    ) -> LaneUsageChipPresentation? {
        if requireDone && stats.doneAt == nil { return nil }
        let usage = laneUsageFromStats(stats)
        guard laneUsageTotal(usage) > 0 else { return nil }
        let badge = laneUsageBadge(usage)
        guard !badge.isEmpty else { return nil }
        return LaneUsageChipPresentation(badge: badge, detail: laneUsageDetail(usage, model: model))
    }

    // MARK: 固定小数位（JS `Number.prototype.toFixed` 口径）

    /// 模拟 JS `toFixed`：先把 Double 的精确二进制展开（`%.17g`，无 locale）转 `Decimal`，
    /// 再按 `.plain`（half-up）舍入。直接用 `String(format: "%.1f")` 会在二进制边界上与
    /// 浏览器展示不一致（如 `9.95` 在 JS 是 `"9.9"`、`String(format:)` 给 `"10.0"`）。
    static func fixed(_ value: Double, _ digits: Int) -> String {
        guard value.isFinite else { return "0" }
        // 注意不能带 locale：`String(format:locale:)` 下 `%.17g` 会退化成最短表示
        // （"9.95" 而不是 "9.9499999999999993"），后续舍入就会跑出 JS 口径。
        let repr = String(format: "%.17g", value)
        var decimal = Decimal(string: repr, locale: posixLocale) ?? Decimal(value)
        var rounded = Decimal()
        NSDecimalRound(&rounded, &decimal, digits, .plain)
        var text = NSDecimalNumber(decimal: rounded).stringValue
        if digits == 0 { return text == "-0" ? "0" : text }
        var negative = false
        if text.hasPrefix("-") {
            negative = true
            text.removeFirst()
        }
        var parts = text.split(separator: ".", omittingEmptySubsequences: false).map(String.init)
        var whole = parts.first ?? "0"
        if whole.isEmpty { whole = "0" }
        var fraction = parts.count > 1 ? parts[1] : ""
        if fraction.count < digits {
            fraction += String(repeating: "0", count: digits - fraction.count)
        }
        if fraction.count > digits {
            fraction = String(fraction.prefix(digits))
        }
        if negative && whole == "0" && fraction.allSatisfy({ $0 == "0" }) { negative = false }
        return (negative ? "-" : "") + whole + "." + fraction
    }
}

// MARK: - 分栏用量的展示形状（对齐 Web domain/usage.ts · LaneUsage）

/// 一栏用量的展示形状：实时账（`TurnLaneStats`）归一到这里，UI 只认这一个形状。
///
/// **字段一律可 nil = 没这个数**（缺失与 0 是两件事）：UI 遇到 nil 整段不渲染；
/// `estimated == true` 时整行只加一个 `≈` 前缀。
public struct LaneUsage: Equatable, Sendable {
    /// 输出 token（生成速度的分母）。
    public var outputTokens: Int?
    /// 输入 token（未命中缓存部分）。
    public var inputTokens: Int?
    /// 缓存读 token。
    public var cacheReadTokens: Int?
    /// 缓存写 token。
    public var cacheWriteTokens: Int?
    /// 首字耗时（ms）；实时路径取不到，恒 nil（Web 同口径，不编数）。
    public var ttftMs: Double?
    /// 总耗时（ms）：实时 = 首字→结束（与 Web `elapsedMs` 同口径）。
    public var durationMs: Double?
    /// 数值来自字符启发式估算（不是 provider 上报）：UI 必须加 `≈`。
    public var estimated: Bool

    public init(
        outputTokens: Int? = nil,
        inputTokens: Int? = nil,
        cacheReadTokens: Int? = nil,
        cacheWriteTokens: Int? = nil,
        ttftMs: Double? = nil,
        durationMs: Double? = nil,
        estimated: Bool = false
    ) {
        self.outputTokens = outputTokens
        self.inputTokens = inputTokens
        self.cacheReadTokens = cacheReadTokens
        self.cacheWriteTokens = cacheWriteTokens
        self.ttftMs = ttftMs
        self.durationMs = durationMs
        self.estimated = estimated
    }
}

/// 单个 agent 栏（lane）的实时/完成统计（对照 Web `turnStatsByLane[kind]` 的 `TurnStats`）。
///
/// 与整轮 `TurnRunStats` 同口径，额外记四桶以支撑栏头的「总量 / 缓存命中率 / 速度」；
/// `exactOutputTokens == nil` 表示该栏尚未收到 `usage` 事件（输出 token 是字符估算，UI 带 `≈`）。
public struct TurnLaneStats: Equatable, Sendable {
    public var firstDeltaAt: Date?
    public var lastDeltaAt: Date?
    public var doneAt: Date?
    public var estimatedTokens: Int
    public var exactOutputTokens: Int?
    public var inputTokens: Int?
    public var cacheReadTokens: Int?
    public var cacheWriteTokens: Int?

    public init(
        firstDeltaAt: Date? = nil,
        lastDeltaAt: Date? = nil,
        doneAt: Date? = nil,
        estimatedTokens: Int = 0,
        exactOutputTokens: Int? = nil,
        inputTokens: Int? = nil,
        cacheReadTokens: Int? = nil,
        cacheWriteTokens: Int? = nil
    ) {
        self.firstDeltaAt = firstDeltaAt
        self.lastDeltaAt = lastDeltaAt
        self.doneAt = doneAt
        self.estimatedTokens = estimatedTokens
        self.exactOutputTokens = exactOutputTokens
        self.inputTokens = inputTokens
        self.cacheReadTokens = cacheReadTokens
        self.cacheWriteTokens = cacheWriteTokens
    }

    /// 该栏输出 token（精确值优先，未上报时用字符启发式估算）。
    public var outputTokens: Int { exactOutputTokens ?? estimatedTokens }
    /// 输出 token 是否为字符估算（UI 需加 `≈`）。
    public var isEstimated: Bool { exactOutputTokens == nil }
    /// 该栏生成耗时（首字 → 该栏 done / 最近 delta；缺首字为 0，对齐 Web `elapsedMs`）。
    public var durationMs: Double {
        TurnStatsFormatting.elapsedMs(
            firstDeltaMs: Self.ms(firstDeltaAt),
            lastDeltaMs: Self.ms(lastDeltaAt),
            doneMs: Self.ms(doneAt)
        )
    }

    private static func ms(_ date: Date?) -> Double? {
        date.map { $0.timeIntervalSince1970 * 1000 }
    }
}

// MARK: - 一轮输出的运行时统计（内存账）

/// 一轮对话的实时/完成统计（对照 Web `TurnStats`）。
///
/// `exactOutputTokens == nil` 表示尚未收到 `usage` 事件（输出 token 是字符启发式估算，
/// UI 必须带 `≈`）；收到后只累加**输出** token（生成速度的分母，不混入输入侧）。
public struct TurnRunStats: Equatable, Sendable {
    /// 所属草稿/会话键（切会话后按 key 隔离；本地稿建会话绑定后会更新为真实会话键）。
    public var draftKey: DraftKey?
    /// 首个正文 delta 到达时间（thinking 不计）。
    public var firstDeltaAt: Date?
    /// 最近一次正文 delta 时间（流未结束时的参考终点）。
    public var lastDeltaAt: Date?
    /// 流收尾时间（最后一栏 done 帧或 release 兜底；只落一次）。
    public var doneAt: Date?
    /// 字符启发式累计估算输出 token。
    public var estimatedTokens: Int
    /// `usage` 事件的精确累计输出 token（未收到为 nil）。
    public var exactOutputTokens: Int?
    /// 最近 4 秒的采样点 `[绝对毫秒, 累计估算 token]`。
    public var samples: [TurnStatsSample]

    public init(
        draftKey: DraftKey? = nil,
        firstDeltaAt: Date? = nil,
        lastDeltaAt: Date? = nil,
        doneAt: Date? = nil,
        estimatedTokens: Int = 0,
        exactOutputTokens: Int? = nil,
        samples: [TurnStatsSample] = []
    ) {
        self.draftKey = draftKey
        self.firstDeltaAt = firstDeltaAt
        self.lastDeltaAt = lastDeltaAt
        self.doneAt = doneAt
        self.estimatedTokens = estimatedTokens
        self.exactOutputTokens = exactOutputTokens
        self.samples = samples
    }

    /// 输出 token（精确值优先，未上报时用字符启发式估算）。
    public var outputTokens: Int { exactOutputTokens ?? estimatedTokens }
    /// 输出 token 是否为字符估算（UI 需加 `≈`）。
    public var isEstimated: Bool { exactOutputTokens == nil }

    /// 流式期间耗时（首字 → 最近 delta；与 Web `elapsedMs` 流式分支同口径）。
    public var streamingElapsedMs: Double {
        TurnStatsFormatting.elapsedMs(
            firstDeltaMs: Self.ms(firstDeltaAt),
            lastDeltaMs: Self.ms(lastDeltaAt),
            doneMs: nil
        )
    }

    /// 完成后的生成耗时（首字 → 结束；缺 firstDeltaAt 时为 0）。
    public var durationMs: Double {
        TurnStatsFormatting.elapsedMs(
            firstDeltaMs: Self.ms(firstDeltaAt),
            lastDeltaMs: Self.ms(lastDeltaAt),
            doneMs: Self.ms(doneAt)
        )
    }

    private static func ms(_ date: Date?) -> Double? {
        date.map { $0.timeIntervalSince1970 * 1000 }
    }
}

/// 一轮统计的内存账（跨视图生命周期保留最近若干轮，供原生 `BotChatView` 读取）。
///
/// 为什么需要它：`BotConversationSlice` 只暴露 `turnOutputTokens`（精确输出），不提供
/// 首字/done 时刻；`CopilotStore` 在 `RunRegistry.begin` / 流事件 / `release` 三处把
/// 运行时事实写进来，UI 通过气泡 id / 用户消息 id / 草稿键查找，不改 `BotChatConfig`。
/// 只存不透明 id、时间与计数，不存正文；容量有界（只保留最近 `capacity` 轮）。
///
/// 刻意**不加 `@Observable`**：流式期 33ms 刷一次账，若被大视图观察会把零刷新
/// 流式管线打回 30Hz 重绘；读取方 `TurnStatsFooterView` 用 250ms `TimelineView`
/// 在叶子里轮询，收尾时由 `isStreaming` 翻转触发最终渲染。
@MainActor
public final class TurnStatsLedger {
    public static let shared = TurnStatsLedger()
    public static let capacity = 64

    private var statsByTurn: [UUID: TurnRunStats] = [:]
    /// 按 `(turnID, lane)` 记录的分栏账（lane = agent kind，多答时每栏一份；空串 = 单栏/未标注）。
    private var laneStatsByTurn: [UUID: [String: TurnLaneStats]] = [:]
    private var order: [UUID] = []
    private var bubbleToTurn: [String: UUID] = [:]
    private var userToTurn: [String: UUID] = [:]

    /// 公开构造仅用于单测隔离；生产代码统一用 `.shared`。
    public init() {}

    /// 登记一轮（`RunRegistry.begin` 调用）：建立气泡 / 用户消息到轮次统计的映射。
    public func register(
        turnID: UUID,
        userID: String?,
        bubbleIDs: [String],
        draftKey: DraftKey?
    ) {
        var stats = statsByTurn[turnID] ?? TurnRunStats(draftKey: draftKey)
        stats.draftKey = draftKey
        statsByTurn[turnID] = stats
        if !order.contains(turnID) {
            order.append(turnID)
        }
        for id in bubbleIDs where !id.isEmpty {
            bubbleToTurn[id] = turnID
        }
        if let userID, !userID.isEmpty {
            userToTurn[userID] = turnID
        }
        trimOverflow()
    }

    /// 本地稿建会话绑定后更新归属键（`RunRegistry.bind` 调用）。
    public func updateDraftKey(turnID: UUID?, key: DraftKey) {
        guard let turnID, var stats = statsByTurn[turnID] else { return }
        guard stats.draftKey != key else { return }
        stats.draftKey = key
        statsByTurn[turnID] = stats
    }

    /// 记录正文增量（33ms 合帧后调用）：累计估算 token、首/末 delta 时间与 4 秒采样窗口。
    /// `lane` 非 nil 时同步写入该栏的账（累计估算、首/末 delta 时间），整轮账与分栏账各一份。
    public func recordDelta(turnID: UUID, lane: String? = nil, chunks: [String], at date: Date = Date()) {
        guard var stats = statsByTurn[turnID] else { return }
        guard !chunks.isEmpty else { return }
        let added = chunks.reduce(0) { $0 + TurnStatsFormatting.estimateTokens($1) }
        if stats.firstDeltaAt == nil { stats.firstDeltaAt = date }
        stats.lastDeltaAt = date
        stats.estimatedTokens += added
        let nowMs = date.timeIntervalSince1970 * 1000
        var samples = stats.samples
        samples.append(TurnStatsSample(atMs: nowMs, tokens: Double(stats.estimatedTokens)))
        stats.samples = TurnStatsFormatting.trimmedSamples(samples, nowMs: nowMs)
        statsByTurn[turnID] = stats
        if let lane {
            recordLaneDelta(turnID: turnID, lane: lane, chunks: chunks, at: date)
        }
    }

    /// 只累加某一栏的分栏账（不触碰整轮账；多栏 flush 时整轮账已由 `recordDelta` 单独写入，
    /// 这样整轮采样窗口的频次与引入分栏前逐字一致）。
    public func recordLaneDelta(turnID: UUID, lane: String, chunks: [String], at date: Date = Date()) {
        guard statsByTurn[turnID] != nil, !chunks.isEmpty else { return }
        let added = chunks.reduce(0) { $0 + TurnStatsFormatting.estimateTokens($1) }
        var laneStats = laneStatsByTurn[turnID]?[lane] ?? TurnLaneStats()
        if laneStats.firstDeltaAt == nil { laneStats.firstDeltaAt = date }
        laneStats.lastDeltaAt = date
        laneStats.estimatedTokens += added
        laneStatsByTurn[turnID, default: [:]][lane] = laneStats
    }

    /// 记录 `usage` 事件（精确输出 token 累加；收到即标记 exact 存在，即使只报了输入侧）。
    /// `lane` 非 nil 时同步累加该栏的四桶（input/cache 为 nil = 本次事件未上报该桶，不写 0）。
    public func recordUsage(
        turnID: UUID,
        lane: String? = nil,
        output: Int,
        input: Int? = nil,
        cacheRead: Int? = nil,
        cacheWrite: Int? = nil,
        at date: Date = Date()
    ) {
        guard var stats = statsByTurn[turnID] else { return }
        stats.exactOutputTokens = (stats.exactOutputTokens ?? 0) + max(0, output)
        statsByTurn[turnID] = stats
        if let lane {
            recordLaneUsage(
                turnID: turnID,
                lane: lane,
                output: output,
                input: input,
                cacheRead: cacheRead,
                cacheWrite: cacheWrite,
                at: date
            )
        }
    }

    /// 只累加某一栏的 `usage` 四桶（不触碰整轮账；多栏时由调用方同时写整轮账与分栏账）。
    public func recordLaneUsage(
        turnID: UUID,
        lane: String,
        output: Int,
        input: Int? = nil,
        cacheRead: Int? = nil,
        cacheWrite: Int? = nil,
        at date: Date = Date()
    ) {
        guard statsByTurn[turnID] != nil else { return }
        var laneStats = laneStatsByTurn[turnID]?[lane] ?? TurnLaneStats()
        laneStats.exactOutputTokens = (laneStats.exactOutputTokens ?? 0) + max(0, output)
        if let input { laneStats.inputTokens = (laneStats.inputTokens ?? 0) + max(0, input) }
        if let cacheRead { laneStats.cacheReadTokens = (laneStats.cacheReadTokens ?? 0) + max(0, cacheRead) }
        if let cacheWrite { laneStats.cacheWriteTokens = (laneStats.cacheWriteTokens ?? 0) + max(0, cacheWrite) }
        laneStatsByTurn[turnID, default: [:]][lane] = laneStats
    }

    /// 记录结束（只落第一次，后续重复调用不覆盖）。
    /// - `lane == nil`：整轮收尾（旧调用语义不变）；
    /// - `lane != nil`：该栏 done（多答每栏各一份，先跑完的栏先落，不影响整轮 `doneAt`）。
    public func recordDone(turnID: UUID, lane: String? = nil, at date: Date = Date()) {
        guard statsByTurn[turnID] != nil else { return }
        if let lane {
            var laneStats = laneStatsByTurn[turnID]?[lane] ?? TurnLaneStats()
            guard laneStats.doneAt == nil else { return }
            laneStats.doneAt = date
            laneStatsByTurn[turnID, default: [:]][lane] = laneStats
            return
        }
        guard var stats = statsByTurn[turnID], stats.doneAt == nil else { return }
        stats.doneAt = date
        statsByTurn[turnID] = stats
    }

    /// 按轮次与栏查该栏统计（多答栏头 `LaneUsageChip` 用）。
    public func laneStats(turnID: UUID, lane: String) -> TurnLaneStats? {
        laneStatsByTurn[turnID]?[lane]
    }

    /// 按气泡 id 反查所属轮次，再按栏查该栏统计（多答各栏气泡各自映射到同一轮）。
    public func laneStats(forBubbleID id: String, lane: String) -> TurnLaneStats? {
        guard let turnID = bubbleToTurn[id] else { return nil }
        return laneStatsByTurn[turnID]?[lane]
    }

    /// 按用户消息 id 反查所属轮次，再按栏查该栏统计。
    public func laneStats(forUserID id: String, lane: String) -> TurnLaneStats? {
        guard let turnID = userToTurn[id] else { return nil }
        return laneStatsByTurn[turnID]?[lane]
    }

    /// 按气泡 id 查该轮统计（多栏各气泡共享同一轮）。
    public func stats(forBubbleID id: String) -> TurnRunStats? {
        guard let turnID = bubbleToTurn[id] else { return nil }
        return statsByTurn[turnID]
    }

    /// 按用户消息 id 查该轮统计。
    public func stats(forUserID id: String) -> TurnRunStats? {
        guard let turnID = userToTurn[id] else { return nil }
        return statsByTurn[turnID]
    }

    /// 按草稿键取最近一轮统计（仅供当前会话/本地稿；切到从未跑过的新会话时返回 nil）。
    public func latestStats(for key: DraftKey) -> TurnRunStats? {
        for turnID in order.reversed() {
            if let stats = statsByTurn[turnID], stats.draftKey == key { return stats }
        }
        return nil
    }

    /// 移除一轮（会话删除/登出清退）。
    public func forget(turnID: UUID) {
        statsByTurn.removeValue(forKey: turnID)
        laneStatsByTurn.removeValue(forKey: turnID)
        order.removeAll { $0 == turnID }
        bubbleToTurn = bubbleToTurn.filter { $0.value != turnID }
        userToTurn = userToTurn.filter { $0.value != turnID }
    }

    /// 清空全部（测试隔离用）。
    func reset() {
        statsByTurn.removeAll()
        laneStatsByTurn.removeAll()
        order.removeAll()
        bubbleToTurn.removeAll()
        userToTurn.removeAll()
    }

    private func trimOverflow() {
        while order.count > Self.capacity {
            let oldest = order.removeFirst()
            statsByTurn.removeValue(forKey: oldest)
            laneStatsByTurn.removeValue(forKey: oldest)
            bubbleToTurn = bubbleToTurn.filter { $0.value != oldest }
            userToTurn = userToTurn.filter { $0.value != oldest }
        }
    }
}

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
    public func recordDelta(turnID: UUID, chunks: [String], at date: Date = Date()) {
        guard var stats = statsByTurn[turnID] else { return }
        let added = chunks.reduce(0) { $0 + TurnStatsFormatting.estimateTokens($1) }
        guard !chunks.isEmpty else { return }
        if stats.firstDeltaAt == nil { stats.firstDeltaAt = date }
        stats.lastDeltaAt = date
        stats.estimatedTokens += added
        let nowMs = date.timeIntervalSince1970 * 1000
        var samples = stats.samples
        samples.append(TurnStatsSample(atMs: nowMs, tokens: Double(stats.estimatedTokens)))
        stats.samples = TurnStatsFormatting.trimmedSamples(samples, nowMs: nowMs)
        statsByTurn[turnID] = stats
    }

    /// 记录 `usage` 事件（精确输出 token 累加；收到即标记 exact 存在，即使只报了输入侧）。
    public func recordUsage(turnID: UUID, output: Int, at date: Date = Date()) {
        guard var stats = statsByTurn[turnID] else { return }
        stats.exactOutputTokens = (stats.exactOutputTokens ?? 0) + max(0, output)
        statsByTurn[turnID] = stats
    }

    /// 记录一轮结束（只落第一次，后续重复调用不覆盖）。
    public func recordDone(turnID: UUID, at date: Date = Date()) {
        guard var stats = statsByTurn[turnID], stats.doneAt == nil else { return }
        stats.doneAt = date
        statsByTurn[turnID] = stats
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
        order.removeAll { $0 == turnID }
        bubbleToTurn = bubbleToTurn.filter { $0.value != turnID }
        userToTurn = userToTurn.filter { $0.value != turnID }
    }

    /// 清空全部（测试隔离用）。
    func reset() {
        statsByTurn.removeAll()
        order.removeAll()
        bubbleToTurn.removeAll()
        userToTurn.removeAll()
    }

    private func trimOverflow() {
        while order.count > Self.capacity {
            let oldest = order.removeFirst()
            statsByTurn.removeValue(forKey: oldest)
            bubbleToTurn = bubbleToTurn.filter { $0.value != oldest }
            userToTurn = userToTurn.filter { $0.value != oldest }
        }
    }
}

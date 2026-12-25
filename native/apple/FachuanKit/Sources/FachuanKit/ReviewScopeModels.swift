import Foundation

// MARK: - 权威轮次（turn）

/// 服务端会话内的用户提问轮次（从 1 起）。
///
/// 只接受显式构造的正整数；模型与解析器都不从当前已加载数组下标、消息 ID
/// 或界面可见组号推算它。
public struct ReviewTurn: Equatable, Comparable, Sendable {
    public let value: Int

    public init?(_ raw: Int) {
        guard raw >= 1 else { return nil }
        value = raw
    }

    public static func < (lhs: ReviewTurn, rhs: ReviewTurn) -> Bool {
        lhs.value < rhs.value
    }
}

/// 服务端显式给出的「用户消息 → 轮次」映射。
///
/// `serverTurn` 只能取自服务端的显式标注字段；加载窗口里的第几个用户消息、
/// 消息主键数值、可见组号都不是轮次。映射缺失或不唯一时解析必须阻断。
public struct ReviewTurnMapping: Equatable, Sendable {
    public struct Entry: Equatable, Sendable {
        public let sessionId: String
        public let userMessageId: Int
        public let turn: Int

        public init(sessionId: String, userMessageId: Int, turn: Int) {
            self.sessionId = sessionId
            self.userMessageId = userMessageId
            self.turn = turn
        }
    }

    /// 一条服务端消息标注：`serverTurn == nil` 表示服务端没有给出权威轮次。
    public struct ServerAnnotation: Equatable, Sendable {
        public let sessionId: String
        public let messageId: Int
        public let role: String
        public let serverTurn: Int?

        public init(sessionId: String, messageId: Int, role: String, serverTurn: Int?) {
            self.sessionId = sessionId
            self.messageId = messageId
            self.role = role
            self.serverTurn = serverTurn
        }
    }

    private let turnsByKey: [String: ReviewTurn]
    private let ambiguousKeys: Set<String>

    public init(entries: [Entry]) {
        var map: [String: ReviewTurn] = [:]
        var ambiguous: Set<String> = []
        for entry in entries {
            let sessionId = entry.sessionId.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !sessionId.isEmpty, entry.userMessageId > 0, let turn = ReviewTurn(entry.turn) else { continue }
            let key = Self.key(sessionId: sessionId, messageId: entry.userMessageId)
            if ambiguous.contains(key) { continue }
            if let existing = map[key] {
                if existing != turn {
                    map.removeValue(forKey: key)
                    ambiguous.insert(key)
                }
            } else {
                map[key] = turn
            }
        }
        turnsByKey = map
        ambiguousKeys = ambiguous
    }

    /// 只读取服务端标注的 `serverTurn`，绝不按数组顺序计数。
    public static func fromServerAnnotations(_ rows: [ServerAnnotation]) -> ReviewTurnMapping {
        let entries = rows.compactMap { row -> Entry? in
            guard row.role.lowercased() == "user", let serverTurn = row.serverTurn else { return nil }
            return Entry(sessionId: row.sessionId, userMessageId: row.messageId, turn: serverTurn)
        }
        return ReviewTurnMapping(entries: entries)
    }

    /// 与 Web `fusion.ts` `reviewTurnOf` 及后端 `ReviewIn.turn` 同口径：
    /// - 只有 `windowComplete == true`（历史已翻到顶或总条数不足一页）才建立权威轮次映射；
    ///   截断的 200 条窗口必须返回 `nil`，绝不把后半页消息错挂到错误轮次；
    /// - 跳过无服务端编号的本地提问副本（`isLocalCopy`），遇到尚未落库的用户消息即停止。
    public static func fromCompleteTranscript(
        sessionId: String,
        messages: [CopilotMessage],
        windowComplete: Bool
    ) -> ReviewTurnMapping? {
        let trimmed = sessionId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard windowComplete, !trimmed.isEmpty else { return nil }
        var turn = 0
        var entries: [Entry] = []
        for message in messages where !message.isLocalCopy {
            guard message.role == .user else { continue }
            guard let serverId = message.serverId, serverId > 0 else { break }
            turn += 1
            entries.append(Entry(sessionId: trimmed, userMessageId: serverId, turn: turn))
        }
        return entries.isEmpty ? nil : ReviewTurnMapping(entries: entries)
    }

    /// 完整历史窗口里的当前轮次（= 第几条 user 消息，1 起，与后端 `ReviewIn.turn` /
    /// Web `fusion.ts` `reviewTurnOf` 同口径）。
    ///
    /// 与 `fromCompleteTranscript` 的区别：刚发完一轮时本地 user 气泡还没有 serverId
    /// （`done` 帧只回填助手消息主键），旧实现会在这里返 nil 把每轮新会话都误阻断；
    /// 窗口完整时用户消息条数就是服务端轮次，不需要先等一次历史刷新。
    public static func completeTranscriptTurn(
        messages: [CopilotMessage],
        windowComplete: Bool
    ) -> ReviewTurn? {
        guard windowComplete else { return nil }
        let count = messages.filter { $0.role == .user && !$0.isLocalCopy }.count
        return ReviewTurn(count)
    }

    /// 提取指定用户提问轮次下实际作答的参与栏（按消息到达保序去重，排除 `synthesis` 合成结果栏）；
    /// 若本轮尚无已落库助手回复则回退到当前选中的参与栏。
    public static func lanesForTurn(
        userMessageId: Int,
        in messages: [CopilotMessage],
        defaultKind: String?,
        fallbackKinds: [String]
    ) -> [String] {
        guard userMessageId > 0,
              let startIndex = messages.firstIndex(where: {
                  $0.role == .user && !$0.isLocalCopy && $0.serverId == userMessageId
              }) else {
            return lanesForLastTurn(in: messages, defaultKind: defaultKind, fallbackKinds: fallbackKinds)
        }
        return lanesAfter(startIndex: startIndex, in: messages, defaultKind: defaultKind, fallbackKinds: fallbackKinds)
    }

    /// 刚发完一轮时本地 user 气泡还没有 serverId；直接按「最后一条非副本用户消息」
    /// 后面的助手栏取实际参与者，而不是回退到当前选择器状态。
    public static func lanesForLastTurn(
        in messages: [CopilotMessage],
        defaultKind: String?,
        fallbackKinds: [String]
    ) -> [String] {
        guard let startIndex = messages.lastIndex(where: { $0.role == .user && !$0.isLocalCopy }) else {
            return ReviewScopeResolver.normalizedAgents(fallbackKinds)
        }
        return lanesAfter(startIndex: startIndex, in: messages, defaultKind: defaultKind, fallbackKinds: fallbackKinds)
    }

    private static func lanesAfter(
        startIndex: Int,
        in messages: [CopilotMessage],
        defaultKind: String?,
        fallbackKinds: [String]
    ) -> [String] {
        let fallbackLane = (defaultKind ?? "pi").trimmingCharacters(in: .whitespacesAndNewlines)
        let resolvedDefault = fallbackLane.isEmpty ? "pi" : fallbackLane
        var seen = Set<String>()
        var lanes: [String] = []
        for message in messages.dropFirst(startIndex + 1) {
            if message.role == .user && !message.isLocalCopy { break }
            guard message.role == .assistant else { continue }
            let raw = (message.agentKind ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let kind = raw.isEmpty ? resolvedDefault : raw
            guard kind != "synthesis", seen.insert(kind).inserted else { continue }
            lanes.append(kind)
        }
        return lanes.isEmpty ? ReviewScopeResolver.normalizedAgents(fallbackKinds) : lanes
    }

    public func turn(sessionId: String, userMessageId: Int) -> ReviewTurn? {
        let trimmed = sessionId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, userMessageId > 0 else { return nil }
        let key = Self.key(sessionId: trimmed, messageId: userMessageId)
        guard !ambiguousKeys.contains(key) else { return nil }
        return turnsByKey[key]
    }

    private static func key(sessionId: String, messageId: Int) -> String {
        "\(sessionId)|\(messageId)"
    }
}

public enum ReviewScopeBlockReason: Equatable, Sendable {
    case emptySession
    case missingAuthoritativeTurnMapping
    case noAgents
    case exceedsServerLaneLimit(Int)

    public var displayText: String {
        switch self {
        case .emptySession:
            return "尚未选择会话"
        case .missingAuthoritativeTurnMapping:
            return "无法确认权威轮次：服务端没有给出这一轮的用户提问映射，已阻断评审与综合"
        case .noAgents:
            return "本轮没有可评审的栏"
        case .exceedsServerLaneLimit(let limit):
            return "参与栏数超过服务端上限（最多 \(limit) 栏）"
        }
    }
}

public struct ReviewScope: Equatable, Sendable {
    public let sessionId: String
    public let turn: ReviewTurn
    public let userMessageId: Int?
    public let agents: [String]

    public init(sessionId: String, turn: ReviewTurn, userMessageId: Int? = nil, agents: [String]) {
        self.sessionId = sessionId
        self.turn = turn
        self.userMessageId = userMessageId
        self.agents = agents
    }

    public var turnValue: Int { turn.value }
}

public enum ReviewScopeResolution: Equatable, Sendable {
    case ready(ReviewScope)
    case blocked(ReviewScopeBlockReason)

    public var scope: ReviewScope? {
        if case .ready(let scope) = self { return scope }
        return nil
    }

    public var blockedReason: ReviewScopeBlockReason? {
        if case .blocked(let reason) = self { return reason }
        return nil
    }
}

/// 把服务端权威映射解析成一次评审/综合的目标。
///
/// 入参里没有「加载窗口下标」「可见组号」这类位置量；没有映射就不产出目标。
public enum ReviewScopeResolver {
    public static func resolve(
        sessionId: String,
        userMessageId: Int,
        mapping: ReviewTurnMapping?,
        agents: [String],
        maxLanes: Int? = nil
    ) -> ReviewScopeResolution {
        let trimmedSession = sessionId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedSession.isEmpty else { return .blocked(.emptySession) }
        let turn = mapping?.turn(sessionId: trimmedSession, userMessageId: userMessageId)
        return resolve(
            sessionId: trimmedSession,
            turn: turn,
            userMessageId: userMessageId,
            agents: agents,
            maxLanes: maxLanes
        )
    }

    /// 直接以解析出的轮次构造目标（调用方已校验 `windowComplete`）；没有轮次则显式阻断。
    public static func resolve(
        sessionId: String,
        turn: ReviewTurn?,
        userMessageId: Int?,
        agents: [String],
        maxLanes: Int? = nil
    ) -> ReviewScopeResolution {
        let trimmedSession = sessionId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedSession.isEmpty else { return .blocked(.emptySession) }

        let lanes = normalizedAgents(agents)
        guard !lanes.isEmpty else { return .blocked(.noAgents) }
        if let maxLanes, maxLanes > 0, lanes.count > maxLanes {
            return .blocked(.exceedsServerLaneLimit(maxLanes))
        }
        guard let turn else { return .blocked(.missingAuthoritativeTurnMapping) }
        return .ready(ReviewScope(
            sessionId: trimmedSession,
            turn: turn,
            userMessageId: userMessageId,
            agents: lanes
        ))
    }

    public static func normalizedAgents(_ agents: [String]) -> [String] {
        var seen = Set<String>()
        var out: [String] = []
        for agent in agents {
            let trimmed = agent.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty, seen.insert(trimmed).inserted else { continue }
            out.append(trimmed)
        }
        return out
    }
}

// MARK: - 栏显示名

public enum ReviewSynthesisAgentLabel {
    /// 与 Web `agentLabel` 同口径；未知 kind 原样显示，不猜。
    public static func label(for kind: String) -> String {
        let trimmed = kind.trimmingCharacters(in: .whitespacesAndNewlines)
        switch trimmed {
        case "pi": return "Pi"
        case "dsh": return "DeepSeek Harness"
        case "openai-agents": return "OpenAI Agents"
        case "antigravity": return "Antigravity"
        case "claude-agent": return "Claude Agent"
        case "qoder": return "Qoder"
        case "pydantic-ai": return "Pydantic AI"
        case "synthesis": return "综合结论"
        default: return trimmed
        }
    }
}

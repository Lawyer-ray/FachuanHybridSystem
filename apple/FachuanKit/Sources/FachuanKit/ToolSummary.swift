import Foundation

/// 一轮里连续工具调用的折叠摘要（纯函数，只看真实工具名 / 状态 / 耗时 / 入参 / 结果）。
///
/// 口径：
/// - 读取成功只说「已查阅」，不称「已核实」；
/// - 改写工具只有服务端确认 `applied=true` 才说「已写回」，失败或未确认一律降级为「尝试修改」；
/// - 没有服务端计划数据，因此不输出百分比或「第 N/M 步」。
public struct ToolActivityStep: Identifiable, Equatable, Sendable {
    public let id: String
    /// 工具短名（`mcp__fachuan__read_contract` → `read_contract`）。
    public let toolName: String
    public let kind: ToolKind
    public let state: ToolState
    public let stateText: String
    public let isRewrite: Bool
    /// 从真实入参识别出的对象（路径 / 查询词 / 文件名），入参为空时为 nil。
    public let objectText: String?
    public let durationText: String?
    /// 仅失败时给出（脱敏后的首行原因）；未返回原因时说明未返回，不编造。
    public let failureReason: String?
    /// 改写工具的结果口径（已写回 / 尝试修改·未确认 / 尝试修改·失败）。
    public let rewriteCaption: String?
    /// 已结算改写工具的结构化前后文差异（供点击进入成果区逐条审阅）。
    public let rewriteArgs: RewriteArgs?
    /// 仅运行中的工具行可取消（需要 tool_call_id）。
    public let cancelCallId: String?

    public var canCancel: Bool { cancelCallId != nil }

    init(id: String, message: CopilotMessage) {
        let state = ToolView.state(of: message)
        let kind = ToolView.kind(of: message.toolName)
        let isRewrite = DiffModel.isRewriteTool(message.toolName)
        self.id = id
        self.toolName = ToolView.shortName(message.toolName)
        self.kind = kind
        self.state = state
        self.stateText = ToolView.label(for: state).text
        self.isRewrite = isRewrite
        self.objectText = ToolActivitySummary.objectText(from: message.toolArgs)
        self.durationText = ToolView.durationText(message)
        self.failureReason = ToolActivitySummary.failureReason(from: message)
        self.rewriteCaption = ToolView.rewriteOutcome(for: message)?.caption
        self.rewriteArgs = (isRewrite && (state == .ok || state == .error))
            ? DiffModel.rewriteArgs(from: message.toolArgs)
            : nil
        let callId = (message.toolCallId ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        self.cancelCallId = state == .running && !callId.isEmpty ? callId : nil
    }
}

/// 连续工具调用的分组描述。`headline` 可直接做折叠标题，`steps` 供展开查看。
public struct ToolActivitySummary: Equatable, Sendable {
    public let steps: [ToolActivityStep]
    public let segments: [String]
    public let headline: String
    public let readCount: Int
    public let searchCount: Int
    public let appliedWriteCount: Int
    public let unconfirmedWriteCount: Int
    public let failedReadCount: Int
    public let failedWriteCount: Int
    public let stoppedCount: Int
    public let runningCount: Int

    public var hasFailure: Bool {
        failedReadCount > 0 || failedWriteCount > 0 || unconfirmedWriteCount > 0
    }

    public var isActive: Bool { runningCount > 0 }

    public var cancelableCallIds: [String] {
        steps.compactMap(\.cancelCallId)
    }

    private enum Classification {
        case read, search, rewrite, write, execute, fetch, other
    }

    private static func classification(of step: ToolActivityStep) -> Classification {
        if step.isRewrite { return .rewrite }
        switch step.kind {
        case .read: return .read
        case .search: return .search
        case .write: return .write
        case .execute: return .execute
        case .fetch: return .fetch
        case .other: return .other
        }
    }

    private static func isActive(_ state: ToolState) -> Bool {
        state == .preparing || state == .running || state == .paused
    }

    /// 把同轮连续工具消息折叠成摘要；没有工具行时返回 nil。
    public static func summarize(_ messages: [CopilotMessage]) -> ToolActivitySummary? {
        let toolMessages = messages.filter { $0.role == .tool }
        guard !toolMessages.isEmpty else { return nil }
        let steps = toolMessages.enumerated().map { index, message in
            ToolActivityStep(id: message.id.isEmpty ? "tool-\(index)" : message.id, message: message)
        }

        var readObjects = Set<String>()
        var readCount = 0
        var searchCount = 0
        var appliedWriteCount = 0
        var writeSuccessCount = 0
        var executeSuccessCount = 0
        var fetchSuccessCount = 0
        var otherSuccessCount = 0
        var unconfirmedWriteCount = 0
        var failedReadCount = 0
        var failedSearchCount = 0
        var failedWriteCount = 0
        var failedExecuteCount = 0
        var failedFetchCount = 0
        var failedOtherCount = 0
        var stoppedCount = 0
        var runningCount = 0
        var runningRead = 0
        var runningSearch = 0
        var runningRewriteCompare = 0
        var runningWrite = 0
        var runningExecute = 0
        var runningFetch = 0
        var runningOther = 0

        for (index, step) in steps.enumerated() {
            let category = classification(of: step)
            if step.state == .stopped {
                stoppedCount += 1
                continue
            }
            if isActive(step.state) {
                runningCount += 1
                switch category {
                case .read: runningRead += 1
                case .search: runningSearch += 1
                case .rewrite:
                    if DiffModel.rewriteArgs(from: toolMessages[index].toolArgs) != nil {
                        runningRewriteCompare += 1
                    } else {
                        runningWrite += 1
                    }
                case .write: runningWrite += 1
                case .execute: runningExecute += 1
                case .fetch: runningFetch += 1
                case .other: runningOther += 1
                }
                continue
            }
            if step.state == .error {
                switch category {
                case .read: failedReadCount += 1
                case .search: failedSearchCount += 1
                case .rewrite, .write: failedWriteCount += 1
                case .execute: failedExecuteCount += 1
                case .fetch: failedFetchCount += 1
                case .other: failedOtherCount += 1
                }
                continue
            }
            // 只有明确 .ok 才进入完成口径；旧数据无 toolState 时 ToolView.state 已有回落。
            guard step.state == .ok else { continue }
            switch category {
            case .read:
                readObjects.insert(step.objectText ?? "call-\(index)")
            case .search:
                searchCount += 1
            case .rewrite:
                if let outcome = ToolView.rewriteOutcome(for: toolMessages[index]), case .applied = outcome {
                    appliedWriteCount += 1
                } else {
                    unconfirmedWriteCount += 1
                }
            case .write:
                writeSuccessCount += 1
            case .execute:
                executeSuccessCount += 1
            case .fetch:
                fetchSuccessCount += 1
            case .other:
                otherSuccessCount += 1
            }
        }
        readCount = readObjects.count

        var segments: [String] = []
        if readCount > 0 { segments.append("已查阅 \(readCount) 份材料") }
        if searchCount > 0 { segments.append("已检索 \(searchCount) 次") }
        if appliedWriteCount > 0 { segments.append("已写回 \(appliedWriteCount) 份文件") }
        if writeSuccessCount > 0 { segments.append("已完成 \(writeSuccessCount) 项写入动作") }
        if executeSuccessCount > 0 { segments.append("已运行 \(executeSuccessCount) 条命令") }
        if fetchSuccessCount > 0 { segments.append("已获取 \(fetchSuccessCount) 项外部内容") }
        if otherSuccessCount > 0 { segments.append("已完成 \(otherSuccessCount) 项其他工具") }

        if runningRead > 0 { segments.append("正在查阅材料") }
        if runningSearch > 0 { segments.append("正在检索") }
        if runningRewriteCompare > 0 { segments.append("正在比对条款") }
        if runningWrite > 0 { segments.append("正在修改文件") }
        if runningExecute > 0 { segments.append("正在运行命令") }
        if runningFetch > 0 { segments.append("正在获取外部内容") }
        if runningOther > 0 { segments.append("正在运行工具") }

        if failedReadCount > 0 { segments.append("\(failedReadCount) 项未能读取") }
        if failedSearchCount > 0 { segments.append("\(failedSearchCount) 次检索失败") }
        if failedWriteCount > 0 { segments.append("\(failedWriteCount) 项尝试修改 · 工具失败，未确认写回") }
        if unconfirmedWriteCount > 0 { segments.append("\(unconfirmedWriteCount) 项尝试修改 · 未确认写回") }
        if failedExecuteCount > 0 { segments.append("\(failedExecuteCount) 条命令失败") }
        if failedFetchCount > 0 { segments.append("\(failedFetchCount) 项外部获取失败") }
        if failedOtherCount > 0 { segments.append("\(failedOtherCount) 项其他工具失败") }
        if stoppedCount > 0 { segments.append("\(stoppedCount) 项已取消") }

        let headline = segments.isEmpty ? "工具执行记录" : segments.joined(separator: " · ")
        return ToolActivitySummary(
            steps: steps,
            segments: segments,
            headline: headline,
            readCount: readCount,
            searchCount: searchCount,
            appliedWriteCount: appliedWriteCount,
            unconfirmedWriteCount: unconfirmedWriteCount,
            failedReadCount: failedReadCount,
            failedWriteCount: failedWriteCount,
            stoppedCount: stoppedCount,
            runningCount: runningCount
        )
    }

    /// 把消息列表切成「同轮连续工具」的行块，供聊天视图决定哪些工具需要折叠在一起。
    public static func consecutiveToolRuns(in messages: [CopilotMessage]) -> [[CopilotMessage]] {
        var runs: [[CopilotMessage]] = []
        var current: [CopilotMessage] = []
        for message in messages {
            if message.role == .tool {
                current.append(message)
            } else if !current.isEmpty {
                runs.append(current)
                current = []
            }
        }
        if !current.isEmpty { runs.append(current) }
        return runs
    }

    public static func summaries(in messages: [CopilotMessage]) -> [ToolActivitySummary] {
        consecutiveToolRuns(in: messages).compactMap { summarize($0) }
    }

    static func objectText(from args: JSONValue?) -> String? {
        guard let args else { return nil }
        // 优先使用真实 subpath/path（保持相对路径，便于律师知道改的是哪一层文件）；
        // 没有路径时才退回改写工具的文件名或短摘要。
        if case .object(let fields) = args {
            for key in ["subpath", "path", "filename", "file", "name"] {
                if case .string(let value)? = fields[key], !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    return ToolRedaction.redactText(value)
                }
            }
        }
        if let rewrite = DiffModel.rewriteArgs(from: args), let filename = rewrite.filename {
            return ToolRedaction.redactText(filename)
        }
        return ToolView.argsSummary(ToolRedaction.redactArgs(args))
    }

    static func failureReason(from message: CopilotMessage) -> String? {
        guard ToolView.state(of: message) == .error else { return nil }
        let formatted = ToolRedaction.redactText(ToolContent.format(message.content))
        let first = formatted.split(whereSeparator: \.isNewline)
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .first { !$0.isEmpty }
        guard let first else { return "工具失败，未返回原因" }
        return first.count > 120 ? String(first.prefix(120)) + "…" : first
    }
}

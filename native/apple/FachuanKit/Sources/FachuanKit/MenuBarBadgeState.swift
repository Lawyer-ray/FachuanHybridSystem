import Foundation

/// 菜单栏角标「待批 / 运行中」的单一数据源：图标、计数、悬停提示与 VoiceOver 文案都从这里出。
///
/// 语义约定（与改造前的菜单栏口径保持一致，只拆分不改单位）：
/// - `pending` = 已验证归属且未过期的待批**条目**数（审批 / 提问，同一会话里可有多条）；
/// - `running` = 活跃流式会话 ∪ 已核实的运行中任务（按**会话**去重）；
/// - 菜单栏只显示 `total`（>99 折叠 `99+`，0 不显示数字），明细放进 `summary`（悬停与 VoiceOver 同一句）；
/// - 图标优先级：有待批（含两者都有）用 `bubble.left.and.exclamationmark.bubble.right.fill`；
///   仅运行中用 `ellipsis.bubble.fill`；空闲用 `bubble.left.and.bubble.right`。
public struct MenuBarBadgeState: Equatable, Sendable {
    public enum Kind: Equatable, Sendable {
        case idle
        case pending
        case running
        case both
    }

    public let pending: Int
    public let running: Int

    public init(pending: Int, running: Int) {
        self.pending = max(pending, 0)
        self.running = max(running, 0)
    }

    public var kind: Kind {
        switch (pending > 0, running > 0) {
        case (false, false): .idle
        case (true, false): .pending
        case (false, true): .running
        case (true, true): .both
        }
    }

    public var total: Int { pending + running }

    /// 菜单栏最多显示两位数：0 不显示数字，超过 99 折叠为 `99+`。
    public var countText: String? {
        switch total {
        case 0: nil
        case 1...99: "\(total)"
        default: "99+"
        }
    }

    /// SF Symbol 名称。`ellipsis.bubble.fill` 自 SF Symbols 2（macOS 11）、
    /// `bubble.left.and.exclamationmark.bubble.right.fill` 自 SF Symbols 3（macOS 12），均早于本包 macOS 14 下限。
    public var symbolName: String {
        switch kind {
        case .idle: "bubble.left.and.bubble.right"
        case .running: "ellipsis.bubble.fill"
        case .pending, .both: "bubble.left.and.exclamationmark.bubble.right.fill"
        }
    }

    /// 悬停提示与 VoiceOver 共用的完整句子；计数为 0 时也给出明确状态，避免状态项静默。
    public var summary: String {
        switch kind {
        case .idle: "法穿：没有待批或运行中的任务"
        case .pending: "法穿：\(pending) 待批"
        case .running: "法穿：\(running) 运行中"
        case .both: "法穿：\(pending) 待批，\(running) 运行中"
        }
    }
}

// MARK: - 菜单栏工作台待办汇总（与 AppModel.menuBarBadgeState 分工）

/// 菜单栏工作台的三页签待办汇总口径：法院短信待配案 + 收件箱未读 + 收款/发票待认领。
/// 与既有 `pending` / `running`（审批与流式任务）分开暴露，不改旧字段语义。
public extension MenuBarWorkbenchCounts {
    /// 菜单栏图标最多显示两位数：0 不显示数字，超过 99 折叠为 `99+`。
    var countText: String? {
        switch total {
        case 0: nil
        case 1...99: "\(total)"
        default: "99+"
        }
    }

    /// 悬停提示与 VoiceOver 共用的完整句子。
    var summary: String {
        "法穿工作台：\(courtSmsManual) 待配案，\(inboxUnread) 未读，\(financePending) 待认领"
    }
}

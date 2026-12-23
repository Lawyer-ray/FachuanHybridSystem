import Foundation

/// C13：顶栏「取消排队」的展示模型。
///
/// 与任务中心共用同一份 `TaskCancelOutcome` → `TaskCenterModel.cancelFeedback(for:)` 回执文案，
/// 视图只读这里的纯判定，避免顶栏再写一套取消文案或再猜一次任务状态。
public enum TaskCancelTopBarModel {
    /// 顶栏在任务式会话上给出的取消动作。
    /// 与任务中心一致：只有排队中才可取消；运行中给「运行中不支持强停」提示
    /// （后端 `cancel_agent_task` 对运行中任务诚实返回 409，不提供中途终止）。
    public enum Action: Equatable, Sendable {
        case cancel(title: String)
        case runningLockHint(title: String)
        case none
    }

    /// 一次取消请求的回执投影：会话归属 + 同源文案 + 是否还要重新同步 + 自动收起时长。
    public struct Notice: Equatable, Sendable {
        public let sessionId: String
        public let feedback: TaskCenterCancelFeedback
        /// 只有「取消成功」是无需再处理的终态，3 秒后自动收起；
        /// 未取消 / 不支持强停 / 请求失败都保留到用户关闭（失败时可点「重新同步」）。
        public let autoDismissAfter: Duration?

        public var text: String { feedback.text }
        public var tone: TaskCenterStatusTone { feedback.tone }
        public var needsResync: Bool { !feedback.isSettled }
    }

    public static func action(taskState: String?, isTaskSession: Bool, isCancelling: Bool) -> Action {
        guard isTaskSession, let taskState else { return .none }
        switch taskState {
        case "queued":
            return .cancel(title: isCancelling ? "取消中…" : "取消排队")
        case "running":
            return .runningLockHint(title: "运行中不支持强停")
        default:
            return .none
        }
    }

    public static func notice(sessionId: String, outcome: TaskCancelOutcome) -> Notice {
        let feedback = TaskCenterModel.cancelFeedback(for: outcome)
        let autoDismiss: Duration?
        switch outcome {
        case .cancelled:
            autoDismiss = .seconds(3)
        case .notCancelled, .runningUnsupported, .failed:
            autoDismiss = nil
        }
        return Notice(sessionId: sessionId, feedback: feedback, autoDismissAfter: autoDismiss)
    }

    /// 回执只挂在发起取消的那个会话上；切走再切回仍可看到，别的会话绝不串显。
    public static func visibleNotice(currentSessionId: String?, notice: Notice?) -> Notice? {
        guard let currentSessionId, let notice, notice.sessionId == currentSessionId else { return nil }
        return notice
    }

    /// 顶栏没有「重新同步」按钮入口时，不留下指向不存在按钮的失败文案。
    public static func displayText(for notice: Notice, canResync: Bool) -> String {
        guard notice.needsResync, !canResync else { return notice.text }
        return notice.text
            .replacingOccurrences(of: "任务状态以重新同步为准。", with: "可稍后重试取消或刷新任务列表。")
            .replacingOccurrences(of: "重新同步", with: "刷新")
    }
}

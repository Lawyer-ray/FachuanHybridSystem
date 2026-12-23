import XCTest
@testable import FachuanKit

final class TaskCancelTopBarTests: XCTestCase {
    // MARK: - C13 顶栏取消排队：与任务中心同源回执

    func testActionMatchesTaskCenterQueuedAndRunningRules() {
        XCTAssertEqual(
            TaskCancelTopBarModel.action(taskState: "queued", isTaskSession: true, isCancelling: false),
            .cancel(title: "取消排队")
        )
        XCTAssertEqual(
            TaskCancelTopBarModel.action(taskState: "queued", isTaskSession: true, isCancelling: true),
            .cancel(title: "取消中…")
        )
        XCTAssertEqual(
            TaskCancelTopBarModel.action(taskState: "running", isTaskSession: true, isCancelling: false),
            .runningLockHint(title: "运行中不支持强停")
        )

        let inactiveStates: [String?] = ["succeeded", "failed", "cancelled", "unknown", nil]
        for state in inactiveStates {
            XCTAssertEqual(
                TaskCancelTopBarModel.action(taskState: state, isTaskSession: true, isCancelling: false),
                .none,
                "非排队/运行态不显示顶栏取消或强停提示：\(String(describing: state))"
            )
        }
        XCTAssertEqual(
            TaskCancelTopBarModel.action(taskState: "queued", isTaskSession: false, isCancelling: false),
            .none,
            "非任务式会话不能出现取消排队"
        )
    }

    func testNoticeReusesTaskCenterCancelFeedbackCopy() {
        let outcomes: [TaskCancelOutcome] = [
            .cancelled,
            .notCancelled(message: "任务已结束，无需取消"),
            .runningUnsupported(message: "任务正在运行，暂不支持中途终止；它会跑到自然结束"),
            .failed(message: "请求超时"),
        ]
        for outcome in outcomes {
            let notice = TaskCancelTopBarModel.notice(sessionId: "task-demo-1", outcome: outcome)
            let feedback = TaskCenterModel.cancelFeedback(for: outcome)
            XCTAssertEqual(notice.text, feedback.text, "顶栏回执必须与任务中心同一文案")
            XCTAssertEqual(notice.tone, feedback.tone)
            XCTAssertEqual(notice.needsResync, !feedback.isSettled)
            XCTAssertEqual(notice.sessionId, "task-demo-1")
        }
    }

    func testNoticeAutoDismissOnlyForConfirmedCancel() {
        let cancelled = TaskCancelTopBarModel.notice(sessionId: "task-demo-1", outcome: .cancelled)
        XCTAssertEqual(cancelled.autoDismissAfter, Duration.seconds(3))
        XCTAssertTrue(cancelled.text.contains("回执"))
        XCTAssertFalse(cancelled.needsResync)

        let persistent: [TaskCancelOutcome] = [
            .notCancelled(message: "任务已结束，无需取消"),
            .runningUnsupported(message: ""),
            .failed(message: "请求超时"),
        ]
        for outcome in persistent {
            XCTAssertNil(
                TaskCancelTopBarModel.notice(sessionId: "task-demo-1", outcome: outcome).autoDismissAfter,
                "非成功回执不自动收起，留给用户关闭或重新同步"
            )
        }
    }

    func testNoticeIsScopedToOriginatingSession() {
        let notice = TaskCancelTopBarModel.notice(sessionId: "task-demo-1", outcome: .cancelled)
        XCTAssertEqual(
            TaskCancelTopBarModel.visibleNotice(currentSessionId: "task-demo-1", notice: notice),
            notice
        )
        XCTAssertNil(TaskCancelTopBarModel.visibleNotice(currentSessionId: "task-demo-2", notice: notice))
        XCTAssertNil(TaskCancelTopBarModel.visibleNotice(currentSessionId: nil, notice: notice))
        XCTAssertNil(TaskCancelTopBarModel.visibleNotice(currentSessionId: "task-demo-1", notice: nil))
    }

    func testFailedNoticeOffersResyncAndKeepsServerMessage() {
        let failed = TaskCancelTopBarModel.notice(sessionId: "task-demo-1", outcome: .failed(message: "请求超时"))
        XCTAssertTrue(failed.needsResync)
        XCTAssertEqual(failed.tone, .failure)
        XCTAssertTrue(failed.text.contains("取消请求失败：请求超时"))
        XCTAssertTrue(failed.text.contains("重新同步"))
    }

    func testFailedNoticeWithoutResyncHidesMissingButtonReference() {
        let notice = TaskCancelTopBarModel.notice(sessionId: "task-demo-1", outcome: .failed(message: "请求超时"))
        let withResync = TaskCancelTopBarModel.displayText(for: notice, canResync: true)
        XCTAssertEqual(withResync, notice.text)
        let withoutResync = TaskCancelTopBarModel.displayText(for: notice, canResync: false)
        XCTAssertFalse(withoutResync.contains("重新同步"), "没有重新同步入口时不得引用不存在的按钮")
        XCTAssertTrue(withoutResync.contains("取消请求失败：请求超时"))
    }

    func testRunningUnsupportedKeepsTaskCenterWording() {
        let notice = TaskCancelTopBarModel.notice(
            sessionId: "task-demo-1",
            outcome: .runningUnsupported(message: "任务正在运行，暂不支持中途终止；它会跑到自然结束")
        )
        XCTAssertEqual(notice.text, "任务正在运行，暂不支持中途终止；它会跑到自然结束")
        XCTAssertEqual(notice.tone, .muted)
        XCTAssertFalse(notice.needsResync)
    }
}

// MAC-01：任务中心行级右键菜单（挂载 ContextMenuPlanner.taskCenterRow，不拉长 TaskCenterView.swift）。
import SwiftUI
import FachuanKit

extension TaskCenterView {
    func taskCardWithContextMenu(_ entry: TaskCenterEntry) -> some View {
        taskCard(entry).modifier(
            TaskCenterRowContextMenu(
                entry: entry,
                category: category,
                showsResync: entry.showsResyncAction(feedback: cancelFeedback[entry.id]),
                onOpenPending: pendingItemID(for: entry).flatMap { id in
                    resolvedPendingOpen.map { open in
                        { open(entry.kind == .approval ? .approval : .question, id, entry.sessionId) }
                    }
                },
                onOpenSession: entry.sessionId.map { sid in { onOpenSession(sid) } },
                onResync: { resync(clearing: entry.id) },
                onCancel: (entry.supportsCancel && onCancelTask != nil)
                    ? entry.sessionId.map { sid in { if let fn = onCancelTask { cancel(entry, sessionId: sid, onCancelTask: fn) } } }
                    : nil
            )
        )
    }
}

struct TaskCenterRowContextMenu: ViewModifier {
    let entry: TaskCenterEntry
    let category: TaskCenterCategory
    let showsResync: Bool
    let onOpenPending: (() -> Void)?
    let onOpenSession: (() -> Void)?
    let onResync: (() -> Void)?
    let onCancel: (() -> Void)?

    func body(content: Content) -> some View {
        let items = ContextMenuPlanner.taskCenterRow(
            kind: entry.kind,
            category: category,
            supportsCancel: entry.supportsCancel && onCancel != nil,
            canOpenSession: entry.canOpenSession && onOpenSession != nil,
            showsResync: showsResync && onResync != nil,
            hasTitle: !entry.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
            capabilities: ContextMenuCapabilities(
                isLoggedIn: true,
                isPrivacyShielded: FachuanFilePreviewAccess.isPrivacyShielded()
            )
        )
        content.fachuanContextMenu(items: items) { action in
            switch action {
            case "taskCenter.openPending":
                onOpenPending?()
            case "taskCenter.openSession":
                onOpenSession?()
            case "taskCenter.resync":
                onResync?()
            case "taskCenter.cancel":
                onCancel?()
            case "taskCenter.copyTitle":
                fachuanCopy(entry.title)
            default:
                break
            }
        }
    }
}

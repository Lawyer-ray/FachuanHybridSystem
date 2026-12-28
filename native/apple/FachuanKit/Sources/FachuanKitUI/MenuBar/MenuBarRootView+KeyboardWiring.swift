// MAC-04：菜单栏工作台与任务中心的单键键盘流接线。
// 复用 `KeyboardTriageMonitor`（搜索框获焦 / IME 组字 / 隐私锁由既有守卫放行），
// AppKit 监听只由 `KeyboardTriageMonitor` 内部在 macOS 挂载；本文件仅补「稳定持有 monitor +
// 每次视图重算刷新门禁上下文与动作闭包」的桥，iOS 编译退化为 no-op。
import Foundation
import SwiftUI
import FachuanKit
#if os(macOS)
import AppKit
#endif

// MARK: - 稳定 monitor 壳与刷新桥

/// 控制器与 monitor 之间的可变槽：`KeyboardTriageMonitor` 的 context/handler 闭包在初始化时固定，
/// 这里让每次 SwiftUI 重算都能把最新上下文与动作闭包写进去（避免闭包捕获旧状态）。
@MainActor
private final class KeyboardTriageWiringBox {
    var context: @MainActor () -> KeyboardTriageMonitor.Context = { KeyboardTriageMonitor.Context() }
    var handler: @MainActor (KeyboardTriageAction) -> Void = { _ in }
}

@MainActor
final class KeyboardTriageWiringController {
    private let box: KeyboardTriageWiringBox
    let monitor: KeyboardTriageMonitor

    init() {
        let box = KeyboardTriageWiringBox()
        self.box = box
        self.monitor = KeyboardTriageMonitor(
            context: {
                var value = box.context()
                // 与 App 根隐私遮罩同源：即使视图未重算，事件到达时再复核一次。
                value.isPrivacyShielded = value.isPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
                return value
            },
            handler: { action in
                box.handler(action)
            }
        )
    }

    func update(
        context: @escaping @MainActor () -> KeyboardTriageMonitor.Context,
        handler: @escaping @MainActor (KeyboardTriageAction) -> Void
    ) {
        box.context = context
        box.handler = handler
    }
}

@MainActor
private struct KeyboardTriageWiringModifier: ViewModifier {
    let contextProvider: @MainActor () -> KeyboardTriageMonitor.Context
    let onAction: @MainActor (KeyboardTriageAction) -> Void

    @State private var controller = KeyboardTriageWiringController()
    @Environment(\.fachuanPrivacyShielded) private var environmentPrivacyShielded

    func body(content: Content) -> some View {
        let environmentShielded = environmentPrivacyShielded
        let provider = contextProvider
        let mergedContext: @MainActor () -> KeyboardTriageMonitor.Context = {
            var value = provider()
            value.isPrivacyShielded = value.isPrivacyShielded || environmentShielded
            return value
        }
        return content
            .fachuanKeyboardTriage(monitor: controller.monitor)
            .background(
                KeyboardTriageConfigurationBridge(
                    controller: controller,
                    contextProvider: mergedContext,
                    onAction: onAction
                )
                .frame(width: 0, height: 0)
                .allowsHitTesting(false)
                .accessibilityHidden(true)
            )
    }
}

#if os(macOS)
@MainActor
private struct KeyboardTriageConfigurationBridge: NSViewRepresentable {
    let controller: KeyboardTriageWiringController
    let contextProvider: @MainActor () -> KeyboardTriageMonitor.Context
    let onAction: @MainActor (KeyboardTriageAction) -> Void

    func makeNSView(context: Context) -> NSView {
        updateController()
        return NSView(frame: .zero)
    }

    func updateNSView(_ nsView: NSView, context: Context) {
        updateController()
    }

    private func updateController() {
        controller.update(context: contextProvider, handler: onAction)
    }
}
#else
@MainActor
private struct KeyboardTriageConfigurationBridge: View {
    let controller: KeyboardTriageWiringController
    let contextProvider: @MainActor () -> KeyboardTriageMonitor.Context
    let onAction: @MainActor (KeyboardTriageAction) -> Void

    var body: some View {
        Color.clear
    }
}
#endif

// MARK: - View 扩展

extension View {
    /// 挂载 `KeyboardTriageMonitor`：稳定持有 monitor，并在视图重算时刷新门禁上下文与动作闭包。
    @MainActor
    func fachuanKeyboardTriageWiring(
        context: @escaping @MainActor () -> KeyboardTriageMonitor.Context,
        onAction: @escaping @MainActor (KeyboardTriageAction) -> Void
    ) -> some View {
        modifier(KeyboardTriageWiringModifier(contextProvider: context, onAction: onAction))
    }

    /// 菜单栏工作台：`J/K` 切行、`Space` 速览、`E` 归档、`U` 已读切换、`1/2/3` 切顶栏页签。
    /// `isPrivacyShielded` 同时收口隐私锁 / 休憩剧场 / 原文件预览层，任一占用时不抢键。
    @MainActor
    func fachuanMenuBarKeyboardTriage(
        store: MenuBarWorkbenchStore?,
        isLoggedIn: Bool,
        isPrivacyShielded: Bool,
        onActivity: @escaping @MainActor () -> Void
    ) -> some View {
        let isActive = isLoggedIn && store != nil && !isPrivacyShielded
        return fachuanKeyboardTriageWiring(
            context: {
                KeyboardTriageMonitor.Context(
                    isPrivacyShielded: !isActive,
                    isConfirmPending: false
                )
            },
            onAction: { action in
                MenuBarKeyboardWiring.handle(action, store: store, isActive: isActive, onActivity: onActivity)
            }
        )
    }

    /// 任务中心：`J/K` 选行，`Space` / `Enter` 打开选中行原会话；任务中心没有归档/已读语义，不挂 E/U。
    @MainActor
    func fachuanTaskCenterKeyboardTriage(
        entries: [TaskCenterEntry],
        selectedEntryID: Binding<String?>,
        onOpen: @escaping @MainActor (TaskCenterEntry) -> Void
    ) -> some View {
        fachuanKeyboardTriageWiring(
            context: {
                KeyboardTriageMonitor.Context(isPrivacyShielded: false, isConfirmPending: false)
            },
            onAction: { action in
                TaskCenterKeyboardWiring.handle(
                    action,
                    entries: entries,
                    selectedEntryID: selectedEntryID,
                    onOpen: onOpen
                )
            }
        )
    }
}

// MARK: - 菜单栏键盘流动作分派

@MainActor
enum MenuBarKeyboardWiring {
    static func handle(
        _ action: KeyboardTriageAction,
        store: MenuBarWorkbenchStore?,
        isActive: Bool,
        onActivity: @escaping @MainActor () -> Void
    ) {
        guard isActive, let store, !FachuanFilePreviewAccess.isPrivacyShielded() else { return }
        switch action {
        case .switchTab(let index):
            guard MenuBarTab.allCases.indices.contains(index) else { return }
            let tab = MenuBarTab.allCases[index]
            onActivity()
            Task { @MainActor in await store.selectTab(tab) }
        case .next, .previous:
            guard store.selectedTab == .inbox,
                  let targetId = neighborInboxMessageId(store: store, action: action) else { return }
            onActivity()
            Task { @MainActor in await store.selectInboxMessage(targetId) }
        case .quickLook:
            guard store.selectedTab == .inbox else { return }
            onActivity()
            previewSelectedInboxAttachment(store: store)
        case .archive:
            guard store.selectedTab == .inbox,
                  let row = selectedInboxRow(store: store),
                  InboxDisplay.canArchive(row) else { return }
            onActivity()
            Task { @MainActor in _ = await store.archiveInboxMessage(messageId: row.id) }
        case .toggleRead:
            guard store.selectedTab == .inbox, let row = selectedInboxRow(store: store) else { return }
            onActivity()
            let targetRead = !row.isRead
            Task { @MainActor in _ = await store.toggleInboxRead(messageId: row.id, read: targetRead) }
        case .confirm, .cancelConfirm:
            break
        }
    }

    private static func selectedInboxRow(store: MenuBarWorkbenchStore) -> InboxMessageRow? {
        guard let id = store.inboxSelectedMessageId else { return nil }
        return store.inboxMessages.first { $0.id == id }
    }

    private static func neighborInboxMessageId(
        store: MenuBarWorkbenchStore,
        action: KeyboardTriageAction
    ) -> Int? {
        let rows = store.inboxMessages
        guard !rows.isEmpty else { return nil }
        let currentIndex = rows.firstIndex { $0.id == store.inboxSelectedMessageId }
        let targetIndex: Int
        if let currentIndex {
            targetIndex = action == .next ? min(currentIndex + 1, rows.count - 1) : max(currentIndex - 1, 0)
        } else {
            targetIndex = 0
        }
        return rows[targetIndex].id
    }

    /// 空格速览：取选中消息首件附件（详情已载入用 `inboxDetail`，否则用列表行附件），
    /// 下载后交系统 QuickLook 面板（与 `MenuBarInboxPane` 现有空格速览同一出口，重复触发幂等）。
    private static func previewSelectedInboxAttachment(store: MenuBarWorkbenchStore) {
        guard let messageId = store.inboxSelectedMessageId,
              let row = store.inboxMessages.first(where: { $0.id == messageId }) else { return }
        let attachment: InboxAttachment?
        if let detail = store.inboxDetail, detail.id == messageId, let first = detail.attachments.first {
            attachment = first
        } else {
            attachment = row.attachments.first
        }
        guard let attachment else { return }
        let fallbackName = attachment.displayName
        Task { @MainActor in
            guard let file = await store.fetchInboxAttachment(
                messageId: messageId,
                partIndex: attachment.partIndex
            ) else { return }
            guard store.inboxSelectedMessageId == messageId,
                  !FachuanFilePreviewAccess.isPrivacyShielded() else { return }
            let trimmed = file.filename.trimmingCharacters(in: .whitespacesAndNewlines)
            _ = QuickLookLocalPreview.shared.present(
                data: file.data,
                filename: trimmed.isEmpty ? fallbackName : trimmed
            )
        }
    }
}

// MARK: - 任务中心键盘导航

@MainActor
enum TaskCenterKeyboardWiring {
    static func handle(
        _ action: KeyboardTriageAction,
        entries: [TaskCenterEntry],
        selectedEntryID: Binding<String?>,
        onOpen: @escaping @MainActor (TaskCenterEntry) -> Void
    ) {
        guard !FachuanFilePreviewAccess.isPrivacyShielded() else { return }
        switch action {
        case .next:
            moveSelection(1, entries: entries, selectedEntryID: selectedEntryID)
        case .previous:
            moveSelection(-1, entries: entries, selectedEntryID: selectedEntryID)
        case .quickLook, .confirm:
            guard let id = selectedEntryID.wrappedValue,
                  let entry = entries.first(where: { $0.id == id }) else { return }
            onOpen(entry)
        case .archive, .toggleRead, .switchTab(_), .cancelConfirm:
            break
        }
    }

    private static func moveSelection(
        _ delta: Int,
        entries: [TaskCenterEntry],
        selectedEntryID: Binding<String?>
    ) {
        guard !entries.isEmpty else {
            selectedEntryID.wrappedValue = nil
            return
        }
        let current = selectedEntryID.wrappedValue.flatMap { id in
            entries.firstIndex { $0.id == id }
        }
        let target: Int
        if let current {
            target = min(max(current + delta, 0), entries.count - 1)
        } else {
            target = delta >= 0 ? 0 : entries.count - 1
        }
        selectedEntryID.wrappedValue = entries[target].id
    }
}

import Foundation
import FachuanKit
import FachuanKitUI

@MainActor
protocol WebBridgeDispatching: AnyObject {
    var isWebMountedForBridge: Bool { get }
    var onNativeBridgeEvent: ((NativeBridgeMessage) -> Void)? { get set }
    @discardableResult
    func dispatchUiAction(callId: String, action: String, payload: [String: JSONValue]) -> Bool
    @discardableResult
    func requestUiSnapshot(requestId: String) -> Bool
    @discardableResult
    func notifyOnlyOfficeDirty(_ event: OnlyOfficeDirtyEvent) -> Bool
}

/// MAC-06：把 `WebViewCoordinator`（`FachuanBridge v2`）与 `CopilotStore.webBridgeRelay` 真正双向接通。
/// - Web → Native：`contextSync` 写入 `relay.activeContext`、`onlyOfficeDirty` 写入 `relay.dirtyOnlyOfficeKeys`、
///   `uiActionAck` / `uiSnapshotReply` 唤醒挂起的 async 续体；
/// - Native → Web：`CopilotStore` 收到 `ui_action` / `ui_snapshot_request` 时若 Web 已挂载，
///   走本适配器派发给前端并限时等待回执（超时 / 休眠自动降级，绝不卡死 SSE）。
@MainActor
final class WebBridgeHostAdapter {
    static let shared = WebBridgeHostAdapter()

    let relay = NativeWebBridgeRelay()

    private weak var activeCoordinator: (any WebBridgeDispatching)?
    private var pendingUiActions: [String: CheckedContinuation<WebUiActionBridgeResult?, Never>] = [:]
    private var pendingSnapshots: [String: CheckedContinuation<WebUiSnapshotBridgeResult?, Never>] = [:]

    private init() {
        relay.isWebMounted = { [weak self] in
            self?.activeCoordinator?.isWebMountedForBridge ?? false
        }
        relay.dispatchUiActionHandler = { [weak self] callId, action, payload in
            guard let self else { return nil }
            return await self.dispatchUiAction(callId: callId, action: action, payload: payload)
        }
        relay.requestUiSnapshotHandler = { [weak self] requestId, page in
            guard let self else { return nil }
            return await self.requestUiSnapshot(requestId: requestId, page: page)
        }
        relay.notifyOnlyOfficeDirtyHandler = { [weak self] ownerKind, ownerId, subpath, dirty in
            self?.notifyOnlyOfficeDirty(ownerKind: ownerKind, ownerId: ownerId, subpath: subpath, dirty: dirty) ?? false
        }
    }

    func attach(coordinator: any WebBridgeDispatching) {
        activeCoordinator = coordinator
        coordinator.onNativeBridgeEvent = { [weak self] message in
            self?.handleBridgeMessage(message)
        }
    }

    func detach(coordinator: any WebBridgeDispatching) {
        if activeCoordinator === coordinator {
            activeCoordinator = nil
            failAllPending()
        }
    }

    func resetOnLogout() {
        failAllPending()
        relay.clearAccountState()
    }

    @discardableResult
    func notifyOnlyOfficeDirty(ownerKind: String, ownerId: Int, subpath: String, dirty: Bool) -> Bool {
        guard let coordinator = activeCoordinator,
              let event = OnlyOfficeDirtyEvent(ownerKind: ownerKind, ownerId: ownerId, subpath: subpath, dirty: dirty) else {
            return false
        }
        return coordinator.notifyOnlyOfficeDirty(event)
    }

    private func handleBridgeMessage(_ message: NativeBridgeMessage) {
        switch message {
        case .contextSync(let ctx):
            relay.activeContext = WebActiveContextSnapshot(
                route: ctx.route,
                caseId: ctx.scopeKind == "case" ? ctx.refId : nil,
                contractId: ctx.scopeKind == "contract" ? ctx.refId : nil,
                subpath: ctx.subpath
            )
        case .onlyOfficeDirty(let event):
            relay.markOnlyOfficeDirty(
                ownerKind: event.ownerKind,
                ownerId: event.ownerId,
                subpath: event.subpath,
                dirty: event.dirty
            )
        case .uiActionAck(let ack):
            if let cont = pendingUiActions.removeValue(forKey: ack.callId) {
                let loc = ack.observedLocation?.isEmpty == false ? (ack.observedLocation ?? "web") : "web"
                cont.resume(returning: WebUiActionBridgeResult(
                    outcome: ack.outcome,
                    code: ack.normalizedCode,
                    detail: ack.detail,
                    observedLocation: loc
                ))
            }
        case .uiSnapshotReply(let reply):
            if let cont = pendingSnapshots.removeValue(forKey: reply.requestId) {
                let blockedNames = reply.blockedActions.map { entry in
                    entry.reason.isEmpty ? entry.name : "\(entry.name):\(entry.reason)"
                }
                cont.resume(returning: WebUiSnapshotBridgeResult(
                    state: reply.state,
                    route: reply.route,
                    note: reply.note,
                    availableActions: reply.availableActions,
                    blockedActions: blockedNames,
                    privateState: reply.privateState
                ))
            }
        case .unknown, .invalid:
            break
        }
    }

    private func dispatchUiAction(
        callId: String,
        action: String,
        payload: [String: JSONValue]
    ) async -> WebUiActionBridgeResult? {
        guard let coordinator = activeCoordinator, coordinator.isWebMountedForBridge else { return nil }
        return await withCheckedContinuation { continuation in
            pendingUiActions[callId] = continuation
            let sent = coordinator.dispatchUiAction(callId: callId, action: action, payload: payload)
            if !sent {
                if let cont = pendingUiActions.removeValue(forKey: callId) {
                    cont.resume(returning: nil)
                }
                return
            }
            Task { @MainActor [weak self] in
                try? await Task.sleep(for: .seconds(8))
                if let cont = self?.pendingUiActions.removeValue(forKey: callId) {
                    cont.resume(returning: nil)
                }
            }
        }
    }

    private func requestUiSnapshot(requestId: String, page: String?) async -> WebUiSnapshotBridgeResult? {
        guard let coordinator = activeCoordinator, coordinator.isWebMountedForBridge else { return nil }
        _ = page
        return await withCheckedContinuation { continuation in
            pendingSnapshots[requestId] = continuation
            let sent = coordinator.requestUiSnapshot(requestId: requestId)
            if !sent {
                if let cont = pendingSnapshots.removeValue(forKey: requestId) {
                    cont.resume(returning: nil)
                }
                return
            }
            Task { @MainActor [weak self] in
                try? await Task.sleep(for: .seconds(6))
                if let cont = self?.pendingSnapshots.removeValue(forKey: requestId) {
                    cont.resume(returning: nil)
                }
            }
        }
    }

    private func failAllPending() {
        let actions = pendingUiActions
        pendingUiActions.removeAll()
        for cont in actions.values { cont.resume(returning: nil) }
        let snaps = pendingSnapshots
        pendingSnapshots.removeAll()
        for cont in snaps.values { cont.resume(returning: nil) }
    }
}

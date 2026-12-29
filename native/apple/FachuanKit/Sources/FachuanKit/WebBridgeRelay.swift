import Foundation
import Observation

/// Native ↔ Web (`FachuanBridge v2`) 跨层纯值中继模型（位于 `FachuanKit`，不依赖 SwiftUI/WebKit）。
public struct WebActiveContextSnapshot: Equatable, Sendable {
    public let route: String
    public let caseId: Int?
    public let contractId: Int?
    public let subpath: String?

    public init(route: String, caseId: Int? = nil, contractId: Int? = nil, subpath: String? = nil) {
        self.route = route
        self.caseId = caseId
        self.contractId = contractId
        self.subpath = subpath
    }
}

public struct WebUiActionBridgeResult: Equatable, Sendable {
    public let outcome: String
    public let code: String
    public let detail: String
    public let observedLocation: String

    public init(outcome: String, code: String = "", detail: String = "", observedLocation: String = "web") {
        self.outcome = outcome
        self.code = code
        self.detail = detail
        self.observedLocation = observedLocation
    }
}

public struct WebUiSnapshotBridgeResult: Equatable, Sendable {
    public let state: [String: JSONValue]
    public let route: String
    public let note: String?
    public let availableActions: [String]
    public let blockedActions: [String]
    public let privateState: [String: JSONValue]

    public init(
        state: [String: JSONValue],
        route: String,
        note: String? = nil,
        availableActions: [String] = [],
        blockedActions: [String] = [],
        privateState: [String: JSONValue] = [:]
    ) {
        self.state = state
        self.route = route
        self.note = note
        self.availableActions = availableActions
        self.blockedActions = blockedActions
        self.privateState = privateState
    }
}

/// `CopilotStore` 与已挂载 `WKWebView` 之间的双向命令中继（壳层 `WebBridgeHostAdapter` 注入实现）。
@MainActor
@Observable
public final class NativeWebBridgeRelay {
    public var activeContext: WebActiveContextSnapshot?
    public var dirtyOnlyOfficeKeys: Set<String> = []

    @ObservationIgnored public var isWebMounted: @MainActor () -> Bool = { false }
    @ObservationIgnored public var dispatchUiActionHandler: (@MainActor (String, String, [String: JSONValue]) async -> WebUiActionBridgeResult?)?
    @ObservationIgnored public var requestUiSnapshotHandler: (@MainActor (String, String?) async -> WebUiSnapshotBridgeResult?)?
    @ObservationIgnored public var notifyOnlyOfficeDirtyHandler: (@MainActor (String, Int, String, Bool) -> Bool)?

    public init() {}

    public func dispatchUiAction(
        callId: String,
        action: String,
        payload: [String: JSONValue]
    ) async -> WebUiActionBridgeResult? {
        guard isWebMounted(), let handler = dispatchUiActionHandler else { return nil }
        return await handler(callId, action, payload)
    }

    public func requestUiSnapshot(requestId: String, page: String?) async -> WebUiSnapshotBridgeResult? {
        guard isWebMounted(), let handler = requestUiSnapshotHandler else { return nil }
        return await handler(requestId, page)
    }

    @discardableResult
    public func notifyOnlyOfficeDirty(ownerKind: String, ownerId: Int, subpath: String, dirty: Bool) -> Bool {
        guard isWebMounted(), let handler = notifyOnlyOfficeDirtyHandler else { return false }
        return handler(ownerKind, ownerId, subpath, dirty)
    }

    public func markOnlyOfficeDirty(ownerKind: String, ownerId: Int, subpath: String, dirty: Bool) {
        let key = "\(ownerKind):\(ownerId):\(subpath)"
        if dirty {
            dirtyOnlyOfficeKeys.insert(key)
        } else {
            dirtyOnlyOfficeKeys.remove(key)
        }
    }

    public func isOnlyOfficeDirty(ownerKind: String, ownerId: Int, subpath: String) -> Bool {
        dirtyOnlyOfficeKeys.contains("\(ownerKind):\(ownerId):\(subpath)")
    }

    public func clearAccountState() {
        activeContext = nil
        dirtyOnlyOfficeKeys.removeAll()
    }
}

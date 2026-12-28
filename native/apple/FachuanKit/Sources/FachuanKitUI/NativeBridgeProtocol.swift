import Foundation
import FachuanKit

/// MAC-06：WebBridge v2 双向业务语义桥的纯值协议模型。
/// 信封统一为 `{ v: 2, type, payload }`；`v != 2` / 缺 `v` 返回 nil，旧 `nativeAuth`
/// 的 `tokenUpdate` / `logout` / `refresh` 继续走 `WebViewCoordinator+Delegates`，互不干扰。
public enum NativeBridgeProtocol {
    public static let version = 2
    /// 与 `WebBridgeScripts.swift` 的 `WebBridge.messageHandlerName` 同名（`nativeAuth`）。
    public static let handlerName = "nativeAuth"
    public static let splitLayoutFlag = "__FACHUAN_NATIVE_SPLIT__"

    public enum MessageType {
        public static let contextSync = "contextSync"
        public static let onlyOfficeDirty = "onlyOfficeDirty"
        public static let dispatchUiAction = "dispatchUiAction"
        public static let requestUiSnapshot = "requestUiSnapshot"
        public static let uiActionAck = "uiActionAck"
        public static let uiSnapshotReply = "uiSnapshotReply"
    }
}
// MARK: - Web → Native：contextSync
/// Web 当前正在查看的业务上下文（案件 / 项目 / 页面）。
public struct WebBridgeActiveContext: Codable, Equatable, Sendable {
    public let route: String
    public let scopeKind: String
    public let refId: Int?
    public let title: String
    public let subpath: String?
    public let selectionQuote: String?
    public static let allowedScopeKinds: Set<String> = ["case", "contract", "global"]

    public init?(route: String, scopeKind: String, refId: Int? = nil, title: String = "", subpath: String? = nil, selectionQuote: String? = nil) {
        guard let safeRoute = Self.sanitizeRoute(route) else { return nil }
        let kind = scopeKind.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard Self.allowedScopeKinds.contains(kind) else { return nil }
        if kind == "global" {
            guard refId == nil else { return nil }
        } else {
            guard let refId, refId > 0 else { return nil }
        }
        let trimmedSubpath = subpath?.trimmingCharacters(in: .whitespacesAndNewlines)
        if let trimmedSubpath, !trimmedSubpath.isEmpty {
            guard let safeSubpath = Self.sanitizeRelativePath(trimmedSubpath) else { return nil }
            self.subpath = safeSubpath
        } else {
            self.subpath = nil
        }
        self.route = safeRoute
        self.scopeKind = kind
        self.refId = refId
        self.title = Self.clipped(title.trimmingCharacters(in: .whitespacesAndNewlines), to: 120)
        self.selectionQuote = Self.sanitizeQuote(selectionQuote)
    }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        guard let value = WebBridgeActiveContext(
            route: try c.decode(String.self, forKey: .route),
            scopeKind: try c.decode(String.self, forKey: .scopeKind),
            refId: try c.decodeIfPresent(Int.self, forKey: .refId),
            title: try c.decodeIfPresent(String.self, forKey: .title) ?? "",
            subpath: try c.decodeIfPresent(String.self, forKey: .subpath),
            selectionQuote: try c.decodeIfPresent(String.self, forKey: .selectionQuote)
        ) else {
            throw DecodingError.dataCorrupted(.init(codingPath: decoder.codingPath, debugDescription: "invalid contextSync"))
        }
        self = value
    }

    private enum CodingKeys: String, CodingKey {
        case route, scopeKind, refId, title, subpath, selectionQuote
    }

    /// 单斜杠开头的站内相对路径（拒绝协议相对 URL、反斜杠、控制字符）。
    public static func sanitizeRoute(_ raw: String) -> String? {
        // 先对原始输入拒绝控制字符（含换行/制表符），再做首尾空格裁剪，避免 "\n" 被裁掉后蒙混过关。
        guard !raw.unicodeScalars.contains(where: { $0.value < 0x20 || $0.value == 0x7F }) else { return nil }
        let trimmed = raw.trimmingCharacters(in: .whitespaces)
        guard !trimmed.isEmpty, trimmed.count <= 512,
              trimmed.hasPrefix("/"), !trimmed.hasPrefix("//"), !trimmed.contains("\\") else { return nil }
        return trimmed
    }

    /// 业务文件夹子路径：必须是相对路径，逐段拒绝 `.` / `..` / 空段 / 反斜杠 / 控制字符。
    public static func sanitizeRelativePath(_ raw: String?) -> String? {
        guard let raw else { return nil }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed.count <= 512,
              !trimmed.hasPrefix("/"), !trimmed.contains("\\"),
              !trimmed.unicodeScalars.contains(where: { $0.value < 0x20 || $0.value == 0x7F }) else { return nil }
        let segments = trimmed.split(separator: "/", omittingEmptySubsequences: false)
        guard !segments.contains(where: { $0.isEmpty || $0 == "." || $0 == ".." }) else { return nil }
        return trimmed
    }

    public static func sanitizeQuote(_ raw: String?) -> String? {
        guard let raw else { return nil }
        let normalized = raw
            .replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\r", with: "\n")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !normalized.isEmpty else { return nil }
        return clipped(normalized, to: 500)
    }

    public static func clipped(_ value: String, to limit: Int) -> String {
        value.count > limit ? String(value.prefix(limit)) : value
    }
}
// MARK: - Web ↔ Native：onlyOfficeDirty
/// 并排态下 OnlyOffice 画布与磁盘的脏/新关系：`dirty == true` 表示磁盘已领先画布
/// （Bot 写回成功），画布应刷新或提示合并，避免旧缓存覆盖新稿。
public struct OnlyOfficeDirtyEvent: Codable, Equatable, Sendable {
    public let ownerKind: String
    public let ownerId: Int
    public let subpath: String
    public let dirty: Bool
    public static let allowedOwnerKinds: Set<String> = ["case", "contract"]

    public init?(ownerKind: String, ownerId: Int, subpath: String, dirty: Bool) {
        let kind = ownerKind.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard Self.allowedOwnerKinds.contains(kind), ownerId > 0,
              let safeSubpath = WebBridgeActiveContext.sanitizeRelativePath(subpath) else { return nil }
        self.ownerKind = kind
        self.ownerId = ownerId
        self.subpath = safeSubpath
        self.dirty = dirty
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        guard let value = OnlyOfficeDirtyEvent(
            ownerKind: try c.decode(String.self, forKey: .ownerKind),
            ownerId: try c.decode(Int.self, forKey: .ownerId),
            subpath: try c.decode(String.self, forKey: .subpath),
            dirty: try c.decode(Bool.self, forKey: .dirty)
        ) else {
            throw DecodingError.dataCorrupted(.init(codingPath: decoder.codingPath, debugDescription: "invalid onlyOfficeDirty"))
        }
        self = value
    }

    private enum CodingKeys: String, CodingKey {
        case ownerKind, ownerId, subpath, dirty
    }

    public var dedupeKey: String { "\(ownerKind):\(ownerId):\(subpath)" }

    public var payloadValue: JSONValue {
        .object([
            "ownerKind": .string(ownerKind),
            "ownerId": .int(ownerId),
            "subpath": .string(subpath),
            "dirty": .bool(dirty),
        ])
    }
}
// MARK: - Web → Native：uiActionAck
/// Web 对 `dispatchUiAction` 的回执；`status` 取值对齐 `UiActionOutcome`。
public struct NativeUiActionAck: Codable, Equatable, Sendable {
    public let callId: String
    public let status: String
    public let detail: String
    public let code: String?
    public let observedLocation: String?

    public static let allowedStatuses: Set<String> = ["ok", "error", "aborted"]

    public init?(
        callId: String, status: String, detail: String = "", code: String? = nil, observedLocation: String? = nil
    ) {
        let id = callId.trimmingCharacters(in: .whitespacesAndNewlines)
        let normalizedStatus = status.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !id.isEmpty, id.count <= 128, Self.allowedStatuses.contains(normalizedStatus) else { return nil }
        self.callId = id
        self.status = normalizedStatus
        self.detail = WebBridgeActiveContext.clipped(detail.trimmingCharacters(in: .whitespacesAndNewlines), to: 200)
        let trimmedCode = (code ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        self.code = trimmedCode.isEmpty ? nil : WebBridgeActiveContext.clipped(trimmedCode, to: 64)
        self.observedLocation = observedLocation.flatMap { WebBridgeActiveContext.sanitizeRoute($0) }
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        guard let value = NativeUiActionAck(
            callId: try c.decode(String.self, forKey: .callId),
            status: try c.decode(String.self, forKey: .status),
            detail: try c.decodeIfPresent(String.self, forKey: .detail) ?? "",
            code: try c.decodeIfPresent(String.self, forKey: .code),
            observedLocation: try c.decodeIfPresent(String.self, forKey: .observedLocation)
        ) else {
            throw DecodingError.dataCorrupted(.init(codingPath: decoder.codingPath, debugDescription: "invalid uiActionAck"))
        }
        self = value
    }

    private enum CodingKeys: String, CodingKey {
        case callId, status, detail, code, observedLocation
    }

    public var outcome: String { status }

    /// 只有 `error` 才带 code，其余状态一律清空（与后端 `UiActionResultIn` 同口径）。
    public var normalizedCode: String {
        status == "error" ? (code ?? "") : ""
    }
}
// MARK: - Web → Native：uiSnapshotReply
public struct NativeBlockedAction: Codable, Equatable, Sendable {
    public let name: String
    public let reason: String

    public init?(name: String, reason: String) {
        let trimmedName = name.trimmingCharacters(in: .whitespacesAndNewlines)
        let trimmedReason = reason.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedName.isEmpty, !trimmedReason.isEmpty else { return nil }
        self.name = WebBridgeActiveContext.clipped(trimmedName, to: 64)
        self.reason = WebBridgeActiveContext.clipped(trimmedReason, to: 200)
    }
}

/// Web 页面状态快照回执（脱敏摘要；字段与前端 `UiPageSnapshotReply` 对齐）。
public struct NativeUiSnapshotReply: Codable, Equatable, Sendable {
    public let requestId: String
    public let state: [String: JSONValue]
    public let route: String
    public let note: String?
    public let availableActions: [String]
    public let blockedActions: [NativeBlockedAction]
    public let privateState: [String: JSONValue]

    public static let maxActions = 10

    public init?(
        requestId: String, state: [String: JSONValue] = [:], route: String = "", note: String? = nil, availableActions: [String] = [], blockedActions: [NativeBlockedAction] = [], privateState: [String: JSONValue] = [:]
    ) {
        let id = requestId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !id.isEmpty, id.count <= 128 else { return nil }
        let safeRoute: String
        if route.isEmpty {
            safeRoute = ""
        } else if let sanitized = WebBridgeActiveContext.sanitizeRoute(route) {
            safeRoute = sanitized
        } else {
            return nil
        }
        let trimmedNote = (note ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        self.requestId = id
        self.state = state
        self.route = safeRoute
        self.note = trimmedNote.isEmpty ? nil : WebBridgeActiveContext.clipped(trimmedNote, to: 200)
        self.availableActions = Self.normalizeActions(availableActions)
        self.blockedActions = Array(blockedActions.prefix(Self.maxActions))
        self.privateState = privateState
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        guard let value = NativeUiSnapshotReply(
            requestId: try c.decode(String.self, forKey: .requestId),
            state: try c.decodeIfPresent([String: JSONValue].self, forKey: .state) ?? [:],
            route: try c.decodeIfPresent(String.self, forKey: .route) ?? "",
            note: try c.decodeIfPresent(String.self, forKey: .note),
            availableActions: try c.decodeIfPresent([String].self, forKey: .availableActions) ?? [],
            blockedActions: try c.decodeIfPresent([NativeBlockedAction].self, forKey: .blockedActions) ?? [],
            privateState: try c.decodeIfPresent([String: JSONValue].self, forKey: .privateState) ?? [:]
        ) else {
            throw DecodingError.dataCorrupted(.init(codingPath: decoder.codingPath, debugDescription: "invalid uiSnapshotReply"))
        }
        self = value
    }

    private enum CodingKeys: String, CodingKey {
        case requestId, state, route, note, availableActions, blockedActions, privateState
    }

    private static func normalizeActions(_ raw: [String]) -> [String] {
        var seen = Set<String>()
        var out: [String] = []
        for item in raw {
            let trimmed = item.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty, !seen.contains(trimmed) else { continue }
            seen.insert(trimmed)
            out.append(WebBridgeActiveContext.clipped(trimmed, to: 64))
            if out.count == maxActions { break }
        }
        return out
    }

    /// 现有 `CopilotAPI.submitUiSnapshot` 只接受动作名数组，这里给接线方一个无信息损失的投影。
    public var blockedActionNames: [String] { blockedActions.map(\.name) }
}
// MARK: - 信封与消息
/// v2 协议信封；解码兼容 `{ v, type, payload: {...} }` 与平铺 `{ v, type, 字段… }`。
public struct NativeBridgeEnvelope: Codable, Equatable, Sendable {
    public let v: Int
    public let type: String
    public let payload: JSONValue

    public init(v: Int = NativeBridgeProtocol.version, type: String, payload: JSONValue = .object([:])) {
        self.v = v
        self.type = type
        self.payload = payload
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        let raw = try container.decode([String: JSONValue].self)
        guard let version = raw["v"]?.intValue else {
            throw DecodingError.dataCorrupted(.init(codingPath: decoder.codingPath, debugDescription: "missing v"))
        }
        self.v = version
        self.type = raw["type"]?.stringValue ?? ""
        if let payload = raw["payload"] {
            self.payload = payload
        } else {
            var rest = raw
            rest.removeValue(forKey: "v")
            rest.removeValue(forKey: "type")
            self.payload = .object(rest)
        }
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        try container.encode([
            "v": JSONValue.int(v), "type": JSONValue.string(type), "payload": payload,
        ])
    }

    /// 非 v2（缺 `v` / `v != 2` / 非对象）返回 `nil`，调用方按旧 `nativeAuth` 消息处理。
    public static func decode(data: Data) -> NativeBridgeEnvelope? {
        guard let envelope = try? JSONDecoder().decode(NativeBridgeEnvelope.self, from: data),
              envelope.v == NativeBridgeProtocol.version else { return nil }
        return envelope
    }

    public static func decode(json: String) -> NativeBridgeEnvelope? {
        json.data(using: .utf8).flatMap { decode(data: $0) }
    }

    public static func decode(messageBody: Any) -> NativeBridgeEnvelope? {
        guard JSONSerialization.isValidJSONObject(messageBody),
              let data = try? JSONSerialization.data(withJSONObject: messageBody) else { return nil }
        return decode(data: data)
    }
}

/// 上行（Web → Native）v2 消息。
public enum NativeBridgeMessage: Equatable, Sendable {
    case contextSync(WebBridgeActiveContext)
    case onlyOfficeDirty(OnlyOfficeDirtyEvent)
    case uiActionAck(NativeUiActionAck)
    case uiSnapshotReply(NativeUiSnapshotReply)
    /// 合法 v2 信封但不认识的 type：忽略并记录，不崩溃（兼容前端先发版）。
    case unknown(type: String)
    /// 已知 type 但 payload 不合法（缺字段 / 路径穿越等）：整条丢弃。
    case invalid(type: String)

    public static func parse(envelope: NativeBridgeEnvelope) -> NativeBridgeMessage {
        let type = envelope.type
        guard !type.isEmpty else { return .invalid(type: type) }
        switch type {
        case NativeBridgeProtocol.MessageType.contextSync:
            guard let value = decodePayload(WebBridgeActiveContext.self, from: envelope.payload) else {
                return .invalid(type: type)
            }
            return .contextSync(value)
        case NativeBridgeProtocol.MessageType.onlyOfficeDirty:
            guard let value = decodePayload(OnlyOfficeDirtyEvent.self, from: envelope.payload) else {
                return .invalid(type: type)
            }
            return .onlyOfficeDirty(value)
        case NativeBridgeProtocol.MessageType.uiActionAck:
            guard let value = decodePayload(NativeUiActionAck.self, from: envelope.payload) else {
                return .invalid(type: type)
            }
            return .uiActionAck(value)
        case NativeBridgeProtocol.MessageType.uiSnapshotReply:
            guard let value = decodePayload(NativeUiSnapshotReply.self, from: envelope.payload) else {
                return .invalid(type: type)
            }
            return .uiSnapshotReply(value)
        default:
            return .unknown(type: type)
        }
    }

    public static func parse(data: Data) -> NativeBridgeMessage? {
        NativeBridgeEnvelope.decode(data: data).map { parse(envelope: $0) }
    }

    public static func parse(json: String) -> NativeBridgeMessage? {
        NativeBridgeEnvelope.decode(json: json).map { parse(envelope: $0) }
    }

    public static func parse(messageBody: Any) -> NativeBridgeMessage? {
        NativeBridgeEnvelope.decode(messageBody: messageBody).map { parse(envelope: $0) }
    }
}
// MARK: - Native → Web 下行命令
/// 下行（Native → Web）v2 命令；统一编码成 `{ v: 2, type, payload }` 信封。
public enum NativeBridgeCommand: Equatable, Sendable {
    case dispatchUiAction(callId: String, action: String, payload: [String: JSONValue])
    case requestUiSnapshot(requestId: String)
    case onlyOfficeDirty(OnlyOfficeDirtyEvent)

    public static func makeDispatchUiAction(
        callId: String, action: String, payload: [String: JSONValue] = [:]
    ) -> NativeBridgeCommand? {
        let id = callId.trimmingCharacters(in: .whitespacesAndNewlines)
        let name = action.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !id.isEmpty, id.count <= 128, !name.isEmpty, name.count <= 64 else { return nil }
        return .dispatchUiAction(callId: id, action: name, payload: payload)
    }

    public static func makeRequestUiSnapshot(requestId: String) -> NativeBridgeCommand? {
        let id = requestId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !id.isEmpty, id.count <= 128 else { return nil }
        return .requestUiSnapshot(requestId: id)
    }

    public var envelope: NativeBridgeEnvelope {
        switch self {
        case .dispatchUiAction(let callId, let action, let payload):
            return NativeBridgeEnvelope(
                type: NativeBridgeProtocol.MessageType.dispatchUiAction,
                payload: .object([
                    "callId": .string(callId),
                    "action": .string(action),
                    "payload": .object(payload),
                ])
            )
        case .requestUiSnapshot(let requestId):
            return NativeBridgeEnvelope(
                type: NativeBridgeProtocol.MessageType.requestUiSnapshot,
                payload: .object(["requestId": .string(requestId)])
            )
        case .onlyOfficeDirty(let event):
            return NativeBridgeEnvelope(
                type: NativeBridgeProtocol.MessageType.onlyOfficeDirty,
                payload: event.payloadValue
            )
        }
    }

    public func encodedJSONString() -> String? {
        guard let data = try? JSONEncoder().encode(envelope) else { return nil }
        return String(data: data, encoding: .utf8)
    }
}
// MARK: - 内存上下文与回调容器
/// 主控/壳层共享的 WebBridge v2 状态容器：v2 消息进入后在这里更新内存上下文并广播回调。
/// 不依赖冻结的 App 层模型，主控可直接读取 `activeContext` 驱动「吸附当前网页案件」芯片。
@MainActor
public final class WebBridgeState {
    public private(set) var activeContext: WebBridgeActiveContext?
    public private(set) var onlyOfficeDirtyEvents: [String: OnlyOfficeDirtyEvent] = [:]
    public private(set) var latestUiActionAck: NativeUiActionAck?
    public private(set) var latestSnapshotReply: NativeUiSnapshotReply?

    public var onContextSync: ((WebBridgeActiveContext) -> Void)?
    public var onOnlyOfficeDirty: ((OnlyOfficeDirtyEvent) -> Void)?
    public var onUiActionAck: ((NativeUiActionAck) -> Void)?
    public var onUiSnapshotReply: ((NativeUiSnapshotReply) -> Void)?
    public init() {}

    /// 应用一条上行消息；`unknown` / `invalid` 返回 `false` 且不触发回调。
    @discardableResult
    public func apply(_ message: NativeBridgeMessage) -> Bool {
        switch message {
        case .contextSync(let context):
            activeContext = context
            onContextSync?(context)
            return true
        case .onlyOfficeDirty(let event):
            onlyOfficeDirtyEvents[event.dedupeKey] = event
            onOnlyOfficeDirty?(event)
            return true
        case .uiActionAck(let ack):
            latestUiActionAck = ack
            onUiActionAck?(ack)
            return true
        case .uiSnapshotReply(let reply):
            latestSnapshotReply = reply
            onUiSnapshotReply?(reply)
            return true
        case .unknown, .invalid:
            return false
        }
    }
    public func isOnlyOfficeDirty(ownerKind: String, ownerId: Int, subpath: String) -> Bool {
        onlyOfficeDirtyEvents["\(ownerKind):\(ownerId):\(subpath)"]?.dirty ?? false
    }
}
// MARK: - payload 解码辅助
private func decodePayload<T: Decodable>(_ type: T.Type, from payload: JSONValue) -> T? {
    guard case .object = payload, let data = try? JSONEncoder().encode(payload) else { return nil }
    return try? JSONDecoder().decode(type, from: data)
}

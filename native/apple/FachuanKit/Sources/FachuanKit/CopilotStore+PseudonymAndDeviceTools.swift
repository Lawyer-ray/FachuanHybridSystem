// W3-D / MAC-31 端侧假名化流式开关 + MAC-15 端侧 Local MCP 闭环。
//
// 两块能力共用一份轻量接线层（不向 `CopilotStore` 主文件加存储属性）：
// 1. 假名化：`PseudonymSessionCoordinator` 维护「账号 × 会话」映射表，出站 `LocalPseudonymizer`
//    替换敏感实体为占位符，入站 `StreamingDePseudonymizer` 按 delta/thinking 分通道滑动窗口还原；
//    开关默认关闭（`PseudonymFeatureFlag` UserDefaults），只有用户显式开启才替换。
// 2. Local MCP：`device_tool_call` 帧 → `LocalDeviceToolRequest` 白名单解析（未知工具 fail-closed 丢弃）
//    → `DeviceToolApprovalCenter` 待确认队列 → 律师确认后 `LocalDeviceToolExecutor` 在本机授权目录内执行
//    → `POST /api/v1/agent/device-tool-results/{call_id}` 回执。隐私锁 / 未授权目录一律拒绝并回执 `denied`。
import Foundation
import Observation

// MARK: - MAC-31 端侧假名化开关（默认关闭）

/// 端侧假名化总开关与自定义敏感词表（本机 UserDefaults，默认 `false`：只有用户显式开启才出站替换）。
public enum PseudonymFeatureFlag {
    public static let userDefaultsKey = "fachuan.pseudonymizationEnabled"
    public static let manualTermsKey = "fachuan.pseudonymManualTerms"

    public static func isEnabled(in defaults: UserDefaults = .standard) -> Bool {
        defaults.bool(forKey: userDefaultsKey)
    }

    public static func setEnabled(_ enabled: Bool, in defaults: UserDefaults = .standard) {
        defaults.set(enabled, forKey: userDefaultsKey)
    }

    public static func manualTerms(in defaults: UserDefaults = .standard) -> [String] {
        (defaults.stringArray(forKey: manualTermsKey) ?? [])
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
    }

    public static func setManualTerms(_ terms: [String], in defaults: UserDefaults = .standard) {
        let cleaned = Array(Set(terms.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty })).sorted()
        defaults.set(cleaned, forKey: manualTermsKey)
    }
}

/// 入站流式还原通道：`delta` 与 `thinking` 各自一条滑动窗口，避免两类文本交错污染驻留探针。
public enum PseudonymInboundChannel: String, Sendable {
    case delta
    case thinking
}

/// 单会话假名化状态机（`@MainActor`，由 `CopilotStore` 扩展在发送/收帧路径调用）。
@MainActor
public final class PseudonymSessionCoordinator {
    public struct SessionState: Sendable {
        public var map: PseudonymSessionMap
        public var streams: [String: StreamingDePseudonymizer]
    }

    public static let shared = PseudonymSessionCoordinator()

    private let pseudonymizer = LocalPseudonymizer()
    private let isEnabled: @MainActor () -> Bool
    private var states: [String: SessionState] = [:]

    public init(isEnabled: @escaping @MainActor () -> Bool = { PseudonymFeatureFlag.isEnabled() }) {
        self.isEnabled = isEnabled
    }

    /// 出站替换：开启时登记映射表并重置本轮入站还原器；关闭时原样返回且不落任何映射。
    public func pseudonymize(
        _ text: String,
        sessionKey: String,
        manualTerms: [String] = [],
        entities: [PseudonymEntity] = []
    ) -> String {
        guard isEnabled(), !text.isEmpty else { return text }
        let combinedTerms = Array(Set(manualTerms + PseudonymFeatureFlag.manualTerms()))
        var state = states[sessionKey] ?? SessionState(map: PseudonymSessionMap(), streams: [:])
        let result = pseudonymizer.pseudonymize(
            text: text,
            manualTerms: combinedTerms,
            map: state.map,
            entities: entities
        )
        state.map = result.updatedMap
        state.streams = [:]
        states[sessionKey] = state
        return result.outgoingText
    }

    /// 入站 SSE 分片还原：按 `(lane, channel)` 独立滑动窗口（多栏并行互不串字），占位符被劈开时尾部驻留直到闭合或 `finishInbound`。
    public func consumeInbound(
        _ chunk: String,
        sessionKey: String,
        channel: PseudonymInboundChannel,
        lane: String = ""
    ) -> String {
        guard !chunk.isEmpty, var state = states[sessionKey] else { return chunk }
        let streamKey = Self.streamKey(lane: lane, channel: channel)
        var stream = state.streams[streamKey] ?? StreamingDePseudonymizer(map: state.map)
        let restored = stream.consume(chunk)
        state.streams[streamKey] = stream
        states[sessionKey] = state
        return restored
    }

    /// 本轮单栏结束（done / error / 断流）：仅冲刷并摘掉该 `(lane, channel)` 窗口，不影响同轮其它并答栏。
    public func finishInbound(
        sessionKey: String,
        channel: PseudonymInboundChannel,
        lane: String = ""
    ) -> String {
        guard var state = states[sessionKey] else { return "" }
        let streamKey = Self.streamKey(lane: lane, channel: channel)
        guard var stream = state.streams.removeValue(forKey: streamKey) else { return "" }
        let tail = stream.finish()
        states[sessionKey] = state
        return tail
    }

    private static func streamKey(lane: String, channel: PseudonymInboundChannel) -> String {
        lane.isEmpty ? channel.rawValue : "\(lane):\(channel.rawValue)"
    }

    /// 当前所有活动会话已登记的替换词条总数（供徽标与弹层展示，不暴露原文以外信息）。
    public var activeTotalMappingCount: Int {
        states.values.reduce(0) { $0 + $1.map.reverse.count }
    }

    /// 供用户在本机弹窗审阅当前已替换占位符清单（占位符 → 替换次数/脱敏预览）。
    public var activePlaceholderSummaries: [(placeholder: String, maskedOriginal: String)] {
        var seen = Set<String>()
        var result: [(String, String)] = []
        for state in states.values {
            for (placeholder, original) in state.map.reverse.sorted(by: { $0.key < $1.key }) {
                guard seen.insert(placeholder).inserted else { continue }
                let chars = Array(original)
                let masked: String = chars.count <= 2
                    ? String(repeating: "*", count: max(1, chars.count))
                    : "\(chars.first!)***\(chars.last!)"
                result.append((placeholder, masked))
            }
        }
        return result
    }

    /// 当前会话是否真的发生过替换（徽标 / 诊断用；仅开关打开不算保护中）。
    public func isProtecting(sessionKey: String) -> Bool {
        guard isEnabled(), let state = states[sessionKey] else { return false }
        return !state.map.reverse.isEmpty
    }

    /// 屏锁 / 切会话：丢弃该会话映射表与驻留半截占位符。
    public func clearSensitiveState(sessionKey: String) {
        states.removeValue(forKey: sessionKey)
    }

    /// 退登 / 换号：清空全部会话的映射表与驻留状态。
    public func clearAllSensitiveState() {
        states.removeAll()
    }
}

extension CopilotStore {
    /// 假名化状态键：账号 × 会话，避免跨账号 / 跨会话复用同一映射表。
    func pseudonymSessionKey(_ sessionID: String?) -> String {
        let accountID = draft.key.account.identifier
        let session = (sessionID ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return "\(accountID):\(session.isEmpty ? "local" : session)"
    }

    /// 出站替换入口：主控应在 `openStream` 调 `api.sendMessage` 前对 `wire` 调用本方法；
    /// 仅替换上行报文，`run.wire` 仍保留原文供本机用户气泡展示。
    public func pseudonymizedOutgoing(
        _ text: String,
        sessionID: String,
        manualTerms: [String] = [],
        entities: [PseudonymEntity] = []
    ) -> String {
        let session = sessionID.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !session.isEmpty else { return text }
        return PseudonymSessionCoordinator.shared.pseudonymize(
            text,
            sessionKey: pseudonymSessionKey(session),
            manualTerms: manualTerms,
            entities: entities
        )
    }

    /// 入站 SSE 分片还原入口：按 `(sessionID, lane, channel)` 分流，支持多栏并行与断线回放。
    public func dePseudonymizedInbound(_ chunk: String, sessionID: String, type: String, lane: String = "") -> String {
        guard let channel = PseudonymInboundChannel(rawValue: type), !sessionID.isEmpty else { return chunk }
        return PseudonymSessionCoordinator.shared.consumeInbound(
            chunk,
            sessionKey: pseudonymSessionKey(sessionID),
            channel: channel,
            lane: lane
        )
    }

    /// `done` / `error` 收口前冲刷本栏驻留尾部：直接并入本帧待刷增量并立即落地，不干扰其它并行栏。
    func flushDePseudonymTail(
        sessionID: String,
        lane: String = "",
        bubbleID: String?,
        in session: SessionRuntime,
        run: SessionRun
    ) {
        let key = pseudonymSessionKey(sessionID)
        let deltaTail = PseudonymSessionCoordinator.shared.finishInbound(sessionKey: key, channel: .delta, lane: lane)
        let thinkingTail = PseudonymSessionCoordinator.shared.finishInbound(sessionKey: key, channel: .thinking, lane: lane)
        guard let bubbleID else { return }
        if !deltaTail.isEmpty { run.pendingDeltas[bubbleID, default: ""] += deltaTail }
        if !thinkingTail.isEmpty { run.pendingThinking[bubbleID, default: ""] += thinkingTail }
        if !deltaTail.isEmpty || !thinkingTail.isEmpty {
            flushPendingStreamText(in: session, run: run)
        }
    }

    /// 退登 / 换号 / 屏锁：清掉全部驻留占位符与还原映射表。
    public func clearPseudonymSensitiveState() {
        PseudonymSessionCoordinator.shared.clearAllSensitiveState()
    }

    /// MAC-03：同窗双会话分屏对照专用只读历史拉取（不修改当前会话 runtime 或草稿状态）。
    public func fetchReadOnlyHistory(sessionId: String, limit: Int = 80) async throws -> [AgentHistoryMessage] {
        try await api.fetchHistory(sessionId: sessionId, limit: limit, beforeId: nil)
    }
}

// MARK: - MAC-15 回执通道与授权目录

/// 后端 `POST /api/v1/agent/device-tool-results/{call_id}` 的回执。
public struct DeviceToolResultReceipt: Decodable, Equatable, Sendable {
    public let accepted: Bool
    public let success: Bool
    public let error: String?
    public let note: String?

    public init(accepted: Bool, success: Bool, error: String? = nil, note: String? = nil) {
        self.accepted = accepted
        self.success = success
        self.error = error
        self.note = note
    }
}

/// 可选能力：把本地工具结果回传后端（测试替身或 `DeviceToolResultClient` 实现）。
public protocol DeviceToolResultSubmitting: Sendable {
    func submitDeviceToolResult(_ result: LocalDeviceToolResult) async throws -> DeviceToolResultReceipt
}

/// 通用回执客户端：与 `LiveCopilotAPI` 共用 `APIClient`（401 单飞刷新 / 网络监视一致）。
public struct DeviceToolResultClient: DeviceToolResultSubmitting {
    private let client: APIClient

    public init(
        baseURL: URL,
        tokenStore: any RequestCredentials,
        session: URLSession = .shared,
        monitor: NetworkMonitor? = nil
    ) {
        self.client = APIClient(baseURL: baseURL, tokenStore: tokenStore, session: session, monitor: monitor)
    }

    public func submitDeviceToolResult(_ result: LocalDeviceToolResult) async throws -> DeviceToolResultReceipt {
        guard DeviceToolCallID.isValid(result.callId) else {
            throw FachuanAPIError.network("本地工具 call_id 不合法")
        }
        return try await client.post("agent/device-tool-results/\(result.callId)", body: result)
    }
}

/// `call_id` 合法性（与后端 `device_tool_api._CALL_ID_RE` 同口径，防路径注入）。
public enum DeviceToolCallID {
    public static func isValid(_ raw: String) -> Bool {
        guard !raw.isEmpty, raw.count <= 64 else { return false }
        return raw.allSatisfy { $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "_" || $0 == "-") }
    }
}

/// 本机参考目录授权（Security-Scoped Bookmark 持久化；未授权返回 nil → 调用方回执 `denied`）。
public enum DeviceToolAuthorization {
    public static let bookmarkDefaultsKey = "fachuan.deviceTool.referenceScopeBookmark"
    public static let displayNameDefaultsKey = "fachuan.deviceTool.referenceScopeName"

    /// 保存授权目录（macOS 写带 security scope 的 bookmark；iOS 无该能力返回 false）。
    @discardableResult
    public static func saveScope(_ url: URL, displayName: String? = nil, defaults: UserDefaults = .standard) -> Bool {
        #if os(macOS)
        let accessing = url.startAccessingSecurityScopedResource()
        defer { if accessing { url.stopAccessingSecurityScopedResource() } }
        guard let bookmark = try? url.bookmarkData(
            options: [.withSecurityScope], includingResourceValuesForKeys: nil, relativeTo: nil
        ) else { return false }
        defaults.set(bookmark, forKey: bookmarkDefaultsKey)
        let name = displayName?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        if !name.isEmpty { defaults.set(name, forKey: displayNameDefaultsKey) }
        return true
        #else
        return false
        #endif
    }

    public static func currentScope(defaults: UserDefaults = .standard) -> LocalDeviceToolScope? {
        #if os(macOS)
        guard let bookmark = defaults.data(forKey: bookmarkDefaultsKey) else { return nil }
        return try? LocalDeviceToolScope(
            bookmarkData: bookmark,
            displayName: defaults.string(forKey: displayNameDefaultsKey)
        )
        #else
        return nil
        #endif
    }

    public static func displayName(defaults: UserDefaults = .standard) -> String? {
        let raw = defaults.string(forKey: displayNameDefaultsKey)?
            .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return raw.isEmpty ? nil : raw
    }

    public static func clear(defaults: UserDefaults = .standard) {
        defaults.removeObject(forKey: bookmarkDefaultsKey)
        defaults.removeObject(forKey: displayNameDefaultsKey)
    }
}

// MARK: - 确认队列

/// 律师对一次本地工具请求的决定（UI 层 `DeviceToolApprovalDecision` 映射到此）。
public enum DeviceToolResolution: Equatable, Sendable {
    case allowOnce
    case deny
}

/// 端侧 Local MCP 确认队列（`@Observable`，供 `FachuanKitUI` 确认条直接观察）。
@MainActor
@Observable
public final class DeviceToolApprovalCenter {
    public struct PendingRequest: Identifiable, Equatable, Sendable {
        public let callId: String
        public let request: LocalDeviceToolRequest
        public let sessionID: String
        public let scopeName: String

        public var id: String { callId }

        public init(callId: String, request: LocalDeviceToolRequest, sessionID: String, scopeName: String) {
            self.callId = callId
            self.request = request
            self.sessionID = sessionID
            self.scopeName = scopeName
        }
    }

    public static let shared = DeviceToolApprovalCenter()

    public private(set) var pending: [PendingRequest] = []

    /// 壳层注入隐私锁同源判据（`AppModel.isPrivacyShielded`）；默认不锁。
    @ObservationIgnored public var isPrivacyLocked: @MainActor () -> Bool = { false }
    /// 壳层注入本机参考目录（Security-Scoped 授权）；未授权返回 nil → 拒绝并回执 `denied`。
    @ObservationIgnored public var scopeProvider: @MainActor () -> LocalDeviceToolScope? = {
        DeviceToolAuthorization.currentScope()
    }
    /// 回执通道（`CopilotAPI` 未实现 `DeviceToolResultSubmitting` 时使用）。
    @ObservationIgnored public var resultSubmitter: (any DeviceToolResultSubmitting)?
    @ObservationIgnored private var resolvers: [String: @MainActor (DeviceToolResolution) async -> Void] = [:]

    public init() {}

    /// 当前最靠前的待确认请求（确认条一次展示一条，其余按到达顺序排队）。
    public var current: PendingRequest? { pending.first }

    /// 入队待确认请求；隐私锁激活时跳过确认条，直接按拒绝回执（fail-closed）。
    public func enqueue(
        _ item: PendingRequest,
        resolver: @escaping @MainActor (DeviceToolResolution) async -> Void
    ) {
        guard resolvers[item.callId] == nil else { return }
        resolvers[item.callId] = resolver
        guard !isPrivacyLocked() else {
            resolvers.removeValue(forKey: item.callId)
            Task { @MainActor in await resolver(.deny) }
            return
        }
        pending.append(item)
    }

    public func decide(callId: String, resolution: DeviceToolResolution) {
        guard let index = pending.firstIndex(where: { $0.callId == callId }) else { return }
        pending.remove(at: index)
        guard let resolver = resolvers.removeValue(forKey: callId) else { return }
        let effective: DeviceToolResolution = isPrivacyLocked() ? .deny : resolution
        Task { @MainActor in await resolver(effective) }
    }

    /// 隐私锁切换 / 退登 / 换号 / 切会话：待确认请求一律按拒绝回执，不等用户点击。
    public func denyAllPending() {
        let items = pending
        pending.removeAll()
        let handlers = resolvers
        resolvers.removeAll()
        for item in items {
            guard let handler = handlers[item.callId] else { continue }
            Task { @MainActor in await handler(.deny) }
        }
    }
}

// MARK: - CopilotStore 接线

extension CopilotStore {
    /// `device_tool_call` 帧入口：白名单解析（未知工具 fail-closed 丢弃）+ 去重 + 入确认队列。
    /// 主控应在 `CopilotStore+Events.swift` 的 `case "device_tool_call"` 调用本方法。
    @discardableResult
    func enqueueDeviceToolCall(_ event: AgentStreamEvent, sessionID: String, run: SessionRun) -> Bool {
        guard let request = LocalDeviceToolRequest(event: event),
              DeviceToolCallID.isValid(request.callId),
              run.handled.insert("device:\(request.callId)").inserted else { return false }
        let item = DeviceToolApprovalCenter.PendingRequest(
            callId: request.callId,
            request: request,
            sessionID: sessionID,
            scopeName: DeviceToolAuthorization.displayName() ?? ""
        )
        DeviceToolApprovalCenter.shared.enqueue(item) { [weak self] decision in
            guard let self else { return }
            await self.resolveDeviceTool(request, sessionID: sessionID, decision: decision)
        }
        return true
    }

    private func resolveDeviceTool(
        _ request: LocalDeviceToolRequest,
        sessionID: String,
        decision: DeviceToolResolution
    ) async {
        let center = DeviceToolApprovalCenter.shared
        let locked = center.isPrivacyLocked()
        let result: LocalDeviceToolResult
        if decision == .deny || locked {
            result = LocalDeviceToolExecutor.deniedResult(
                for: request,
                reason: locked ? "隐私锁已开启，本次本地工具请求已拒绝" : "律师已拒绝本次本地工具执行"
            )
        } else if let scope = center.scopeProvider() {
            let accessing = scope.rootURL.startAccessingSecurityScopedResource()
            defer { if accessing { scope.rootURL.stopAccessingSecurityScopedResource() } }
            result = await LocalDeviceToolExecutor.execute(request, in: scope)
        } else {
            result = LocalDeviceToolExecutor.deniedResult(
                for: request,
                reason: "尚未授权本机参考目录，已拒绝本地工具执行"
            )
        }
        await submitDeviceToolResult(result, sessionID: sessionID)
    }

    private func submitDeviceToolResult(_ result: LocalDeviceToolResult, sessionID: String) async {
        let center = DeviceToolApprovalCenter.shared
        guard let submitter = (api as? any DeviceToolResultSubmitting) ?? center.resultSubmitter else {
            if currentSessionId == sessionID { errorMessage = "本地工具结果未送达：缺少回执通道" }
            return
        }
        do {
            let receipt = try await submitter.submitDeviceToolResult(result)
            guard !receipt.accepted, currentSessionId == sessionID else { return }
            let message = receipt.error?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            errorMessage = message.isEmpty ? "本地工具结果未被服务端接受" : message
        } catch {
            if currentSessionId == sessionID { errorMessage = Self.errorMessage(for: error) }
        }
    }
}

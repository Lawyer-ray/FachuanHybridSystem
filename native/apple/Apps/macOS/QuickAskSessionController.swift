#if os(macOS)
import AppKit
import Foundation
import Observation
import SwiftUI
import FachuanKit
import FachuanKitUI

/// MAC-05 速问悬浮舱两段式尺寸（`QuickAskPanelController` 与 SwiftUI 视图共用同一真源）。
enum QuickAskPanelMetrics {
    static let width: CGFloat = 580
    static let collapsedHeight: CGFloat = 176
    static let expandedHeight: CGFloat = 440
    static let collapsedSize = CGSize(width: width, height: collapsedHeight)
    static let expandedSize = CGSize(width: width, height: expandedHeight)
}

/// 速问流式传输：生产由 `LiveCopilotAPI` 适配（与主窗口同一登录凭据），单测注入假实现。
struct QuickAskTransport: Sendable {
    let createSession: @Sendable (_ title: String, _ scope: SessionScope) async throws -> AgentSession
    let sendMessage: @Sendable (
        _ sessionId: String, _ message: String, _ agents: [AgentSpec], _ idempotencyKey: String
    ) async throws -> AsyncThrowingStream<SSEFrame, Error>
    let abort: @Sendable (_ sessionId: String) async throws -> Void

    /// 单测注入：三个闭包对应 `createSession` / `sendMessage` / `abort`。
    init(
        createSession: @escaping @Sendable (_ title: String, _ scope: SessionScope) async throws -> AgentSession,
        sendMessage: @escaping @Sendable (
            _ sessionId: String, _ message: String, _ agents: [AgentSpec], _ idempotencyKey: String
        ) async throws -> AsyncThrowingStream<SSEFrame, Error>,
        abort: @escaping @Sendable (_ sessionId: String) async throws -> Void
    ) {
        self.createSession = createSession
        self.sendMessage = sendMessage
        self.abort = abort
    }

    /// 复用与主窗口同一 `LiveCopilotAPI`（同一 baseURL / 登录凭据 / URLSession / 网络监视器）。
    init(api: any CopilotAPI) {
        self.init(
            createSession: { title, scope in try await api.createSession(title: title, agentKind: nil, scope: scope) },
            sendMessage: { sessionId, message, agents, key in
                try await api.sendMessage(sessionId: sessionId, message: message, agents: agents, idempotencyKey: key)
            },
            abort: { sessionId in _ = try await api.abort(sessionId: sessionId) }
        )
    }

    /// 配置缺失（无合法 API 地址 / 无登录凭据）时的 fail-closed 传输。
    static let unavailable = QuickAskTransport(
        createSession: { _, _ in throw FachuanAPIError.network("当前无法连接服务，请稍后重试。") },
        sendMessage: { _, _, _, _ in throw FachuanAPIError.network("当前无法连接服务，请稍后重试。") },
        abort: { _ in }
    )
}

private struct QuickAskPendingRequest: Sendable {
    let text: String
    let scope: SessionScope
    let agents: [AgentSpec]
}

/// MAC-05：速问独立轻量会话投影。
///
/// 复用注入的 `CopilotAPI`（生产 = 与主窗口同一 `LiveCopilotAPI` 凭据）但只维护自己的内存会话、
/// 流式文本与错误，**绝不改写主窗口 `CopilotStore` 当前正在看的会话**。并发上限与
/// `RunRegistry.maxConcurrent` 同口径（3 槽），由 `activeRunCountProvider` 注入主窗口在飞数；
/// 达上限时与主窗一样明确阻断新发送，而不是取消旧流。
@MainActor
@Observable
final class QuickAskSessionController {
    enum Phase: Equatable, Sendable {
        case idle
        case streaming
        case result
        case failed(String)
    }

    /// 与 `RunRegistry.maxConcurrent` 同口径（`RunRegistry` 为 FachuanKit internal，App 模块
    /// 无法直接引用，故维持同一数值并由单测钉住「上限 3 槽」）。
    static let maxConcurrent = 3
    /// 未吸附具体案件/项目时的默认归属胶囊文案。
    static let defaultScopeLabel = "通用对话"

    private(set) var phase: Phase = .idle
    private(set) var streamedText: String = ""
    private(set) var sessionId: String?
    private(set) var attachedScopeLabel: String = QuickAskSessionController.defaultScopeLabel
    private(set) var modelLabel: String = ""
    private(set) var thinkingLabel: String = ""
    private(set) var submittedText: String = ""
    private(set) var lastError: String?
    private(set) var serviceKind: QuickAskServiceKind?
    /// 图钉态：true = 失焦/切应用也不自动收起（面板同步 `hidesOnDeactivate` / `resignKey`）。
    var isPinned: Bool = false

    /// `onOpenInMain`：把已生成的 `sessionId` 交回主窗继续追问（⌘⇧O）。
    @ObservationIgnored var onOpenInMain: (@MainActor (String) -> Void)?

    @ObservationIgnored private let transport: QuickAskTransport
    @ObservationIgnored private let canUseQuickAskProvider: @MainActor () -> Bool
    @ObservationIgnored private let activeRunCountProvider: @MainActor () -> Int
    @ObservationIgnored private var runTask: Task<Void, Never>?
    @ObservationIgnored private var currentRunID: UUID?
    @ObservationIgnored private var pending: QuickAskPendingRequest?
    @ObservationIgnored private var currentIdempotencyKey: String?
    @ObservationIgnored private var didOpenStream = false

    init(
        transport: QuickAskTransport,
        canUseQuickAskProvider: @escaping @MainActor () -> Bool = { true },
        activeRunCountProvider: @escaping @MainActor () -> Int = { 0 }
    ) {
        self.transport = transport
        self.canUseQuickAskProvider = canUseQuickAskProvider
        self.activeRunCountProvider = activeRunCountProvider
    }

    // MARK: - Derived state

    /// 两段式高度：初始（idle）= 580×176；提交后（streaming/result/failed）= 580×440。
    var isExpanded: Bool { phase != .idle }
    var canCopy: Bool { !QuickAskCopyPolicy.cleaned(streamedText).isEmpty }
    var canOpenInMain: Bool { phase != .streaming && !(sessionId ?? "").isEmpty }
    var canRetry: Bool { pending != nil && phase != .streaming }

    /// 面板显示初始态时同步吸附的归属 / 模型 / 思考标签（只更新显示，不发起请求）。
    func adoptContext(scope: SessionScope, scopeLabel: String? = nil, model: String = "", thinking: String = "") {
        attachedScopeLabel = scopeLabel ?? QuickAskSessionController.scopeLabel(for: QuickAskSessionController.resolvedScope(scope))
        modelLabel = QuickAskSessionController.modelLabel(for: model)
        thinkingLabel = QuickAskSessionController.thinkingLabel(for: thinking)
    }

    func togglePinned() { isPinned.toggle() }

    // MARK: - Submit / Retry / Cancel

    /// 提交速问并原地流式回答（⌘↩ / NSServices）。返回是否成功启动。
    @discardableResult
    func submit(
        text: String, scope: SessionScope = .chat, attachedScopeLabel: String? = nil,
        model: String = "", thinking: String = "", agents: [AgentSpec] = [],
        serviceKind: QuickAskServiceKind? = nil
    ) -> Bool {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        // C-12：门禁为假（未登录 / 系统锁屏 / 生物识别锁 / lockOnInactive）时绝不发起请求或展示缓存回答。
        guard canUseQuickAskProvider() else {
            resetForPrivacyLock()
            return false
        }
        guard !trimmed.isEmpty, phase != .streaming else { return false }
        let resolved = QuickAskSessionController.resolvedScope(scope)
        // 悬浮舱只承接单栏回答：多栏并排属于主窗口语义，这里取首个 AgentSpec 避免多路 delta 混写。
        let request = QuickAskPendingRequest(text: trimmed, scope: resolved, agents: Array(agents.prefix(1)))
        pending = request
        submittedText = trimmed
        self.serviceKind = serviceKind
        self.attachedScopeLabel = attachedScopeLabel ?? QuickAskSessionController.scopeLabel(for: resolved)
        modelLabel = QuickAskSessionController.modelLabel(for: model)
        thinkingLabel = QuickAskSessionController.thinkingLabel(for: thinking)
        streamedText = ""
        lastError = nil
        currentIdempotencyKey = nil
        didOpenStream = false
        guard acquireSlot() else { return false }
        phase = .streaming
        currentIdempotencyKey = UUID().uuidString
        startRun(request)
        return true
    }

    /// 重试（⌘R）：尚未打开 SSE（建会话/发送前失败）复用同一幂等键防重复落库；已有回答重答则开新一轮。
    @discardableResult
    func retry() -> Bool {
        guard canUseQuickAskProvider() else {
            resetForPrivacyLock()
            return false
        }
        guard let request = pending, phase != .streaming else { return false }
        streamedText = ""
        lastError = nil
        guard acquireSlot() else { return false }
        phase = .streaming
        if didOpenStream || currentIdempotencyKey == nil {
            currentIdempotencyKey = UUID().uuidString
        }
        didOpenStream = false
        startRun(request)
        return true
    }

    /// 用户停止生成：取消本地订阅并对服务端尽力 abort；已有部分正文保留为可复制结果。
    func cancel() {
        guard phase == .streaming else { return }
        let sid = sessionId
        cancelRun()
        if let sid, !sid.isEmpty {
            let transport = self.transport
            Task.detached(priority: .utility) { _ = try? await transport.abort(sid) }
        }
        if QuickAskCopyPolicy.cleaned(streamedText).isEmpty {
            pending = nil
            phase = .idle
        } else {
            phase = .result
        }
    }

    /// C-12：锁屏 / 隐私遮罩瞬间销毁面板内存里的流缓冲、提问原文、会话号与标签，并取消在途任务。
    /// 隐私锁路径不发任何网络请求（不调用 abort），也不保留任何可展示的缓存回答。
    func resetForPrivacyLock() {
        cancelRun()
        pending = nil
        currentIdempotencyKey = nil
        didOpenStream = false
        streamedText = ""
        submittedText = ""
        sessionId = nil
        lastError = nil
        serviceKind = nil
        attachedScopeLabel = Self.defaultScopeLabel
        modelLabel = ""
        thinkingLabel = ""
        isPinned = false
        phase = .idle
    }

    /// ⌘⇧O：把完整会话交回主窗继续追问（流式途中不交接，避免半截回答与主窗抢同一轮）。
    @discardableResult
    func openInMain() -> Bool {
        guard canUseQuickAskProvider(), phase != .streaming,
              let id = sessionId, !id.isEmpty, let handler = onOpenInMain else { return false }
        handler(id)
        return true
    }

    private func acquireSlot() -> Bool {
        guard activeRunCountProvider() < Self.maxConcurrent else {
            let message = "同时回答的会话已达上限（\(Self.maxConcurrent) 个），完成一个后可重试。"
            lastError = message
            phase = .failed(message)
            return false
        }
        return true
    }

    private func cancelRun() {
        runTask?.cancel()
        runTask = nil
        currentRunID = nil
    }

    // MARK: - Streaming

    private func startRun(_ request: QuickAskPendingRequest) {
        let key = currentIdempotencyKey ?? UUID().uuidString
        currentIdempotencyKey = key
        let runID = UUID()
        currentRunID = runID
        runTask?.cancel()
        runTask = Task { [weak self] in
            await self?.run(request, idempotencyKey: key, runID: runID)
        }
    }

    private func run(_ request: QuickAskPendingRequest, idempotencyKey: String, runID: UUID) async {
        guard isCurrent(runID) else { return }
        do {
            let id = try await ensureSession(request: request, runID: runID)
            guard isCurrent(runID) else { return }
            let stream = try await transport.sendMessage(id, request.text, request.agents, idempotencyKey)
            guard isCurrent(runID) else { return }
            didOpenStream = true
            for try await frame in stream {
                guard isCurrent(runID) else { return }
                consume(frame)
            }
            guard isCurrent(runID) else { return }
            if phase == .streaming { finishStream() }
        } catch is CancellationError {
            // cancel()/resetForPrivacyLock() 已清 currentRunID（isCurrent=false）；凭据失效等外部取消收敛为可重试失败。
            if isCurrent(runID) { fail("请求已取消，请重试。") }
        } catch {
            guard isCurrent(runID) else { return }
            fail(Self.userFacingMessage(error))
        }
    }

    private func ensureSession(request: QuickAskPendingRequest, runID: UUID) async throws -> String {
        if let existing = sessionId, !existing.isEmpty { return existing }
        let created = try await transport.createSession(
            QuickAskSessionController.sessionTitle(for: request.text), request.scope
        )
        guard isCurrent(runID) else { throw CancellationError() }
        sessionId = created.sessionId
        return created.sessionId
    }

    private func consume(_ frame: SSEFrame) {
        let event = frame.event
        switch event.type {
        case "delta":
            if let chunk = event.content, !chunk.isEmpty { streamedText += chunk }
        case "meta":
            if sessionId == nil, let sid = event.sessionId, !sid.isEmpty { sessionId = sid }
        case "done":
            if phase == .streaming { finishStream() }
        case "error":
            let message = event.message?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            fail(message.isEmpty ? "请求失败，请重试。" : message)
        default:
            break
        }
    }

    private func finishStream() {
        if QuickAskCopyPolicy.cleaned(streamedText).isEmpty {
            fail("未收到回答内容，请重试。")
        } else {
            phase = .result
        }
    }

    private func fail(_ message: String) {
        lastError = message
        phase = .failed(message)
    }

    private func isCurrent(_ runID: UUID) -> Bool {
        currentRunID == runID && !Task.isCancelled
    }

    nonisolated static func userFacingMessage(_ error: Error) -> String {
        if let localized = error as? LocalizedError,
           let description = localized.errorDescription,
           !description.isEmpty {
            return description
        }
        return "请求失败，请重试。"
    }
}

// MARK: - 纯策略（对齐 CopilotStore 同源口径，可单测）

extension QuickAskSessionController {
    /// 归属标题回退（对齐 `CopilotStore.sendScope`）：空标题按业务类型补「案件/合同 #id」。
    static func resolvedScope(_ scope: SessionScope) -> SessionScope {
        guard scope.kind != .chat else { return scope }
        var resolved = scope
        if let refId = resolved.refId, refId > 0,
           resolved.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            resolved.title = resolved.kind == .caseGroup ? "案件 #\(refId)" : "合同 #\(refId)"
        }
        return resolved
    }

    /// 顶栏归属胶囊文案：通用对话 / 案件名 / 合同名 / 回退 `案件 #id`、`合同 #id`。
    static func scopeLabel(for scope: SessionScope) -> String {
        let trimmed = scope.title.trimmingCharacters(in: .whitespacesAndNewlines)
        switch scope.kind {
        case .chat: return defaultScopeLabel
        case .contract: return !trimmed.isEmpty ? trimmed : (scope.refId.map { "合同 #\($0)" } ?? "合同")
        case .caseGroup: return !trimmed.isEmpty ? trimmed : (scope.refId.map { "案件 #\($0)" } ?? "案件")
        }
    }

    static func modelLabel(for model: String) -> String {
        let trimmed = model.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "默认模型" : trimmed
    }

    /// 思考档位显示文案（off/low/high/xhigh/max；空串或未知 = 默认思考）。
    static func thinkingLabel(for level: String) -> String {
        switch level.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "off": return "关闭思考"
        case "low": return "轻度思考"
        case "high": return "深度思考"
        case "xhigh": return "超深思考"
        case "max": return "最大思考"
        default: return "默认思考"
        }
    }

    /// 对齐 `CopilotStore.agentSpecs`：多栏选择优先，否则按后端 + 模型 + 思考强度组装单栏。
    static func agentSpecs(
        selectedAgents: [AgentSpec], backend: String?, model: String?, thinking: String
    ) -> [AgentSpec] {
        if !selectedAgents.isEmpty { return selectedAgents }
        let kind = backend?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard !kind.isEmpty else { return [] }
        let trimmedModel = model?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let trimmedThinking = thinking.trimmingCharacters(in: .whitespacesAndNewlines)
        return [AgentSpec(
            kind: kind,
            model: trimmedModel.isEmpty ? nil : trimmedModel,
            thinkingLevel: trimmedThinking.isEmpty ? nil : trimmedThinking
        )]
    }

    /// 速问会话标题：取首行并截断，绝不把整段条款正文写进会话列表标题。
    static func sessionTitle(for text: String, limit: Int = 20) -> String {
        let firstLine = text.split(whereSeparator: \.isNewline).first.map(String.init) ?? ""
        let trimmed = firstLine.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "速问" }
        return "速问：" + String(trimmed.prefix(max(limit, 1)))
    }
}

// MARK: - 面板子视图（原地流式结果；提示条/附件条见 ServicesProvider.swift）

/// 速问原地流式结果视图（展开态 580×440）：
/// - 只读滚动显示流式正文（可划选复制片段）；
/// - 底栏快捷键：`⌘C` 复制纯净结论并收起、`⌘R` 重试、`⌘⇧O` 在主窗口打开完整会话继续追问。
struct QuickAskResultView: View {
    let session: QuickAskSessionController
    let onCopy: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            if !session.submittedText.isEmpty {
                Text(session.submittedText)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
                    .accessibilityLabel("本次提问：\(session.submittedText)")
            }
            if let meta = metaLine {
                Text(verbatim: meta)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
                    if case .failed(let message) = session.phase {
                        QuickAskNoticeBar(message: message, icon: "exclamationmark.triangle")
                    }
                    if session.streamedText.isEmpty {
                        Text(session.phase == .streaming ? "正在生成…" : "暂无内容")
                            .font(FachuanType.body)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    } else {
                        Text(verbatim: session.streamedText)
                            .font(FachuanType.body)
                            .foregroundStyle(FachuanColor.foreground)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            Divider()
            footer
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    private var metaLine: String? {
        var parts: [String] = []
        if !session.modelLabel.isEmpty { parts.append(session.modelLabel) }
        if !session.thinkingLabel.isEmpty { parts.append(session.thinkingLabel) }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    private var footer: some View {
        HStack(spacing: FachuanSpacing.sm) {
            if session.phase == .streaming {
                Button("停止") { session.cancel() }
                    .controlSize(.small)
                    .keyboardShortcut(".", modifiers: .command)
                    .accessibilityLabel("停止生成")
                Text("正在生成…")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            Spacer(minLength: 0)
            Button("重试 ⌘R") { _ = session.retry() }
                .controlSize(.small)
                .keyboardShortcut("r", modifiers: .command)
                .disabled(!session.canRetry)
            Button("主窗口打开 ⌘⇧O") { _ = session.openInMain() }
                .controlSize(.small)
                .keyboardShortcut("o", modifiers: [.command, .shift])
                .disabled(!session.canOpenInMain)
            Button("复制 ⌘C") { onCopy() }
                .buttonStyle(.borderedProminent)
                .controlSize(.small)
                .keyboardShortcut("c", modifiers: .command)
                .disabled(!session.canCopy)
        }
    }
}
#endif

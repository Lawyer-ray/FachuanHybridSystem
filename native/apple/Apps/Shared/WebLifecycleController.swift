import Dispatch
import Foundation
import Observation

/// 窗口独立保留恢复路径。共享导航请求只读，新深链和新账号优先，旧请求不重复执行。
struct WebWindowState {
    typealias Request = (id: UUID, path: String)
    var mountedGeneration: Int?
    private var savedGeneration: Int?
    private var previousRequestID: UUID?
    private var restoredRequest: Request?

    mutating func hibernate(path: String?, requestID: UUID?) {
        savedGeneration = mountedGeneration
        mountedGeneration = nil
        previousRequestID = requestID
        restoredRequest = path.map { (UUID(), $0) }
    }

    func navigationRequest(_ shared: Request?, generation: Int) -> Request? {
        guard savedGeneration == generation, previousRequestID == shared?.id else { return shared }
        return restoredRequest
    }
}

/// MAC-30：隐藏 `WKWebView` 的智能休眠 / 恢复控制器（16GB 统一内存保卫）。
///
/// 休眠必须同时满足三条件：
/// 1. 非 Web 可见态持续满 `idleTimeout`（默认 5 分钟）；收到系统内存压力 warning / critical 后
///    阈值缩短为 `memoryPressureTimeout`（默认 30 秒）；
/// 2. 无活动下载（`noteDownloadsChanged(0)`）；
/// 3. JS 探针 `window.__fachuanCanHibernate()` 确认页面干净（无未提交脏表单 / 无活跃 OnlyOffice）：
///    到点仍缺探针结论时经 `onDirtyProbeRequest` 通知壳层执行 JS，壳层回传 `noteDirtyProbe(_:)`。
///
/// 休眠动作：把当前页面规整为**同源相对路径**（含 query，不含 fragment）存入 `hibernatedPath`，
/// 再通知壳层把路径转交本窗口，卸载 WKWebView 并保留内存 cookie。再次挂载时以此路径导航。
///
/// 本类型不依赖 `AppModel` / `CopilotStore` / `WebKit`：纯值 + 闭包驱动；时钟、计时器与内存压力源
/// 全部可注入，无宿主单测用手动推进的假时钟即可覆盖全状态机。退登 / 切账号调用 `reset()` 清空休眠记录。
@MainActor
@Observable
final class WebLifecycleController {
    // MARK: - 常量与类型

    /// 非 Web 可见态默认等待窗口：5 分钟。
    static let defaultIdleTimeout: TimeInterval = 5 * 60
    /// 系统内存压力告警下的缩短窗口：30 秒。
    static let defaultMemoryPressureTimeout: TimeInterval = 30
    /// 探针未确认页面干净（脏表单 / OnlyOffice 活跃 / 无响应）时的复探间隔。
    static let defaultProbeRetryDelay: TimeInterval = 30

    /// 当前待触发休眠的原因（倒计时、等下载清零或等探针确认期间保持非 nil）。
    enum HibernationReason: String, Equatable, Sendable {
        /// 非 Web 可见态持续满 `idleTimeout`（默认 5 分钟）。
        case idleTimeout
        /// 收到系统内存压力告警后缩短为 `memoryPressureTimeout`（默认 30 秒）。
        case memoryPressure
    }

    private enum DirtyProbeState: Equatable, Sendable {
        case unknown
        case clean
        case dirty
    }

    // MARK: - 可观察状态

    /// Web 标签当前是否可见（`selectedTab == .web && !showingSettings`）。
    private(set) var isWebVisible = false
    /// 是否存在尚未休眠的 Web 会话：首次汇报 Web 可见后置 true，休眠 / 重置后置 false。
    private(set) var hasActiveWebSession = false
    /// `WKWebView` 是否已因休眠被壳层销毁（再次可见或消费恢复路径后清除）。
    private(set) var isHibernated = false
    /// 休眠前保存的同源相对路径（含 query，不含 fragment）；`consumeHibernatedPath()` 消费后清空。
    private(set) var hibernatedPath: String?
    /// 当前待触发休眠的原因；nil 表示没有待触发的休眠（可见 / 已休眠 / 已取消 / 已重置）。
    private(set) var pendingHibernationReason: HibernationReason?

    // MARK: - 注入依赖

    @ObservationIgnored private let webOriginURL: URL
    @ObservationIgnored private let idleTimeout: TimeInterval
    @ObservationIgnored private let memoryPressureTimeout: TimeInterval
    @ObservationIgnored private let probeRetryDelay: TimeInterval
    @ObservationIgnored private let clock: WebLifecycleClock

    /// 当前页面 URL（壳层指向 `coordinator.webView?.url`）；控制器只接受与 `webURL` 同源的 URL。
    @ObservationIgnored var currentPageURL: @MainActor () -> URL?
    /// 休眠触发回调：壳层在此取走恢复路径并卸载页面。
    @ObservationIgnored var onHibernate: @MainActor () -> Void
    typealias ProbeReply = @MainActor (Bool) -> Void
    @ObservationIgnored var onDirtyProbeRequest: @MainActor (@escaping ProbeReply) -> Void

    // MARK: - 内部状态

    @ObservationIgnored private var nonVisibleSince: TimeInterval?
    @ObservationIgnored private var activeDownloadsCount = 0
    @ObservationIgnored private var dirtyProbeState: DirtyProbeState = .unknown
    @ObservationIgnored private var pendingProbeID: UUID?
    @ObservationIgnored private var isMemoryPressureActive = false
    @ObservationIgnored private var timerToken: WebLifecycleToken?
    @ObservationIgnored private var scheduledReason: HibernationReason?

    // MARK: - 生命周期

    init(
        webURL: URL,
        idleTimeout: TimeInterval = WebLifecycleController.defaultIdleTimeout,
        memoryPressureTimeout: TimeInterval = WebLifecycleController.defaultMemoryPressureTimeout,
        probeRetryDelay: TimeInterval = WebLifecycleController.defaultProbeRetryDelay,
        clock: WebLifecycleClock? = nil,
        currentPageURL: @escaping @MainActor () -> URL? = { nil },
        onHibernate: @escaping @MainActor () -> Void = {},
        onDirtyProbeRequest: @escaping @MainActor (@escaping ProbeReply) -> Void = { _ in }
    ) {
        self.webOriginURL = webURL
        self.idleTimeout = max(0, idleTimeout)
        self.memoryPressureTimeout = max(0, memoryPressureTimeout)
        self.probeRetryDelay = max(0, probeRetryDelay)
        let resolvedClock = clock ?? WebLifecycleClock.makeLive()
        self.clock = resolvedClock
        self.currentPageURL = currentPageURL
        self.onHibernate = onHibernate
        self.onDirtyProbeRequest = onDirtyProbeRequest
        // 内存压力订阅随控制器生命周期存活（live runtime 持有的 source 盒随控制器释放取消订阅）。
        _ = resolvedClock.subscribeMemoryPressure { [weak self] in
            self?.handleMemoryPressure()
        }
    }

    // MARK: - 壳层汇报 API

    /// 汇报 Web 标签可见性变化。
    /// - 变为可见：立即取消待休眠并退出休眠态（`hibernatedPath` 仍等壳层 `consumeHibernatedPath()` 取走）；
    /// - 变为不可见：若有存活 Web 会话，从此刻起算非可见窗口（5 分钟；内存压力下 30 秒）。
    func noteWebVisibilityChanged(isVisible: Bool) {
        if isVisible {
            isWebVisible = true
            hasActiveWebSession = true
            isHibernated = false
            // 用户回到 Web（有交互）：解除内存压力缩短标记，下次隐藏重新按正常窗口计。
            isMemoryPressureActive = false
            clearPendingWindow()
            return
        }
        let wasVisible = isWebVisible
        isWebVisible = false
        guard hasActiveWebSession, !isHibernated else {
            clearPendingWindow()
            return
        }
        // 只有从可见切入隐藏（或尚未起算）才重置窗口起点；重复汇报保持原倒计时。
        if wasVisible || nonVisibleSince == nil {
            nonVisibleSince = clock.now()
            dirtyProbeState = .unknown
            pendingProbeID = nil
        }
        evaluate()
    }

    /// 汇报 Web 页面当前活动下载数（壳层指向 `WebViewCoordinator.activeDownloadsCount`）。
    func noteDownloadsChanged(_ count: Int) {
        let clamped = max(0, count)
        guard clamped != activeDownloadsCount else { return }
        activeDownloadsCount = clamped
        // 下载开始与结束都使在途判断失效。归零后必须重新确认。
        dirtyProbeState = .unknown
        pendingProbeID = nil
        evaluate()
    }

    /// 汇报 JS 探针结论：`true` = 页面干净可休眠（无未提交脏表单 / 无活跃 OnlyOffice）。
    func noteDirtyProbe(_ canHibernate: Bool) {
        dirtyProbeState = canHibernate ? .clean : .dirty
        evaluate()
    }

    /// 中心决策：按当前状态推进休眠状态机（状态变化后自动调用；壳层也可显式触发）。
    func evaluate() {
        guard hasActiveWebSession, !isWebVisible, !isHibernated else {
            cancelScheduledTimer()
            pendingHibernationReason = nil
            return
        }
        if nonVisibleSince == nil { nonVisibleSince = clock.now() }
        guard let nonVisibleSince else { return }
        let elapsed = max(0, clock.now() - nonVisibleSince)
        let reason: HibernationReason = isMemoryPressureActive ? .memoryPressure : .idleTimeout
        let timeout = isMemoryPressureActive ? memoryPressureTimeout : idleTimeout
        if elapsed < timeout {
            armPending(reason: reason, delay: timeout - elapsed)
            return
        }
        // 时长条件已满足：还需无活动下载 + 探针确认页面干净。
        guard activeDownloadsCount == 0 else {
            cancelScheduledTimer()
            pendingHibernationReason = reason
            return
        }
        switch dirtyProbeState {
        case .clean:
            hibernate()
        case .unknown, .dirty:
            pendingHibernationReason = reason
            if pendingProbeID == nil {
                // 快速切回、切账号或超时复探后，旧页面迟到的「干净」不能放行新页面。
                let id = UUID()
                pendingProbeID = id
                onDirtyProbeRequest { [weak self] clean in
                    guard let self, self.pendingProbeID == id else { return }
                    self.noteDirtyProbe(clean)
                }
                guard pendingProbeID == id else { return }
            }
            // 未获干净确认（在途 / 刚判脏）：保持非可见态，隔 `probeRetryDelay` 再探一次。
            armPending(reason: reason, delay: probeRetryDelay)
        }
    }

    /// 恢复入口：返回休眠前保存的同源相对路径（含 query）并一次性清空；无休眠记录返回 nil。
    /// 消费即退出休眠态；壳层随后把返回值作为 `initialNavigationRequest`，并汇报 Web 可见。
    @discardableResult
    func consumeHibernatedPath() -> String? {
        let path = hibernatedPath
        hibernatedPath = nil
        if isHibernated { isHibernated = false }
        return path
    }

    /// 取消当前待触发的休眠并清空计数窗口（下次 `evaluate()` 或再次变为非可见时从零起算）。
    /// 不改变可见性、休眠态与已保存的 `hibernatedPath`。
    func cancelPendingHibernation() {
        clearPendingWindow()
    }

    /// 退登 / 切账号：清空休眠态、恢复路径与全部计数（内存压力订阅保留，供下个账号继续使用）。
    func reset() {
        clearPendingWindow()
        activeDownloadsCount = 0
        isMemoryPressureActive = false
        isWebVisible = false
        hasActiveWebSession = false
        isHibernated = false
        hibernatedPath = nil
    }

    // MARK: - 同源相对路径

    /// 把页面 URL 规整为可安全回放的**同源**相对路径（含 query，丢弃 fragment）。
    /// 非同源、带 userinfo、`//host`、反斜杠、控制字符、`.` / `..` 段一律返回 nil（fail-closed）。
    nonisolated static func sameOriginRelativePath(for url: URL, relativeTo origin: URL) -> String? {
        guard let expectedOrigin = originKey(of: origin),
              let actualOrigin = originKey(of: url),
              expectedOrigin == actualOrigin,
              url.user == nil, url.password == nil else { return nil }
        let decodedPath = url.path.isEmpty ? "/" : url.path
        guard decodedPath.hasPrefix("/"),
              !decodedPath.hasPrefix("//"),
              !decodedPath.contains("\\"),
              decodedPath.rangeOfCharacter(from: .controlCharacters) == nil,
              !decodedPath.split(separator: "/").contains(where: { $0 == "." || $0 == ".." })
        else { return nil }
        let encodedPath = url.path(percentEncoded: true)
        let path = encodedPath.isEmpty ? "/" : encodedPath
        guard path.hasPrefix("/"),
              !path.hasPrefix("//"),
              !path.contains("\\"),
              path.rangeOfCharacter(from: .controlCharacters) == nil
        else { return nil }
        guard let query = url.query(percentEncoded: true), !query.isEmpty else { return path }
        guard query.rangeOfCharacter(from: .controlCharacters) == nil else { return nil }
        return path + "?" + query
    }

    /// 同源键：scheme + host + 有效端口（http 默认 80 / https 默认 443）；只认 http / https。
    nonisolated private static func originKey(of url: URL) -> String? {
        guard let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https",
              let host = url.host?.lowercased(), !host.isEmpty else { return nil }
        let port = url.port ?? (scheme == "https" ? 443 : 80)
        return "\(scheme)://\(host):\(port)"
    }

    // MARK: - 状态机内部

    private func armPending(
        reason: HibernationReason,
        delay: TimeInterval,
        replacingExisting: Bool = false
    ) {
        pendingHibernationReason = reason
        if !replacingExisting, timerToken != nil, scheduledReason == reason {
            return
        }
        cancelScheduledTimer()
        scheduledReason = reason
        let wait = max(0, delay)
        timerToken = clock.scheduleTimer(wait) { [weak self] in
            self?.handleTimerFired()
        }
    }

    private func cancelScheduledTimer() {
        if let token = timerToken {
            clock.cancelTimer(token)
            timerToken = nil
        }
        scheduledReason = nil
    }

    private func clearPendingWindow() {
        cancelScheduledTimer()
        pendingHibernationReason = nil
        nonVisibleSince = nil
        dirtyProbeState = .unknown
        pendingProbeID = nil
    }

    private func handleTimerFired() {
        timerToken = nil
        scheduledReason = nil
        // 主超时或复探计时器到点：允许本轮重新发起一次 JS 探针。
        pendingProbeID = nil
        evaluate()
    }

    private func handleMemoryPressure() {
        isMemoryPressureActive = true
        guard hasActiveWebSession, !isWebVisible, !isHibernated else { return }
        // 已在非 Web 可见态：阈值从 5 分钟缩到 30 秒（仍以 `nonVisibleSince` 起算），重新调度。
        dirtyProbeState = .unknown
        pendingProbeID = nil
        evaluate()
    }

    private func hibernate() {
        guard hasActiveWebSession, !isWebVisible, !isHibernated else {
            cancelScheduledTimer()
            pendingHibernationReason = nil
            return
        }
        let captured = currentPageURL()
        let path = captured.flatMap { Self.sameOriginRelativePath(for: $0, relativeTo: webOriginURL) }
        cancelScheduledTimer()
        hibernatedPath = path
        isHibernated = true
        hasActiveWebSession = false
        nonVisibleSince = nil
        dirtyProbeState = .unknown
        pendingProbeID = nil
        pendingHibernationReason = nil
        onHibernate()
    }
}

// MARK: - 可注入时钟 / 计时器 / 内存压力源

/// 计时器与内存压力订阅句柄（值类型；测试替身只需回传递增编号）。
struct WebLifecycleToken: Hashable, Sendable {
    let rawValue: UInt64
}

/// 可注入的时钟、计时器与系统内存压力源。
/// 生产走 `makeLive()`（单调挂钟 + `Task.sleep` + `DispatchSource.makeMemoryPressureSource`）；
/// 无宿主单测注入手动推进的替身，零真实等待。
struct WebLifecycleClock {
    /// 单调时间（秒）。
    var now: @MainActor () -> TimeInterval
    /// 延迟 `delay` 秒后在 MainActor 执行 `handler`，返回可取消令牌。
    var scheduleTimer: @MainActor (TimeInterval, @escaping @MainActor @Sendable () -> Void) -> WebLifecycleToken
    /// 取消尚未触发的计时器。
    var cancelTimer: @MainActor (WebLifecycleToken) -> Void
    /// 订阅系统内存压力（warning / critical）；返回订阅令牌，nil 表示当前平台无此能力。
    var subscribeMemoryPressure: @MainActor (@escaping @MainActor @Sendable () -> Void) -> WebLifecycleToken?
}

extension WebLifecycleClock {
    /// 生产实现：挂钟取 `ProcessInfo.systemUptime`（单调，不受系统时间调整影响）。
    @MainActor
    static func makeLive() -> WebLifecycleClock {
        let runtime = LiveWebLifecycleRuntime()
        return WebLifecycleClock(
            now: { ProcessInfo.processInfo.systemUptime },
            scheduleTimer: { delay, handler in runtime.scheduleTimer(after: delay, handler: handler) },
            cancelTimer: { token in runtime.cancelTimer(token) },
            subscribeMemoryPressure: { handler in runtime.subscribeMemoryPressure(handler: handler) }
        )
    }
}

/// 生产调度运行时：持有在途 `Task.sleep` 计时器与内存压力 `DispatchSource`。
@MainActor
private final class LiveWebLifecycleRuntime {
    private var nextRawToken: UInt64 = 0
    private var timerTasks: [UInt64: Task<Void, Never>] = [:]
    #if os(macOS)
    private var memoryPressureSources: [UInt64: MemoryPressureSourceBox] = [:]
    #endif

    func scheduleTimer(
        after delay: TimeInterval,
        handler: @escaping @MainActor @Sendable () -> Void
    ) -> WebLifecycleToken {
        nextRawToken &+= 1
        let token = WebLifecycleToken(rawValue: nextRawToken)
        let wait = max(0, delay)
        timerTasks[token.rawValue] = Task { @MainActor [weak self] in
            if wait > 0 {
                try? await Task.sleep(for: .seconds(wait))
            }
            // runtime 随控制器释放后弱引用为 nil：直接退出，不触发已无人接管的回调。
            guard let self, !Task.isCancelled else { return }
            self.timerTasks.removeValue(forKey: token.rawValue)
            handler()
        }
        return token
    }

    func cancelTimer(_ token: WebLifecycleToken) {
        timerTasks.removeValue(forKey: token.rawValue)?.cancel()
    }

    func subscribeMemoryPressure(
        handler: @escaping @MainActor @Sendable () -> Void
    ) -> WebLifecycleToken? {
        #if os(macOS)
        // 一个 runtime 只服务一个控制器；若重复订阅，先取消旧 source 避免重复事件。
        for box in memoryPressureSources.values { box.cancel() }
        memoryPressureSources.removeAll()
        nextRawToken &+= 1
        let token = WebLifecycleToken(rawValue: nextRawToken)
        memoryPressureSources[token.rawValue] = MemoryPressureSourceBox(handler: Self.memoryPressureHandler(handler))
        return token
        #else
        _ = handler
        return nil
        #endif
    }

    #if os(macOS)
    /// Dispatch 事件处理器在非隔离队列执行：抽到 `nonisolated static`，再 `Task { @MainActor in }` 回到主 Actor
    /// （Swift 6 严格并发）。
    nonisolated private static func memoryPressureHandler(
        _ handler: @escaping @MainActor @Sendable () -> Void
    ) -> @Sendable () -> Void {
        { Task { @MainActor in handler() } }
    }
    #endif
}

#if os(macOS)
/// `DispatchSource.makeMemoryPressureSource` 的持有盒：释放时取消 source，避免悬挂源崩溃。
private final class MemoryPressureSourceBox: @unchecked Sendable {
    private let source: any DispatchSourceMemoryPressure
    private let lock = NSLock()
    private var isCancelled = false

    init(handler: @escaping @Sendable () -> Void) {
        let source = DispatchSource.makeMemoryPressureSource(
            eventMask: [.warning, .critical],
            queue: .main
        )
        source.setEventHandler { handler() }
        self.source = source
        source.resume()
    }

    func cancel() {
        let shouldCancel = lock.withLock {
            guard !isCancelled else { return false }
            isCancelled = true
            return true
        }
        if shouldCancel { source.cancel() }
    }

    deinit {
        cancel()
    }
}
#endif

import Foundation

/// 菜单栏休憩剧场的空闲判定与超时约束（纯函数，可单测）。
public enum MenuBarIdlePolicy {
    public static let defaultTimeoutSeconds = 15
    public static let timeoutRange = 5...120

    public static func clampedTimeout(_ raw: Int) -> Int {
        min(max(raw, timeoutRange.lowerBound), timeoutRange.upperBound)
    }

    /// 距「最近活动 + 超时」还差多少秒；用于单次 `Task.sleep`，不再每秒轮询。
    public static func remainingSeconds(lastActivity: Date, now: Date, timeoutSeconds: Int) -> TimeInterval {
        let timeout = TimeInterval(clampedTimeout(timeoutSeconds))
        let elapsed = max(0, now.timeIntervalSince(lastActivity))
        return max(0, timeout - elapsed)
    }

    /// 进入休憩态的全部条件：设置开启 + 已登录 + 当前不在剧场 + 无输入焦点 + 空闲达到阈值。
    public static func shouldEnterTheatre(
        enabled: Bool,
        isTheatreVisible: Bool,
        isLoggedIn: Bool,
        hasTextInputFocus: Bool,
        idleSeconds: Double,
        timeoutSeconds: Int
    ) -> Bool {
        guard enabled, isLoggedIn, !isTheatreVisible, !hasTextInputFocus else { return false }
        let timeout = Double(clampedTimeout(timeoutSeconds))
        return idleSeconds.isFinite && idleSeconds >= timeout
    }
}

/// 菜单栏空闲计时器：交互只写锁保护的非观察 `lastActivity`（零 SwiftUI 重绘、零每事件建 Task），
/// 单个计时任务睡到「最近活动 + 超时」才检查一次；期间有活动则在醒来后按剩余时长续睡。
public final class MenuBarIdleController: @unchecked Sendable {
    public typealias Now = @Sendable () -> Date
    public typealias Sleep = @Sendable (TimeInterval) async throws -> Void
    public typealias WakeDecision = @MainActor () -> Bool

    private let lock = NSLock()
    private var storedLastActivity: Date
    private var storedToken: UInt64 = 0
    private var storedTask: Task<Void, Never>?
    private let now: Now
    private let sleep: Sleep

    public init(
        now: @escaping Now = { Date() },
        sleep: @escaping Sleep = { seconds in
            try await Task.sleep(for: .seconds(seconds))
        }
    ) {
        self.now = now
        self.sleep = sleep
        self.storedLastActivity = now()
    }

    /// 最近一次真实交互时间（线程安全；菜单栏事件监听回调可同步写入，无需 `Task`）。
    public var lastActivity: Date {
        lock.lock()
        defer { lock.unlock() }
        return storedLastActivity
    }

    public func recordActivity(at date: Date? = nil) {
        let value = date ?? now()
        lock.lock()
        storedLastActivity = value
        lock.unlock()
    }

    public var isArmed: Bool {
        lock.lock()
        defer { lock.unlock() }
        return storedTask != nil
    }

    /// 启动/重建计时。`onWake` 仅在空闲达到 `timeoutSeconds` 后被调用：
    /// 返回 `true` 表示条件未满足但需稍后复查（如输入框仍有焦点），按 1 秒间隔重查；
    /// 返回 `false` 表示已进入剧场或无需继续等待，计时结束。
    @MainActor
    public func arm(timeoutSeconds: Int, onWake: @escaping WakeDecision) {
        let currentToken = nextToken(cancelPrevious: true)
        let timeout = MenuBarIdlePolicy.clampedTimeout(timeoutSeconds)
        let sleepFn = sleep
        let task = Task { @MainActor [weak self] in
            while !Task.isCancelled {
                let remaining: TimeInterval
                do {
                    // 只在计算剩余时长时短暂强持有 controller，跨 `await` 不持强引用，
                    // 避免 controller -> task -> controller 的临时环延迟 deinit。
                    guard let controller = self, controller.isCurrent(currentToken) else { return }
                    remaining = MenuBarIdlePolicy.remainingSeconds(
                        lastActivity: controller.lastActivity,
                        now: controller.now(),
                        timeoutSeconds: timeout
                    )
                }
                if remaining > 0 {
                    do {
                        try await sleepFn(remaining)
                    } catch {
                        return
                    }
                    if Task.isCancelled { return }
                    continue
                }
                if onWake() {
                    do {
                        try await sleepFn(1)
                    } catch {
                        return
                    }
                    if Task.isCancelled { return }
                    continue
                }
                self?.finish(token: currentToken)
                return
            }
        }
        lock.lock()
        if storedToken == currentToken {
            storedTask = task
        }
        lock.unlock()
    }

    public func stop() {
        lock.lock()
        storedToken &+= 1
        storedTask?.cancel()
        storedTask = nil
        lock.unlock()
    }

    private func nextToken(cancelPrevious: Bool) -> UInt64 {
        lock.lock()
        defer { lock.unlock() }
        storedToken &+= 1
        if cancelPrevious {
            storedTask?.cancel()
            storedTask = nil
        }
        return storedToken
    }

    private func isCurrent(_ token: UInt64) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return storedToken == token
    }

    private func finish(token: UInt64) {
        lock.lock()
        if storedToken == token { storedTask = nil }
        lock.unlock()
    }

    deinit {
        storedTask?.cancel()
    }
}

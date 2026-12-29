import Foundation
import XCTest

/// MAC-30：隐藏 `WKWebView` 休眠 / 恢复状态机单测。
/// 全部由可手动推进的假时钟 + 闭包 spy 驱动：无 App 宿主、无真实等待、不触碰系统内存压力源。
@MainActor
private final class ManualWebLifecycleClock {
    private struct PendingTimer {
        let fireAt: TimeInterval
        let handler: @MainActor @Sendable () -> Void
    }

    private(set) var now: TimeInterval = 0
    private(set) var scheduledDelays: [TimeInterval] = []
    private(set) var cancelCount = 0
    private var nextRawToken: UInt64 = 0
    private var pending: [UInt64: PendingTimer] = [:]
    private var memoryPressureHandlers: [@MainActor @Sendable () -> Void] = []

    var lastScheduledDelay: TimeInterval? { scheduledDelays.last }
    var hasMemoryPressureSubscriber: Bool { !memoryPressureHandlers.isEmpty }

    func makeClock() -> WebLifecycleClock {
        WebLifecycleClock(
            now: { [self] in self.now },
            scheduleTimer: { [self] delay, handler in
                self.scheduleTimer(after: delay, handler: handler)
            },
            cancelTimer: { [self] token in self.cancelTimer(token) },
            subscribeMemoryPressure: { [self] handler in self.subscribeMemoryPressure(handler) }
        )
    }

    func scheduleTimer(
        after delay: TimeInterval,
        handler: @escaping @MainActor @Sendable () -> Void
    ) -> WebLifecycleToken {
        nextRawToken &+= 1
        let token = WebLifecycleToken(rawValue: nextRawToken)
        scheduledDelays.append(delay)
        pending[token.rawValue] = PendingTimer(fireAt: now + delay, handler: handler)
        return token
    }

    func cancelTimer(_ token: WebLifecycleToken) {
        cancelCount += 1
        pending.removeValue(forKey: token.rawValue)
    }

    func subscribeMemoryPressure(
        _ handler: @escaping @MainActor @Sendable () -> Void
    ) -> WebLifecycleToken? {
        memoryPressureHandlers.append(handler)
        return WebLifecycleToken(rawValue: 0)
    }

    /// 推进假时钟并触发所有到点的计时器（含期间新排程的计时器）。
    func advance(by interval: TimeInterval) {
        now += interval
        fireDueTimers()
    }

    /// 模拟系统内存压力 warning / critical 事件。
    func triggerMemoryPressure() {
        for handler in memoryPressureHandlers { handler() }
    }

    private func fireDueTimers() {
        while let next = pending
            .filter({ $0.value.fireAt <= now + 0.000_001 })
            .min(by: { ($0.value.fireAt, $0.key) < ($1.value.fireAt, $1.key) }) {
            pending.removeValue(forKey: next.key)
            next.value.handler()
        }
    }
}

@MainActor
private final class WebLifecycleSpy {
    var hibernateCount = 0
    var probeRequestCount = 0
    var pageURL: URL?
    var hibernatedPathAtCallback: String?
}

@MainActor
final class WebLifecycleHibernationTests: XCTestCase {
    private let webURL = URL(string: "https://h1.test")!
    private let caseURL = URL(string: "https://h1.test/cases/515?tab=doc#section-2")!

    private func makeController(
        clock: ManualWebLifecycleClock,
        spy: WebLifecycleSpy
    ) -> WebLifecycleController {
        WebLifecycleController(
            webURL: webURL,
            clock: clock.makeClock(),
            currentPageURL: { spy.pageURL },
            onHibernate: { spy.hibernateCount += 1 },
            onDirtyProbeRequest: { _ in spy.probeRequestCount += 1 }
        )
    }

    // MARK: - 时间窗口

    func testDoesNotHibernateBeforeFiveMinuteWindow() {
        let clock = ManualWebLifecycleClock()
        let spy = WebLifecycleSpy()
        spy.pageURL = caseURL
        let controller = makeController(clock: clock, spy: spy)
        XCTAssertTrue(clock.hasMemoryPressureSubscriber, "初始化应订阅系统内存压力源（warning/critical）")

        controller.noteWebVisibilityChanged(isVisible: true)
        controller.noteWebVisibilityChanged(isVisible: false)
        XCTAssertFalse(controller.isWebVisible)
        XCTAssertTrue(controller.hasActiveWebSession)
        XCTAssertEqual(controller.pendingHibernationReason, .idleTimeout)
        XCTAssertEqual(clock.lastScheduledDelay, 300, "非 Web 可见窗口默认 5 分钟（300 秒）")
        controller.noteDirtyProbe(true)

        clock.advance(by: 299)
        XCTAssertFalse(controller.isHibernated, "未满 5 分钟不得休眠")
        XCTAssertEqual(spy.hibernateCount, 0)
        XCTAssertNil(controller.hibernatedPath)
        XCTAssertEqual(controller.pendingHibernationReason, .idleTimeout)

        clock.advance(by: 1)
        XCTAssertTrue(controller.isHibernated, "满 5 分钟且无下载、探针干净应休眠")
        XCTAssertEqual(spy.hibernateCount, 1)
    }

    func testHibernatesAtFiveMinutesCapturesPathAndFiresCallback() {
        let clock = ManualWebLifecycleClock()
        let spy = WebLifecycleSpy()
        spy.pageURL = caseURL
        let controller = makeController(clock: clock, spy: spy)
        controller.onHibernate = { [weak controller] in
            spy.hibernatedPathAtCallback = controller?.hibernatedPath
            spy.hibernateCount += 1
        }

        controller.noteWebVisibilityChanged(isVisible: true)
        controller.noteWebVisibilityChanged(isVisible: false)
        controller.noteDirtyProbe(true)
        clock.advance(by: 300)

        XCTAssertTrue(controller.isHibernated)
        XCTAssertFalse(controller.hasActiveWebSession)
        XCTAssertNil(controller.pendingHibernationReason)
        XCTAssertEqual(controller.hibernatedPath, "/cases/515?tab=doc", "保存同源相对路径含 query，丢弃 fragment")
        XCTAssertEqual(spy.hibernatedPathAtCallback, "/cases/515?tab=doc", "onHibernate 触发时 hibernatedPath 已就绪")
        XCTAssertEqual(spy.hibernateCount, 1)
    }

    func testRepeatedNonVisibleReportsKeepOriginalWindow() {
        let clock = ManualWebLifecycleClock()
        let spy = WebLifecycleSpy()
        let controller = makeController(clock: clock, spy: spy)
        controller.noteWebVisibilityChanged(isVisible: true)
        controller.noteWebVisibilityChanged(isVisible: false)
        clock.advance(by: 200)

        // 壳层重复汇报非可见 / 下载数未变：不得把 5 分钟窗口重新起算。
        controller.noteWebVisibilityChanged(isVisible: false)
        controller.noteDownloadsChanged(0)
        XCTAssertEqual(clock.scheduledDelays, [300], "重复汇报不得重排倒计时")

        controller.noteDirtyProbe(true)
        clock.advance(by: 100)
        XCTAssertTrue(controller.isHibernated)
        XCTAssertEqual(spy.hibernateCount, 1)
    }

    // MARK: - 下载条件

    func testActiveDownloadBlocksHibernationUntilDroppedToZero() {
        let clock = ManualWebLifecycleClock()
        let spy = WebLifecycleSpy()
        spy.pageURL = caseURL
        let controller = makeController(clock: clock, spy: spy)
        controller.noteWebVisibilityChanged(isVisible: true)
        controller.noteWebVisibilityChanged(isVisible: false)
        controller.noteDirtyProbe(true)
        controller.noteDownloadsChanged(1)

        clock.advance(by: 300)
        XCTAssertFalse(controller.isHibernated, "有活动下载时不得休眠")
        XCTAssertEqual(spy.hibernateCount, 0)
        XCTAssertEqual(controller.pendingHibernationReason, .idleTimeout)

        controller.noteDirtyProbe(true)
        XCTAssertFalse(controller.isHibernated, "下载未归零前探针干净也不休眠")

        controller.noteDownloadsChanged(0)
        XCTAssertFalse(controller.isHibernated, "下载归零后须重新探针确认")
        XCTAssertEqual(spy.probeRequestCount, 1, "下载归零后应请求壳层执行 JS 探针")
        XCTAssertEqual(clock.lastScheduledDelay, 30, "未获探针确认时按复探间隔重试")

        controller.noteDirtyProbe(true)
        XCTAssertTrue(controller.isHibernated)
        XCTAssertEqual(spy.hibernateCount, 1)
        XCTAssertEqual(controller.hibernatedPath, "/cases/515?tab=doc")
    }

    // MARK: - JS 探针条件

    func testDelayedCleanReplyCannotHibernateANewHiddenPage() {
        let clock = ManualWebLifecycleClock()
        let controller = makeController(clock: clock, spy: WebLifecycleSpy())
        var replies: [WebLifecycleController.ProbeReply] = []
        controller.onDirtyProbeRequest = { replies.append($0) }
        controller.noteWebVisibilityChanged(isVisible: true)
        controller.noteWebVisibilityChanged(isVisible: false)
        clock.advance(by: 300)
        guard replies.count == 1 else { return XCTFail("旧页面应请求一次探针") }
        controller.noteWebVisibilityChanged(isVisible: true)
        controller.noteWebVisibilityChanged(isVisible: false)
        replies[0](true)
        clock.advance(by: 300)
        XCTAssertFalse(controller.isHibernated)
        guard replies.count == 2 else { return XCTFail("新页面必须独立确认") }
        replies[1](true)
        XCTAssertTrue(controller.isHibernated)
    }

    func testRetryAndDownloadInvalidateOutstandingProbes() {
        let clock = ManualWebLifecycleClock()
        let controller = makeController(clock: clock, spy: WebLifecycleSpy())
        var replies: [WebLifecycleController.ProbeReply] = []
        controller.onDirtyProbeRequest = { replies.append($0) }
        controller.noteWebVisibilityChanged(isVisible: true)
        controller.noteWebVisibilityChanged(isVisible: false)
        clock.advance(by: 300)
        clock.advance(by: 30)
        controller.noteDownloadsChanged(1)
        controller.noteDownloadsChanged(0)
        guard replies.count == 3 else { return XCTFail("超时和下载完成都应重新探测") }
        replies[0](true)
        replies[1](true)
        XCTAssertFalse(controller.isHibernated)
        replies[2](false)
        XCTAssertFalse(controller.isHibernated)
        controller.reset()
        clock.advance(by: 600)
        XCTAssertEqual(replies.count, 3)
    }

    func testDirtyProbeBlocksHibernationAndRetriesProbe() {
        let clock = ManualWebLifecycleClock()
        let spy = WebLifecycleSpy()
        let controller = makeController(clock: clock, spy: spy)
        controller.noteWebVisibilityChanged(isVisible: true)
        controller.noteWebVisibilityChanged(isVisible: false)
        controller.noteDirtyProbe(false)

        clock.advance(by: 300)
        XCTAssertFalse(controller.isHibernated, "探针判脏（未提交表单 / OnlyOffice）时不得休眠")
        XCTAssertEqual(spy.hibernateCount, 0)
        XCTAssertEqual(spy.probeRequestCount, 1, "到点仍不干净应请求壳层重新执行 JS 探针")
        XCTAssertEqual(controller.pendingHibernationReason, .idleTimeout)
        XCTAssertEqual(clock.lastScheduledDelay, 30)

        clock.advance(by: 30)
        XCTAssertFalse(controller.isHibernated)
        XCTAssertEqual(spy.probeRequestCount, 2, "复探间隔到期后再次请求探针")

        controller.noteDirtyProbe(true)
        XCTAssertTrue(controller.isHibernated)
        XCTAssertEqual(spy.hibernateCount, 1)
    }

    // MARK: - 内存压力缩短窗口

    func testMemoryPressureShortensPendingWindowToThirtySeconds() {
        let clock = ManualWebLifecycleClock()
        let spy = WebLifecycleSpy()
        spy.pageURL = caseURL
        let controller = makeController(clock: clock, spy: spy)
        controller.noteWebVisibilityChanged(isVisible: true)
        controller.noteWebVisibilityChanged(isVisible: false)
        XCTAssertEqual(clock.lastScheduledDelay, 300)

        clock.advance(by: 10)
        clock.triggerMemoryPressure()
        XCTAssertEqual(controller.pendingHibernationReason, .memoryPressure, "内存压力下原因切为 memoryPressure")
        XCTAssertEqual(clock.lastScheduledDelay, 20, "已不可见 10 秒：30 秒阈值下剩余 20 秒")
        XCTAssertGreaterThanOrEqual(clock.cancelCount, 1, "缩短阈值应取消原 5 分钟计时器并重新调度")

        controller.noteDirtyProbe(true)
        clock.advance(by: 19)
        XCTAssertFalse(controller.isHibernated)
        clock.advance(by: 1)
        XCTAssertTrue(controller.isHibernated)
        XCTAssertEqual(spy.hibernateCount, 1)
    }

    func testMemoryPressureAfterThresholdHibernatesOnCleanProbe() {
        let clock = ManualWebLifecycleClock()
        let spy = WebLifecycleSpy()
        spy.pageURL = caseURL
        let controller = makeController(clock: clock, spy: spy)
        controller.noteWebVisibilityChanged(isVisible: true)
        controller.noteWebVisibilityChanged(isVisible: false)

        clock.advance(by: 45)
        clock.triggerMemoryPressure()
        XCTAssertFalse(controller.isHibernated)
        XCTAssertEqual(controller.pendingHibernationReason, .memoryPressure)
        XCTAssertEqual(spy.probeRequestCount, 1, "已超过 30 秒阈值：立即请求 JS 探针")

        controller.noteDirtyProbe(true)
        XCTAssertTrue(controller.isHibernated, "探针干净后立即休眠，无需等满 5 分钟")
        XCTAssertEqual(spy.hibernateCount, 1)
        XCTAssertEqual(controller.hibernatedPath, "/cases/515?tab=doc")
    }

    // MARK: - 可见性取消与恢复

    func testWindowLocalRecoveryDoesNotNavigateOtherWindowsOrOverrideNewRequests() {
        let original = (id: UUID(), path: "/projects/7")
        let next = (id: UUID(), path: "/cases/9")
        var primary = WebWindowState()
        primary.mountedGeneration = 1
        var secondary = primary
        secondary.hibernate(path: "/cases/515?tab=doc", requestID: original.id)
        XCTAssertNil(secondary.mountedGeneration)
        XCTAssertEqual(primary.mountedGeneration, 1)
        XCTAssertEqual(primary.navigationRequest(original, generation: 1)?.id, original.id)
        secondary.mountedGeneration = 1
        let restored = secondary.navigationRequest(original, generation: 1)
        XCTAssertEqual(restored?.path, "/cases/515?tab=doc")
        XCTAssertEqual(secondary.navigationRequest(original, generation: 1)?.id, restored?.id)
        XCTAssertEqual(secondary.navigationRequest(next, generation: 1)?.id, next.id)
        XCTAssertNil(secondary.navigationRequest(nil, generation: 2))
        secondary.hibernate(path: nil, requestID: next.id)
        XCTAssertNil(secondary.navigationRequest(next, generation: 1), "不能回放上一次已消费的深链")
    }

    func testReturningToVisibleCancelsPendingHibernation() {
        let clock = ManualWebLifecycleClock()
        let spy = WebLifecycleSpy()
        let controller = makeController(clock: clock, spy: spy)
        controller.noteWebVisibilityChanged(isVisible: true)
        controller.noteWebVisibilityChanged(isVisible: false)
        clock.advance(by: 100)
        XCTAssertEqual(controller.pendingHibernationReason, .idleTimeout)
        let cancelsBeforeReturn = clock.cancelCount

        controller.noteWebVisibilityChanged(isVisible: true)
        XCTAssertTrue(controller.isWebVisible)
        XCTAssertNil(controller.pendingHibernationReason, "回到 Web 可见态立即取消待休眠")
        XCTAssertGreaterThan(clock.cancelCount, cancelsBeforeReturn)
        clock.advance(by: 500)
        XCTAssertFalse(controller.isHibernated)
        XCTAssertEqual(spy.hibernateCount, 0)

        // 再次切回 Bot：重新起算完整 5 分钟窗口。
        controller.noteWebVisibilityChanged(isVisible: false)
        XCTAssertEqual(controller.pendingHibernationReason, .idleTimeout)
        XCTAssertEqual(clock.lastScheduledDelay, 300)
        controller.noteDirtyProbe(true)
        clock.advance(by: 299)
        XCTAssertFalse(controller.isHibernated)
        clock.advance(by: 1)
        XCTAssertTrue(controller.isHibernated)
        XCTAssertEqual(spy.hibernateCount, 1)
    }

    func testCancelPendingHibernationRestartsWindowOnNextEvaluate() {
        let clock = ManualWebLifecycleClock()
        let spy = WebLifecycleSpy()
        spy.pageURL = caseURL
        let controller = makeController(clock: clock, spy: spy)
        controller.noteWebVisibilityChanged(isVisible: true)
        controller.noteWebVisibilityChanged(isVisible: false)
        clock.advance(by: 120)

        controller.cancelPendingHibernation()
        XCTAssertNil(controller.pendingHibernationReason)
        clock.advance(by: 400)
        XCTAssertFalse(controller.isHibernated, "取消后原计时器不得触发休眠")

        controller.evaluate()
        XCTAssertEqual(controller.pendingHibernationReason, .idleTimeout)
        XCTAssertEqual(clock.lastScheduledDelay, 300, "显式 evaluate 从零起算完整 5 分钟")
        controller.noteDirtyProbe(true)
        clock.advance(by: 299)
        XCTAssertFalse(controller.isHibernated)
        clock.advance(by: 1)
        XCTAssertTrue(controller.isHibernated)
        XCTAssertEqual(spy.hibernateCount, 1)
    }

    func testConsumeHibernatedPathRestoresOnceAndAllowsNextCycle() {
        let clock = ManualWebLifecycleClock()
        let spy = WebLifecycleSpy()
        spy.pageURL = caseURL
        let controller = makeController(clock: clock, spy: spy)
        controller.noteWebVisibilityChanged(isVisible: true)
        controller.noteWebVisibilityChanged(isVisible: false)
        controller.noteDirtyProbe(true)
        clock.advance(by: 300)
        XCTAssertTrue(controller.isHibernated)
        XCTAssertEqual(controller.hibernatedPath, "/cases/515?tab=doc")

        let restored = controller.consumeHibernatedPath()
        XCTAssertEqual(restored, "/cases/515?tab=doc")
        XCTAssertNil(controller.hibernatedPath, "消费后清空恢复路径")
        XCTAssertFalse(controller.isHibernated)
        XCTAssertNil(controller.consumeHibernatedPath(), "恢复路径只消费一次")

        // 恢复后重新可见并再次切回 Bot：可进入下一轮休眠。
        controller.noteWebVisibilityChanged(isVisible: true)
        XCTAssertTrue(controller.isWebVisible)
        controller.noteWebVisibilityChanged(isVisible: false)
        controller.noteDirtyProbe(true)
        clock.advance(by: 300)
        XCTAssertTrue(controller.isHibernated)
        XCTAssertEqual(controller.hibernatedPath, "/cases/515?tab=doc")
        XCTAssertEqual(spy.hibernateCount, 2)
    }

    // MARK: - 退登 / 切账号重置

    func testResetClearsHibernatedPathAndPendingHibernation() {
        let clock = ManualWebLifecycleClock()
        let spy = WebLifecycleSpy()
        spy.pageURL = caseURL
        let controller = makeController(clock: clock, spy: spy)
        controller.noteWebVisibilityChanged(isVisible: true)
        controller.noteWebVisibilityChanged(isVisible: false)
        controller.noteDirtyProbe(true)
        clock.advance(by: 300)
        XCTAssertTrue(controller.isHibernated)
        XCTAssertNotNil(controller.hibernatedPath)

        controller.reset()
        XCTAssertNil(controller.hibernatedPath, "退登/切账号必须清空恢复路径")
        XCTAssertFalse(controller.isHibernated)
        XCTAssertFalse(controller.isWebVisible)
        XCTAssertFalse(controller.hasActiveWebSession)
        XCTAssertNil(controller.pendingHibernationReason)
        clock.advance(by: 600)
        XCTAssertEqual(spy.hibernateCount, 1, "reset 后时间流逝不得触发休眠")

        // 倒计时进行中 reset：取消计时并清零，原计时器不得再触发休眠。
        controller.noteWebVisibilityChanged(isVisible: true)
        controller.noteWebVisibilityChanged(isVisible: false)
        XCTAssertEqual(controller.pendingHibernationReason, .idleTimeout)
        controller.reset()
        XCTAssertNil(controller.pendingHibernationReason)
        controller.noteDirtyProbe(true)
        clock.advance(by: 600)
        XCTAssertFalse(controller.isHibernated)
        XCTAssertEqual(spy.hibernateCount, 1)
    }

    // MARK: - 同源相对路径安全

    private func relativePath(_ raw: String) -> String? {
        WebLifecycleController.sameOriginRelativePath(for: URL(string: raw)!, relativeTo: webURL)
    }

    func testSameOriginRelativePathSanitization() {
        XCTAssertEqual(relativePath("https://h1.test/cases/515?tab=doc#section-2"), "/cases/515?tab=doc")
        XCTAssertEqual(relativePath("https://h1.test"), "/")
        XCTAssertEqual(relativePath("https://h1.test:443/cases/515"), "/cases/515", "默认端口与无端口等价同源")
        XCTAssertNil(relativePath("https://evil.test/cases/515"), "跨 host 不得保存为恢复路径")
        XCTAssertNil(relativePath("https://h1.test:8443/cases/515"), "跨端口不得保存为恢复路径")
        XCTAssertNil(relativePath("http://h1.test/cases/515"), "跨 scheme 不得保存为恢复路径")
        XCTAssertNil(relativePath("https://h1.test//evil.test/cases"), "协议相对 //host 路径不得保存")
        XCTAssertNil(relativePath("https://h1.test/cases/../admin"), "含 .. 段路径不得保存")
        XCTAssertNil(relativePath("https://" + "user" + "@h1.test/cases/515"), "带 userinfo 的 URL 不得保存（虚构域名）")
        XCTAssertNil(relativePath("javascript:alert(1)"), "非 http/https scheme 不得保存")
    }

    func testHibernationDropsForeignOriginPathButStillFreesWebView() {
        let clock = ManualWebLifecycleClock()
        let spy = WebLifecycleSpy()
        spy.pageURL = URL(string: "https://other.test/cases/515?tab=doc")!
        let controller = makeController(clock: clock, spy: spy)
        controller.noteWebVisibilityChanged(isVisible: true)
        controller.noteWebVisibilityChanged(isVisible: false)
        controller.noteDirtyProbe(true)
        clock.advance(by: 300)

        XCTAssertTrue(controller.isHibernated)
        XCTAssertEqual(spy.hibernateCount, 1, "跨源页面仍应休眠释放内存")
        XCTAssertNil(controller.hibernatedPath, "跨源 URL 不得存入恢复路径（恢复回 Web 根入口）")
        XCTAssertNil(controller.consumeHibernatedPath())
    }
}

import Foundation
import XCTest
@testable import FachuanKit

@MainActor
final class MenuBarRefreshTests: XCTestCase {
    func testOpeningAndRetryingEachTabFetchEachBadgeOnce() async {
        for tab in MenuBarTab.allCases {
            let api = MockMenuBarDomainAPI()
            let store = MenuBarWorkbenchStore(api: api)
            store.selectedTab = tab
            await store.loadInitial()
            let initial = await api.calls
            assertSingleBadgePass(initial)
            XCTAssertEqual(initial.count, tab == .inbox ? 5 : 6)

            await api.clearCalls()
            _ = await store.retryLastFailure()
            let retry = await api.calls
            assertSingleBadgePass(retry)
            XCTAssertEqual(retry.count, initial.count)
        }
    }

    func testSilentFinanceRefreshSkipsListsWhenInspectingAnItem() async {
        let api = MockMenuBarDomainAPI()
        let store = MenuBarWorkbenchStore(api: api)
        store.selectedTab = .finance
        await store.silentRefresh()
        let full = await api.calls
        assertSingleBadgePass(full)
        XCTAssertEqual(full.count, 6)

        await api.clearCalls()
        store.selectFinanceItem(.payment(42))
        await store.silentRefresh()
        let badges = await api.calls
        assertSingleBadgePass(badges)
        XCTAssertEqual(badges.count, 4)
        XCTAssertEqual(store.financeSelection, .payment(42))

        await api.clearCalls()
        store.pauseForHidden()
        await store.loadInitial()
        await store.silentRefresh()
        let hidden = await api.calls
        XCTAssertTrue(hidden.isEmpty)
    }

    func testFailedCountsPreserveListFallbackAndFinanceFeedback() async {
        let api = MockMenuBarDomainAPI()
        await api.failCounts()
        let row = CourtSmsItem(id: 1, content: "测试", receivedAt: "", status: "pending_manual")
        await api.setCourtSmsPage(CourtSmsPage(items: [row], count: 40))
        let store = MenuBarWorkbenchStore(api: api)
        await store.loadInitial()
        XCTAssertEqual(store.courtSmsManualCount, 1)
        let calls = await api.calls
        XCTAssertEqual(calls.filter { $0 == .fetchCourtSmsCaseOptions }.count, 1)
        XCTAssertNil(store.lastError)

        store.selectedTab = .finance
        store.paymentPendingCount = 9
        await store.loadInitial()
        XCTAssertEqual(store.paymentPendingCount, 9)
        XCTAssertNotNil(store.lastError)
    }

    func testLateResponsesAfterAccountChangeLockHideOrCancellationAreIgnored() async {
        enum Interruption: CaseIterable { case account, lock, hide, cancellation }
        for interruption in Interruption.allCases {
            let api = HeldMenuBarAPI()
            let store = MenuBarWorkbenchStore(api: api)
            let initial = Task { await store.loadInitial() }
            await api.waitForParallelRequests()
            switch interruption {
            case .account: store.invalidate()
            case .lock: store.clearSensitiveContentForPrivacyShield()
            case .hide: store.pauseForHidden()
            case .cancellation: initial.cancel()
            }
            await api.release()
            await initial.value
            XCTAssertEqual(store.counts.total, 0)
            XCTAssertNil(store.courtSmsCapability)
            XCTAssertTrue(store.courtSmsItems.isEmpty)
            XCTAssertFalse(store.isLoadingCourtSms)
            XCTAssertFalse(store.isLoadingCourtSmsCapability)
            XCTAssertFalse(store.isRefreshingCounts)
        }
    }

    func testSwitchingTabsKeepsNewerCountsAndDropsOldContent() async {
        let api = HeldMenuBarAPI()
        let store = MenuBarWorkbenchStore(api: api)
        let initial = Task { await store.loadInitial() }
        await api.waitForParallelRequests()
        await store.selectTab(.inbox)
        await api.release()
        await initial.value
        XCTAssertEqual(store.inboxCounts.unread, 2)
        XCTAssertEqual(store.courtSmsManualCount, 9)
        XCTAssertNil(store.courtSmsCapability)
        XCTAssertTrue(store.courtSmsItems.isEmpty)
        XCTAssertFalse(store.isLoadingCourtSms)
    }

    func testLeavingFinanceKeepsItsCountsButNotItsListError() async {
        let api = HeldMenuBarAPI()
        let store = MenuBarWorkbenchStore(api: api)
        store.selectedTab = .finance
        let initial = Task { await store.loadInitial() }
        await api.waitForParallelRequests(expected: 3)
        await store.selectTab(.inbox)
        await api.release()
        await initial.value
        XCTAssertEqual(store.financePendingCount, 10)
        XCTAssertNil(store.lastError)
        XCTAssertFalse(store.isLoadingFinance)
    }

    private func assertSingleBadgePass(_ calls: [MockMenuBarDomainAPI.Call]) {
        let counts: [MockMenuBarDomainAPI.Call] = [
            .fetchCourtSmsPendingManualCount,
            .fetchInboxCounts(sourceType: MenuBarInboxSourceFilter.all.sourceTypeParam),
            .fetchPaymentIntakeCount, .fetchInvoiceIntakeCount,
        ]
        for count in counts { XCTAssertEqual(calls.filter { $0 == count }.count, 1) }
    }
}

private extension MockMenuBarDomainAPI {
    func failCounts() {
        pendingManualCountError = .network("短信计数失败")
        paymentIntakeCountError = .network("财务计数失败")
    }
}

/// 挂起响应，验证首批请求同时在途。故意忽略取消，模拟迟到回包。
private actor HeldMenuBarAPI: MenuBarDomainAPI {
    private var pending: [CheckedContinuation<Void, Never>] = []
    private var released = false
    private var inboxRequests = 0

    private func hold() async {
        guard !released else { return }
        await withCheckedContinuation { pending.append($0) }
    }

    func waitForParallelRequests(expected: Int = 5) async {
        let deadline = ContinuousClock.now + .seconds(3)
        while pending.count < expected || inboxRequests == 0 {
            guard ContinuousClock.now < deadline else { XCTFail("首批角标、能力和列表未并发"); return }
            await Task.yield()
        }
    }

    func release() {
        released = true
        for waiter in pending { waiter.resume() }
        pending.removeAll()
    }

    func fetchCourtSmsCapability() async throws -> CourtSmsCollectCapability {
        await hold()
        return CourtSmsCollectCapability(mode: "api")
    }

    func fetchCourtSmsList(page: Int, pageSize: Int) async throws -> CourtSmsPage {
        await hold()
        let row = CourtSmsItem(id: 1, content: "测试", receivedAt: "", status: "completed")
        return CourtSmsPage(items: [row], count: 1)
    }

    func fetchCourtSmsPendingManualCount() async throws -> Int {
        await hold()
        return 9
    }

    func fetchPaymentIntakeCount() async throws -> Int {
        await hold()
        return 7
    }

    func fetchInvoiceIntakeCount() async throws -> Int {
        await hold()
        return 3
    }

    func fetchInboxCounts(sourceType: String) async throws -> InboxCounts {
        inboxRequests += 1
        return InboxCounts(total: 10, unread: inboxRequests)
    }

    func fetchInboxMessages(
        sourceType: String, unreadOnly: Bool, search: String?, limit: Int, cursor: String?
    ) async throws -> [InboxMessageRow] { [] }
}

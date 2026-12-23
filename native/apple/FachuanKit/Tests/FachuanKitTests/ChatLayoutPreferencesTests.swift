import XCTest
@testable import FachuanKit

final class ChatLayoutPreferencesTests: XCTestCase {
    private var suiteName = ""
    private var defaults: UserDefaults!

    override func setUp() {
        super.setUp()
        suiteName = "chat-layout-tests-\(UUID().uuidString)"
        defaults = UserDefaults(suiteName: suiteName)
    }

    override func tearDown() {
        defaults.removePersistentDomain(forName: suiteName)
        defaults = nil
        super.tearDown()
    }

    func testSanitizedClampsOutOfRangeAndFallsBackForNonFinite() {
        let policy = ChatLayoutPolicy.default
        let dirty = ChatLayoutPreferences(
            sidebarWidth: .nan,
            sidebarVisible: true,
            inspectorWidth: 99_999,
            inspectorOpen: true
        )
        let clean = dirty.sanitized(policy: policy)
        XCTAssertEqual(clean.sidebarWidth, policy.sidebarIdealWidth, "NaN 回落 ideal")
        XCTAssertEqual(clean.inspectorWidth, policy.inspectorMaximumWidth, "超大值 clamp 到 max")
        XCTAssertTrue(clean.inspectorOpen)

        let negative = ChatLayoutPreferences(
            sidebarWidth: -10, sidebarVisible: false,
            inspectorWidth: .infinity, inspectorOpen: false
        ).sanitized(policy: policy)
        XCTAssertEqual(negative.sidebarWidth, policy.sidebarMinimumWidth)
        XCTAssertEqual(negative.inspectorWidth, policy.inspectorIdealWidth)
        XCTAssertFalse(negative.sidebarVisible)
    }

    func testStoreRoundTripsAndIsolatesByAccountAndRole() {
        let store = ChatLayoutPreferencesStore(defaults: defaults)
        let accountA = String(repeating: "a", count: 64)
        let accountB = String(repeating: "b", count: 64)

        var main = ChatLayoutPreferences.default
        main.sidebarWidth = 320
        main.inspectorWidth = 420
        main.inspectorOpen = true
        store.save(main, accountIdentifier: accountA, role: .main)

        var secondary = ChatLayoutPreferences.default
        secondary.sidebarWidth = 288
        store.save(secondary, accountIdentifier: accountA, role: .secondaryBot)

        let loadedMain = store.load(accountIdentifier: accountA, role: .main)
        let loadedSecondary = store.load(accountIdentifier: accountA, role: .secondaryBot)
        let loadedOtherAccount = store.load(accountIdentifier: accountB, role: .main)

        XCTAssertEqual(loadedMain, main)
        XCTAssertEqual(loadedSecondary, secondary)
        XCTAssertEqual(loadedOtherAccount.sidebarWidth, ChatLayoutPolicy.default.sidebarIdealWidth)
        XCTAssertEqual(store.storageKey(accountIdentifier: accountA, role: .main),
                       "chatLayout.v1.\(accountA).main")
    }

    func testCorruptStoredDataFallsBackToDefault() {
        let store = ChatLayoutPreferencesStore(defaults: defaults)
        let key = store.storageKey(accountIdentifier: "acct-x", role: .main)
        defaults.set(Data("not json".utf8), forKey: key)
        let loaded = store.load(accountIdentifier: "acct-x", role: .main)
        XCTAssertEqual(loaded, ChatLayoutPreferences.default)
    }

    func testSaveSanitizesBeforeWriting() {
        let store = ChatLayoutPreferencesStore(defaults: defaults)
        let huge = ChatLayoutPreferences(sidebarWidth: 5_000, sidebarVisible: true,
                                         inspectorWidth: 1, inspectorOpen: false)
        store.save(huge, accountIdentifier: "acct-y", role: .main)
        let loaded = store.load(accountIdentifier: "acct-y", role: .main)
        XCTAssertEqual(loaded.sidebarWidth, ChatLayoutPolicy.default.sidebarMaximumWidth)
        XCTAssertEqual(loaded.inspectorWidth, ChatLayoutPolicy.default.inspectorMinimumWidth)
    }
}

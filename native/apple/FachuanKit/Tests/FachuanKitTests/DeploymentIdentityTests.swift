import XCTest
@testable import FachuanKit

final class DeploymentIdentityTests: XCTestCase {
    private func deployment(_ raw: String) -> DeploymentIdentity? {
        DeploymentIdentity(apiURL: URL(string: raw)!)
    }

    private func plan(_ raw: String) -> DeploymentKeychainPlan {
        DeploymentIdentity.keychainPlan(apiURL: URL(string: raw)!)
    }

    func testNormalizationTable() {
        let prodVariant = deployment("https://APP.xlaw.top:443/api/v1/")
        XCTAssertEqual(prodVariant?.key, "https://app.xlaw.top/api/v1")
        XCTAssertEqual(prodVariant?.keychainAccount, "tokens")
        XCTAssertEqual(prodVariant?.isProduction, true)
        XCTAssertEqual(prodVariant?.origin, "https://app.xlaw.top")
        XCTAssertEqual(prodVariant?.path, "/api/v1/")

        let staging = deployment("https://staging.example.test/api/v1")
        XCTAssertEqual(staging?.key, "https://staging.example.test/api/v1")
        XCTAssertEqual(staging?.keychainAccount, "tokens:https://staging.example.test/api/v1")
        XCTAssertEqual(staging?.isProduction, false)
        XCTAssertEqual(deployment("https://staging.example.test/api/v1/")?.key, staging?.key)
        XCTAssertNotEqual(deployment("https://staging.example.test/api//v1")?.key, staging?.key)

        XCTAssertEqual(
            deployment("http://127.0.0.1:8002/api/v1")?.keychainAccount,
            "tokens:http://127.0.0.1:8002/api/v1"
        )
        XCTAssertEqual(deployment("http://127.0.0.1:8002/api/v1")?.isProduction, false)
    }

    func testFailClosedInvalidURLsNeverTouchProductionTokens() {
        let invalidURLs = [
            "staging.example.test/api/v1",
            "https://user:pass@staging.example.test/api/v1", // pragma: allowlist secret（测试凭据拒绝用例）
            "https://staging.example.test/api/v1?x=1",
            "https://staging.example.test/api/v1#f",
            "ftp://staging.example.test/api/v1",
        ]
        for raw in invalidURLs {
            let url = URL(string: raw)!
            XCTAssertNil(DeploymentIdentity(apiURL: url), raw)
            let plan = DeploymentIdentity.keychainPlan(apiURL: url)
            XCTAssertTrue(plan.account.hasPrefix("tokens:invalid:"), raw)
            XCTAssertTrue(plan.legacyAccounts.isEmpty, raw)
            XCTAssertNotEqual(plan.account, KeychainStore.defaultAccount, raw)
            XCTAssertFalse(plan.account.contains("pass"), raw)
        }
    }

    func testKeychainPlanForProductionVariantsAndLegacyFallback() {
        let canonical = plan("https://app.xlaw.top/api/v1")
        XCTAssertEqual(canonical.account, "tokens")
        XCTAssertEqual(canonical.legacyAccounts, [])

        let prodSlash = plan("https://app.xlaw.top/api/v1/")
        XCTAssertEqual(prodSlash.account, "tokens")
        XCTAssertEqual(prodSlash.legacyAccounts, ["tokens:https://app.xlaw.top/api/v1/"])

        let staging = plan("https://staging.example.test/api/v1")
        XCTAssertEqual(staging.account, "tokens:https://staging.example.test/api/v1")
        XCTAssertEqual(staging.legacyAccounts, [])

        let stagingSlash = plan("https://staging.example.test/api/v1/")
        XCTAssertEqual(stagingSlash.account, "tokens:https://staging.example.test/api/v1")
        XCTAssertEqual(stagingSlash.legacyAccounts, ["tokens:https://staging.example.test/api/v1/"])

        let local = plan("http://127.0.0.1:8002/api/v1")
        XCTAssertEqual(local.account, "tokens:http://127.0.0.1:8002/api/v1")
        XCTAssertEqual(local.legacyAccounts, [])
    }

    func testAccountNamespaceGoldenSHA256Unchanged() {
        let cases: [(raw: String, userID: Int, tenantID: String?, expected: String)] = [
            ("https://staging.example.test/api/v1/", 7, "t1",
             "864b61385ae40f273e89154889039753543fee501f50c9cd04e48cc2c6f03b10"), // pragma: allowlist secret
            ("https://app.xlaw.top/api/v1/", 7, nil,
             "287fedd1122923b0dec8372229f9be9f5e9bc249c76f35a671579fd9e1b64a87"), // pragma: allowlist secret
            ("http://127.0.0.1:8002/api/v1/", 7, nil,
             "b41b061d04e75fceddb9e5471b142311f92561dfb8cc39106b2929d452dc0148"), // pragma: allowlist secret
        ]
        for item in cases {
            let ns = AccountNamespace(apiURL: URL(string: item.raw)!, userID: item.userID, tenantID: item.tenantID)
            XCTAssertTrue(ns.isPersistent, item.raw)
            XCTAssertEqual(ns.identifier, item.expected, item.raw)
        }
        // 尾斜杠变体与 canonical 等价；重复斜杠不合并（与 StateDraftBookTests 既有语义一致）。
        XCTAssertEqual(
            AccountNamespace(apiURL: URL(string: "https://staging.example.test/api/v1")!, userID: 7, tenantID: "t1"),
            AccountNamespace(apiURL: URL(string: "https://staging.example.test/api/v1/")!, userID: 7, tenantID: "t1")
        )
        XCTAssertNotEqual(
            AccountNamespace(apiURL: URL(string: "https://staging.example.test/api//v1")!, userID: 7, tenantID: "t1"),
            AccountNamespace(apiURL: URL(string: "https://staging.example.test/api/v1")!, userID: 7, tenantID: "t1")
        )
        XCTAssertFalse(AccountNamespace(apiURL: URL(string: "https://staging.example.test/api/v1?x=1")!, userID: 7).isPersistent)
    }

    func testKeychainLegacyAccountReadsMigratesAndClearRemovesBoth() throws {
        let service = "top.xlaw.fachuan.tests.\(UUID().uuidString)"
        let legacyAccount = "tokens:https://staging.example.test/api/v1/"
        let primaryAccount = "tokens:https://staging.example.test/api/v1"
        let legacyStore = KeychainStore(service: service, account: legacyAccount)
        let primaryStore = KeychainStore(
            service: service,
            account: primaryAccount,
            legacyAccounts: [legacyAccount]
        )
        defer {
            legacyStore.clear()
            primaryStore.clear()
        }

        let tokens = TokenPair(access: "demo-access", refresh: "demo-refresh")
        try legacyStore.save(tokens)
        XCTAssertEqual(primaryStore.load(), tokens)

        // 命中 legacy 后迁移：primary 落盘、legacy 删除。
        XCTAssertNil(legacyStore.load())
        XCTAssertEqual(KeychainStore(service: service, account: primaryAccount).load(), tokens)

        // 登出 clear 必须覆盖 primary + legacy 双区，防止下次 load 从 legacy 读回（登出复活）。
        try legacyStore.save(tokens)
        primaryStore.clear()
        XCTAssertNil(KeychainStore(service: service, account: primaryAccount).load())
        XCTAssertNil(legacyStore.load())
    }
}

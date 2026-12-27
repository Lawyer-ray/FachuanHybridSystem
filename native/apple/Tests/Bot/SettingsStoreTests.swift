import XCTest
@testable import FachuanKit
import FachuanKitUI

/// `SettingsStore` 部署地址编辑行为：PR-8 M4 修订。
/// 契约：非法输入显式给出 `apiBaseURLIssue`，保留草稿输入，不改持久化值，不把生效地址切到默认（生产）。
@MainActor
final class SettingsStoreTests: XCTestCase {
    private func suite() -> UserDefaults {
        UserDefaults(suiteName: "settings-tests-\(UUID().uuidString)")!
    }

    private let storedKey = "fachuan.apiBaseURL"

    func testDefaultConfigurationResolvesWithoutIssue() {
        let defaults = suite()
        let settings = SettingsStore(defaults: defaults, environment: [:])
        XCTAssertNil(settings.apiBaseURLIssue)
        XCTAssertEqual(settings.apiBaseURL, SettingsStore.defaultAPIBaseURL)
        XCTAssertEqual(settings.apiBaseURLDraft, SettingsStore.defaultAPIBaseURL)
        XCTAssertEqual(settings.apiBaseURLValue?.absoluteString, SettingsStore.defaultAPIBaseURL)
    }

    func testInvalidDraftPreservesInputAndLastValidEffectiveURL() {
        let defaults = suite()
        let first = "https://first.example.test/api/v1"
        let settings = SettingsStore(defaults: defaults, environment: ["FACHUAN_API_BASE_URL": first])
        XCTAssertNil(settings.apiBaseURLIssue)
        XCTAssertEqual(settings.apiBaseURLValue?.absoluteString, first)

        let rejected = "http://192.168.1.5:8002/api/v1"
        settings.apiBaseURLDraft = rejected
        XCTAssertEqual(settings.apiBaseURLIssue, .plaintextHTTPNotAllowed)
        XCTAssertEqual(settings.apiBaseURLDraft, rejected, "被拒绝的输入必须原样留在输入框里")
        XCTAssertEqual(settings.apiBaseURL, first, "非法输入不得改写已提交地址")
        XCTAssertEqual(settings.apiBaseURLValue?.absoluteString, first, "生效地址不得跳到默认（生产）基址")
        XCTAssertEqual(settings.effectiveAPIBaseURLString, first)
        XCTAssertNil(defaults.string(forKey: storedKey), "环境变量覆盖值不写回 UserDefaults；非法草稿更不得写入")
    }

    func testValidDraftCommitsNormalizedValueAndInvalidDraftDoesNotUndoIt() {
        let defaults = suite()
        let settings = SettingsStore(defaults: defaults, environment: ["FACHUAN_API_BASE_URL": "https://first.example.test/api/v1"])
        let second = "https://second.example.test/api/v1"
        settings.apiBaseURLDraft = "  \(second) "
        XCTAssertNil(settings.apiBaseURLIssue)
        XCTAssertEqual(settings.apiBaseURL, second)
        XCTAssertEqual(settings.apiBaseURLValue?.absoluteString, second)
        XCTAssertEqual(defaults.string(forKey: storedKey), second)

        settings.apiBaseURLDraft = "\(second)?x=1"
        XCTAssertEqual(settings.apiBaseURLIssue, .queryOrFragmentNotAllowed)
        XCTAssertEqual(settings.apiBaseURL, second)
        XCTAssertEqual(settings.apiBaseURLValue?.absoluteString, second)
        XCTAssertEqual(defaults.string(forKey: storedKey), second)
    }

    func testEmptyDraftIsRejectedWithoutClearingEffectiveURL() {
        let defaults = suite()
        let first = "https://first.example.test/api/v1"
        let settings = SettingsStore(defaults: defaults, environment: ["FACHUAN_API_BASE_URL": first])
        settings.apiBaseURLDraft = "   "
        XCTAssertEqual(settings.apiBaseURLIssue, .empty)
        XCTAssertEqual(settings.apiBaseURLDraft, "   ")
        XCTAssertEqual(settings.apiBaseURLValue?.absoluteString, first)
        XCTAssertEqual(settings.apiBaseURL, first)
    }

    func testRevertDraftRestoresEffectiveURLNotDefault() {
        let defaults = suite()
        let first = "https://first.example.test/api/v1"
        let settings = SettingsStore(defaults: defaults, environment: ["FACHUAN_API_BASE_URL": first])
        settings.apiBaseURLDraft = "ftp://first.example.test/api/v1"
        XCTAssertEqual(settings.apiBaseURLIssue, .unsupportedScheme("ftp"))
        settings.revertAPIBaseURLDraft()
        XCTAssertNil(settings.apiBaseURLIssue)
        XCTAssertEqual(settings.apiBaseURLDraft, first)
        XCTAssertEqual(settings.apiBaseURLValue?.absoluteString, first)
    }

    func testBootWithInvalidStoredValueSurfacesIssueAndKeepsRawInput() {
        let defaults = suite()
        let raw = "http://192.168.1.5:8002/api/v1"
        defaults.set(raw, forKey: storedKey)
        let settings = SettingsStore(defaults: defaults, environment: [:])
        XCTAssertEqual(settings.apiBaseURLIssue, .plaintextHTTPNotAllowed, "启动时读到非法配置必须显式暴露原因")
        XCTAssertEqual(settings.apiBaseURLDraft, raw, "输入框保留原值，不覆盖为默认地址")
        XCTAssertEqual(settings.apiBaseURL, raw, "不静默改写持久化值")
        XCTAssertEqual(defaults.string(forKey: storedKey), raw)
        XCTAssertNil(settings.apiBaseURLValue, "启动期非法配置必须 fail-closed，不得回退默认（Release = 生产）地址")
        XCTAssertNil(settings.effectiveAPIBaseURLString)
    }

    func testBootWithInvalidEnvironmentOverrideSurfacesIssue() {
        let defaults = suite()
        let settings = SettingsStore(defaults: defaults, environment: ["FACHUAN_API_BASE_URL": "ftp://staging.example.test/api/v1"])
        XCTAssertEqual(settings.apiBaseURLIssue, .unsupportedScheme("ftp"))
        XCTAssertNil(settings.apiBaseURLValue, "环境变量非法同样 fail-closed，不回退默认地址")
    }

    func testInvalidBootRevertIsNoOpAndExplicitFixRecovers() {
        let defaults = suite()
        let raw = "ftp://staging.example.test/api/v1"
        let settings = SettingsStore(defaults: defaults, environment: ["FACHUAN_API_BASE_URL": raw])
        settings.revertAPIBaseURLDraft()
        XCTAssertEqual(settings.apiBaseURLDraft, raw, "没有生效地址时「改用当前生效地址」不得变相回退默认")
        XCTAssertNil(settings.apiBaseURLValue)

        let fixed = "https://fixed.example.test/api/v1"
        settings.apiBaseURLDraft = fixed
        XCTAssertNil(settings.apiBaseURLIssue)
        XCTAssertEqual(settings.apiBaseURLValue?.absoluteString, fixed)
        XCTAssertEqual(defaults.string(forKey: storedKey), fixed)
    }

    func testTextScaleDefaultsToOneClampsAndPersists() {
        let defaults = suite()
        let settings = SettingsStore(defaults: defaults, environment: [:])
        XCTAssertEqual(settings.textScale, 1.0, accuracy: 1e-9)
        XCTAssertNil(defaults.object(forKey: "fachuan.textScale"), "首次启动不写脏 key")

        settings.textScale = 1.4
        XCTAssertEqual(defaults.double(forKey: "fachuan.textScale"), 1.4, accuracy: 1e-9)

        settings.textScale = 9
        XCTAssertEqual(settings.textScale, FachuanTextScale.clampRange.upperBound, accuracy: 1e-9)
        XCTAssertEqual(
            defaults.double(forKey: "fachuan.textScale"),
            Double(FachuanTextScale.clampRange.upperBound),
            accuracy: 1e-9
        )

        defaults.set(0.1, forKey: "fachuan.textScale")
        let reread = SettingsStore(defaults: defaults, environment: [:])
        XCTAssertEqual(reread.textScale, FachuanTextScale.clampRange.lowerBound, accuracy: 1e-9, "读盘 clamp")

        defaults.set("not-a-number", forKey: "fachuan.textScale")
        let corrupt = SettingsStore(defaults: defaults, environment: [:])
        XCTAssertEqual(corrupt.textScale, 1.0, accuracy: 1e-9, "非法存储值回落 1.0")
    }

    func testTextScaleStepAndRestoreDefaultThroughSettings() {
        let defaults = suite()
        let settings = SettingsStore(defaults: defaults, environment: [:])
        settings.textScale = FachuanTextScale.stepped(settings.textScale, by: FachuanTextScale.step)
        XCTAssertEqual(settings.textScale, 1.1, accuracy: 1e-9)
        XCTAssertEqual(defaults.double(forKey: "fachuan.textScale"), 1.1, accuracy: 1e-9)
        settings.textScale = FachuanTextScale.defaultValue
        XCTAssertEqual(settings.textScale, 1.0, accuracy: 1e-9)
        XCTAssertEqual(defaults.double(forKey: "fachuan.textScale"), 1.0, accuracy: 1e-9)
    }

    func testExplicitUseDefaultDraftCommitsDefaultOnlyOnUserAction() {
        let defaults = suite()
        let settings = SettingsStore(defaults: defaults, environment: ["FACHUAN_API_BASE_URL": "ftp://staging.example.test/api/v1"])
        XCTAssertNil(settings.apiBaseURLValue)
        settings.useDefaultAPIBaseURLDraft()
        XCTAssertNil(settings.apiBaseURLIssue)
        XCTAssertEqual(settings.apiBaseURLValue?.absoluteString, SettingsStore.defaultAPIBaseURL)
        XCTAssertEqual(defaults.string(forKey: storedKey), SettingsStore.defaultAPIBaseURL)
    }

    // MARK: - B09 导出 / 重置

    func testExportPortableSettingsUsesWhitelistAndExcludesConnectionValues() throws {
        let defaults = suite()
        let settings = SettingsStore(defaults: defaults, environment: [:])
        let apiCanary = "https://internal-canary.example.test/api/v1"
        let webCanary = "https://web-canary.example.test"
        let backendCanary = "backend-canary"
        settings.apiBaseURLDraft = apiCanary
        settings.webURL = webCanary
        settings.defaultBackend = backendCanary
        settings.appearance = "dark"
        settings.textScale = 1.2
        let data = try settings.exportPortableSettings(
            appVersion: "1.0",
            platform: "macOS",
            exportedAt: Date(timeIntervalSince1970: 1_700_000_000)
        )
        let json = String(decoding: data, as: UTF8.self)
        XCTAssertFalse(json.contains(apiCanary))
        XCTAssertFalse(json.contains(webCanary))
        XCTAssertFalse(json.contains(backendCanary))
        XCTAssertFalse(json.contains("internal-canary.example.test"))
        XCTAssertFalse(json.contains("machineName"))
        XCTAssertFalse(json.contains("userName"))

        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        let payload = try decoder.decode(SettingsStore.PortableSettings.self, from: data)
        XCTAssertEqual(payload.excludedKeyCount, 3)
        XCTAssertEqual(Set(payload.settings.keys), Set(SettingsStore.PortableKey.allCases.map(\.rawValue)))
        XCTAssertEqual(SettingsStore.PortableKey.allCases.count, 13)
        XCTAssertEqual(payload.settings["appearance"], .string("dark"))
        XCTAssertEqual(payload.settings["windowRestorationPolicy"], .string("system"))
        XCTAssertEqual(payload.settings["textScale"], .double(1.2))
    }

    func testResetToDefaultsRestoresAllPreferencesAndResetsAPIBaseURLDraft() {
        let defaults = suite()
        let settings = SettingsStore(defaults: defaults, environment: [:])
        settings.apiBaseURLDraft = "https://first.example.test/api/v1"
        settings.webURL = "https://web.example.test"
        settings.appearance = "dark"
        settings.notificationsEnabled = false
        settings.defaultBackend = "backend-canary"
        settings.lockOnInactive = true
        settings.docWriteBackEnabled = true
        settings.biometricLockEnabled = true
        settings.biometricLockTimeoutMinutes = 15
        settings.globalHotKeyEnabled = false
        settings.windowRestorationPolicy = "always"
        settings.offlineCacheEnabled = false
        settings.spotlightIndexingEnabled = true
        settings.autoCheckUpdates = false
        settings.textScale = 1.3
        settings.showMenuBarExtra = false
        settings.menuBarFlavor = "jade"
        settings.menuBarLastTailDigits = "4821"
        settings.menuBarIdleTheatreEnabled = false
        settings.menuBarIdleTimeoutSeconds = 30
        settings.menuBarTheatreVideoBookmark = Data([0x01, 0x02])
        defaults.set(["s1"], forKey: "fachuan.sessionLocal.v1.canary")

        settings.resetToDefaults()

        XCTAssertEqual(settings.appearance, SettingsStore.defaultAppearance)
        XCTAssertTrue(settings.notificationsEnabled)
        XCTAssertEqual(settings.defaultBackend, "")
        XCTAssertFalse(settings.lockOnInactive)
        XCTAssertFalse(settings.docWriteBackEnabled)
        XCTAssertFalse(settings.biometricLockEnabled)
        XCTAssertEqual(settings.biometricLockTimeoutMinutes, 5)
        XCTAssertTrue(settings.globalHotKeyEnabled)
        XCTAssertEqual(settings.windowRestorationPolicy, SettingsStore.defaultWindowRestorationPolicy)
        XCTAssertEqual(settings.textScale, FachuanTextScale.defaultValue, accuracy: 1e-9)
        XCTAssertTrue(settings.offlineCacheEnabled)
        XCTAssertFalse(settings.spotlightIndexingEnabled)
        XCTAssertTrue(settings.autoCheckUpdates)
        XCTAssertEqual(settings.apiBaseURLDraft, SettingsStore.defaultAPIBaseURL)
        XCTAssertNil(settings.apiBaseURLIssue)
        XCTAssertEqual(settings.apiBaseURL, SettingsStore.defaultAPIBaseURL)
        XCTAssertEqual(settings.apiBaseURLValue?.absoluteString, SettingsStore.defaultAPIBaseURL)
        XCTAssertEqual(settings.webURL, SettingsStore.defaultWebURL)
        XCTAssertTrue(settings.showMenuBarExtra)
        XCTAssertEqual(settings.menuBarFlavor, "hyrule")
        XCTAssertEqual(settings.menuBarLastTailDigits, "")
        XCTAssertTrue(settings.menuBarIdleTheatreEnabled)
        XCTAssertEqual(settings.menuBarIdleTimeoutSeconds, MenuBarIdlePolicy.defaultTimeoutSeconds)
        XCTAssertNil(settings.menuBarTheatreVideoBookmark)
        XCTAssertNil(defaults.object(forKey: "fachuan.menuBarTheatreVideoBookmark"))
        XCTAssertEqual(settings.menuBarPreferences, MenuBarPreferences.default)
        XCTAssertEqual(defaults.stringArray(forKey: "fachuan.sessionLocal.v1.canary"), ["s1"])
    }

    func testPortableSettingsRoundTripsWithISO8601() throws {
        let payload = SettingsStore.PortableSettings(
            exportedAt: Date(timeIntervalSince1970: 1_700_000_000),
            appVersion: "1.0",
            platform: "macOS",
            excludedKeyCount: 3,
            settings: [
                "appearance": .string("system"),
                "notificationsEnabled": .bool(true),
                "biometricLockTimeoutMinutes": .int(5),
                "textScale": .double(1.2),
                "windowRestorationPolicy": .string("always"),
            ]
        )
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .iso8601
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        let data = try encoder.encode(payload)
        let decoded = try decoder.decode(SettingsStore.PortableSettings.self, from: data)
        XCTAssertEqual(decoded, payload)
    }

    // MARK: - 菜单栏图标显隐（NOW-1）

    func testShowMenuBarExtraDefaultsTruePersistsAndExports() throws {
        let defaults = suite()
        let settings = SettingsStore(defaults: defaults, environment: [:])
        XCTAssertTrue(settings.showMenuBarExtra, "默认在菜单栏显示图标（兼容旧版本无此键）")
        XCTAssertNil(defaults.object(forKey: "fachuan.showMenuBarExtra"), "首次启动不写脏 key")

        settings.showMenuBarExtra = false
        XCTAssertFalse(defaults.bool(forKey: "fachuan.showMenuBarExtra"))
        XCTAssertFalse(SettingsStore(defaults: defaults, environment: [:]).showMenuBarExtra, "重启后保持隐藏偏好")

        let data = try settings.exportPortableSettings(appVersion: "1.0", platform: "macOS")
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        let payload = try decoder.decode(SettingsStore.PortableSettings.self, from: data)
        XCTAssertEqual(payload.settings["showMenuBarExtra"], .bool(false))
        XCTAssertEqual(SettingsStore.PortableKey.allCases.count, 13)

        let corrupt = suite()
        corrupt.set("not-a-bool", forKey: "fachuan.showMenuBarExtra")
        XCTAssertTrue(SettingsStore(defaults: corrupt, environment: [:]).showMenuBarExtra, "非法存储值回落默认 true")
    }

    // MARK: - 菜单栏偏好

    func testMenuBarPreferencesDefaultWithoutWritingKeys() {
        let defaults = suite()
        let settings = SettingsStore(defaults: defaults, environment: [:])
        XCTAssertEqual(settings.menuBarFlavor, "hyrule")
        XCTAssertEqual(settings.menuBarLastTailDigits, "")
        XCTAssertTrue(settings.menuBarIdleTheatreEnabled)
        XCTAssertEqual(settings.menuBarIdleTimeoutSeconds, MenuBarIdlePolicy.defaultTimeoutSeconds)
        XCTAssertEqual(settings.menuBarIdleTimeoutSeconds, 15)
        XCTAssertNil(settings.menuBarTheatreVideoBookmark)
        XCTAssertEqual(settings.menuBarPreferences, MenuBarPreferences.default)
        XCTAssertNil(defaults.object(forKey: "fachuan.menuBarFlavor"), "首次启动不写脏 key")
        XCTAssertNil(defaults.object(forKey: "fachuan.menuBarLastTailDigits"))
        XCTAssertNil(defaults.object(forKey: "fachuan.menuBarIdleTheatreEnabled"))
        XCTAssertNil(defaults.object(forKey: "fachuan.menuBarIdleTimeoutSeconds"))
        XCTAssertNil(defaults.object(forKey: "fachuan.menuBarTheatreVideoBookmark"))
    }

    func testMenuBarPreferencesPersistAcrossReload() {
        let defaults = suite()
        let settings = SettingsStore(defaults: defaults, environment: [:])
        settings.menuBarFlavor = "jade"
        settings.menuBarLastTailDigits = "4821"
        settings.menuBarIdleTheatreEnabled = false
        settings.menuBarIdleTimeoutSeconds = 30
        let bookmark = Data([0x01, 0x02, 0x03])
        settings.menuBarTheatreVideoBookmark = bookmark

        XCTAssertEqual(defaults.string(forKey: "fachuan.menuBarFlavor"), "jade")
        XCTAssertEqual(defaults.string(forKey: "fachuan.menuBarLastTailDigits"), "4821")
        XCTAssertFalse(defaults.bool(forKey: "fachuan.menuBarIdleTheatreEnabled"))
        XCTAssertEqual(defaults.integer(forKey: "fachuan.menuBarIdleTimeoutSeconds"), 30)
        XCTAssertEqual(defaults.data(forKey: "fachuan.menuBarTheatreVideoBookmark"), bookmark)

        let reread = SettingsStore(defaults: defaults, environment: [:])
        XCTAssertEqual(reread.menuBarFlavor, "jade")
        XCTAssertEqual(reread.menuBarLastTailDigits, "4821")
        XCTAssertFalse(reread.menuBarIdleTheatreEnabled)
        XCTAssertEqual(reread.menuBarIdleTimeoutSeconds, 30)
        XCTAssertEqual(reread.menuBarTheatreVideoBookmark, bookmark)

        reread.menuBarLastTailDigits = ""
        XCTAssertEqual(defaults.string(forKey: "fachuan.menuBarLastTailDigits"), "", "清除后保留空串，不保留旧后四位")
    }

    func testMenuBarFlavorNormalizesInvalidValuesToHyrule() {
        let defaults = suite()
        let settings = SettingsStore(defaults: defaults, environment: [:])
        for flavor in MenuBarFlavor.allCases {
            settings.menuBarFlavor = flavor.rawValue
            XCTAssertEqual(settings.menuBarFlavor, flavor.rawValue)
            XCTAssertEqual(defaults.string(forKey: "fachuan.menuBarFlavor"), flavor.rawValue)
            XCTAssertEqual(settings.menuBarPreferences.flavor, flavor)
        }

        settings.menuBarFlavor = "emerald"
        XCTAssertEqual(settings.menuBarFlavor, "hyrule")
        XCTAssertEqual(defaults.string(forKey: "fachuan.menuBarFlavor"), "hyrule")
        XCTAssertEqual(settings.menuBarPreferences.flavor, .hyrule)

        defaults.set("not-a-flavor", forKey: "fachuan.menuBarFlavor")
        let corrupt = SettingsStore(defaults: defaults, environment: [:])
        XCTAssertEqual(corrupt.menuBarFlavor, "hyrule", "读盘非法风味回落 hyrule")
        XCTAssertEqual(corrupt.menuBarPreferences.flavor, .hyrule)
    }

    func testMenuBarIdleTimeoutClampsAndPersists() {
        let defaults = suite()
        let settings = SettingsStore(defaults: defaults, environment: [:])
        XCTAssertEqual(settings.menuBarIdleTimeoutSeconds, 15)
        XCTAssertNil(defaults.object(forKey: "fachuan.menuBarIdleTimeoutSeconds"), "首次启动不写脏 key")

        settings.menuBarIdleTimeoutSeconds = 1
        XCTAssertEqual(settings.menuBarIdleTimeoutSeconds, MenuBarIdlePolicy.timeoutRange.lowerBound)
        XCTAssertEqual(
            defaults.integer(forKey: "fachuan.menuBarIdleTimeoutSeconds"),
            MenuBarIdlePolicy.timeoutRange.lowerBound
        )

        settings.menuBarIdleTimeoutSeconds = 999
        XCTAssertEqual(settings.menuBarIdleTimeoutSeconds, MenuBarIdlePolicy.timeoutRange.upperBound)
        XCTAssertEqual(
            defaults.integer(forKey: "fachuan.menuBarIdleTimeoutSeconds"),
            MenuBarIdlePolicy.timeoutRange.upperBound
        )

        settings.menuBarIdleTimeoutSeconds = 30
        XCTAssertEqual(defaults.integer(forKey: "fachuan.menuBarIdleTimeoutSeconds"), 30)

        defaults.set(1, forKey: "fachuan.menuBarIdleTimeoutSeconds")
        XCTAssertEqual(
            SettingsStore(defaults: defaults, environment: [:]).menuBarIdleTimeoutSeconds,
            MenuBarIdlePolicy.timeoutRange.lowerBound,
            "读盘 clamp 下限"
        )

        defaults.set(999, forKey: "fachuan.menuBarIdleTimeoutSeconds")
        XCTAssertEqual(
            SettingsStore(defaults: defaults, environment: [:]).menuBarIdleTimeoutSeconds,
            MenuBarIdlePolicy.timeoutRange.upperBound,
            "读盘 clamp 上限"
        )

        defaults.set("not-a-number", forKey: "fachuan.menuBarIdleTimeoutSeconds")
        XCTAssertEqual(SettingsStore(defaults: defaults, environment: [:]).menuBarIdleTimeoutSeconds, 15, "非法存储值回落 15")
    }

    func testMenuBarTheatreVideoBookmarkPersistsAndNilRemovesKey() {
        let defaults = suite()
        let settings = SettingsStore(defaults: defaults, environment: [:])
        XCTAssertNil(settings.menuBarTheatreVideoBookmark)
        XCTAssertNil(defaults.object(forKey: "fachuan.menuBarTheatreVideoBookmark"))

        let bookmark = Data([0xDE, 0xAD, 0xBE, 0xEF])
        settings.menuBarTheatreVideoBookmark = bookmark
        XCTAssertEqual(defaults.data(forKey: "fachuan.menuBarTheatreVideoBookmark"), bookmark)
        XCTAssertEqual(SettingsStore(defaults: defaults, environment: [:]).menuBarTheatreVideoBookmark, bookmark)

        settings.menuBarTheatreVideoBookmark = nil
        XCTAssertNil(defaults.object(forKey: "fachuan.menuBarTheatreVideoBookmark"), "置 nil 须移除键，不留脏值")
        XCTAssertNil(SettingsStore(defaults: defaults, environment: [:]).menuBarTheatreVideoBookmark)
    }

    func testMenuBarPreferencesRoundTripBridgesAllFiveKeys() {
        let defaults = suite()
        let settings = SettingsStore(defaults: defaults, environment: [:])
        let preferences = MenuBarPreferences(
            flavor: .ruins,
            lastTailDigits: "A9c2",
            idleTheatreEnabled: false,
            idleTimeoutSeconds: 60,
            theatreVideoBookmark: Data([0x10, 0x20])
        )
        settings.menuBarPreferences = preferences
        XCTAssertEqual(settings.menuBarPreferences, preferences)
        XCTAssertEqual(defaults.string(forKey: "fachuan.menuBarFlavor"), "ruins")
        XCTAssertEqual(defaults.string(forKey: "fachuan.menuBarLastTailDigits"), "A9c2")
        XCTAssertFalse(defaults.bool(forKey: "fachuan.menuBarIdleTheatreEnabled"))
        XCTAssertEqual(defaults.integer(forKey: "fachuan.menuBarIdleTimeoutSeconds"), 60)
        XCTAssertEqual(defaults.data(forKey: "fachuan.menuBarTheatreVideoBookmark"), Data([0x10, 0x20]))

        let reread = SettingsStore(defaults: defaults, environment: [:])
        XCTAssertEqual(reread.menuBarPreferences, preferences)

        settings.menuBarPreferences = MenuBarPreferences.default
        XCTAssertEqual(settings.menuBarPreferences, MenuBarPreferences.default)
        XCTAssertNil(defaults.object(forKey: "fachuan.menuBarTheatreVideoBookmark"), "整体写回 nil 书签同样移除键")
    }

    // MARK: - 更新检查时间戳（B06）

    func testLastUpdateCheckAtPersistsAndClears() {
        let defaults = suite()
        let settings = SettingsStore(defaults: defaults, environment: [:])
        XCTAssertNil(settings.lastUpdateCheckAt, "从未检查时为 nil，UI 显示「从未」")

        let stamp = Date(timeIntervalSince1970: 1_767_225_600)
        settings.lastUpdateCheckAt = stamp
        XCTAssertEqual(defaults.object(forKey: "fachuan.lastUpdateCheckAt") as? Date, stamp)

        let reread = SettingsStore(defaults: defaults, environment: [:])
        XCTAssertEqual(reread.lastUpdateCheckAt, stamp, "重启后仍能读到上次检查时间")

        settings.lastUpdateCheckAt = nil
        XCTAssertNil(defaults.object(forKey: "fachuan.lastUpdateCheckAt"), "置 nil 须移除键，不留脏值")
    }
}

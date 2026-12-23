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
}

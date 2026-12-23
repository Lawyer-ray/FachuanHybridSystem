import AVFoundation
import Speech
import UserNotifications
import XCTest

/// 设置页权限三态映射契约：只测纯映射，不触碰真实系统授权。
final class SettingsPermissionTests: XCTestCase {
    func testNotificationMappingCoversThreeStatesAndAlertsOff() {
        XCTAssertEqual(
            SettingsPermissionState.notification(status: .notDetermined, alertSetting: .notSupported),
            .notDetermined
        )
        XCTAssertEqual(
            SettingsPermissionState.notification(status: .denied, alertSetting: .disabled),
            .denied
        )
        XCTAssertEqual(
            SettingsPermissionState.notification(status: .authorized, alertSetting: .enabled),
            .allowed
        )
        XCTAssertEqual(
            SettingsPermissionState.notification(status: .authorized, alertSetting: .disabled),
            .disabled,
            "系统已授权但提醒被关闭时，不得回显为已允许"
        )
        XCTAssertEqual(
            SettingsPermissionState.notification(status: .provisional, alertSetting: .enabled),
            .allowed
        )
    }

    func testMicrophoneMappingCoversFourStates() {
        XCTAssertEqual(SettingsPermissionState.microphone(.authorized), .allowed)
        XCTAssertEqual(SettingsPermissionState.microphone(.denied), .denied)
        XCTAssertEqual(SettingsPermissionState.microphone(.restricted), .restricted)
        XCTAssertEqual(SettingsPermissionState.microphone(.notDetermined), .notDetermined)
    }

    func testSpeechMappingCoversFourStates() {
        XCTAssertEqual(SettingsPermissionState.speech(.authorized), .allowed)
        XCTAssertEqual(SettingsPermissionState.speech(.denied), .denied)
        XCTAssertEqual(SettingsPermissionState.speech(.restricted), .restricted)
        XCTAssertEqual(SettingsPermissionState.speech(.notDetermined), .notDetermined)
    }

    func testLabelsAndGrantedSemantics() {
        XCTAssertTrue(SettingsPermissionState.allowed.isGranted)
        XCTAssertTrue(SettingsPermissionState.enabled.isGranted)
        XCTAssertFalse(SettingsPermissionState.notDetermined.isGranted)
        XCTAssertFalse(SettingsPermissionState.denied.isGranted)
        XCTAssertFalse(SettingsPermissionState.restricted.isGranted)
        XCTAssertFalse(SettingsPermissionState.disabled.isGranted)
        XCTAssertFalse(SettingsPermissionState.failed.isGranted)
        XCTAssertEqual(SettingsPermissionState.notDetermined.label, "未询问")
        XCTAssertEqual(SettingsPermissionState.denied.label, "已拒绝")
        XCTAssertEqual(SettingsPermissionState.allowed.label, "已允许")
    }
}

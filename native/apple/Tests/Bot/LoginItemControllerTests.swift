import ServiceManagement
import XCTest

/// 登录项控制器单测：注入替身，不调用真实 `SMAppService.register()`。
@MainActor
private final class FakeLoginItemService: LoginItemService {
    var status: SMAppService.Status = .notRegistered
    var registerError: Error?
    var unregisterError: Error?
    var registerCalls = 0
    var unregisterCalls = 0
    var openSettingsCalls = 0

    func register() throws {
        registerCalls += 1
        if let registerError { throw registerError }
        status = .enabled
    }

    func unregister() throws {
        unregisterCalls += 1
        if let unregisterError { throw unregisterError }
        status = .notRegistered
    }

    func openSystemSettingsLoginItems() {
        openSettingsCalls += 1
    }
}

@MainActor
final class LoginItemControllerTests: XCTestCase {
    func testStateMappingCoversAllSystemStatuses() {
        let service = FakeLoginItemService()
        service.status = .notRegistered
        XCTAssertEqual(LoginItemController(service: service).state, .disabled)
        service.status = .enabled
        XCTAssertEqual(LoginItemController(service: service).state, .enabled)
        service.status = .requiresApproval
        let pending = LoginItemController(service: service)
        XCTAssertEqual(pending.state, .requiresApproval)
        XCTAssertTrue(pending.state.isOn)
        service.status = .notFound
        XCTAssertEqual(LoginItemController(service: service).state, .unavailable)
    }

    func testEnableRegistersAndDisableUnregisters() {
        let service = FakeLoginItemService()
        let controller = LoginItemController(service: service)

        controller.setEnabled(true)
        XCTAssertEqual(service.registerCalls, 1)
        XCTAssertEqual(controller.state, .enabled)
        XCTAssertNil(controller.lastError)

        controller.setEnabled(false)
        XCTAssertEqual(service.unregisterCalls, 1)
        XCTAssertEqual(controller.state, .disabled)
    }

    func testRegisterFailureIsSurfacedAndStateStaysSystemTruth() {
        let service = FakeLoginItemService()
        service.registerError = NSError(domain: "test.login-item", code: 1, userInfo: [NSLocalizedDescriptionKey: "示例失败"])
        let controller = LoginItemController(service: service)

        controller.setEnabled(true)
        XCTAssertEqual(service.registerCalls, 1)
        XCTAssertEqual(controller.state, .disabled)
        XCTAssertNotNil(controller.lastError)
    }

    func testRequiresApprovalDoesNotReRegisterAndCanDisable() {
        let service = FakeLoginItemService()
        service.status = .requiresApproval
        let controller = LoginItemController(service: service)

        controller.setEnabled(true)
        XCTAssertEqual(service.registerCalls, 0)
        XCTAssertEqual(controller.state, .requiresApproval)

        controller.openSystemSettings()
        XCTAssertEqual(service.openSettingsCalls, 1)

        controller.setEnabled(false)
        XCTAssertEqual(service.unregisterCalls, 1)
        XCTAssertEqual(controller.state, .disabled)
    }

    func testRefreshPicksUpExternalSystemSettingsChange() {
        let service = FakeLoginItemService()
        let controller = LoginItemController(service: service)
        XCTAssertEqual(controller.state, .disabled)

        // 用户绕过 App 在系统设置里打开登录项
        service.status = .enabled
        controller.refresh()
        XCTAssertEqual(controller.state, .enabled)
    }
}

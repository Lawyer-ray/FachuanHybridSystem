import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// 任务中心视觉精修回归测试：覆盖微信来件状态中文化映射与编辑风容器契约。
final class TaskCenterViewTests: XCTestCase {
    @MainActor
    func testIntakeStatusPresentationLocalizesAllBackendStatuses() {
        XCTAssertEqual(TaskCenterView.intakeStatusPresentation("skipped"), IntakeStatusBadge(label: "已跳过", tone: .muted))
        XCTAssertEqual(TaskCenterView.intakeStatusPresentation("pending"), IntakeStatusBadge(label: "待处理", tone: .pending))
        XCTAssertEqual(TaskCenterView.intakeStatusPresentation("unmatched_client"), IntakeStatusBadge(label: "未匹配客户", tone: .pending))
        XCTAssertEqual(TaskCenterView.intakeStatusPresentation("no_contract"), IntakeStatusBadge(label: "未匹配项目", tone: .pending))
        XCTAssertEqual(TaskCenterView.intakeStatusPresentation("no_binding"), IntakeStatusBadge(label: "未绑定文件夹", tone: .pending))
        XCTAssertEqual(TaskCenterView.intakeStatusPresentation("filed"), IntakeStatusBadge(label: "已入卷", tone: .success))
        XCTAssertEqual(TaskCenterView.intakeStatusPresentation("review_created"), IntakeStatusBadge(label: "已入卷 · 已建审查", tone: .success))
        XCTAssertEqual(TaskCenterView.intakeStatusPresentation("review_skipped"), IntakeStatusBadge(label: "已入卷 · 未建审查", tone: .muted))
        XCTAssertEqual(TaskCenterView.intakeStatusPresentation("failed"), IntakeStatusBadge(label: "处理失败", tone: .failure))
        XCTAssertEqual(TaskCenterView.intakeStatusPresentation(""), IntakeStatusBadge(label: "未知状态", tone: .muted))
    }

    func testTaskCenterUsesCenteredEditorialContainerAndCustomTabs() throws {
        let appleRoot = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let src = try String(
            contentsOf: appleRoot.appendingPathComponent("FachuanKit/Sources/FachuanKitUI/TaskCenterView.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(src.contains(".frame(maxWidth: 740, alignment: .leading)"))
        XCTAssertTrue(src.contains("func categoryTabBar("))
        XCTAssertFalse(src.contains(".pickerStyle(.segmented)"), "任务中心不再使用原生刺眼蓝分段控件")
        XCTAssertTrue(src.contains("emptyStateCard("))
    }
}

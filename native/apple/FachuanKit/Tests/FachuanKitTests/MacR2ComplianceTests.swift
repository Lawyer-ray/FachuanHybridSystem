import XCTest
@testable import FachuanKitUI

/// 2026-12-27 合规补齐（AUDIT §9 #6/#9 / 旧 D7·L7）：
/// - 双端 Info.plist 声明本地网络用途与版权；
/// - 双端 PrivacyInfo.xcprivacy 如实声明向后端收集的数据类型（每项四键齐全、Tracking=false）；
/// - 仓库内 THIRD-PARTY-NOTICES.md 列出实际第三方依赖（Sparkle 2.11.0 MIT / MiaoYan 移植片段 MIT）；
/// - macOS / iOS 设置页提供「开源许可」入口，许可文本常量与 NOTICES 同步。
final class MacR2ComplianceTests: XCTestCase {
    /// `.../native/apple/FachuanKit/Tests/FachuanKitTests/MacR2ComplianceTests.swift` → `.../native/apple`
    private static let appleRoot: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent() // FachuanKitTests
        .deletingLastPathComponent() // Tests
        .deletingLastPathComponent() // FachuanKit
        .deletingLastPathComponent() // apple

    private func plist(_ relativePath: String) throws -> [String: Any] {
        let url = Self.appleRoot.appendingPathComponent(relativePath)
        let data = try Data(contentsOf: url)
        let parsed = try PropertyListSerialization.propertyList(from: data, options: [], format: nil)
        return try XCTUnwrap(parsed as? [String: Any], "\(relativePath) 不是字典 plist")
    }

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: Self.appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    // MARK: - 1. Info.plist

    func testAppInfoPlistsDeclareLocalNetworkUsageAndCopyright() throws {
        for path in ["Apps/macOS/Info.plist", "Apps/iOS/Info.plist"] {
            let info = try plist(path)
            let localNetwork = try XCTUnwrap(
                info["NSLocalNetworkUsageDescription"] as? String,
                "\(path) 缺 NSLocalNetworkUsageDescription"
            )
            XCTAssertFalse(localNetwork.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            XCTAssertTrue(localNetwork.contains("局域网"), "\(path) 本地网络用途文案应说明局域网场景")
            XCTAssertTrue(localNetwork.contains("法穿"), "\(path) 本地网络用途文案应说明用途对象")

            let copyright = try XCTUnwrap(
                info["NSHumanReadableCopyright"] as? String,
                "\(path) 缺 NSHumanReadableCopyright"
            )
            let trimmedCopyright = copyright.trimmingCharacters(in: .whitespacesAndNewlines)
            XCTAssertFalse(trimmedCopyright.isEmpty)
            XCTAssertTrue(trimmedCopyright.contains("©"), "\(path) 版权声明应含 ©")
            XCTAssertTrue(trimmedCopyright.contains("2026"), "\(path) 版权声明应含年份")
            XCTAssertTrue(trimmedCopyright.contains("法穿"), "\(path) 版权声明应署法穿而非个人姓名")
        }
    }

    // MARK: - 2. PrivacyInfo.xcprivacy

    private static let requiredCollectedTypes: Set<String> = [
        "NSPrivacyCollectedDataTypeName",
        "NSPrivacyCollectedDataTypePhoneNumber",
        "NSPrivacyCollectedDataTypeUserID",
        "NSPrivacyCollectedDataTypeOtherUserContent",
        "NSPrivacyCollectedDataTypePhotosorVideos",
        "NSPrivacyCollectedDataTypeOtherDataTypes",
        "NSPrivacyCollectedDataTypeDeviceID",
    ]

    func testPrivacyManifestsDeclareCollectedDataTypesCompletely() throws {
        for path in ["Apps/macOS/PrivacyInfo.xcprivacy", "Apps/iOS/PrivacyInfo.xcprivacy"] {
            let manifest = try plist(path)
            XCTAssertEqual(manifest["NSPrivacyTracking"] as? Bool, false, "\(path) 不应开启追踪")

            let rows = try XCTUnwrap(
                manifest["NSPrivacyCollectedDataTypes"] as? [[String: Any]],
                "\(path) NSPrivacyCollectedDataTypes 应是数组"
            )
            XCTAssertFalse(rows.isEmpty, "\(path) NSPrivacyCollectedDataTypes 不得为空数组")

            var seen = Set<String>()
            for row in rows {
                let type = try XCTUnwrap(
                    row["NSPrivacyCollectedDataType"] as? String,
                    "\(path) 条目缺 NSPrivacyCollectedDataType"
                )
                XCTAssertFalse(type.isEmpty)
                XCTAssertNotNil(row["NSPrivacyCollectedDataTypeLinked"], "\(path) \(type) 缺 Linked")
                let tracking = try XCTUnwrap(
                    row["NSPrivacyCollectedDataTypeTracking"] as? Bool,
                    "\(path) \(type) 缺 Tracking"
                )
                XCTAssertFalse(tracking, "\(path) \(type) App 无广告追踪，Tracking 必须 false")
                let purposes = try XCTUnwrap(
                    row["NSPrivacyCollectedDataTypePurposes"] as? [String],
                    "\(path) \(type) 缺 Purposes"
                )
                XCTAssertFalse(purposes.isEmpty, "\(path) \(type) Purposes 不得为空")
                XCTAssertTrue(purposes.allSatisfy { $0 == "NSPrivacyCollectedDataTypePurposeAppFunctionality" },
                              "\(path) \(type) 仅用于 App 功能，不应声明分析/广告用途")
                seen.insert(type)
            }
            XCTAssertTrue(
                Self.requiredCollectedTypes.isSubset(of: seen),
                "\(path) 缺少应如实声明的收集类型：\(Self.requiredCollectedTypes.subtracting(seen).sorted())"
            )
            // 账号模型（LawyerUser）没有 email 字段，不夸大声明邮箱。
            XCTAssertFalse(seen.contains("NSPrivacyCollectedDataTypeEmailAddress"), "\(path) 无邮箱采集，不应声明 EmailAddress")

            // 访问 API 类型保持原有三项声明不动。
            let accessed = try XCTUnwrap(manifest["NSPrivacyAccessedAPITypes"] as? [[String: Any]])
            XCTAssertEqual(accessed.count, 3, "\(path) 访问 API 声明数量不应变化")
            let categories = accessed.compactMap { $0["NSPrivacyAccessedAPIType"] as? String }
            XCTAssertEqual(Set(categories), [
                "NSPrivacyAccessedAPICategoryUserDefaults",
                "NSPrivacyAccessedAPICategoryFileTimestamp",
                "NSPrivacyAccessedAPICategoryDiskSpace",
            ])
        }
    }

    func testExtensionManifestsStayValidAndTrackingFree() throws {
        for path in ["Apps/ShareExtension/PrivacyInfo.xcprivacy", "Apps/Widgets/PrivacyInfo.xcprivacy"] {
            let manifest = try plist(path)
            XCTAssertEqual(manifest["NSPrivacyTracking"] as? Bool, false, "\(path) 不应开启追踪")
            XCTAssertNotNil(manifest["NSPrivacyCollectedDataTypes"] as? [[String: Any]], "\(path) 收集数组结构应合法")
            XCTAssertNotNil(manifest["NSPrivacyAccessedAPITypes"] as? [[String: Any]], "\(path) 访问 API 数组结构应合法")
        }
    }

    // MARK: - 3. 第三方许可声明

    func testThirdPartyNoticesListActualDependencies() throws {
        let notices = try source("THIRD-PARTY-NOTICES.md")
        XCTAssertTrue(notices.contains("Sparkle"), "NOTICES 必须列出 Sparkle")
        XCTAssertTrue(notices.contains("2.11.0"), "NOTICES 版本须与 project.yml 精确固定版本一致")
        XCTAssertTrue(notices.contains("MIT"), "NOTICES 必须写明 MIT 许可")
        XCTAssertTrue(notices.contains("sparkle-project/Sparkle/blob/2.11.0/LICENSE"), "NOTICES 应给出 Sparkle 许可全文链接")
        XCTAssertTrue(notices.contains("MiaoYan"), "NOTICES 应列出实际移植的 MiaoYan PdfTextRepair 片段")
        XCTAssertTrue(notices.contains("tw93/MiaoYan"), "NOTICES 应给出 MiaoYan 来源链接")
        XCTAssertTrue(notices.contains("FachuanKit"), "NOTICES 应说明本地包无第三方依赖")
        XCTAssertFalse(notices.contains("/Users/"), "公开仓声明文件不得包含个人绝对路径")
    }

    func testOpenSourceLicenseViewConstantMatchesNotices() {
        let text = OpenSourceLicenseNotices.text
        XCTAssertEqual(OpenSourceLicenseNotices.title, "开源许可")
        XCTAssertFalse(text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        XCTAssertTrue(text.contains("Sparkle"))
        XCTAssertTrue(text.contains("2.11.0"))
        XCTAssertTrue(text.contains("MIT"))
        XCTAssertTrue(text.contains("MiaoYan"))
        XCTAssertTrue(text.contains("Copyright (c) 2022 Tw93"))
        XCTAssertFalse(text.contains("/Users/"), "许可文本不得包含个人绝对路径")
    }

    // MARK: - 4. 设置「开源许可」入口

    func testMacAndIOSSettingsExposeOpenSourceLicensesEntry() throws {
        let macSettings = try source("Apps/macOS/SettingsView+AccountAndGeneral.swift")
        XCTAssertTrue(macSettings.contains("OpenSourceLicensesRow()"), "macOS 设置「版本与更新」应有开源许可入口")
        XCTAssertTrue(macSettings.contains("OpenSourceLicensesView()"), "macOS 入口应弹出只读许可 sheet")
        XCTAssertTrue(macSettings.contains("settings.openSourceLicenses"), "macOS 入口应有可访问标识")

        let macSettingsView = try source("Apps/macOS/SettingsView.swift")
        XCTAssertTrue(macSettingsView.contains("开源许可"), "macOS 设置搜索应能检索到开源许可")

        let iosSettings = try source("Apps/iOS/iOSSettingsView.swift")
        XCTAssertTrue(iosSettings.contains("import FachuanKitUI"))
        XCTAssertTrue(iosSettings.contains("OpenSourceLicensesView()"), "iOS 设置应弹出同一只读许可 sheet")
        XCTAssertTrue(iosSettings.contains("开源许可"), "iOS 设置应提供开源许可入口")
    }
}

import AVFoundation
import SwiftUI
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// macOS 界面升级回归单测：覆盖柔和用户气泡 WCAG 对比度、时间感知问候、文件体积格式化与侧栏按时间分组。
final class MacUIRedesignTests: XCTestCase {
    func testUserBubbleMeetsWCAGAAContrastInLightAndDark() {
        let fgLight = WCAGContrast.ratio(FachuanPalette.foreground.light, FachuanPalette.userBubble.light)
        let fgDark = WCAGContrast.ratio(FachuanPalette.foreground.dark, FachuanPalette.userBubble.dark)
        XCTAssertGreaterThanOrEqual(fgLight, WCAGContrast.textThreshold)
        XCTAssertGreaterThanOrEqual(fgDark, WCAGContrast.textThreshold)

        let mutedLight = WCAGContrast.ratio(FachuanPalette.mutedForeground.light, FachuanPalette.userBubble.light)
        let mutedDark = WCAGContrast.ratio(FachuanPalette.mutedForeground.dark, FachuanPalette.userBubble.dark)
        XCTAssertGreaterThanOrEqual(mutedLight, WCAGContrast.textThreshold)
        XCTAssertGreaterThanOrEqual(mutedDark, WCAGContrast.textThreshold)
    }

    func testLawyerAddresseeFormatting() {
        XCTAssertEqual(fachuanLawyerAddressee(from: "示例名"), "示律师")
        XCTAssertEqual(fachuanLawyerAddressee(from: "欧阳示例"), "欧阳律师")
        XCTAssertEqual(fachuanLawyerAddressee(from: "示律师"), "示律师")
        XCTAssertEqual(fachuanLawyerAddressee(from: "demo_counsel"), "demo_counsel")
        XCTAssertEqual(fachuanLawyerAddressee(from: "   "), "律师")
    }

    func testTimeAwareGreetingCoversDayPeriods() {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(secondsFromGMT: 8 * 3600) ?? .current

        let morning = calendar.date(from: DateComponents(year: 2026, month: 12, day: 24, hour: 10, minute: 0))!
        let afternoon = calendar.date(from: DateComponents(year: 2026, month: 12, day: 24, hour: 15, minute: 30))!
        let evening = calendar.date(from: DateComponents(year: 2026, month: 12, day: 24, hour: 20, minute: 0))!
        let lateNight = calendar.date(from: DateComponents(year: 2026, month: 12, day: 24, hour: 1, minute: 0))!

        XCTAssertTrue(fachuanGreeting(userName: "示例名", now: morning, calendar: calendar).hasPrefix("上午过半"))
        XCTAssertTrue(fachuanGreeting(userName: "示例名", now: afternoon, calendar: calendar).contains("示律师"))
        XCTAssertTrue(fachuanGreeting(userName: nil, now: evening, calendar: calendar).hasPrefix("夜幕降临"))
        XCTAssertTrue(fachuanGreeting(userName: "示例名", now: lateNight, calendar: calendar).contains("夜深了"))

        let parts = fachuanGreetingParts(userName: "示例名", now: afternoon, calendar: calendar)
        XCTAssertEqual(parts.lead, "下午过半，接下来先忙哪一件，")
        XCTAssertEqual(parts.highlight, "示律师？")
    }

    func testFileSizeHumanReadableFormatting() {
        XCTAssertEqual(fachuanFileSize(0), "0 B")
        XCTAssertEqual(fachuanFileSize(512), "512 B")
        XCTAssertEqual(fachuanFileSize(1536), "1.5 KB")
        XCTAssertEqual(fachuanFileSize(43_008), "42 KB")
        XCTAssertEqual(fachuanFileSize(2_621_440), "2.5 MB")
        XCTAssertEqual(fachuanFileSize(1_342_177_280), "1.25 GB")
    }

    func testSessionTimeGrouperBucketsAndOrdersSessions() {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(secondsFromGMT: 0)!
        let now = calendar.date(from: DateComponents(year: 2026, month: 12, day: 24, hour: 12, minute: 0))!

        let sessions = [
            AgentSession(sessionId: "s-old", title: "更早会话", updatedAt: "2026-11-01T08:00:00Z"),
            AgentSession(sessionId: "s-today-1", title: "今天较早", updatedAt: "2026-12-24T08:00:00Z"),
            AgentSession(sessionId: "s-today-2", title: "今天最新", updatedAt: "2026-12-24T11:30:00Z"),
            AgentSession(sessionId: "s-yest", title: "昨天会话", updatedAt: "2026-12-23T18:00:00Z"),
            AgentSession(sessionId: "s-week", title: "三天前", updatedAt: "2026-12-21T09:00:00Z"),
        ]

        let groups = SessionTimeGrouper.group(sessions, now: now, calendar: calendar)
        XCTAssertEqual(groups.map(\.bucket), [.today, .yesterday, .last7Days, .earlier])
        XCTAssertEqual(groups[0].sessions.map(\.sessionId), ["s-today-2", "s-today-1"])
        XCTAssertEqual(groups[1].sessions.map(\.sessionId), ["s-yest"])
        XCTAssertEqual(groups[2].sessions.map(\.sessionId), ["s-week"])
        XCTAssertEqual(groups[3].sessions.map(\.sessionId), ["s-old"])
    }

    func testSpeechDictationAudioFormatValidationRejectsZeroSampleRateOrChannels() {
        let valid = AVAudioFormat(standardFormatWithSampleRate: 44_100, channels: 1)!
        XCTAssertTrue(SpeechDictationController.isValidAudioFormat(valid))

        var zeroDesc = AudioStreamBasicDescription()
        zeroDesc.mSampleRate = 0
        zeroDesc.mChannelsPerFrame = 0
        if let invalid = AVAudioFormat(streamDescription: &zeroDesc) {
            XCTAssertFalse(SpeechDictationController.isValidAudioFormat(invalid))
        }
    }

    func testHomeStatusEyebrowFormatsDateAndRealSkillCount() {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(secondsFromGMT: 8 * 3600) ?? .current
        let date = calendar.date(from: DateComponents(year: 2026, month: 12, day: 24, hour: 10, minute: 0))!

        XCTAssertEqual(
            ChatEmptyStateView<EmptyView>.homeStatusEyebrow(enabledSkillsCount: 4, now: date, calendar: calendar),
            "12月24日 星期四 · 4 项技能就绪"
        )
        XCTAssertEqual(
            ChatEmptyStateView<EmptyView>.homeStatusEyebrow(enabledSkillsCount: 0, now: date, calendar: calendar),
            "12月24日 星期四 · 法律工作台"
        )
    }

    func testSkillDisplayTitleHumanizesBuiltinSlugsAndPreservesCustomTitles() {
        let builtin = SkillOut(key: "b:1", name: "deadline-queries", title: "deadline-queries", description: "", scope: "builtin", source: "builtin")
        XCTAssertEqual(SkillDrawerSheet.displayTitle(for: builtin), "期限与排期查询")
        XCTAssertEqual(SkillDrawerSheet.displayIcon(for: builtin), "calendar.badge.clock")

        let custom = SkillOut(key: "u:1", name: "contract-audit", title: "并购合同风控审查", description: "", scope: "lawyer", source: "user")
        XCTAssertEqual(SkillDrawerSheet.displayTitle(for: custom), "并购合同风控审查")
    }
}

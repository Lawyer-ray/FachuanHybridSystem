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

    @MainActor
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

    @MainActor
    func testSkillDisplayTitleHumanizesBuiltinSlugsAndPreservesCustomTitles() {
        let builtin = SkillOut(key: "b:1", name: "deadline-queries", title: "deadline-queries", description: "", scope: "builtin", source: "builtin")
        XCTAssertEqual(SkillDrawerSheet.displayTitle(for: builtin), "期限与排期查询")
        XCTAssertEqual(SkillDrawerSheet.displayIcon(for: builtin), "calendar.badge.clock")

        let custom = SkillOut(key: "u:1", name: "contract-audit", title: "并购合同风控审查", description: "", scope: "lawyer", source: "user")
        XCTAssertEqual(SkillDrawerSheet.displayTitle(for: custom), "并购合同风控审查")
    }

    func testSkillMarkdownParserParsesFrontmatterAndFolderSkillMD() throws {
        let md = """
        ---
        name: "MA_DD Review!"
        description: |
          用于并购交易尽调清单核查
          输出风险分级与补正建议
        ---

        # 并购尽调清单审查

        1. 先核对主体资格与股权穿透。
        2. 列出核心瑕疵与补正方案。
        """
        let parsed = SkillMarkdownParser.parse(markdown: md)
        XCTAssertEqual(parsed.name, "ma-dd-review")
        XCTAssertEqual(parsed.title, "并购尽调清单审查")
        XCTAssertEqual(parsed.description, "用于并购交易尽调清单核查 输出风险分级与补正建议")
        XCTAssertFalse(parsed.description.contains("\n"))
        XCTAssertTrue(parsed.body.contains("主体资格与股权穿透"))

        let tempDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("fachuan-skill-test-\(UUID().uuidString)", isDirectory: true)
            .appendingPathComponent("custom-litigation-sop", isDirectory: true)
        try FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tempDir.deletingLastPathComponent()) }

        let skillFile = tempDir.appendingPathComponent("SKILL.md")
        try "# 诉讼立案核查\n\n核对管辖法院、诉讼时效与基础证据目录。".write(to: skillFile, atomically: true, encoding: .utf8)

        let fromFolder = try SkillMarkdownParser.loadFromLocalURL(tempDir)
        XCTAssertEqual(fromFolder.name, "custom-litigation-sop")
        XCTAssertEqual(fromFolder.title, "诉讼立案核查")
        XCTAssertEqual(fromFolder.description, "核对管辖法院、诉讼时效与基础证据目录。")
        XCTAssertEqual(fromFolder.sourceFilename, "SKILL.md")
    }

    func testFastISO8601TimestampParserMatchesExpectedEpochs() {
        let zulu = SessionFilter.parseTimestamp("2026-12-24T04:00:00Z")
        let offset = SessionFilter.parseTimestamp("2026-12-24T12:00:00+08:00")
        let frac = SessionFilter.parseTimestamp("2026-12-24T04:00:00.500000Z")
        let naive = SessionFilter.parseTimestamp("2026-12-24 04:00:00")

        XCTAssertNotNil(zulu)
        XCTAssertEqual(zulu, offset)
        XCTAssertEqual(zulu, naive)
        XCTAssertEqual((frac?.timeIntervalSince1970 ?? 0) - (zulu?.timeIntervalSince1970 ?? 0), 0.5, accuracy: 0.0001)
    }

    @MainActor
    func testTaskCenterRowAppearsOnlyOnDemand() {
        XCTAssertFalse(SessionSidebarNav.shouldShowTaskCenterRow(pendingCount: 0, runningCount: 0, intakeCount: 0, activeSection: .chat))
        XCTAssertTrue(SessionSidebarNav.shouldShowTaskCenterRow(pendingCount: 1, runningCount: 0, intakeCount: 0, activeSection: .chat))
        XCTAssertTrue(SessionSidebarNav.shouldShowTaskCenterRow(pendingCount: 0, runningCount: 2, intakeCount: 0, activeSection: .chat))
        XCTAssertTrue(SessionSidebarNav.shouldShowTaskCenterRow(pendingCount: 0, runningCount: 0, intakeCount: 1, activeSection: .chat))
        XCTAssertTrue(SessionSidebarNav.shouldShowTaskCenterRow(pendingCount: 0, runningCount: 0, intakeCount: 0, activeSection: .taskCenter))
    }
}

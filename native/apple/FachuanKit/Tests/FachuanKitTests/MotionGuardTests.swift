import XCTest

/// 源码级守卫：钉住 Reduce Motion 门控与信息时钟不被误关（只读扫描 Sources/FachuanKitUI）。
final class MotionGuardTests: XCTestCase {
    private static let uiSourceDir = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent() // FachuanKitTests
        .deletingLastPathComponent() // Tests
        .deletingLastPathComponent() // FachuanKit
        .appendingPathComponent("Sources/FachuanKitUI")

    private struct SwiftSource {
        let name: String
        let text: String
        let lines: [(number: Int, text: String)]
    }

    private func uiSwiftSources() throws -> [SwiftSource]? {
        let dir = Self.uiSourceDir
        guard FileManager.default.fileExists(atPath: dir.path) else { return nil }
        let urls = try FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)
            .filter { $0.pathExtension == "swift" }
            .sorted { $0.lastPathComponent < $1.lastPathComponent }
        return try urls.map { url in
            let text = try String(contentsOf: url, encoding: .utf8)
            let lines = text.components(separatedBy: .newlines).enumerated().compactMap { offset, line -> (Int, String)? in
                let trimmed = line.trimmingCharacters(in: .whitespaces)
                guard !trimmed.hasPrefix("//") else { return nil }
                return (offset + 1, line)
            }
            return SwiftSource(name: url.lastPathComponent, text: text, lines: lines)
        }
    }

    private func requireSources() throws -> [SwiftSource] {
        guard let sources = try uiSwiftSources() else {
            throw XCTSkip("找不到 Sources/FachuanKitUI（非源码检出环境），跳过源码守卫")
        }
        return sources
    }

    func testWithAnimationOnlyInMotionHelper() throws {
        let sources = try requireSources()
        var offenders: [String] = []
        var helperHits = 0
        for source in sources {
            for line in source.lines where line.text.contains("withAnimation(") {
                if source.name == "Motion.swift" {
                    helperHits += 1
                } else {
                    offenders.append("\(source.name):\(line.number)")
                }
            }
        }
        XCTAssertEqual(offenders, [], "withAnimation 只应出现在 Motion.swift：\(offenders.joined(separator: ", "))")
        XCTAssertEqual(helperHits, 1, "Motion.swift 应保留唯一一处 withAnimation 实现")
    }

    func testAnimationModifierIsGated() throws {
        let sources = try requireSources()
        // LoginSquirrel.swift 的 :40-41 用 live（已含 !reduceMotion）门控，属既有正例。
        let whitelist: Set<String> = ["LoginSquirrel.swift"]
        var offenders: [String] = []
        for source in sources where !whitelist.contains(source.name) {
            for line in source.lines where line.text.contains(".animation(") {
                // TimelineView(.animation … 由 testTimelineAnimationIsGatedAndPaused 负责。
                if line.text.contains("TimelineView(.animation") { continue }
                if !line.text.contains("reduceMotion") {
                    offenders.append("\(source.name):\(line.number)")
                }
            }
        }
        XCTAssertEqual(offenders, [], "未门控的 .animation 修饰器：\(offenders.joined(separator: ", "))")
    }

    func testTimelineAnimationIsGatedAndPaused() throws {
        let sources = try requireSources()
        // LoginSquirrel.swift 用 paused: !active（live 含 !reduceMotion），属既有正例。
        let whitelist: Set<String> = ["LoginSquirrel.swift"]
        var offenders: [String] = []
        for source in sources where !whitelist.contains(source.name) {
            for line in source.lines where line.text.contains("TimelineView(.animation") {
                if !line.text.contains("paused:") || !source.text.contains("reduceMotion") {
                    offenders.append("\(source.name):\(line.number)")
                }
            }
        }
        XCTAssertEqual(offenders, [], "TimelineView(.animation 必须带 paused: 且文件读取 reduceMotion：\(offenders.joined(separator: ", "))")
    }

    func testExistingReduceMotionPositiveExamplesStayGated() throws {
        let sources = try requireSources()
        let byName = Dictionary(uniqueKeysWithValues: sources.map { ($0.name, $0.text) })
        XCTAssertTrue(byName["LoginScene.swift"]?.contains("!reduceMotion") ?? false,
                      "LoginScene 循环必须读取 reduceMotion")
        XCTAssertTrue(byName["LoginScene.swift"]?.contains("world.settle(in: map)") ?? false,
                      "LoginScene 停止时必须 settle 到静态终态")
        XCTAssertTrue(byName["LoginSquirrel.swift"]?.contains("!reduceMotion") ?? false,
                      "SquirrelPet.live 必须包含 !reduceMotion")
        XCTAssertTrue(byName["LoginSquirrel.swift"]?.contains("paused: !active") ?? false,
                      "SquirrelPet 时间线必须随活跃态暂停")
    }

    func testInfoClocksAreNotGatedByReduceMotion() throws {
        let sources = try requireSources()
        var periodic: [String: Int] = [:]
        var everyMinute: [String: Int] = [:]
        for source in sources {
            for line in source.lines {
                if line.text.contains("TimelineView(.periodic(from: .now, by: 1))") {
                    periodic[source.name, default: 0] += 1
                }
                if line.text.contains("TimelineView(.everyMinute)") {
                    everyMinute[source.name, default: 0] += 1
                }
            }
        }
        XCTAssertEqual(periodic, [
            "ApprovalSheet.swift": 2,
            "BackgroundRunsBar.swift": 1,
            "BotChatView+Banners.swift": 1,
            "InlineApprovalBar.swift": 1,
            "QuestionSheet.swift": 1,
            "RunStatusView.swift": 1,
        ], "审批/提问时限、重试冷却、后台耗时的每秒刷新是信息时钟，不得按 Reduce Motion 关掉")
        XCTAssertEqual(everyMinute, [
            "EvidencePreviewView.swift": 1,
            "LoginScene.swift": 1,
            "SnapshotTimelineView.swift": 1,
        ], "分钟级换光是日历时钟，不按 Reduce Motion 冻结；EvidencePreviewView 的核验相对时间与 SnapshotTimelineView 的版本相对时间同为信息时钟")
    }
}

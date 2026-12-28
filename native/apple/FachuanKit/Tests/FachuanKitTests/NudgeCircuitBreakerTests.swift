import Foundation
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// MAC-21 客户端主动态势：熔断器纯值行为、后端契约解码与气泡源码守卫。
/// 夹具全部使用虚构主体（示例甲公司 / 示例乙公司），不含真实人名、手机号或案号。
final class NudgeCircuitBreakerTests: XCTestCase {
    // MARK: - 夹具

    private func nudge(
        key: String,
        category: NudgeCategory = .reminderDue,
        severity: NudgeSeverity = .medium,
        title: String = "示例甲公司开庭提醒",
        body: String = "示例甲公司与示例乙公司合同纠纷开庭安排临近。",
        actionLabel: String = "查看提醒",
        caseId: Int? = 42,
        createdAt: String = "2026-12-30T09:00:00+08:00"
    ) -> ProactiveNudge {
        ProactiveNudge(
            nudgeDedupeKey: key,
            category: category,
            severity: severity,
            title: title,
            body: body,
            actionLabel: actionLabel,
            caseId: caseId,
            createdAt: createdAt
        )
    }

    // MARK: - 1. 默认展示

    func testFirstNudgePresentsByDefault() {
        let breaker = NudgeCircuitBreaker()
        let first = nudge(key: "reminder_due:1")
        XCTAssertTrue(breaker.shouldPresent(first))
        XCTAssertTrue(breaker.tombstonedKeys.isEmpty)
        XCTAssertTrue(breaker.mutedCategories.isEmpty)
        XCTAssertEqual(breaker.consecutiveIgnores(for: .reminderDue), 0)
    }

    // MARK: - 2. 永久墓碑

    func testIgnoredDedupeKeyIsPermanentlyTombstoned() {
        var breaker = NudgeCircuitBreaker()
        let item = nudge(key: "reminder_due:1")

        let firstOutcome = breaker.ignore(item)
        XCTAssertEqual(firstOutcome, .tombstoned)
        XCTAssertFalse(firstOutcome.shouldShowMuteHint)
        XCTAssertNil(firstOutcome.muteHintText)
        XCTAssertFalse(breaker.shouldPresent(item), "ignore 后同 dedupeKey 永久墓碑不再弹")

        let repeatOutcome = breaker.ignore(item)
        XCTAssertEqual(repeatOutcome, .recorded, "同 key 重复忽略幂等，不重复累计")
        XCTAssertEqual(breaker.consecutiveIgnores(for: .reminderDue), 1)
        XCTAssertFalse(breaker.shouldPresent(item))

        let sameKeyOtherCategory = nudge(key: "reminder_due:1", category: .filingCorrection)
        XCTAssertFalse(breaker.shouldPresent(sameKeyOtherCategory), "墓碑按 dedupeKey 永久阻断")
    }

    // MARK: - 3. 连续 3 次忽略 → 自动静音

    func testThirdConsecutiveIgnoreMutesCategoryWithHint() {
        var breaker = NudgeCircuitBreaker()
        let category = NudgeCategory.reminderConflict

        let first = breaker.ignore(nudge(key: "conflict:1", category: category))
        let second = breaker.ignore(nudge(key: "conflict:2", category: category))
        XCTAssertEqual(first, .tombstoned)
        XCTAssertEqual(second, .tombstoned)
        XCTAssertTrue(breaker.mutedCategories.isEmpty, "仅 2 次不应提前静音")
        XCTAssertEqual(breaker.consecutiveIgnores(for: category), 2)

        let third = breaker.ignore(nudge(key: "conflict:3", category: category))
        XCTAssertEqual(third, .mutedCategory)
        XCTAssertTrue(third.shouldShowMuteHint)
        XCTAssertEqual(third.muteHintText, "已为您自动静音此类提醒（可在设置恢复）")
        XCTAssertEqual(third.muteHintText, Optional(NudgeCircuitBreaker.muteHintText))
        XCTAssertEqual(breaker.mutedCategories, [category])
        XCTAssertEqual(breaker.consecutiveIgnores(for: category), 0, "静音后计数归零")

        let next = nudge(key: "conflict:4", category: category)
        XCTAssertFalse(breaker.shouldPresent(next), "已静音类别的新 Nudge 不再展示")
        let mutedIgnore = breaker.ignore(next)
        XCTAssertEqual(mutedIgnore, .recorded)
        XCTAssertFalse(mutedIgnore.shouldShowMuteHint)
        XCTAssertNil(mutedIgnore.muteHintText)
        XCTAssertFalse(breaker.shouldPresent(next))
    }

    // MARK: - 4. accept 重置连续计数

    func testAcceptResetsConsecutiveIgnoreCount() {
        var breaker = NudgeCircuitBreaker()
        let category = NudgeCategory.reminderDue

        XCTAssertEqual(breaker.ignore(nudge(key: "due:1", category: category)), .tombstoned)
        XCTAssertEqual(breaker.consecutiveIgnores(for: category), 1)

        breaker.accept(nudge(key: "due:accept", category: category))
        XCTAssertEqual(breaker.consecutiveIgnores(for: category), 0)

        XCTAssertEqual(breaker.ignore(nudge(key: "due:2", category: category)), .tombstoned)
        XCTAssertEqual(breaker.ignore(nudge(key: "due:3", category: category)), .tombstoned)
        XCTAssertEqual(breaker.consecutiveIgnores(for: category), 2)
        XCTAssertTrue(breaker.mutedCategories.isEmpty, "ignore → accept → ignore → ignore 不应静音")

        let fourth = nudge(key: "due:4", category: category)
        XCTAssertTrue(breaker.shouldPresent(fourth))
        XCTAssertEqual(breaker.ignore(fourth), .mutedCategory, "重置后重新累计到第 3 次才触发静音")
    }

    // MARK: - 5. 类别互不影响

    func testCategoriesAreIsolated() {
        var breaker = NudgeCircuitBreaker()
        let due = NudgeCategory.reminderDue
        let conflict = NudgeCategory.reminderConflict

        _ = breaker.ignore(nudge(key: "due:1", category: due))
        _ = breaker.ignore(nudge(key: "due:2", category: due))
        _ = breaker.ignore(nudge(key: "conflict:1", category: conflict))
        _ = breaker.ignore(nudge(key: "conflict:2", category: conflict))
        XCTAssertEqual(breaker.consecutiveIgnores(for: due), 2)
        XCTAssertEqual(breaker.consecutiveIgnores(for: conflict), 2)

        XCTAssertEqual(breaker.ignore(nudge(key: "due:3", category: due)), .mutedCategory)
        XCTAssertEqual(breaker.mutedCategories, [due])
        XCTAssertEqual(breaker.consecutiveIgnores(for: conflict), 2, "其他类别计数不受影响")

        let conflictNext = nudge(key: "conflict:3", category: conflict)
        XCTAssertTrue(breaker.shouldPresent(conflictNext))
        XCTAssertEqual(breaker.ignore(conflictNext), .mutedCategory)
        XCTAssertEqual(breaker.mutedCategories, [due, conflict])

        let filingNext = nudge(key: "filing:1", category: .filingCorrection)
        XCTAssertTrue(breaker.shouldPresent(filingNext), "未静音类别照常展示")
        XCTAssertEqual(breaker.consecutiveIgnores(for: .filingCorrection), 0)
    }

    // MARK: - 6. restore 恢复

    func testRestoreCategoryClearsMuteAndResetsCountButKeepsTombstones() {
        var breaker = NudgeCircuitBreaker()
        let category = NudgeCategory.filingCorrection
        let ignored = (1...3).map { nudge(key: "filing:\($0)", category: category) }
        for item in ignored {
            _ = breaker.ignore(item)
        }
        XCTAssertTrue(breaker.mutedCategories.contains(category))

        breaker.restore(category: category)
        XCTAssertFalse(breaker.mutedCategories.contains(category))
        XCTAssertEqual(breaker.consecutiveIgnores(for: category), 0)

        let fresh = nudge(key: "filing:4", category: category)
        XCTAssertTrue(breaker.shouldPresent(fresh), "restore 后新 Nudge 恢复展示")
        XCTAssertFalse(breaker.shouldPresent(ignored[0]), "restore 不复活已墓碑的 dedupeKey")

        XCTAssertEqual(breaker.ignore(nudge(key: "filing:5", category: category)), .tombstoned)
        XCTAssertTrue(breaker.mutedCategories.isEmpty, "恢复后需重新连续忽略 3 次才静音")
    }

    // MARK: - 7. 隐私锁

    func testPrivacyShieldSuppressesPresentationAndHostVisibility() {
        let item = nudge(key: "privacy:1")

        let shielded = NudgeCircuitBreaker(isPrivacyShielded: true)
        XCTAssertFalse(shielded.shouldPresent(item), "隐私锁时 shouldPresent 必须 false")

        var breaker = NudgeCircuitBreaker()
        breaker.setPrivacyShielded(true)
        XCTAssertFalse(breaker.shouldPresent(item))
        breaker.setPrivacyShielded(false)
        XCTAssertTrue(breaker.shouldPresent(item))

        XCTAssertNil(SquirrelNudgeHost.visibleNudge(item, isPrivacyShielded: true))
        XCTAssertEqual(SquirrelNudgeHost.visibleNudge(item, isPrivacyShielded: false), Optional(item))
        XCTAssertNil(
            SquirrelNudgeHost.visibleNudge(item, isPrivacyShielded: false, breaker: shielded),
            "熔断器自身隐私锁态也必须收起气泡"
        )
        XCTAssertFalse(SquirrelNudgePopover.showsContent(isPrivacyShielded: true))
        XCTAssertTrue(SquirrelNudgePopover.showsContent(isPrivacyShielded: false))

        var mutedBreaker = NudgeCircuitBreaker()
        for index in 1...3 {
            _ = mutedBreaker.ignore(nudge(key: "mute-host:\(index)", category: .reminderConflict))
        }
        let mutedNudge = nudge(key: "mute-host:4", category: .reminderConflict)
        XCTAssertNil(SquirrelNudgeHost.visibleNudge(mutedNudge, isPrivacyShielded: false, breaker: mutedBreaker))
        XCTAssertEqual(
            SquirrelNudgeHost.visibleNudge(
                mutedNudge,
                isPrivacyShielded: false,
                breaker: mutedBreaker,
                keepsVisibleForMuteHint: true
            ),
            Optional(mutedNudge),
            "触发静音的那一帧保留气泡以展示底部轻提示"
        )
        XCTAssertNil(
            SquirrelNudgeHost.visibleNudge(
                mutedNudge,
                isPrivacyShielded: true,
                breaker: mutedBreaker,
                keepsVisibleForMuteHint: true
            ),
            "隐私锁优先于静音轻提示"
        )
    }

    // MARK: - 8. Codable 持久化往返

    func testCodableRoundTripPreservesBreakerState() throws {
        var breaker = NudgeCircuitBreaker()
        _ = breaker.ignore(nudge(key: "tomb:1", category: .reminderDue))
        for index in 1...3 {
            _ = breaker.ignore(nudge(key: "mute:\(index)", category: .reminderConflict))
        }
        breaker.setPrivacyShielded(true)

        let data = try JSONEncoder().encode(breaker)
        let jsonText = try XCTUnwrap(String(data: data, encoding: .utf8))
        XCTAssertTrue(jsonText.contains("reminder_due"))
        XCTAssertTrue(jsonText.contains("tomb:1"))

        let decoded = try JSONDecoder().decode(NudgeCircuitBreaker.self, from: data)
        XCTAssertFalse(decoded.isPrivacyShielded, "隐私锁运行时态不落盘")
        XCTAssertEqual(decoded.tombstonedKeys, breaker.tombstonedKeys)
        XCTAssertEqual(decoded.mutedCategories, breaker.mutedCategories)
        XCTAssertEqual(decoded.consecutiveIgnores(for: .reminderDue), 1)
        XCTAssertEqual(decoded.consecutiveIgnores(for: .reminderConflict), 0)
        XCTAssertFalse(decoded.shouldPresent(nudge(key: "tomb:1", category: .reminderDue)))
        XCTAssertFalse(decoded.shouldPresent(nudge(key: "new:1", category: .reminderConflict)))
        XCTAssertTrue(decoded.shouldPresent(nudge(key: "new:1", category: .reminderDue)))

        let empty = try JSONDecoder().decode(NudgeCircuitBreaker.self, from: Data("{}".utf8))
        XCTAssertTrue(empty.tombstonedKeys.isEmpty)
        XCTAssertTrue(empty.mutedCategories.isEmpty)
        XCTAssertTrue(empty.shouldPresent(nudge(key: "fresh:1")))
    }

    // MARK: - 8b. UserDefaults 工厂注入与账号隔离

    func testStoreRoundTripUsesInjectableDefaultsAndAccountScope() throws {
        let suite = "fachuan.nudgeBreaker.tests.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }

        let store = NudgeCircuitBreakerStore(accountKey: "account-a", defaultsFactory: { defaults })
        XCTAssertEqual(store.storageKey, "fachuan.nudgeBreaker.v1.account-a")
        XCTAssertTrue(store.storageKey.hasPrefix(NudgeCircuitBreakerStore.keyPrefix))

        var breaker = NudgeCircuitBreaker()
        _ = breaker.ignore(nudge(key: "stored:1", category: .repeatedAction))
        store.save(breaker)

        let loaded = store.load()
        XCTAssertEqual(loaded.tombstonedKeys, ["stored:1"])
        XCTAssertEqual(loaded.consecutiveIgnores(for: .repeatedAction), 1)
        XCTAssertFalse(loaded.shouldPresent(nudge(key: "stored:1", category: .repeatedAction)))

        let otherAccount = NudgeCircuitBreakerStore(accountKey: "account-b", defaultsFactory: { defaults })
        XCTAssertTrue(otherAccount.load().tombstonedKeys.isEmpty)
        XCTAssertTrue(otherAccount.load().mutedCategories.isEmpty)

        let emptyStore = NudgeCircuitBreakerStore(defaultsFactory: { defaults })
        XCTAssertTrue(emptyStore.load().tombstonedKeys.isEmpty)
        XCTAssertTrue(emptyStore.load().shouldPresent(nudge(key: "fresh:1")))
    }

    // MARK: - 9. ProactiveNudge 蛇形解码与枚举校验

    func testProactiveNudgeDecodesSnakeCaseJSONAndValidatesEnums() throws {
        let snakeJSON = """
        {"nudge_dedupe_key":"reminder_conflict:2026-12-30","category":"reminder_conflict","severity":"high","title":"12月30日有 2 场开庭时间撞期","body":"当日安排：09:00 示例甲公司开庭；10:30 示例乙公司开庭。","action_label":"查看日程","case_id":42,"created_at":"2026-12-30T09:00:00+08:00"}
        """
        let wire = try JSONDecoder().decode(ProactiveNudge.self, from: Data(snakeJSON.utf8))
        XCTAssertEqual(wire.nudgeDedupeKey, "reminder_conflict:2026-12-30")
        XCTAssertEqual(wire.category, .reminderConflict)
        XCTAssertTrue(wire.category.isKnown)
        XCTAssertEqual(wire.category.rawValue, "reminder_conflict")
        XCTAssertEqual(wire.severity, .high)
        XCTAssertEqual(wire.severity.rank, 3)
        XCTAssertEqual(wire.title, "12月30日有 2 场开庭时间撞期")
        XCTAssertEqual(wire.body, "当日安排：09:00 示例甲公司开庭；10:30 示例乙公司开庭。")
        XCTAssertEqual(wire.actionLabel, "查看日程")
        XCTAssertEqual(wire.caseId, 42)
        XCTAssertEqual(wire.createdAt, "2026-12-30T09:00:00+08:00")

        let viaFachuanJSON = try FachuanJSON.decoder().decode(ProactiveNudge.self, from: Data(snakeJSON.utf8))
        XCTAssertEqual(viaFachuanJSON, wire, "FachuanJSON.decoder() 的 convertFromSnakeCase 路径同样可解")

        let camelJSON = #"{"nudgeDedupeKey":"k-camel","category":"reminder_due","severity":"medium","title":"示例甲公司提醒","body":"示例正文","actionLabel":"查看提醒","caseId":7,"createdAt":"2026-12-30T09:00:00+08:00"}"#
        let camel = try JSONDecoder().decode(ProactiveNudge.self, from: Data(camelJSON.utf8))
        XCTAssertEqual(
            camel,
            ProactiveNudge(
                nudgeDedupeKey: "k-camel",
                category: .reminderDue,
                severity: .medium,
                title: "示例甲公司提醒",
                body: "示例正文",
                actionLabel: "查看提醒",
                caseId: 7,
                createdAt: "2026-12-30T09:00:00+08:00"
            )
        )

        let minimalJSON = #"{"nudge_dedupe_key":"k-min","category":"repeated_action","severity":"low","title":"重复操作","body":"示例正文","action_label":"查看"}"#
        let minimal = try JSONDecoder().decode(ProactiveNudge.self, from: Data(minimalJSON.utf8))
        XCTAssertNil(minimal.caseId)
        XCTAssertEqual(minimal.createdAt, "")
        XCTAssertEqual(minimal.severity, .low)

        let unknownJSON = #"{"nudge_dedupe_key":"k-unknown","category":"future_rule","severity":"urgent","title":"新规则","body":"示例正文","action_label":"查看"}"#
        let unknown = try JSONDecoder().decode(ProactiveNudge.self, from: Data(unknownJSON.utf8))
        XCTAssertEqual(unknown.category.rawValue, "future_rule", "未知类别原样保留，便于墓碑/静音前向兼容")
        XCTAssertFalse(unknown.category.isKnown)
        XCTAssertEqual(unknown.category.title, "future_rule")
        XCTAssertEqual(unknown.severity, .low, "未知严重度按低档收敛，不夸大提醒级别")

        XCTAssertEqual(NudgeCategory.known, [.filingCorrection, .reminderConflict, .reminderDue, .repeatedAction])
        XCTAssertEqual(NudgeCategory(rawValue: "reminder_due"), .reminderDue)
        XCTAssertEqual(NudgeSeverity(wireValue: "HIGH"), .high)
        XCTAssertEqual(NudgeSeverity(wireValue: "medium"), .medium)
        XCTAssertEqual(NudgeSeverity(wireValue: "unknown"), .low)

        let encoded = try FachuanJSON.encoder().encode(wire)
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: encoded) as? [String: Any])
        XCTAssertNotNil(object["nudge_dedupe_key"])
        XCTAssertNotNil(object["action_label"])
        XCTAssertNil(object["nudgeDedupeKey"], "上行/落盘编码保持后端 snake_case")
        XCTAssertEqual(try JSONDecoder().decode(ProactiveNudge.self, from: encoded), wire)

        let listJSON = "{\"items\":[\(snakeJSON)],\"count\":1}"
        let list = try FachuanJSON.decoder().decode(ProactiveNudgeList.self, from: Data(listJSON.utf8))
        XCTAssertEqual(list.items, [wire])
        XCTAssertEqual(list.count, 1)
    }

    // MARK: - 10. 气泡源码守卫

    private static var popoverSourceURL: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // FachuanKitTests
            .deletingLastPathComponent() // Tests
            .deletingLastPathComponent() // FachuanKit
            .appendingPathComponent("Sources/FachuanKitUI/SquirrelNudgePopover.swift")
    }

    private func modifierChain(in lines: [String], at index: Int) -> String {
        let indent = lines[index].prefix { $0 == " " || $0 == "\t" }.count
        var chain = [lines[index]]
        var cursor = index + 1
        while cursor < lines.count && cursor < index + 12 {
            let line = lines[cursor]
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            let lineIndent = line.prefix { $0 == " " || $0 == "\t" }.count
            if trimmed.isEmpty { break }
            if lineIndent < indent { break }
            if lineIndent == indent && !trimmed.hasPrefix(".") { break }
            if lineIndent > indent && !trimmed.hasPrefix(".") { break }
            chain.append(line)
            cursor += 1
        }
        return chain.joined(separator: "\n")
    }

    func testSquirrelNudgePopoverSourceGuard() throws {
        let source = try String(contentsOf: Self.popoverSourceURL, encoding: .utf8)
        XCTAssertTrue(source.contains("import SwiftUI"))
        XCTAssertTrue(source.contains("import FachuanKit"))
        XCTAssertTrue(source.contains("isPrivacyShielded"), "气泡必须接收隐私锁状态")
        XCTAssertTrue(source.contains("showsContent(isPrivacyShielded:"), "隐私锁门禁必须是纯值可测函数")
        XCTAssertTrue(source.contains("shieldedPlaceholder"), "隐私锁态必须有中性占位分支")
        let placeholderStart = try XCTUnwrap(source.range(of: "private var shieldedPlaceholder"))
        let placeholderEnd = try XCTUnwrap(source.range(of: "private var headline"))
        let placeholderSource = String(source[placeholderStart.lowerBound..<placeholderEnd.lowerBound])
        for sensitive in ["nudge.title", "nudge.body", "nudge.caseId", "nudge.actionLabel"] {
            XCTAssertFalse(placeholderSource.contains(sensitive), "中性占位不得读取 \(sensitive)")
        }
        XCTAssertTrue(source.contains("showsMuteHint"), "气泡必须支持静音轻提示")
        XCTAssertTrue(source.contains("NudgeCircuitBreaker.muteHintText"), "静音轻提示必须与熔断器文案同源")

        for token in ["FachuanColor.", "FachuanRadius.", "FachuanSpacing.", ".fachuanFont("] {
            XCTAssertTrue(source.contains(token), "气泡缺少设计令牌 \(token)")
        }
        XCTAssertFalse(source.contains("font(.system(size:"), "不得使用静态字号绕过 fachuanTextScale")
        XCTAssertFalse(source.contains("CopilotStore"), "FachuanKitUI 不得引用 CopilotStore")
        XCTAssertFalse(source.contains("AppModel"), "FachuanKitUI 不得引用 AppModel")

        let lines = source.components(separatedBy: .newlines)
        var iconCount = 0
        for (index, line) in lines.enumerated() where line.contains("Image(systemName:") {
            iconCount += 1
            let chain = modifierChain(in: lines, at: index)
            XCTAssertTrue(
                chain.contains(".accessibilityHidden(true)") || chain.contains(".accessibilityLabel("),
                "第 \(index + 1) 行 Image(systemName:) 缺少无障碍修饰：\(line.trimmingCharacters(in: .whitespaces))"
            )
        }
        XCTAssertGreaterThanOrEqual(iconCount, 2, "锁图标与关闭图标都应纳入守卫")
        XCTAssertTrue(source.contains("SquirrelNudgeHost"), "必须提供存在可见 Nudge 才渲染的 Host 包装")
    }
}

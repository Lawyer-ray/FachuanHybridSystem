import Foundation
import XCTest
@testable import FachuanKit

/// macOS 质量审查 R2 · §6.3 测试空白补强（二）：
/// - `SemanticVersion` / `AppUpdateChecker` / `AppVersionInfo` 未覆盖边界（占位构建号、非法版本、降级、网络失败）；
/// - `SessionFilter` / `SessionTreeBuilder` 未覆盖分支（时间戳回退解析、排序回退、归档搜索、折叠上限、重复 scopeOptions）。
///
/// 全部是离线纯函数测试：不联网、不触碰 UI。
final class MacQualityR2SessionCatalogTests: XCTestCase {

    // MARK: - SemanticVersion 解析与比较

    func testSemanticVersionParsesPrefixesPrereleasesAndPadsMissingComponents() {
        let v1 = SemanticVersion(parsing: "1.0")
        let v2 = SemanticVersion(parsing: "1.0.0")
        XCTAssertNotNil(v1)
        XCTAssertEqual(v1, v2, "1.0 == 1.0.0（缺省补丁号为 0）")

        let tagged = SemanticVersion(parsing: "  v2.3.4-beta.1 ")
        XCTAssertEqual(tagged?.major, 2)
        XCTAssertEqual(tagged?.minor, 3)
        XCTAssertEqual(tagged?.patch, 4, "预发布后缀被截断，不影响数字段")
        XCTAssertEqual(SemanticVersion(parsing: "V10"), SemanticVersion(parsing: "10.0.0"))
        XCTAssertEqual(SemanticVersion(parsing: "27.74"), SemanticVersion(parsing: "27.74.0"))
    }

    func testSemanticVersionRejectsMalformedOrOverlongVersions() {
        XCTAssertNil(SemanticVersion(parsing: ""))
        XCTAssertNil(SemanticVersion(parsing: "   "))
        XCTAssertNil(SemanticVersion(parsing: "abc"))
        XCTAssertNil(SemanticVersion(parsing: "1.2.3.4"), "超过三段拒绝")
        XCTAssertNil(SemanticVersion(parsing: "x.y.z"))
        XCTAssertNil(SemanticVersion(parsing: "v"))
    }

    func testSemanticVersionOrderingIsLexicographicByNumericComponents() {
        let ordered = ["1.0.0", "1.0.1", "1.2.0", "1.10.0", "2.0.0", "10.0.0"].map { SemanticVersion(parsing: $0)! }
        for (lhs, rhs) in zip(ordered, ordered.dropFirst()) {
            XCTAssertLessThan(lhs, rhs, "\(lhs.major).\(lhs.minor).\(lhs.patch) 应小于 \(rhs.major).\(rhs.minor).\(rhs.patch)")
        }
        // 数值比较而非字符串比较：1.10 > 1.9。
        XCTAssertLessThan(SemanticVersion(parsing: "1.9.9")!, SemanticVersion(parsing: "1.10.0")!)
        // 相等版本互不小于。
        XCTAssertFalse(SemanticVersion(parsing: "1.0")! < SemanticVersion(parsing: "1.0.0")!)
        XCTAssertFalse(SemanticVersion(parsing: "1.0.0")! < SemanticVersion(parsing: "1.0")!)
    }

    // MARK: - AppUpdateChecker.evaluate 边界

    func testEvaluateTreatsEqualVersionAsUpToDateAndPatchBumpAsUpdate() {
        let equal = AppReleaseInfo(version: "1.2")
        XCTAssertEqual(
            AppUpdateChecker.evaluate(currentVersion: "1.2.0", remote: equal),
            .upToDate(current: "1.2.0"),
            "1.2 与 1.2.0 等值，不得提示有更新"
        )

        let patchRelease = AppReleaseInfo(version: "v27.74.1")
        XCTAssertEqual(
            AppUpdateChecker.evaluate(currentVersion: "27.74.0", remote: patchRelease),
            .updateAvailable(current: "27.74.0", release: patchRelease),
            "v 前缀远端版本可正常比较"
        )

        let downgrade = AppReleaseInfo(version: "1.1.9")
        XCTAssertEqual(
            AppUpdateChecker.evaluate(currentVersion: "1.2.0", remote: downgrade),
            .upToDate(current: "1.2.0"),
            "远端更旧不得提示更新"
        )
    }

    func testEvaluateRejectsUnparseableCurrentOrRemoteVersion() {
        let release = AppReleaseInfo(version: "1.3.0")
        XCTAssertEqual(
            AppUpdateChecker.evaluate(currentVersion: "—", remote: release),
            .unavailable(reason: "版本号格式无法识别"),
            "AppVersionInfo 的缺值占位符不得让更新检查误判"
        )
        XCTAssertEqual(
            AppUpdateChecker.evaluate(currentVersion: "1.2.0", remote: AppReleaseInfo(version: "bad")),
            .unavailable(reason: "版本号格式无法识别")
        )
        XCTAssertEqual(
            AppUpdateChecker.evaluate(currentVersion: "", remote: release),
            .unavailable(reason: "版本号格式无法识别")
        )
    }

    // MARK: - AppUpdateChecker.check（离线 stub：URLProtocol）

    override func tearDown() {
        NetMockURLProtocol.reset()
        super.tearDown()
    }

    private func makeChecker() -> AppUpdateChecker {
        AppUpdateChecker(
            feedURL: URL(string: "https://updates.example.test/appcast.json")!,
            session: NetMockURLProtocol.makeSession()
        )
    }

    func testUpdateCheckerFeedSuccessAndErrorMapping() async {
        NetMockURLProtocol.install { _ in
            .json(#"{"version":"1.3.0","releaseNotes":"新增离线缓存","downloadURL":"https://updates.example.test/app.dmg"}"#)
        }
        let update = await makeChecker().check(currentVersion: "1.2.0")
        XCTAssertEqual(
            update,
            .updateAvailable(
                current: "1.2.0",
                release: AppReleaseInfo(
                    version: "1.3.0",
                    releaseNotes: "新增离线缓存",
                    downloadURL: URL(string: "https://updates.example.test/app.dmg")
                )
            )
        )

        // 非 2xx：统一归为"暂未发布更新通道"。
        NetMockURLProtocol.install { _ in .json("not found", status: 404) }
        let missing = await makeChecker().check(currentVersion: "1.2.0")
        XCTAssertEqual(missing, .unavailable(reason: "暂未发布更新通道"))
        XCTAssertEqual(missing.failureReason, "暂未发布更新通道")
        XCTAssertEqual(missing.summaryText, "暂未发布更新通道")

        // 传输错误：归为"无法连接更新服务"。
        NetMockURLProtocol.install { _ in
            NetMockURLProtocol.Stub(statusCode: 200, error: URLError(.notConnectedToInternet))
        }
        let offline = await makeChecker().check(currentVersion: "1.2.0")
        XCTAssertEqual(offline, .unavailable(reason: "无法连接更新服务"))

        // 200 但 JSON 损坏：走 catch 归为无法连接（契约现状，不得抛异常）。
        NetMockURLProtocol.install { _ in .json("{not-json") }
        let broken = await makeChecker().check(currentVersion: "1.2.0")
        XCTAssertEqual(broken, .unavailable(reason: "无法连接更新服务"))
    }

    // MARK: - AppVersionInfo 缺值/空白归一化

    func testAppVersionInfoNormalizesWhitespaceOnlyValuesToPlaceholder() {
        XCTAssertEqual(AppVersionInfo(shortVersion: "  \n", build: "45").displayText, "—")
        XCTAssertEqual(AppVersionInfo(shortVersion: "  \n", build: "45").diagnosticVersion, "—")
        XCTAssertEqual(AppVersionInfo(shortVersion: "1.2.3", build: "   ").displayText, "v1.2.3")
        XCTAssertEqual(AppVersionInfo(shortVersion: " 1.2.3 ", build: " 45 ").displayText, "v1.2.3 (45)")
        XCTAssertEqual(AppVersionInfo(shortVersion: "1.2.3", build: "45").diagnosticVersion, "1.2.3")
        XCTAssertEqual(AppVersionInfo(shortVersion: "1.2.3", build: "45"), AppVersionInfo(shortVersion: "1.2.3", build: "45"))
    }

    func testAppVersionInfoReadsBundleInfoDictionaryAndFallsBackToPlaceholder() throws {
        let dir = URL.temporaryDirectory.appending(path: "fachuan-version-\(UUID().uuidString)", directoryHint: .isDirectory)
        defer { try? FileManager.default.removeItem(at: dir) }
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)

        let fullBundle = dir.appending(path: "Full.bundle", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: fullBundle, withIntermediateDirectories: true)
        try """
        <?xml version="1.0" encoding="UTF-8"?>
        <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
        <plist version="1.0"><dict>
        <key>CFBundleShortVersionString</key><string> 9.8.7 </string>
        <key>CFBundleVersion</key><string> 123 </string>
        </dict></plist>
        """.write(to: fullBundle.appending(path: "Info.plist"), atomically: true, encoding: .utf8)

        let loaded = try XCTUnwrap(Bundle(url: fullBundle))
        let info = AppVersionInfo(bundle: loaded)
        XCTAssertEqual(info.shortVersion, " 9.8.7 ")
        XCTAssertEqual(info.build, " 123 ")
        XCTAssertEqual(info.displayText, "v9.8.7 (123)")
        XCTAssertEqual(info.diagnosticVersion, "9.8.7")

        let emptyBundle = dir.appending(path: "Empty.bundle", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: emptyBundle, withIntermediateDirectories: true)
        try """
        <?xml version="1.0" encoding="UTF-8"?>
        <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
        <plist version="1.0"><dict/></plist>
        """.write(to: emptyBundle.appending(path: "Info.plist"), atomically: true, encoding: .utf8)
        let empty = AppVersionInfo(bundle: try XCTUnwrap(Bundle(url: emptyBundle)))
        XCTAssertEqual(empty.displayText, "—", "缺版本 key 不得伪装成 1.0")
        XCTAssertEqual(empty.diagnosticVersion, "—")
    }

    // MARK: - SessionFilter.parseTimestamp 边界

    func testParseTimestampHandlesFractionOffsetsLowercaseAndWhitespace() {
        let base = SessionFilter.parseTimestamp("2026-12-24T04:00:00Z")
        XCTAssertNotNil(base)
        XCTAssertEqual(
            SessionFilter.parseTimestamp("2026-12-24t04:00:00z"),
            base,
            "小写 t/z 与回退解析器一致"
        )
        XCTAssertEqual(
            SessionFilter.parseTimestamp("  2026-12-24T04:00:00Z  "),
            base,
            "首尾空白先被裁剪"
        )
        // 12:00 +08:30 = 03:30Z，比 04:00Z 早 1800 秒（偏移分钟必须计入，不能只按整小时算）。
        let halfHour = SessionFilter.parseTimestamp("2026-12-24T12:00:00+08:30")
        XCTAssertEqual(
            (halfHour ?? .distantPast).timeIntervalSince(base ?? .distantFuture),
            -1800,
            accuracy: 0.5,
            "半小时偏移量必须按分钟计入"
        )
        let fractional = SessionFilter.parseTimestamp("2026-12-24T04:00:00.25Z")
        XCTAssertEqual(
            (fractional ?? .distantPast).timeIntervalSince(base ?? .distantFuture),
            0.25,
            accuracy: 0.0001
        )
    }

    func testParseTimestampReturnsNilForNonTimestampInput() {
        for raw in ["", "   ", "not-a-timestamp", "2026-12-24", "2026-12-24T04:00:00.Z"] {
            XCTAssertNil(SessionFilter.parseTimestamp(raw), "\(raw.debugDescription) 不应被解析成时间")
        }
    }

    // MARK: - SessionFilter.sortedByUpdatedAtDesc 稳定排序与回退

    private func session(
        _ id: String,
        title: String = "",
        origin: String? = "chat",
        caseId: Int? = nil,
        contractId: Int? = nil,
        scopeName: String? = nil,
        taskState: String? = nil,
        updatedAt: String
    ) -> AgentSession {
        AgentSession(
            sessionId: id, title: title, origin: origin,
            caseId: caseId, contractId: contractId, scopeName: scopeName,
            taskState: taskState, updatedAt: updatedAt
        )
    }

    func testSortedByUpdatedAtDescOrdersParsedDatesThenFallsBackToRawAndID() {
        let older = session("older", updatedAt: "2026-12-20T10:00:00+08:00")
        let newer = session("newer", updatedAt: "2026-12-20T11:00:00+08:00")
        let sameInstantDifferentOffset = session("offset", updatedAt: "2026-12-20T03:00:00Z")
        let missingDate = session("missing", updatedAt: "")
        let invalidDate = session("invalid", updatedAt: "昨天")

        let sorted = SessionFilter.sortedByUpdatedAtDesc([
            missingDate, older, sameInstantDifferentOffset, newer, invalidDate
        ])
        // newer 与 offset 是同一时刻（11:00+08:00 == 03:00Z）→ 回退原始字符串比较，"11:00" > "03:00"。
        // 不可解析时间排在最后，按原始字符串倒序（"昨天" > ""）。
        XCTAssertEqual(sorted.map(\.sessionId), ["newer", "offset", "older", "invalid", "missing"],
                       "可解析时间按 Date 倒序；不可解析按原始字符串倒序；同 instant 回退字符串比较")
    }

    func testSortedByUpdatedAtDescTieBreaksOnSessionIDWhenTimestampsIdentical() {
        let rows = [
            session("b", updatedAt: "2026-12-20T10:00:00+08:00"),
            session("a", updatedAt: "2026-12-20T10:00:00+08:00"),
            session("c", updatedAt: "2026-12-20T10:00:00+08:00")
        ]
        XCTAssertEqual(SessionFilter.sortedByUpdatedAtDesc(rows).map(\.sessionId), ["a", "b", "c"])
        XCTAssertEqual(SessionFilter.sortedByUpdatedAtDesc([]), [])
    }

    // MARK: - SessionFilter.archived 搜索与排序

    func testArchivedSearchMatchesScopeNameAndExcludesActiveSessions() {
        let archivedByTitle = session("a1", title: "劳动争议归档", updatedAt: "2026-12-19T10:00:00+08:00")
        let archivedByScope = session(
            "a2", title: "无关标题", origin: "case", caseId: 7, contractId: 5,
            scopeName: "张三诉讼案", updatedAt: "2026-12-20T10:00:00+08:00"
        )
        let active = session("live", title: "劳动争议", updatedAt: "2026-12-21T10:00:00+08:00")
        let rows = [archivedByTitle, archivedByScope, active]
        let archivedIDs: Set<String> = ["a1", "a2"]

        let all = SessionFilter.archived(rows, archivedIDs: archivedIDs)
        XCTAssertEqual(all.map(\.sessionId), ["a2", "a1"], "归档分区按更新时间倒序")

        XCTAssertEqual(
            SessionFilter.archived(rows, archivedIDs: archivedIDs, query: "劳动").map(\.sessionId),
            ["a1"],
            "搜索同时命中标题与归属名，且不包含活跃会话"
        )
        XCTAssertEqual(
            SessionFilter.archived(rows, archivedIDs: archivedIDs, query: "张三").map(\.sessionId),
            ["a2"],
            "scopeName 参与归档搜索"
        )
        XCTAssertEqual(SessionFilter.archived(rows, archivedIDs: [], query: "劳动"), [])
    }

    // MARK: - SessionFilter.foldingGroup 边界

    func testFoldingGroupNonPositiveLimitShowsAllWithoutOverflowFlag() {
        let rows = (1...5).map { session("s\($0)", updatedAt: "2026-12-20T10:00:00+08:00") }
        let zero = SessionFilter.foldingGroup(rows, expanded: false, limit: 0)
        XCTAssertEqual(zero.visible.map(\.sessionId), rows.map(\.sessionId), "limit<=0 视为不折叠")
        XCTAssertEqual(zero.hiddenCount, 0)
        XCTAssertFalse(zero.isOverflowing)

        let negative = SessionFilter.foldingGroup(rows, expanded: false, limit: -3)
        XCTAssertEqual(negative.visible.count, 5)
        XCTAssertFalse(negative.isOverflowing)

        let exact = SessionFilter.foldingGroup(rows, expanded: false, limit: 5)
        XCTAssertEqual(exact.visible.count, 5)
        XCTAssertEqual(exact.hiddenCount, 0)
        XCTAssertFalse(exact.isOverflowing, "恰好等于上限不出现展开/收起按钮")

        let empty = SessionFilter.foldingGroup([], expanded: false, limit: 8)
        XCTAssertTrue(empty.visible.isEmpty)
        XCTAssertEqual(empty.hiddenCount, 0)
        XCTAssertFalse(empty.isOverflowing)
    }

    // MARK: - SessionFilter.isUnread / markingRead 未覆盖分支

    func testUnreadHandlesWhitespaceAndUnparseableTimestampsFailSafe() {
        let base = session("s1", updatedAt: "2026-12-20T10:00:00+08:00")
        XCTAssertFalse(
            SessionFilter.isUnread(base, lastReadUpdatedAt: ["s1": "   "]),
            "空白已读时间戳等同没有已读记录"
        )
        XCTAssertFalse(
            SessionFilter.isUnread(session("s2", updatedAt: "  "), lastReadUpdatedAt: ["s2": "2026-12-20T10:00:00+08:00"]),
            "会话自身 updatedAt 为空时不标未读"
        )
        XCTAssertTrue(
            SessionFilter.isUnread(
                session("s3", updatedAt: "2026-12-21T10:00:00+08:00"),
                lastReadUpdatedAt: ["s3": "legacy-read-marker"]
            ),
            "任一时间戳无法解析时保守判未读"
        )

        // markingRead：空 updatedAt 不写入；旧格式已读标记（不可解析）允许被新时间戳覆盖。
        var state = SessionLocalState()
        XCTAssertEqual(SessionFilter.markingRead(session("s4", updatedAt: "  "), in: state), state)
        state = SessionFilter.markingRead(base, in: state)
        XCTAssertEqual(state.lastReadUpdatedAt["s1"], "2026-12-20T10:00:00+08:00")

        state.lastReadUpdatedAt["legacy"] = "legacy-read-marker"
        state = SessionFilter.markingRead(session("legacy", updatedAt: "2026-12-20T10:00:00+08:00"), in: state)
        XCTAssertEqual(
            state.lastReadUpdatedAt["legacy"],
            "2026-12-20T10:00:00+08:00",
            "旧版不可解析标记应被可解析的新时间戳替换（不永久卡未读）"
        )
    }

    // MARK: - SessionTreeBuilder：重复 scopeOptions / 空 scopeName 回退 / 搜索命中组名

    func testSessionTreeDuplicateScopeOptionsKeepFirstAndEmptyScopeNamesFallback() {
        let rows = [
            session(
                "m1", origin: "contract", contractId: 5,
                scopeName: "   ", updatedAt: "2026-12-20T10:00:00+08:00"
            ),
            session(
                "k1", origin: "case", caseId: 10, contractId: 5,
                scopeName: "  ", updatedAt: "2026-12-20T11:00:00+08:00"
            ),
        ]
        let options = [
            ScopeOption(id: "contract:5", kind: "contract", name: "首次名称", contractId: 5),
            ScopeOption(id: "contract:5", kind: "contract", name: "重复名称", contractId: 5),
            ScopeOption(id: "case:10", kind: "case", name: "第一个案名", contractId: 5),
            ScopeOption(id: "case:10", kind: "case", name: "第二个案名", contractId: 5),
        ]
        let tree = SessionTreeBuilder.build(sessions: rows, scopeOptions: options)
        let contract = tree.first { $0.kind == .contract && $0.refId == 5 }
        XCTAssertEqual(contract?.label, "首次名称", "重复 scopeOptions 保留首次出现（不得崩溃）")
        XCTAssertEqual(contract?.children.first?.label, "第一个案名")
        XCTAssertEqual(contract?.sessions.map(\.sessionId), ["m1"])
        XCTAssertEqual(contract?.children.first?.sessions.map(\.sessionId), ["k1"])

        // 没有任何可用名称时回退 "#id"。
        let fallbackTree = SessionTreeBuilder.build(sessions: rows, scopeOptions: [])
        let fallback = fallbackTree.first { $0.kind == .contract && $0.refId == 5 }
        XCTAssertEqual(fallback?.label, "合同 #5")
        XCTAssertEqual(fallback?.children.first?.label, "案件 #10")
    }

    func testSessionTreeFilterKeepsWholeGroupOnGroupNameHitAndPreservesSiblings() {
        let rows = [
            session("c1", title: "通用咨询", origin: "chat", updatedAt: "2026-12-20T10:00:00+08:00"),
            session("m1", title: "会议纪要", origin: "contract", contractId: 5, updatedAt: "2026-12-20T11:00:00+08:00"),
            session("k1", title: "证据清单", origin: "case", caseId: 10, contractId: 5, updatedAt: "2026-12-20T12:00:00+08:00"),
        ]
        let options = [
            ScopeOption(id: "contract:5", kind: "contract", name: "采购合同", contractId: 5),
            ScopeOption(id: "case:10", kind: "case", name: "采购纠纷案", contractId: 5),
        ]
        let tree = SessionTreeBuilder.build(sessions: rows, scopeOptions: options)

        // 组名命中：整组保留，不因标题不匹配而被过滤。
        let byContractName = SessionTreeBuilder.filter(tree, query: "采购合同")
        XCTAssertEqual(byContractName.map(\.id), ["contract:5"])
        XCTAssertEqual(byContractName.first?.sessions.map(\.sessionId), ["m1"])
        XCTAssertEqual(byContractName.first?.children.first?.sessions.map(\.sessionId), ["k1"])

        // 子组名命中：保留祖先合同组，仅留下命中子组；合同直属会话被过滤为空数组但祖先仍在。
        let byCaseName = SessionTreeBuilder.filter(tree, query: "采购纠纷")
        XCTAssertEqual(byCaseName.map(\.id), ["contract:5"])
        XCTAssertEqual(byCaseName.first?.sessions, [])
        XCTAssertEqual(byCaseName.first?.children.map(\.id), ["case:10"])

        // 空/空白查询原样返回；大小写不敏感匹配标题。
        XCTAssertEqual(SessionTreeBuilder.filter(tree, query: "   ").map(\.id), tree.map(\.id))
        XCTAssertEqual(SessionTreeBuilder.filter(tree, query: "会议").first?.id, "contract:5")
    }

    // MARK: - SessionWindowNotification：无 userInfo 时的 object 字符串令牌

    func testWindowNotificationMatchesStringObjectToken() {
        let token = UUID()
        XCTAssertTrue(SessionWindowNotification.matches(notificationObject: token.uuidString, windowToken: token))
        XCTAssertFalse(SessionWindowNotification.matches(notificationObject: "not-a-uuid", windowToken: token))
        XCTAssertFalse(SessionWindowNotification.matches(notificationObject: 123 as Any, windowToken: token))
    }
}

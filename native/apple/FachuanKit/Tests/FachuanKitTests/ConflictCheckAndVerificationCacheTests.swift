import CryptoKit
import Foundation
import SQLite3
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

private let testSQLiteTransient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

/// MAC-20 客户端测试：`/cc` 利冲红绿灯模型 + 证据核验记录加密落库 + 立案退回补正徽标纯值。
final class ConflictCheckAndVerificationCacheTests: XCTestCase {
    // MARK: - 夹具

    private func namespace(_ userID: Int, tenant: String? = nil) -> AccountNamespace {
        AccountNamespace(apiURL: URL(string: "https://cc.test/api/v1")!, userID: userID, tenantID: tenant)
    }

    private func makeVerificationRecord(
        scope: String = "示例案件·三性核验",
        sourceKey: String = "evidence:1:示例合同.pdf",
        version: String = "v1",
        decision: VerificationDecision = .support,
        note: String = "示例质证批注：来源合法"
    ) -> EvidenceVerificationRecord {
        EvidenceVerificationRecord(
            layer: .citationSnapshot,
            sourceKey: sourceKey,
            version: version,
            scope: scope,
            time: Date(timeIntervalSince1970: 1_780_000_000),
            user: "示例律师",
            decision: decision,
            note: note,
            isLocalOnly: true
        )
    }

    private func makeTempDirectory() -> URL {
        URL.temporaryDirectory.appending(path: "fachuan-verification-\(UUID().uuidString)", directoryHint: .isDirectory)
    }

    // MARK: - 1. `/cc` 斜杠命令解析

    func testConflictCheckCommandParsesChineseEntity() {
        XCTAssertEqual(
            ConflictCheckCommandParser.parse("/cc 示例甲公司"),
            .command(ConflictCheckSlashCommand(entities: ["示例甲公司"]))
        )
        XCTAssertEqual(
            ConflictCheckCommandParser.parse("  /cc   示例甲科技有限公司  "),
            .command(ConflictCheckSlashCommand(entities: ["示例甲科技有限公司"]))
        )
        XCTAssertEqual(
            ConflictCheckCommandParser.parse("/cc 示例甲公司、示例乙公司，示例丙公司"),
            .command(ConflictCheckSlashCommand(entities: ["示例甲公司", "示例乙公司", "示例丙公司"]))
        )
        if case .command(let command) = ConflictCheckCommandParser.parse("/cc 示例甲公司") {
            XCTAssertEqual(command.primaryEntity, "示例甲公司")
        } else {
            XCTFail("合法 /cc 命令应解析成功")
        }
    }

    func testConflictCheckCommandHandlesWhitespaceAndDedupes() {
        XCTAssertEqual(
            ConflictCheckCommandParser.parse("/cc\t示例甲公司\u{3000}示例乙公司"),
            .command(ConflictCheckSlashCommand(entities: ["示例甲公司", "示例乙公司"]))
        )
        // 重复主体去重保序
        XCTAssertEqual(
            ConflictCheckCommandParser.parse("/cc 示例甲公司 示例甲公司 示例乙公司"),
            .command(ConflictCheckSlashCommand(entities: ["示例甲公司", "示例乙公司"]))
        )
        XCTAssertEqual(ConflictCheckCommandParser.entityCandidates(from: " 、 ,，;； "), [])
        XCTAssertEqual(ConflictCheckCommandParser.parse("/cc"), .missingEntity)
        XCTAssertEqual(ConflictCheckCommandParser.parse("/cc    "), .missingEntity)
    }

    func testConflictCheckCommandRejectsMissingPrefixAndOtherSlashCommands() {
        XCTAssertEqual(ConflictCheckCommandParser.parse("示例甲公司"), .notCommand)
        XCTAssertEqual(ConflictCheckCommandParser.parse("cc 示例甲公司"), .notCommand)
        XCTAssertEqual(ConflictCheckCommandParser.parse("/c 示例甲公司"), .notCommand)
        XCTAssertEqual(ConflictCheckCommandParser.parse("/compact"), .notCommand)
        XCTAssertEqual(ConflictCheckCommandParser.parse("/ccc 示例甲公司"), .notCommand)
        XCTAssertEqual(ConflictCheckCommandParser.parse("/cc示例甲公司"), .notCommand)
        // 只处理单行命令：换行后是正文，不能把整段话当实体
        XCTAssertEqual(ConflictCheckCommandParser.parse("/cc 示例甲公司\n再帮我写一份起诉状"), .notCommand)
        XCTAssertEqual(ConflictCheckCommandParser.parse(""), .notCommand)
    }

    func testConflictCheckCommandRejectsOverlongEntityAndTooManyEntities() {
        let maxLength = ConflictCheckCommandParser.maxEntityLength
        let atLimit = String(repeating: "案", count: maxLength)
        let overLimit = String(repeating: "案", count: maxLength + 1)
        XCTAssertEqual(
            ConflictCheckCommandParser.parse("/cc \(atLimit)"),
            .command(ConflictCheckSlashCommand(entities: [atLimit]))
        )
        XCTAssertEqual(ConflictCheckCommandParser.parse("/cc \(overLimit)"), .entityTooLong)

        let five = (1...ConflictCheckCommandParser.maxEntityCount).map { "示例\($0)公司" }
        XCTAssertEqual(
            ConflictCheckCommandParser.parse("/cc " + five.joined(separator: " ")),
            .command(ConflictCheckSlashCommand(entities: five))
        )
        let six = (1...(ConflictCheckCommandParser.maxEntityCount + 1)).map { "示例\($0)公司" }
        XCTAssertEqual(ConflictCheckCommandParser.parse("/cc " + six.joined(separator: " ")), .tooManyEntities)
    }

    // MARK: - 2. 三色判定模型

    func testConflictCheckVerdictMapsBackendFiveLevelsToTrafficLight() {
        XCTAssertEqual(ConflictCheckVerdict.fromBackendVerdict("block"), .red)
        XCTAssertEqual(ConflictCheckVerdict.fromBackendVerdict("review"), .yellow)
        XCTAssertEqual(ConflictCheckVerdict.fromBackendVerdict("approve"), .yellow)
        XCTAssertEqual(ConflictCheckVerdict.fromBackendVerdict("none"), .green)
        XCTAssertEqual(ConflictCheckVerdict.fromBackendVerdict("unknown"), .yellow)
        XCTAssertEqual(ConflictCheckVerdict.fromBackendVerdict(""), .yellow)
        XCTAssertEqual(ConflictCheckVerdict.fromBackendVerdict(" BLOCK "), .red)
        // 没查成（降级）绝不能亮绿灯
        XCTAssertEqual(ConflictCheckVerdict.fromBackendVerdict("none", degraded: true), .yellow)

        XCTAssertEqual(ConflictCheckVerdict.worst([.green, .yellow, .red]), .red)
        XCTAssertEqual(ConflictCheckVerdict.worst([.green, .yellow]), .yellow)
        XCTAssertEqual(ConflictCheckVerdict.worst([.green]), .green)
        XCTAssertEqual(ConflictCheckVerdict.worst([]), .green)
        XCTAssertTrue(ConflictCheckVerdict.red.severityRank > ConflictCheckVerdict.yellow.severityRank)
        XCTAssertTrue(ConflictCheckVerdict.yellow.severityRank > ConflictCheckVerdict.green.severityRank)
        XCTAssertEqual(ConflictCheckVerdict.green.title, "无记录")
        XCTAssertEqual(ConflictCheckVerdict.yellow.title, "潜在关联需核查")
        XCTAssertEqual(ConflictCheckVerdict.red.title, "直接利益冲突")
        XCTAssertTrue(ConflictCheckVerdict.allCases.allSatisfy { !$0.symbolName.isEmpty && !$0.defaultAdvice.isEmpty })
    }

    func testConflictCheckResultDecodesBackendWirePayload() throws {
        let wire = """
        {
          "verdict": "block",
          "advice": "命中的未结案件与本次立项构成直接冲突面",
          "total": 1,
          "hits": [{
            "role": "案中他方",
            "project_name": "示例项目",
            "project_no": "P-001",
            "customer_name": "示例甲公司",
            "status": "在办中",
            "status_open": true,
            "manager_name": "示例律师",
            "relation": "",
            "apptype": "诉讼",
            "card_no": "",
            "party_type": "对方当事人",
            "manager_is_me": false
          }],
          "degraded_reason": null
        }
        """
        let decoded = try JSONDecoder().decode(ConflictCheckResult.self, from: Data(wire.utf8))
        XCTAssertEqual(decoded.verdict, .red)
        XCTAssertEqual(decoded.backendVerdict, "block")
        XCTAssertEqual(decoded.total, 1)
        XCTAssertEqual(decoded.hits.count, 1)
        XCTAssertEqual(decoded.hits[0].projectName, "示例项目")
        XCTAssertEqual(decoded.hits[0].projectNo, "P-001")
        XCTAssertTrue(decoded.hits[0].statusOpen)
        XCTAssertEqual(decoded.hits[0].partyType, "对方当事人")
        XCTAssertFalse(decoded.isDegraded)
        XCTAssertEqual(decoded.displayAdvice, "命中的未结案件与本次立项构成直接冲突面")

        let degradedWire = """
        {"verdict": "unknown", "advice": "", "total": 0, "hits": [], "degraded_reason": "OA 登录态失效"}
        """
        let degraded = try JSONDecoder().decode(ConflictCheckResult.self, from: Data(degradedWire.utf8))
        XCTAssertEqual(degraded.verdict, .yellow, "没查成必须黄灯，不能当绿灯放行")
        XCTAssertTrue(degraded.isDegraded)
        XCTAssertEqual(degraded.displayAdvice, ConflictCheckVerdict.yellow.defaultAdvice)

        let none = ConflictCheckResult.fromBackend(entity: "示例甲公司", backendVerdict: "none")
        XCTAssertEqual(none.verdict, .green)
        XCTAssertFalse(none.isDegraded)
        XCTAssertEqual(none.total, 0)

        let roundTripped = try JSONDecoder().decode(
            ConflictCheckResult.self,
            from: try JSONEncoder().encode(none)
        )
        XCTAssertEqual(roundTripped.verdict, .green)
        XCTAssertEqual(roundTripped.entity, "示例甲公司")
        XCTAssertEqual(roundTripped.backendVerdict, "none")
    }

    func testConflictCheckRecordCarriesAuditTrail() throws {
        let hit = ConflictCheckHit(
            projectName: "示例项目",
            projectNo: "P-001",
            customerName: "示例甲公司",
            status: "在办中",
            statusOpen: true,
            role: "案中他方",
            partyType: "对方当事人"
        )
        let result = ConflictCheckResult.fromBackend(
            entity: "示例甲公司",
            backendVerdict: "review",
            advice: "",
            hits: [hit],
            checkedAt: Date(timeIntervalSince1970: 1_780_000_000)
        )
        let record = result.makeRecord(
            operatorName: "示例律师",
            note: "已电话确认主体同一",
            savedAt: Date(timeIntervalSince1970: 1_780_000_100)
        )
        XCTAssertEqual(record.entity, "示例甲公司")
        XCTAssertEqual(record.verdict, .yellow)
        XCTAssertEqual(record.backendVerdict, "review")
        XCTAssertEqual(record.advice, ConflictCheckVerdict.yellow.defaultAdvice)
        XCTAssertEqual(record.hitCount, 1)
        XCTAssertFalse(record.isDegraded)
        XCTAssertEqual(record.operatorName, "示例律师")
        XCTAssertEqual(record.note, "已电话确认主体同一")
        XCTAssertEqual(record.checkedAt, result.checkedAt)
        XCTAssertTrue(record.summaryLine.contains("示例甲公司"))
        XCTAssertTrue(record.summaryLine.contains("黄灯"))
        XCTAssertTrue(record.summaryLine.contains("命中 1 条"))

        let red = ConflictCheckResult.fromBackend(entity: "示例乙公司", backendVerdict: "block")
            .makeRecord(operatorName: "示例律师")
        XCTAssertTrue(red.summaryLine.contains("红灯"))
        let degraded = ConflictCheckResult.fromBackend(
            entity: "示例丙公司",
            backendVerdict: "unknown",
            degradedReason: "OA 登录态失效"
        ).makeRecord(operatorName: "示例律师")
        XCTAssertTrue(degraded.summaryLine.contains("降级"))

        let decoded = try JSONDecoder().decode(ConflictCheckRecord.self, from: try JSONEncoder().encode(record))
        XCTAssertEqual(decoded, record)
    }

    // MARK: - 3. 核验记录加密落库

    func testVerificationCacheRoundTripEncryptsAndUpserts() async throws {
        let dir = makeTempDirectory()
        defer { try? FileManager.default.removeItem(at: dir) }
        let key = SymmetricKey(size: .bits256)
        let account = namespace(101)
        let engine = EvidenceVerificationCache(directory: dir) { _, _ in key }

        let first = makeVerificationRecord()
        let second = makeVerificationRecord(
            scope: "示例案件·关联性核验",
            sourceKey: "evidence:2:示例流水.pdf",
            decision: .oppose,
            note: "示例质证批注：与待证事实无关"
        )
        await engine.save(first, for: account)
        await engine.save(second, for: account)

        let loaded = await engine.loadRecords(for: account)
        XCTAssertEqual(loaded.count, 2)
        XCTAssertTrue(loaded.contains(first))
        XCTAssertTrue(loaded.contains(second))
        let scoped = await engine.loadRecords(scopeKey: first.scope, for: account)
        XCTAssertEqual(scoped, [first])

        // 磁盘密文不得出现案名、文件名、批注等任何明文
        let dbURL = dir.appending(path: "\(account.identifier).sqlite")
        var rawBytes = try Data(contentsOf: dbURL)
        let walURL = URL(fileURLWithPath: dbURL.path + "-wal")
        if let wal = try? Data(contentsOf: walURL) { rawBytes.append(wal) }
        let rawText = String(decoding: rawBytes, as: UTF8.self)
        XCTAssertFalse(rawText.contains("示例合同.pdf"))
        XCTAssertFalse(rawText.contains("示例质证批注"))
        XCTAssertFalse(rawText.contains("示例案件·三性核验"))
        XCTAssertFalse(rawText.contains("示例流水.pdf"))

        // 同一 (scope, sourceKey, version) 覆盖写：只保留最新决定
        var revised = first
        revised.decision = .needsMore
        revised.note = "改判需补证"
        await engine.save(revised, for: account)
        let afterUpdate = await engine.loadRecords(scopeKey: first.scope, for: account)
        XCTAssertEqual(afterUpdate.count, 1)
        XCTAssertEqual(afterUpdate.first?.decision, .needsMore)
        XCTAssertEqual(afterUpdate.first?.note, "改判需补证")

        await engine.destroy(for: account)
    }

    func testVerificationCacheReopenReadsBackAndIsolatesAccounts() async throws {
        let dir = makeTempDirectory()
        defer { try? FileManager.default.removeItem(at: dir) }
        let key = SymmetricKey(size: .bits256)
        let accountA = namespace(201)
        let accountB = namespace(202)
        let record = makeVerificationRecord()

        let engineBefore = EvidenceVerificationCache(directory: dir) { _, _ in key }
        await engineBefore.save(record, for: accountA)

        // 模拟「关窗重启」：新建引擎实例（同目录 + 同密钥来源）读回
        let engineAfter = EvidenceVerificationCache(directory: dir) { _, _ in key }
        let reopened = await engineAfter.loadRecords(for: accountA)
        XCTAssertEqual(reopened, [record])
        // 另一账号完全隔离（无同库文件 / 无记录）
        let other = await engineAfter.loadRecords(for: accountB)
        XCTAssertTrue(other.isEmpty)

        await engineBefore.destroy(for: accountA)
    }

    func testVerificationCacheAADIsolatesAccountsEvenWhenKeyIsShared() async throws {
        let dir = makeTempDirectory()
        defer { try? FileManager.default.removeItem(at: dir) }
        let sharedKey = SymmetricKey(size: .bits256)
        let accountA = namespace(301)
        let accountB = namespace(302)
        // 刻意让两个账号共用同一把密钥：只有 AAD 绑定账号才能挡住跨账号重放
        let engine = EvidenceVerificationCache(directory: dir) { _, _ in sharedKey }

        let recordA = makeVerificationRecord(note: "账号 A 的机密批注")
        let recordB = makeVerificationRecord(
            scope: "另一案",
            sourceKey: "evidence:9:示例证据.pdf",
            note: "账号 B 的记录"
        )
        await engine.save(recordA, for: accountA)
        await engine.save(recordB, for: accountB)

        let scopeKey = EvidenceVerificationCache.scopeKey(for: recordA.scope)
        let targetKey = EvidenceVerificationCache.targetKey(sourceKey: recordA.sourceKey, version: recordA.version)
        let aadA = EvidenceVerificationCache.aad(for: accountA, scopeKey: scopeKey, targetKey: targetKey)
        let aadB = EvidenceVerificationCache.aad(for: accountB, scopeKey: scopeKey, targetKey: targetKey)
        XCTAssertNotEqual(aadA, aadB, "AAD 必须绑定账号标识")
        XCTAssertNotEqual(
            aadA,
            EvidenceVerificationCache.aad(
                for: accountA,
                scopeKey: EvidenceVerificationCache.scopeKey(for: "另一案"),
                targetKey: targetKey
            )
        )

        // 把 A 的密文原样挪进 B 的库（account_id 改成 B、AAD 键不变）：同密钥也必须解不开
        let dbA = dir.appending(path: "\(accountA.identifier).sqlite")
        let dbB = dir.appending(path: "\(accountB.identifier).sqlite")
        let sealedA = try readSealedPayload(in: dbA, accountId: accountA.identifier, scopeKey: scopeKey, targetKey: targetKey)
        try plantSealedPayload(
            sealedA,
            in: dbB,
            accountId: accountB.identifier,
            scopeKey: scopeKey,
            targetKey: targetKey
        )

        let loadedB = await engine.loadRecords(for: accountB)
        XCTAssertEqual(loadedB, [recordB], "跨账号拷贝的密文必须被 AES-GCM 认证拒绝")
        let loadedA = await engine.loadRecords(for: accountA)
        XCTAssertEqual(loadedA, [recordA])

        await engine.destroy(for: accountA)
        await engine.destroy(for: accountB)
    }

    func testVerificationCacheDeleteByScopeAndDestroyWipes() async throws {
        let dir = makeTempDirectory()
        defer { try? FileManager.default.removeItem(at: dir) }
        let key = SymmetricKey(size: .bits256)
        let account = namespace(401)
        let engine = EvidenceVerificationCache(directory: dir) { _, _ in key }

        let recordA = makeVerificationRecord(scope: "scope-a")
        let recordB = makeVerificationRecord(scope: "scope-b", sourceKey: "evidence:3:示例证据.pdf")
        await engine.save(recordA, for: account)
        await engine.save(recordB, for: account)

        await engine.deleteRecords(scopeKey: "scope-a", for: account)
        let afterScopeDelete = await engine.loadRecords(for: account)
        XCTAssertEqual(afterScopeDelete, [recordB])

        // 临时账号（非持久化）不落盘、读回为空
        await engine.save(recordA, for: .temporary)
        let transient = await engine.loadRecords(for: .temporary)
        XCTAssertTrue(transient.isEmpty)

        // 退登物理销毁：库文件与密钥一起消失，重开也读不回
        let dbURL = dir.appending(path: "\(account.identifier).sqlite")
        XCTAssertTrue(FileManager.default.fileExists(atPath: dbURL.path))
        await engine.destroy(for: account)
        XCTAssertFalse(FileManager.default.fileExists(atPath: dbURL.path))
        let reopenedEngine = EvidenceVerificationCache(directory: dir) { _, _ in key }
        let afterDestroy = await reopenedEngine.loadRecords(for: account)
        XCTAssertTrue(afterDestroy.isEmpty)
        await engine.deleteRecords(for: account)
    }

    func testEncryptedSQLiteCacheStoreExtensionPersistsAndDestroyKeyWipes() async throws {
        let account = namespace(501, tenant: "extension-\(UUID().uuidString)")
        let record = makeVerificationRecord(scope: "示例案件·扩展入口", sourceKey: "evidence:5:示例合同.pdf")
        let store = EncryptedSQLiteCacheStore()

        await store.saveVerificationRecord(record, for: account)

        // 重开（新 store 实例）读回；按 scope 过滤同样命中
        let reopened = EncryptedSQLiteCacheStore()
        let loaded = await reopened.loadVerificationRecords(for: account)
        XCTAssertEqual(loaded, [record])
        let scoped = await reopened.loadVerificationRecords(scope: record.scope, for: account)
        XCTAssertEqual(scoped, [record])
        let otherAccount = await reopened.loadVerificationRecords(for: namespace(502))
        XCTAssertTrue(otherAccount.isEmpty)

        await reopened.deleteVerificationRecords(scope: record.scope, for: account)
        let afterScopeDelete = await reopened.loadVerificationRecords(for: account)
        XCTAssertTrue(afterScopeDelete.isEmpty)

        await reopened.saveVerificationRecord(record, for: account)
        let reSaved = await reopened.loadVerificationRecords(for: account)
        XCTAssertEqual(reSaved, [record])

        // destroyKey 语义：删密文库文件 + 删账号密钥 → 核验记录随账号一起物理销毁
        await store.destroyKey(for: account)
        let freshStore = EncryptedSQLiteCacheStore()
        let afterWipe = await freshStore.loadVerificationRecords(for: account)
        XCTAssertTrue(afterWipe.isEmpty)
    }

    // MARK: - 4. 立案退回补正徽标纯值

    func testFilingCorrectionUrgencyBadgePureValue() {
        let badge = urgencyBadge(for: "filing_correction")
        XCTAssertEqual(badge?.tone, .red)
        XCTAssertEqual(badge?.tag, "filing_correction")
        XCTAssertEqual(badge?.title, "立案退回补正")
        XCTAssertEqual(badge?.isHighPriority, true)
        XCTAssertFalse(badge?.symbolName.isEmpty ?? true)
        XCTAssertTrue(badge?.accessibilityText.contains("高优处理") ?? false)
        XCTAssertEqual(urgencyBadge(for: " FILING_CORRECTION \n"), badge)
        XCTAssertNil(urgencyBadge(for: nil))
        XCTAssertNil(urgencyBadge(for: ""))
        XCTAssertNil(urgencyBadge(for: "filing_correction_extra"))
        XCTAssertNil(urgencyBadge(for: "other_tag"))
    }

    // MARK: - 原始 SQLite 读写（跨账号重放夹具）
    private func sqliteError(_ message: String) -> NSError {
        NSError(domain: "ConflictCheckAndVerificationCacheTests", code: 1, userInfo: [NSLocalizedDescriptionKey: message])
    }

    private func readSealedPayload(in dbURL: URL, accountId: String, scopeKey: String, targetKey: String) throws -> Data {
        var db: OpaquePointer?
        guard sqlite3_open_v2(dbURL.path, &db, SQLITE_OPEN_READWRITE, nil) == SQLITE_OK, let db else {
            throw sqliteError("无法打开核验库")
        }
        defer { sqlite3_close(db) }
        var stmt: OpaquePointer?
        let sql = "SELECT sealed_payload FROM evidence_verifications WHERE account_id = ? AND scope_key = ? AND target_key = ? LIMIT 1;"
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else { throw sqliteError("无法准备读取密文语句") }
        defer { sqlite3_finalize(stmt) }
        sqlite3_bind_text(stmt, 1, accountId, -1, testSQLiteTransient)
        sqlite3_bind_text(stmt, 2, scopeKey, -1, testSQLiteTransient)
        sqlite3_bind_text(stmt, 3, targetKey, -1, testSQLiteTransient)
        guard sqlite3_step(stmt) == SQLITE_ROW, let blob = sqlite3_column_blob(stmt, 0) else { throw sqliteError("未找到待重放密文") }
        return Data(bytes: blob, count: Int(sqlite3_column_bytes(stmt, 0)))
    }

    private func plantSealedPayload(_ payload: Data, in dbURL: URL, accountId: String, scopeKey: String, targetKey: String) throws {
        var db: OpaquePointer?
        guard sqlite3_open_v2(dbURL.path, &db, SQLITE_OPEN_READWRITE, nil) == SQLITE_OK, let db else {
            throw sqliteError("无法打开目标核验库")
        }
        defer { sqlite3_close(db) }
        var stmt: OpaquePointer?
        let sql = "INSERT OR REPLACE INTO evidence_verifications (account_id, scope_key, target_key, sealed_payload, updated_at) VALUES (?, ?, ?, ?, ?);"
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else { throw sqliteError("无法准备重放写入语句") }
        defer { sqlite3_finalize(stmt) }
        sqlite3_bind_text(stmt, 1, accountId, -1, testSQLiteTransient)
        sqlite3_bind_text(stmt, 2, scopeKey, -1, testSQLiteTransient)
        sqlite3_bind_text(stmt, 3, targetKey, -1, testSQLiteTransient)
        payload.withUnsafeBytes { raw in
            _ = sqlite3_bind_blob(stmt, 4, raw.baseAddress, Int32(payload.count), testSQLiteTransient)
        }
        sqlite3_bind_double(stmt, 5, Date().timeIntervalSince1970 + 1)
        guard sqlite3_step(stmt) == SQLITE_DONE else { throw sqliteError("跨账号重放写入失败") }
    }
}

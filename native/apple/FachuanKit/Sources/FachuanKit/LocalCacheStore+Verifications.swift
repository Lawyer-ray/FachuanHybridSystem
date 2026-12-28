import CryptoKit
import Foundation
import SQLite3

private let verificationSQLiteTransient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

// MARK: - 证据核验记录加密落库（MAC-20 子项 C）

/// 证据核验记录（`EvidenceVerificationRecord`）的账号级加密持久化（系统 SQLite3 + CryptoKit AES-256-GCM）。
///
/// - 与 `EncryptedSQLiteCacheStore` 共用同一账号库文件（`Cache-v1/<account>.sqlite`）与同一
///   Keychain 缓存密钥（`LocalKeychainKeyStore.cacheService`），新增 `evidence_verifications` 表；
///   退登调用 `EncryptedSQLiteCacheStore.destroyKey(for:)` 即连密文文件与账号密钥一起物理销毁。
/// - `scope_key` / `target_key` 列只存 **SHA-256 摘要**（案名、文件名、条款原文都不明文落盘）；
///   每条密文 AAD 绑定 `verification:<account.identifier>:<scope_key>:<target_key>`，
///   即使两个账号共用同一把密钥也不能互相解密（防跨账号 / 跨目标重放）。
/// - 同一 `(scope, target)` 覆盖写：核验决定是「当前结论」，重开读回最近一次。
/// - 引擎不保留内存密钥（每次读写按 `keyProvider` 现取）：`evictKey` 语义天然满足，
///   `destroyKey` 语义由共享库文件 + Keychain 删除兜底。
public actor EvidenceVerificationCache {
    public typealias KeyProvider = @Sendable (AccountNamespace, Bool) throws -> SymmetricKey

    public static let tableName = "evidence_verifications"

    private let directory: URL
    private let keyProvider: KeyProvider
    private let usesKeychainKeys: Bool

    public init(
        directory: URL? = nil,
        keyProvider: KeyProvider? = nil
    ) {
        self.directory = directory ?? URL.applicationSupportDirectory
            .appending(path: Bundle.main.bundleIdentifier ?? "Fachuan")
            .appending(path: "Cache-v1", directoryHint: .isDirectory)
        self.usesKeychainKeys = keyProvider == nil
        self.keyProvider = keyProvider ?? Self.keychainKey
    }

    // MARK: 键与 AAD（纯函数，单测钉住隔离）

    /// `scope_key` 列：scope 原文的 SHA-256 摘要（不落明文）。
    public static func scopeKey(for rawScope: String) -> String {
        digest("verification-scope:\(rawScope)")
    }

    /// `target_key` 列：来源键 + 版本的 SHA-256 摘要（版本变化即视为不同目标，旧结论不沿用）。
    public static func targetKey(sourceKey: String, version: String) -> String {
        digest("verification-target:\(sourceKey)\n\(version)")
    }

    /// AES-GCM 认证附加数据：账号 + scope 摘要 + target 摘要。
    static func aad(for account: AccountNamespace, scopeKey: String, targetKey: String) -> Data {
        Data("verification:\(account.identifier):\(scopeKey):\(targetKey)".utf8)
    }

    private static func digest(_ raw: String) -> String {
        SHA256.hash(data: Data(raw.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    // MARK: Load / Save / Delete

    /// 读回该账号的全部核验记录（按更新时间倒序）。
    public func loadRecords(for account: AccountNamespace) -> [EvidenceVerificationRecord] {
        loadRecords(scopeKey: nil, for: account)
    }

    /// 读回某 scope 下的核验记录；`scopeKey == nil` 表示该账号全部记录。
    public func loadRecords(scopeKey rawScope: String?, for account: AccountNamespace) -> [EvidenceVerificationRecord] {
        guard let dbURL = databaseURL(for: account),
              FileManager.default.fileExists(atPath: dbURL.path),
              let key = try? keyProvider(account, false) else { return [] }
        let scopeFilter = rawScope.map { Self.scopeKey(for: $0) }

        var rows: [(scopeKey: String, targetKey: String, sealed: Data)] = []
        withDatabase(at: dbURL, createIfNeeded: false) { db in
            var stmt: OpaquePointer?
            defer { sqlite3_finalize(stmt) }
            let sql = scopeFilter == nil
                ? "SELECT scope_key, target_key, sealed_payload FROM evidence_verifications WHERE account_id = ? ORDER BY updated_at DESC, target_key ASC;"
                : "SELECT scope_key, target_key, sealed_payload FROM evidence_verifications WHERE account_id = ? AND scope_key = ? ORDER BY updated_at DESC, target_key ASC;"
            guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else { return }
            sqlite3_bind_text(stmt, 1, account.identifier, -1, verificationSQLiteTransient)
            if let scopeFilter {
                sqlite3_bind_text(stmt, 2, scopeFilter, -1, verificationSQLiteTransient)
            }
            while sqlite3_step(stmt) == SQLITE_ROW {
                guard let scopeText = sqlite3_column_text(stmt, 0),
                      let targetText = sqlite3_column_text(stmt, 1),
                      let blob = sqlite3_column_blob(stmt, 2) else { continue }
                let sealed = Data(bytes: blob, count: Int(sqlite3_column_bytes(stmt, 2)))
                rows.append((String(cString: scopeText), String(cString: targetText), sealed))
            }
        }

        var records: [EvidenceVerificationRecord] = []
        for row in rows {
            do {
                let box = try AES.GCM.SealedBox(combined: row.sealed)
                let plaintext = try AES.GCM.open(
                    box,
                    using: key,
                    authenticating: Self.aad(for: account, scopeKey: row.scopeKey, targetKey: row.targetKey)
                )
                records.append(try FachuanJSON.decoder().decode(EvidenceVerificationRecord.self, from: plaintext))
            } catch {
                // 跨账号拷贝 / 密钥不匹配 / 密文损坏：按认证失败跳过该行，不污染其余合法记录。
                FachuanLog.record(.cache_decrypt_or_decode_failed, level: .warning)
            }
        }
        return records
    }

    /// 加密落盘一条核验记录；同一 `(scope, sourceKey, version)` 覆盖写。
    public func save(_ record: EvidenceVerificationRecord, for account: AccountNamespace) {
        guard let dbURL = databaseURL(for: account) else { return }
        let scope = Self.scopeKey(for: record.scope)
        let target = Self.targetKey(sourceKey: record.sourceKey, version: record.version)
        do {
            let key = try keyProvider(account, true)
            let plaintext = try FachuanJSON.encoder().encode(record)
            let sealed = try AES.GCM.seal(
                plaintext,
                using: key,
                authenticating: Self.aad(for: account, scopeKey: scope, targetKey: target)
            )
            guard let combined = sealed.combined else { return }
            try ensureDirectory()
            withDatabase(at: dbURL, createIfNeeded: true) { db in
                var stmt: OpaquePointer?
                defer { sqlite3_finalize(stmt) }
                let sql = """
                INSERT INTO evidence_verifications (account_id, scope_key, target_key, sealed_payload, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(account_id, scope_key, target_key) DO UPDATE SET
                    sealed_payload = excluded.sealed_payload,
                    updated_at = excluded.updated_at;
                """
                guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else { return }
                sqlite3_bind_text(stmt, 1, account.identifier, -1, verificationSQLiteTransient)
                sqlite3_bind_text(stmt, 2, scope, -1, verificationSQLiteTransient)
                sqlite3_bind_text(stmt, 3, target, -1, verificationSQLiteTransient)
                combined.withUnsafeBytes { raw in
                    _ = sqlite3_bind_blob(stmt, 4, raw.baseAddress, Int32(combined.count), verificationSQLiteTransient)
                }
                sqlite3_bind_double(stmt, 5, Date().timeIntervalSince1970)
                sqlite3_step(stmt)
            }
            protectFile(at: dbURL)
        } catch {
            FachuanLog.record(.cache_write_failed, level: .warning)
        }
    }

    /// 删除该账号的全部核验记录（保留同库的会话缓存与账号密钥）。
    public func deleteRecords(for account: AccountNamespace) {
        deleteRecords(scopeKey: nil, for: account)
    }

    /// 删除某 scope 下的核验记录；`scopeKey == nil` 表示清空该账号全部记录。
    public func deleteRecords(scopeKey rawScope: String?, for account: AccountNamespace) {
        guard let dbURL = databaseURL(for: account),
              FileManager.default.fileExists(atPath: dbURL.path) else { return }
        let scopeFilter = rawScope.map { Self.scopeKey(for: $0) }
        withDatabase(at: dbURL, createIfNeeded: false) { db in
            var stmt: OpaquePointer?
            defer { sqlite3_finalize(stmt) }
            let sql = scopeFilter == nil
                ? "DELETE FROM evidence_verifications WHERE account_id = ?;"
                : "DELETE FROM evidence_verifications WHERE account_id = ? AND scope_key = ?;"
            guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else { return }
            sqlite3_bind_text(stmt, 1, account.identifier, -1, verificationSQLiteTransient)
            if let scopeFilter {
                sqlite3_bind_text(stmt, 2, scopeFilter, -1, verificationSQLiteTransient)
            }
            sqlite3_step(stmt)
        }
    }

    /// 退登物理销毁（与 `EncryptedSQLiteCacheStore.destroyKey` 同语义）：删密文库文件 → 删账号密钥。
    public func destroy(for account: AccountNamespace) {
        if let dbURL = databaseURL(for: account) {
            let fm = FileManager.default
            for suffix in ["", "-wal", "-shm"] {
                try? fm.removeItem(at: URL(fileURLWithPath: dbURL.path + suffix))
            }
        }
        if usesKeychainKeys {
            LocalKeychainKeyStore.delete(service: LocalKeychainKeyStore.cacheService, account: account.identifier)
        }
    }

    // MARK: Encrypted SQLite I/O

    private func databaseURL(for account: AccountNamespace) -> URL? {
        guard account.isPersistent,
              account.identifier.count == 64,
              account.identifier.allSatisfy(\.isHexDigit) else {
            return nil
        }
        return directory.appending(path: "\(account.identifier).sqlite")
    }

    private func ensureDirectory() throws {
        try FileManager.default.createDirectory(
            at: directory,
            withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700]
        )
        try? FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: directory.path)
        var folder = directory
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try folder.setResourceValues(values)
    }

    private func protectFile(at url: URL) {
        var mutable = url
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? mutable.setResourceValues(values)
        #if os(iOS)
        try? FileManager.default.setAttributes(
            [.protectionKey: FileProtectionType.complete],
            ofItemAtPath: url.path
        )
        #endif
    }

    private func withDatabase(at url: URL, createIfNeeded: Bool, body: (OpaquePointer) -> Void) {
        var db: OpaquePointer?
        let flags = createIfNeeded
            ? (SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE | SQLITE_OPEN_FULLMUTEX)
            : (SQLITE_OPEN_READWRITE | SQLITE_OPEN_FULLMUTEX)
        guard sqlite3_open_v2(url.path, &db, flags, nil) == SQLITE_OK, let db else {
            if let db { sqlite3_close(db) }
            return
        }
        defer { sqlite3_close(db) }
        sqlite3_busy_timeout(db, 1500)
        if createIfNeeded {
            sqlite3_exec(db, "PRAGMA journal_mode=WAL;", nil, nil, nil)
            sqlite3_exec(
                db,
                "CREATE TABLE IF NOT EXISTS evidence_verifications (account_id TEXT NOT NULL, scope_key TEXT NOT NULL, target_key TEXT NOT NULL, sealed_payload BLOB NOT NULL, updated_at REAL NOT NULL, PRIMARY KEY (account_id, scope_key, target_key));",
                nil, nil, nil
            )
            sqlite3_exec(
                db,
                "CREATE INDEX IF NOT EXISTS idx_evidence_verifications_scope ON evidence_verifications(account_id, scope_key, updated_at);",
                nil, nil, nil
            )
        }
        body(db)
    }

    private static func keychainKey(_ account: AccountNamespace, create: Bool) throws -> SymmetricKey {
        try LocalKeychainKeyStore.loadOrCreate(
            service: LocalKeychainKeyStore.cacheService,
            account: account.identifier,
            create: create
        )
    }
}

// MARK: - EncryptedSQLiteCacheStore 扩展入口

/// 核验记录读写挂在既有 `EncryptedSQLiteCacheStore` 上：
/// - 同一账号库文件 + 同一账号密钥 → `destroyKey(for:)` 直接连带销毁核验记录；
/// - 引擎不缓存内存密钥 → `evictKey(for:)` 后下次读取自然重新取密；
/// - 临时账号（`isPersistent == false`）不落盘，读写均返回空。
public extension EncryptedSQLiteCacheStore {
    func loadVerificationRecords(for account: AccountNamespace) async -> [EvidenceVerificationRecord] {
        await EvidenceVerificationCache().loadRecords(for: account)
    }

    func loadVerificationRecords(scope: String, for account: AccountNamespace) async -> [EvidenceVerificationRecord] {
        await EvidenceVerificationCache().loadRecords(scopeKey: scope, for: account)
    }

    func saveVerificationRecord(_ record: EvidenceVerificationRecord, for account: AccountNamespace) async {
        await EvidenceVerificationCache().save(record, for: account)
    }

    func deleteVerificationRecords(for account: AccountNamespace) async {
        await EvidenceVerificationCache().deleteRecords(for: account)
    }

    func deleteVerificationRecords(scope: String, for account: AccountNamespace) async {
        await EvidenceVerificationCache().deleteRecords(scopeKey: scope, for: account)
    }
}

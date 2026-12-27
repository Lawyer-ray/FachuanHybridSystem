import CryptoKit
import Foundation
import OSLog
import Security
import SQLite3

/// SQLite 固定析构标记（与 `EncryptedSQLiteCacheStore` 同口径）：绑定文本/Blob 后由 SQLite 复制。
private let draftSQLiteTransient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

public enum SQLiteDraftRowKey {
    public static let draftPrefix = "draft:"
    public static let outboxPrefix = "outbox:"
    public static let lastKey = "meta:lastKey"
    /// 非 `DraftBook.Archive` JSON 的整包数据（兼容既有 `DraftStorage` 任意字节读写契约）单行保存。
    public static let archiveBlob = "blob:archive"
}

public enum SQLiteDraftStorageError: Error, Equatable, Sendable {
    case decryptionFailed, corruption
    case sqlite(Int32)
}

/// 与 `DraftBook.Archive` 同形的镜像：键名/类型逐字段一致，保证既有整档 JSON 与行级记录无损互转。
struct DraftArchiveEnvelope: Codable, Sendable {
    var drafts: [DraftKey: ComposerDraft]
    var outbox: [SendSnapshot]
    var lastKey: DraftKey?
}

/// MAC-03：行级加密 SQLite 草稿仓（SQLite3 + WAL + busy_timeout 3000ms + AES-256-GCM）。表 `drafts_v2(draft_key TEXT PRIMARY KEY, window_claim TEXT, updated_at REAL NOT NULL, sealed_blob BLOB NOT NULL)`；
/// 每条草稿 / 待发快照 / lastKey 独立一行，AAD = `"\(account.identifier):\(rowKey)"`；整档 `DraftStorage`
/// 协议按实例基线差量 upsert/delete（不同 draft_key 零覆盖冲突，同 key 后写覆盖前写）；旧 `Drafts-v1/<64hex>`
/// 首次打开解密导入并重命名 `.migrated-v2`（失败保留 `.orphan-*`）；`wipe(for:)` 删库与 `-wal`/`-shm`/Keychain 密钥，`evictKey(for:)` 仅擦内存密钥。
@MainActor
public final class SQLiteDraftStorage: DraftStorage {
    public typealias KeyProvider = (AccountNamespace, Bool) throws -> SymmetricKey
    private struct RowValue { let plaintext: Data; let windowClaim: String? }
    private struct StoredRow { let key: String; let windowClaim: String?; let updatedAt: Double; let sealed: Data }

    private let directory: URL
    private let legacyDirectory: URL
    private let windowClaim: String?
    private let explicitKeyProvider: KeyProvider?
    private let keyProvider: KeyProvider
    private var keys: [AccountNamespace: SecureKeyBox] = [:]
    /// 本实例上次读/写的行明文摘要：仅用于差量写，不保留明文。
    private var baselines: [AccountNamespace: [String: Data]] = [:]
    private static let log = Logger(subsystem: FachuanLog.subsystem, category: FachuanLogCategory.store.rawValue)
    private static let sqliteHeader = Data("SQLite format 3\0".utf8)

    /// `directory` 默认 `<AppSupport>/<BundleID>/Drafts-v2`，`legacyDirectory` 默认同目录或 `Drafts-v1`。
    public init(directory: URL? = nil, legacyDirectory: URL? = nil, windowClaim: String? = nil,
                keyProvider: KeyProvider? = nil) {
        let base = URL.applicationSupportDirectory.appending(path: Bundle.main.bundleIdentifier ?? "Fachuan")
        if let directory {
            self.directory = directory
            self.legacyDirectory = legacyDirectory ?? directory
        } else {
            self.directory = base.appending(path: "Drafts-v2", directoryHint: .isDirectory)
            self.legacyDirectory = legacyDirectory ?? base.appending(path: "Drafts-v1", directoryHint: .isDirectory)
        }
        self.windowClaim = windowClaim
        self.explicitKeyProvider = keyProvider
        self.keyProvider = keyProvider ?? Self.keychainKey
    }
    /// 同账号同目录/同密钥的新实例（副窗/标签页各自独立基线，WAL 行级并发不互盖）。
    public func makeSibling(windowClaim: String) -> SQLiteDraftStorage {
        SQLiteDraftStorage(directory: directory, legacyDirectory: legacyDirectory, windowClaim: windowClaim, keyProvider: explicitKeyProvider)
    }
    /// 草稿行的稳定主键（不含账号标识；账号由独立数据库文件 + AAD 绑定）。
    public nonisolated static func rowKey(for key: DraftKey) -> String {
        let destination: String
        switch key.destination {
        case .session(let id): destination = "s:\(id)"
        case .local(let uuid): destination = "l:\(uuid.uuidString)"
        }
        let kind = key.kind?.rawValue ?? "-"
        return "\(SQLiteDraftRowKey.draftPrefix)\(destination)|\(kind)|\(key.refID.map { String($0) } ?? "-")"
    }
    public nonisolated static func outboxRowKey(for id: UUID) -> String {
        "\(SQLiteDraftRowKey.outboxPrefix)\(id.uuidString)"
    }

    // MARK: - DraftStorage（整档协议）

    public func read(for account: AccountNamespace) throws -> Data? {
        let dbURL = try prepareDatabase(for: account)
        guard fileExists(dbURL) else { return nil }
        let key: SymmetricKey
        do {
            key = try symmetricKey(for: account, create: false)
        } catch KeychainStoreError.unexpectedStatus(errSecItemNotFound) {
            // 密文在而密钥永久丢失：保留原件为 `.orphan-*`，本轮按无旧档启动并用新密钥重建可写档案。
            let backup = try quarantineDatabase(at: dbURL)
            Self.log.warning("draft_db_orphaned_key_missing backup=\(backup.lastPathComponent, privacy: .private)")
            return nil
        }
        let rows = try withDatabase(at: dbURL, create: false) {
            try scan($0, sql: "SELECT draft_key, window_claim, updated_at, sealed_blob FROM drafts_v2 ORDER BY updated_at ASC, draft_key ASC;", map: { try readRow($0) })
        }
        let (data, digests) = try decodeArchive(rows: rows, account: account, key: key)
        baselines[account] = digests
        return data
    }
    public func write(_ data: Data, for account: AccountNamespace) throws {
        let dbURL = try prepareDatabase(for: account)
        try ensureDirectory()
        let exists = fileExists(dbURL)
        let key = try symmetricKey(for: account, create: !exists)
        try applyRowSet(makeRowSet(from: data), account: account, key: key, dbURL: dbURL, createIfNeeded: !exists)
    }

    // MARK: - Row-level API（每条草稿独立 AAD 加密；待发快照走整档同名行）

    @discardableResult
    public func saveDraft(_ draft: ComposerDraft, windowClaim: String? = nil,
                          for account: AccountNamespace) throws -> String {
        try saveEncodedRow(try JSONEncoder().encode(draft), rowKey: Self.rowKey(for: draft.key),
                           windowClaim: windowClaim, account: account)
    }
    public func loadDraft(for key: DraftKey, account: AccountNamespace) throws -> ComposerDraft? {
        guard let plaintext = try loadRowPlaintext(rowKey: Self.rowKey(for: key), account: account) else { return nil }
        let draft: ComposerDraft = try decodeJSON(ComposerDraft.self, from: plaintext)
        guard draft.key == key else { throw SQLiteDraftStorageError.corruption }
        return draft
    }
    public func storedRowKeys(for account: AccountNamespace) throws -> [String] {
        let dbURL = try prepareDatabase(for: account)
        guard fileExists(dbURL) else { return [] }
        return try withDatabase(at: dbURL, create: false) { db in
            try scan(db, sql: "SELECT draft_key FROM drafts_v2 ORDER BY draft_key ASC;") { sqlite3_column_text($0, 0).map { String(cString: $0) } }.compactMap { $0 }
        }
    }

    // MARK: - Key lifecycle

    /// 屏锁/退后台：只擦内存密钥；磁盘密文与 Keychain 项保留，下次读写按需重取。
    public func evictKey(for account: AccountNamespace) { keys.removeValue(forKey: account)?.wipe() }
    public func evictMemoryKeys() {
        for box in keys.values { box.wipe() }
        keys.removeAll()
    }
    /// 彻底销毁某账号草稿库（清本机数据 / 账号注销）：删密文（含 -wal/-shm 与备份）→ 删 Keychain 项 → 擦内存密钥；幂等。
    public func wipe(for account: AccountNamespace) throws {
        let dbURL = try accountPath(in: directory, for: account)
        let legacyURL = try accountPath(in: legacyDirectory, for: account)
        let fm = FileManager.default
        for base in Set([dbURL.path, legacyURL.path]) {
            for suffix in ["", "-wal", "-shm"] { try? fm.removeItem(at: URL(fileURLWithPath: base + suffix)) }
        }
        let prefixes = [account.identifier + ".orphan-", account.identifier + ".migrated-v2", account.identifier + "-wal.", account.identifier + "-shm."]
        for dir in Set([directory, legacyDirectory]) {
            let entries = (try? fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)) ?? []
            for entry in entries where prefixes.contains(where: { entry.lastPathComponent.hasPrefix($0) }) {
                try? fm.removeItem(at: entry)
            }
        }
        if explicitKeyProvider == nil {
            LocalKeychainKeyStore.delete(service: LocalKeychainKeyStore.draftsService, account: account.identifier)
        }
        keys.removeValue(forKey: account)?.wipe()
        baselines.removeValue(forKey: account)
    }

    // MARK: - Legacy Drafts-v1 migration

    /// 首次打开自动迁移旧单文件并返回账号数据库路径（旧单文件位于 legacyDirectory，或原地在 dbURL 路径）。
    private func prepareDatabase(for account: AccountNamespace) throws -> URL {
        let dbURL = try accountPath(in: directory, for: account)
        let legacyURL = try accountPath(in: legacyDirectory, for: account)
        if fileExists(dbURL) {
            if !isSQLiteDatabase(at: dbURL) { try migrateLegacyFile(at: dbURL, to: dbURL, account: account) }
        } else if fileExists(legacyURL), !isSQLiteDatabase(at: legacyURL) {
            try migrateLegacyFile(at: legacyURL, to: dbURL, account: account)
        }
        return dbURL
    }
    private func migrateLegacyFile(at legacyURL: URL, to dbURL: URL, account: AccountNamespace) throws {
        let fm = FileManager.default
        let sealed = try Data(contentsOf: legacyURL)
        let key: SymmetricKey
        do {
            key = try symmetricKey(for: account, create: false)
        } catch KeychainStoreError.unexpectedStatus(errSecItemNotFound) {
            try quarantineOrphan(legacyURL, reason: "key_missing")
            return
        }
        let plaintext: Data
        do {
            let box = try AES.GCM.SealedBox(combined: sealed)
            plaintext = try AES.GCM.open(box, using: key, authenticating: Data(account.identifier.utf8))
        } catch {
            // 旧密钥 / 跨账号拷贝 / 损坏：保留原件为 `.orphan-*`，绝不覆盖或删除。
            try quarantineOrphan(legacyURL, reason: "decrypt_failed")
            return
        }
        let migratedURL = uniqueBackupURL(for: legacyURL, tag: "migrated-v2")
        try fm.moveItem(at: legacyURL, to: migratedURL)
        try? fm.setAttributes([.posixPermissions: 0o600], ofItemAtPath: migratedURL.path)
        do {
            try ensureDirectory()
            baselines.removeValue(forKey: account)
            try applyRowSet(makeRowSet(from: plaintext), account: account, key: key, dbURL: dbURL, createIfNeeded: true)
        } catch {
            // 导入失败回滚旧档名，避免下次启动误判「无旧档」。
            for suffix in ["", "-wal", "-shm"] { try? fm.removeItem(at: URL(fileURLWithPath: dbURL.path + suffix)) }
            if !fileExists(legacyURL) { try? fm.moveItem(at: migratedURL, to: legacyURL) }
            throw error
        }
    }
    private func quarantineOrphan(_ url: URL, reason: String) throws {
        let backup = try quarantine(url, tag: "orphan")
        Self.log.warning("draft_legacy_orphaned_\(reason, privacy: .private) backup=\(backup.lastPathComponent, privacy: .private)")
    }

    // MARK: - Encrypted SQLite I/O

    private func saveEncodedRow(_ plaintext: Data, rowKey: String, windowClaim: String?,
                                account: AccountNamespace) throws -> String {
        let dbURL = try prepareDatabase(for: account)
        try ensureDirectory()
        let exists = fileExists(dbURL)
        let key = try symmetricKey(for: account, create: !exists)
        try upsertRowsOnly([rowKey: RowValue(plaintext: plaintext, windowClaim: windowClaim)],
                           account: account, key: key, dbURL: dbURL, createIfNeeded: !exists)
        return rowKey
    }
    private func loadRowPlaintext(rowKey: String, account: AccountNamespace) throws -> Data? {
        let dbURL = try prepareDatabase(for: account)
        guard fileExists(dbURL) else { return nil }
        let symmetric = try symmetricKey(for: account, create: false)
        let row = try withDatabase(at: dbURL, create: false) { db in
            try scan(db, sql: "SELECT draft_key, window_claim, updated_at, sealed_blob FROM drafts_v2 WHERE draft_key = ? LIMIT 1;", bind: { sqlite3_bind_text($0, 1, rowKey, -1, draftSQLiteTransient) }, map: { try readRow($0) }).first
        }
        guard let row else { return nil }
        let plaintext = try openSealed(row.sealed, account: account, rowKey: row.key, key: symmetric)
        var baseline = baselines[account] ?? [:]
        baseline[rowKey] = Data(SHA256.hash(data: plaintext))
        baselines[account] = baseline
        return plaintext
    }
    private func applyRowSet(_ rows: [String: RowValue], account: AccountNamespace, key: SymmetricKey,
                             dbURL: URL, createIfNeeded: Bool) throws {
        let existing = fileExists(dbURL)
        let baseline = baselines[account] ?? [:]
        let desiredDigests = rows.mapValues { Data(SHA256.hash(data: $0.plaintext)) }
        let upserts = rows.keys.filter { baseline[$0] != desiredDigests[$0] }.sorted()
        let deletes = baseline.keys.filter { rows[$0] == nil }.sorted()
        if existing, upserts.isEmpty, deletes.isEmpty { baselines[account] = desiredDigests; return }
        try persistRowChanges(deletes: deletes, upserts: upserts, rows: rows, account: account,
                              key: key, dbURL: dbURL, createIfNeeded: createIfNeeded || !existing)
        baselines[account] = desiredDigests
    }
    private func upsertRowsOnly(_ rows: [String: RowValue], account: AccountNamespace, key: SymmetricKey,
                                dbURL: URL, createIfNeeded: Bool) throws {
        try persistRowChanges(deletes: [], upserts: rows.keys.sorted(), rows: rows, account: account,
                              key: key, dbURL: dbURL, createIfNeeded: createIfNeeded)
        var baseline = baselines[account] ?? [:]
        for (rowKey, row) in rows { baseline[rowKey] = Data(SHA256.hash(data: row.plaintext)) }
        baselines[account] = baseline
    }
    private func persistRowChanges(deletes: [String], upserts: [String], rows: [String: RowValue],
                                   account: AccountNamespace, key: SymmetricKey, dbURL: URL,
                                   createIfNeeded: Bool) throws {
        try withDatabase(at: dbURL, create: createIfNeeded) { db in
            try transact(db) {
                for rowKey in deletes { try deleteRow(rowKey, db: db) }
                let now = Date().timeIntervalSince1970
                for rowKey in upserts {
                    guard let row = rows[rowKey] else { continue }
                    try upsertRow(rowKey: rowKey, windowClaim: row.windowClaim ?? windowClaim, updatedAt: now, sealed: try seal(row.plaintext, account: account, rowKey: rowKey, key: key), db: db)
                }
            }
            _ = sqlite3_wal_checkpoint_v2(db, nil, SQLITE_CHECKPOINT_TRUNCATE, nil, nil)
        }
        protectFile(at: dbURL)
    }
    private func makeRowSet(from data: Data) -> [String: RowValue] {
        // 非 DraftBook 整档（旧测试/任意字节协议调用）：单行原样封存，read 原样返回。
        if let rows = try? structuredRows(from: data) { return rows }
        return [SQLiteDraftRowKey.archiveBlob: RowValue(plaintext: data, windowClaim: nil)]
    }
    private func structuredRows(from data: Data) throws -> [String: RowValue] {
        let envelope: DraftArchiveEnvelope = try decodeJSON(DraftArchiveEnvelope.self, from: data)
        var rows: [String: RowValue] = [:]
        for (key, draft) in envelope.drafts {
            let rowKey = Self.rowKey(for: key)
            guard key == draft.key, rows[rowKey] == nil else { throw SQLiteDraftStorageError.corruption }
            rows[rowKey] = RowValue(plaintext: try JSONEncoder().encode(draft), windowClaim: nil)
        }
        for snapshot in envelope.outbox {
            let rowKey = Self.outboxRowKey(for: snapshot.id)
            guard rows[rowKey] == nil else { throw SQLiteDraftStorageError.corruption }
            rows[rowKey] = RowValue(plaintext: try JSONEncoder().encode(snapshot), windowClaim: nil)
        }
        if let lastKey = envelope.lastKey {
            rows[SQLiteDraftRowKey.lastKey] = RowValue(plaintext: try JSONEncoder().encode(lastKey), windowClaim: nil)
        }
        return rows
    }
    private func decodeArchive(rows: [StoredRow], account: AccountNamespace,
                               key: SymmetricKey) throws -> (data: Data, digests: [String: Data]) {
        var drafts: [DraftKey: ComposerDraft] = [:]
        var outboxRows: [(updatedAt: Double, rowKey: String, snapshot: SendSnapshot)] = []
        var lastKey: DraftKey?, archiveBlob: Data?
        var digests: [String: Data] = [:]
        for row in rows {
            let plaintext = try openSealed(row.sealed, account: account, rowKey: row.key, key: key)
            digests[row.key] = Data(SHA256.hash(data: plaintext))
            if row.key == SQLiteDraftRowKey.archiveBlob {
                archiveBlob = plaintext
            } else if row.key == SQLiteDraftRowKey.lastKey {
                lastKey = try decodeJSON(DraftKey.self, from: plaintext)
            } else if row.key.hasPrefix(SQLiteDraftRowKey.draftPrefix) {
                let draft: ComposerDraft = try decodeJSON(ComposerDraft.self, from: plaintext)
                guard Self.rowKey(for: draft.key) == row.key, drafts[draft.key] == nil else { throw SQLiteDraftStorageError.corruption }
                drafts[draft.key] = draft
            } else if row.key.hasPrefix(SQLiteDraftRowKey.outboxPrefix) {
                let snapshot: SendSnapshot = try decodeJSON(SendSnapshot.self, from: plaintext)
                guard Self.outboxRowKey(for: snapshot.id) == row.key else { throw SQLiteDraftStorageError.corruption }
                outboxRows.append((row.updatedAt, row.key, snapshot))
            } else {
                throw SQLiteDraftStorageError.corruption
            }
        }
        if let archiveBlob, drafts.isEmpty, outboxRows.isEmpty, lastKey == nil { return (archiveBlob, digests) }
        if archiveBlob != nil { throw SQLiteDraftStorageError.corruption }
        outboxRows.sort { $0.updatedAt == $1.updatedAt ? $0.rowKey < $1.rowKey : $0.updatedAt < $1.updatedAt }
        let envelope = DraftArchiveEnvelope(drafts: drafts, outbox: outboxRows.map { $0.snapshot }, lastKey: lastKey)
        return (try JSONEncoder().encode(envelope), digests)
    }

    // MARK: - SQLite primitives

    private func withDatabase<T>(at url: URL, create: Bool, _ body: (OpaquePointer) throws -> T) throws -> T {
        var db: OpaquePointer?
        let flags = SQLITE_OPEN_READWRITE | SQLITE_OPEN_FULLMUTEX | (create ? SQLITE_OPEN_CREATE : 0)
        let openCode = sqlite3_open_v2(url.path, &db, flags, nil)
        guard openCode == SQLITE_OK, let db else {
            let code = openCode == SQLITE_OK ? sqlite3_errcode(db) : openCode
            if let db { sqlite3_close(db) }
            throw SQLiteDraftStorageError.sqlite(code)
        }
        defer { sqlite3_close(db) }
        sqlite3_busy_timeout(db, 3000)
        if create {
            try exec(db, "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA user_version=2;")
            try exec(db, "CREATE TABLE IF NOT EXISTS drafts_v2 (draft_key TEXT PRIMARY KEY, window_claim TEXT, updated_at REAL NOT NULL, sealed_blob BLOB NOT NULL);")
        }
        return try body(db)
    }
    private func prepare(_ db: OpaquePointer, _ sql: String) throws -> OpaquePointer {
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
            let code = sqlite3_errcode(db)
            sqlite3_finalize(stmt)
            throw SQLiteDraftStorageError.sqlite(code)
        }
        return stmt
    }
    private func scan<T>(_ db: OpaquePointer, sql: String, bind: (OpaquePointer) -> Void = { _ in },
                         map: (OpaquePointer) throws -> T) throws -> [T] {
        let stmt = try prepare(db, sql)
        defer { sqlite3_finalize(stmt) }
        bind(stmt)
        var out: [T] = []
        while true {
            let rc = sqlite3_step(stmt)
            if rc == SQLITE_ROW { out.append(try map(stmt)) }
            else if rc == SQLITE_DONE { return out }
            else { throw SQLiteDraftStorageError.sqlite(sqlite3_errcode(db)) }
        }
    }
    private func run(_ db: OpaquePointer, sql: String, bind: (OpaquePointer) -> Void) throws {
        let stmt = try prepare(db, sql)
        defer { sqlite3_finalize(stmt) }
        bind(stmt)
        guard sqlite3_step(stmt) == SQLITE_DONE else { throw SQLiteDraftStorageError.sqlite(sqlite3_errcode(db)) }
    }
    private func exec(_ db: OpaquePointer, _ sql: String) throws {
        var error: UnsafeMutablePointer<CChar>?
        let code = sqlite3_exec(db, sql, nil, nil, &error)
        if let error { sqlite3_free(error) }
        guard code == SQLITE_OK else { throw SQLiteDraftStorageError.sqlite(code) }
    }
    private func transact(_ db: OpaquePointer, _ body: () throws -> Void) throws {
        try exec(db, "BEGIN IMMEDIATE;")
        do { try body(); try exec(db, "COMMIT;") }
        catch { try? exec(db, "ROLLBACK;"); throw error }
    }
    private func readRow(_ stmt: OpaquePointer) throws -> StoredRow {
        guard let keyText = sqlite3_column_text(stmt, 0) else { throw SQLiteDraftStorageError.corruption }
        let claim = sqlite3_column_type(stmt, 1) == SQLITE_NULL
            ? nil : sqlite3_column_text(stmt, 1).map { String(cString: $0) }
        let count = Int(sqlite3_column_bytes(stmt, 3))
        guard let blob = sqlite3_column_blob(stmt, 3), count > 0 else { throw SQLiteDraftStorageError.corruption }
        return StoredRow(key: String(cString: keyText), windowClaim: claim,
                         updatedAt: sqlite3_column_double(stmt, 2), sealed: Data(bytes: blob, count: count))
    }
    private func upsertRow(rowKey: String, windowClaim: String?, updatedAt: Double,
                           sealed: Data, db: OpaquePointer) throws {
        let sql = "INSERT INTO drafts_v2 (draft_key, window_claim, updated_at, sealed_blob) VALUES (?, ?, ?, ?)"
            + " ON CONFLICT(draft_key) DO UPDATE SET window_claim = excluded.window_claim,"
            + " updated_at = excluded.updated_at, sealed_blob = excluded.sealed_blob;"
        try run(db, sql: sql) { stmt in
            sqlite3_bind_text(stmt, 1, rowKey, -1, draftSQLiteTransient)
            if let windowClaim { sqlite3_bind_text(stmt, 2, windowClaim, -1, draftSQLiteTransient) }
            else { sqlite3_bind_null(stmt, 2) }
            sqlite3_bind_double(stmt, 3, updatedAt)
            sealed.withUnsafeBytes { raw in
                _ = sqlite3_bind_blob(stmt, 4, raw.baseAddress, Int32(sealed.count), draftSQLiteTransient)
            }
        }
    }
    private func deleteRow(_ rowKey: String, db: OpaquePointer) throws {
        try run(db, sql: "DELETE FROM drafts_v2 WHERE draft_key = ?;") { stmt in
            sqlite3_bind_text(stmt, 1, rowKey, -1, draftSQLiteTransient)
        }
    }

    // MARK: - Crypto / filesystem helpers

    private func seal(_ plaintext: Data, account: AccountNamespace, rowKey: String, key: SymmetricKey) throws -> Data {
        do {
            guard let combined = try AES.GCM.seal(plaintext, using: key, authenticating: Data("\(account.identifier):\(rowKey)".utf8)).combined else {
                throw SQLiteDraftStorageError.corruption
            }
            return combined
        } catch let error as SQLiteDraftStorageError { throw error }
        catch { throw SQLiteDraftStorageError.decryptionFailed }
    }
    private func openSealed(_ sealed: Data, account: AccountNamespace, rowKey: String, key: SymmetricKey) throws -> Data {
        do {
            let box = try AES.GCM.SealedBox(combined: sealed)
            return try AES.GCM.open(box, using: key, authenticating: Data("\(account.identifier):\(rowKey)".utf8))
        } catch { throw SQLiteDraftStorageError.decryptionFailed }
    }
    private func decodeJSON<T: Decodable>(_ type: T.Type, from data: Data) throws -> T {
        do { return try JSONDecoder().decode(type, from: data) } catch { throw SQLiteDraftStorageError.corruption }
    }
    private func accountPath(in dir: URL, for account: AccountNamespace) throws -> URL {
        guard account.isPersistent, account.identifier.count == 64, account.identifier.allSatisfy(\.isHexDigit) else { throw CocoaError(.fileWriteInvalidFileName) }
        return dir.appending(path: account.identifier)
    }
    private func fileExists(_ url: URL) -> Bool { FileManager.default.fileExists(atPath: url.path) }
    private func isSQLiteDatabase(at url: URL) -> Bool {
        guard let handle = try? FileHandle(forReadingFrom: url) else { return false }
        defer { try? handle.close() }
        return ((try? handle.read(upToCount: Self.sqliteHeader.count)) ?? Data()) == Self.sqliteHeader
    }
    private func ensureDirectory() throws {
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        // 已存在目录不会随 createDirectory(attributes:) 收紧权限，显式再设一次。
        try? FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: directory.path)
        try? setExcludedFromBackup(directory)
    }
    private func setExcludedFromBackup(_ url: URL) throws {
        var mutable = url
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try mutable.setResourceValues(values)
    }
    private func protectFile(at url: URL) {
        try? setExcludedFromBackup(url)
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
        for suffix in ["-wal", "-shm"] { try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path + suffix) }
        #if os(iOS)
        try? FileManager.default.setAttributes([.protectionKey: FileProtectionType.complete], ofItemAtPath: url.path)
        #endif
    }
    private func uniqueBackupURL(for url: URL, tag: String) -> URL {
        var candidate = url.appendingPathExtension(tag)
        var suffix = 1
        while fileExists(candidate) { candidate = url.appendingPathExtension("\(tag)-\(suffix)"); suffix += 1 }
        return candidate
    }
    private func quarantine(_ url: URL, tag: String) throws -> URL {
        let candidate = uniqueBackupURL(for: url, tag: "\(tag)-\(Int(Date().timeIntervalSince1970))")
        try FileManager.default.moveItem(at: url, to: candidate)
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: candidate.path)
        return candidate
    }
    private func quarantineDatabase(at dbURL: URL) throws -> URL {
        let backup = try quarantine(dbURL, tag: "orphan")
        for suffix in ["-wal", "-shm"] where fileExists(URL(fileURLWithPath: dbURL.path + suffix)) {
            try? FileManager.default.moveItem(at: URL(fileURLWithPath: dbURL.path + suffix), to: URL(fileURLWithPath: backup.path + suffix))
        }
        return backup
    }
    private func symmetricKey(for account: AccountNamespace, create: Bool) throws -> SymmetricKey {
        if let cached = keys[account] { return cached.symmetricKey }
        let value = try keyProvider(account, create)
        keys[account] = SecureKeyBox(value)
        return value
    }
    private static func keychainKey(_ account: AccountNamespace, create: Bool) throws -> SymmetricKey {
        try LocalKeychainKeyStore.loadOrCreate(service: LocalKeychainKeyStore.draftsService, account: account.identifier, create: create)
    }
}

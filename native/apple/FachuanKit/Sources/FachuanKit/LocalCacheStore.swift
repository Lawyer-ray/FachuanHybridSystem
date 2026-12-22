import CryptoKit
import Foundation
import Security
import SQLite3

/// 本地加密只读缓存协议（冷启动秒开、法庭/高铁弱网离线查阅）。
/// 写操作仍以服务端权威为准，缓存绝不替代业务提交或归属核验。
public protocol CopilotCacheStore: Sendable {
    func loadSessions(for account: AccountNamespace) async -> [AgentSession]?
    func saveSessions(_ sessions: [AgentSession], for account: AccountNamespace) async
    func loadHistory(sessionId: String, for account: AccountNamespace) async -> [AgentHistoryMessage]?
    func saveHistory(_ rows: [AgentHistoryMessage], sessionId: String, for account: AccountNamespace) async
    func deleteSession(_ sessionId: String, for account: AccountNamespace) async
    func clear(for account: AccountNamespace) async
}

private let sqliteTransient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

/// 基于系统 `SQLite3` + `CryptoKit`（AES-256-GCM）的按账号隔离本地加密缓存。
///
/// - 零第三方依赖，iOS 17 / macOS 14 原生内置。
/// - 按 `AccountNamespace` 独立分库，不入 iCloud/iTunes 备份（`isExcludedFromBackup = true`）。
/// - 每条记录使用独立 AAD（`account.identifier:record_key`）做 AES-GCM 认证加密；
///   即使读取磁盘 `.sqlite` 文件也看不到任何案名、标题或对话正文。
/// - LRU 限制最多保留最近 `maxSessionHistories` 个会话的历史页，避免磁盘无限膨胀。
public actor EncryptedSQLiteCacheStore: CopilotCacheStore {
    public typealias KeyProvider = @Sendable (AccountNamespace, Bool) throws -> SymmetricKey

    private let directory: URL
    private let keyProvider: KeyProvider
    private let maxSessionHistories: Int
    private var keyCache: [AccountNamespace: SymmetricKey] = [:]

    public init(
        directory: URL? = nil,
        maxSessionHistories: Int = 100,
        keyProvider: KeyProvider? = nil
    ) {
        self.directory = directory ?? URL.applicationSupportDirectory
            .appending(path: Bundle.main.bundleIdentifier ?? "Fachuan")
            .appending(path: "Cache-v1", directoryHint: .isDirectory)
        self.maxSessionHistories = max(10, maxSessionHistories)
        self.keyProvider = keyProvider ?? Self.keychainKey
    }

    public func loadSessions(for account: AccountNamespace) async -> [AgentSession]? {
        read([AgentSession].self, recordKey: "sessions", account: account)
    }

    public func saveSessions(_ sessions: [AgentSession], for account: AccountNamespace) async {
        write(Array(sessions.prefix(200)), recordKey: "sessions", account: account)
    }

    public func loadHistory(sessionId: String, for account: AccountNamespace) async -> [AgentHistoryMessage]? {
        guard !sessionId.isEmpty else { return nil }
        return read([AgentHistoryMessage].self, recordKey: "history:\(sessionId)", account: account)
    }

    public func saveHistory(_ rows: [AgentHistoryMessage], sessionId: String, for account: AccountNamespace) async {
        guard !sessionId.isEmpty else { return }
        write(Array(rows.suffix(200)), recordKey: "history:\(sessionId)", account: account)
        evictOldHistories(account: account)
    }

    public func deleteSession(_ sessionId: String, for account: AccountNamespace) async {
        guard !sessionId.isEmpty, let dbURL = databaseURL(for: account) else { return }
        guard FileManager.default.fileExists(atPath: dbURL.path) else { return }
        withDatabase(at: dbURL, createIfNeeded: false) { db in
            var stmt: OpaquePointer?
            defer { sqlite3_finalize(stmt) }
            if sqlite3_prepare_v2(db, "DELETE FROM cache_entries WHERE record_key = ?;", -1, &stmt, nil) == SQLITE_OK {
                sqlite3_bind_text(stmt, 1, "history:\(sessionId)", -1, sqliteTransient)
                sqlite3_step(stmt)
            }
        }
    }

    public func clear(for account: AccountNamespace) async {
        keyCache.removeValue(forKey: account)
        guard let dbURL = databaseURL(for: account) else { return }
        let fm = FileManager.default
        for suffix in ["", "-wal", "-shm"] {
            let candidate = URL(fileURLWithPath: dbURL.path + suffix)
            try? fm.removeItem(at: candidate)
        }
        FachuanLog.record(.cache, level: .info, event: "offline_cache_cleared")
    }

    // MARK: - Encrypted SQLite I/O

    private func read<T: Decodable>(_ type: T.Type, recordKey: String, account: AccountNamespace) -> T? {
        guard let dbURL = databaseURL(for: account),
              FileManager.default.fileExists(atPath: dbURL.path) else { return nil }
        guard let key = try? symmetricKey(for: account, create: false) else { return nil }

        var sealedData: Data?
        withDatabase(at: dbURL, createIfNeeded: false) { db in
            var stmt: OpaquePointer?
            defer { sqlite3_finalize(stmt) }
            let sql = "SELECT payload FROM cache_entries WHERE record_key = ? LIMIT 1;"
            guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else { return }
            sqlite3_bind_text(stmt, 1, recordKey, -1, sqliteTransient)
            if sqlite3_step(stmt) == SQLITE_ROW, let bytes = sqlite3_column_blob(stmt, 0) {
                let count = Int(sqlite3_column_bytes(stmt, 0))
                sealedData = Data(bytes: bytes, count: count)
            }
        }

        guard let sealed = sealedData else { return nil }
        do {
            let box = try AES.GCM.SealedBox(combined: sealed)
            let aad = Data("\(account.identifier):\(recordKey)".utf8)
            let plaintext = try AES.GCM.open(box, using: key, authenticating: aad)
            return try FachuanJSON.decoder().decode(T.self, from: plaintext)
        } catch {
            FachuanLog.record(.cache, level: .warning, event: "cache_decrypt_or_decode_failed")
            return nil
        }
    }

    private func write<T: Encodable>(_ value: T, recordKey: String, account: AccountNamespace) {
        guard let dbURL = databaseURL(for: account) else { return }
        do {
            let key = try symmetricKey(for: account, create: true)
            let plaintext = try FachuanJSON.encoder().encode(value)
            let aad = Data("\(account.identifier):\(recordKey)".utf8)
            let sealed = try AES.GCM.seal(plaintext, using: key, authenticating: aad)
            guard let combined = sealed.combined else { return }

            try ensureDirectory()
            withDatabase(at: dbURL, createIfNeeded: true) { db in
                var stmt: OpaquePointer?
                defer { sqlite3_finalize(stmt) }
                let sql = """
                INSERT INTO cache_entries (record_key, payload, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(record_key) DO UPDATE SET
                    payload = excluded.payload,
                    updated_at = excluded.updated_at;
                """
                guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else { return }
                sqlite3_bind_text(stmt, 1, recordKey, -1, sqliteTransient)
                combined.withUnsafeBytes { raw in
                    _ = sqlite3_bind_blob(stmt, 2, raw.baseAddress, Int32(combined.count), sqliteTransient)
                }
                sqlite3_bind_double(stmt, 3, Date().timeIntervalSince1970)
                sqlite3_step(stmt)
            }
            protectFile(at: dbURL)
        } catch {
            FachuanLog.record(.cache, level: .warning, event: "cache_write_failed")
        }
    }

    private func evictOldHistories(account: AccountNamespace) {
        guard let dbURL = databaseURL(for: account) else { return }
        withDatabase(at: dbURL, createIfNeeded: false) { db in
            var stmt: OpaquePointer?
            defer { sqlite3_finalize(stmt) }
            let sql = """
            DELETE FROM cache_entries
            WHERE record_key LIKE 'history:%'
              AND record_key NOT IN (
                  SELECT record_key FROM cache_entries
                  WHERE record_key LIKE 'history:%'
                  ORDER BY updated_at DESC
                  LIMIT ?
              );
            """
            guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else { return }
            sqlite3_bind_int(stmt, 1, Int32(maxSessionHistories))
            sqlite3_step(stmt)
        }
    }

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
            sqlite3_exec(db, "PRAGMA user_version=1;", nil, nil, nil)
            sqlite3_exec(
                db,
                "CREATE TABLE IF NOT EXISTS cache_entries (record_key TEXT PRIMARY KEY, payload BLOB NOT NULL, updated_at REAL NOT NULL);",
                nil, nil, nil
            )
        }
        body(db)
    }

    private func symmetricKey(for account: AccountNamespace, create: Bool) throws -> SymmetricKey {
        if let cached = keyCache[account] { return cached }
        let key = try keyProvider(account, create)
        keyCache[account] = key
        return key
    }

    private static func keychainKey(_ account: AccountNamespace, create: Bool) throws -> SymmetricKey {
        let base: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: "top.xlaw.fachuan.cache.v1",
            kSecAttrAccount as String: account.identifier,
            kSecAttrSynchronizable as String: false,
        ]
        var query = base
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        if status == errSecSuccess, let bytes = item as? Data, bytes.count == 32 {
            return SymmetricKey(data: bytes)
        }
        guard status == errSecItemNotFound, create else {
            throw KeychainStoreError.unexpectedStatus(status)
        }
        let key = SymmetricKey(size: .bits256)
        var add = base
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        add[kSecValueData as String] = key.withUnsafeBytes { Data($0) }
        let result = SecItemAdd(add as CFDictionary, nil)
        if result == errSecDuplicateItem { return try keychainKey(account, create: false) }
        guard result == errSecSuccess else { throw KeychainStoreError.unexpectedStatus(result) }
        return key
    }
}

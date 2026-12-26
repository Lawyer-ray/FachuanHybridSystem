import CryptoKit
import Foundation
import OSLog
import Security
import FachuanKit

/// 每个部署/账号一个设备私有密钥和一份原子档案。附件正文不进入档案；原始文件不在这里管理。
@MainActor
final class ProtectedDraftStorage: DraftStorage {
    typealias KeyProvider = (AccountNamespace, Bool) throws -> SymmetricKey
    private let directory: URL
    private let keyProvider: KeyProvider
    private let usesKeychainKeys: Bool
    private var keys: [AccountNamespace: SecureKeyBox] = [:]

    init(directory: URL? = nil, keyProvider: KeyProvider? = nil) {
        self.directory = directory ?? URL.applicationSupportDirectory
            .appending(path: Bundle.main.bundleIdentifier ?? "Fachuan")
            .appending(path: "Drafts-v1", directoryHint: .isDirectory)
        self.usesKeychainKeys = keyProvider == nil
        self.keyProvider = keyProvider ?? Self.keychainKey
    }

    /// 屏锁 / 切后台：只擦除内存里的密钥并在下次读写时从 Keychain 重取；磁盘密文与 Keychain 项保留。
    func evictMemoryKeys() {
        for box in keys.values { box.wipe() }
        keys.removeAll()
    }

    private static let log = Logger(subsystem: FachuanLog.subsystem, category: FachuanLogCategory.store.rawValue)

    /// 彻底销毁某账号的本机草稿与密钥（账号注销 / 清除本机数据）：
    /// 先删密文文件（不可恢复），再删 Keychain 项，最后擦内存密钥；幂等。
    /// 孤儿备份（`<id>.orphan-*`）也一并删除，避免注销后残留旧密文。
    func wipe(for account: AccountNamespace) throws {
        let url = try file(for: account)
        let fm = FileManager.default
        if fm.fileExists(atPath: url.path) {
            try fm.removeItem(at: url)
        }
        if let entries = try? fm.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil) {
            for entry in entries where entry.lastPathComponent.hasPrefix(account.identifier + ".orphan-") {
                try? fm.removeItem(at: entry)
            }
        }
        if usesKeychainKeys {
            LocalKeychainKeyStore.delete(service: LocalKeychainKeyStore.draftsService, account: account.identifier)
        }
        keys.removeValue(forKey: account)?.wipe()
    }

    func read(for account: AccountNamespace) throws -> Data? {
        let url = try file(for: account)
        let sealed: Data
        do { sealed = try Data(contentsOf: url) }
        catch CocoaError.fileReadNoSuchFile { return nil }
        let key: SymmetricKey
        do {
            key = try self.key(for: account, create: false)
        } catch KeychainStoreError.unexpectedStatus(errSecItemNotFound) {
            // 密文档案在而密钥已永久丢失（历史上「迁移后删旧项」缺显式区标记会双杀 DP+旧区，
            // 或用户手动删了钥匙串项）。旧档案已不可解密：保留原件备份（绝不静默丢弃），
            // 按「无旧档」启动，让本轮用新密钥重建可写档案，UI 不陷入永久仅内存。
            let backup = try quarantineOrphanArchive(at: url)
            Self.log.warning("draft_archive_orphaned_key_missing backup=\(backup.lastPathComponent, privacy: .private)")
            return nil
        }
        return try AES.GCM.open(AES.GCM.SealedBox(combined: sealed), using: key,
                                authenticating: Data(account.identifier.utf8))
    }

    /// 把无法解密的旧档案改名保留（0600）。改名失败则抛错：宁可按保护不可用降级，也不覆盖原档。
    private func quarantineOrphanArchive(at url: URL) throws -> URL {
        let fm = FileManager.default
        let stamp = Int(Date().timeIntervalSince1970)
        var backup = url.appendingPathExtension("orphan-\(stamp)")
        var suffix = 1
        while fm.fileExists(atPath: backup.path) {
            backup = url.appendingPathExtension("orphan-\(stamp)-\(suffix)")
            suffix += 1
        }
        try fm.moveItem(at: url, to: backup)
        try? fm.setAttributes([.posixPermissions: 0o600], ofItemAtPath: backup.path)
        return backup
    }

    func write(_ data: Data, for account: AccountNamespace) throws {
        let url = try file(for: account)
        let key = try key(for: account, create: !FileManager.default.fileExists(atPath: url.path))
        let box = try AES.GCM.seal(data, using: key, authenticating: Data(account.identifier.utf8))
        guard let bytes = box.combined else { throw CocoaError(.fileWriteUnknown) }
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        try? FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: directory.path)
        var folder = directory
        var flags = URLResourceValues()
        flags.isExcludedFromBackup = true
        try folder.setResourceValues(flags)
        #if os(iOS)
        try bytes.write(to: url, options: [.atomic, .completeFileProtection])
        #else
        try bytes.write(to: url, options: [.atomic])
        #endif
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
    }

    private func file(for account: AccountNamespace) throws -> URL {
        guard account.isPersistent, account.identifier.count == 64,
              account.identifier.allSatisfy(\.isHexDigit) else { throw CocoaError(.fileWriteInvalidFileName) }
        return directory.appending(path: account.identifier)
    }

    private func key(for account: AccountNamespace, create: Bool) throws -> SymmetricKey {
        if let cached = keys[account] { return cached.symmetricKey }
        let value = try keyProvider(account, create)
        keys[account] = SecureKeyBox(value)
        return value
    }

    private static func keychainKey(_ account: AccountNamespace, create: Bool) throws -> SymmetricKey {
        try LocalKeychainKeyStore.loadOrCreate(
            service: LocalKeychainKeyStore.draftsService,
            account: account.identifier,
            create: create
        )
    }
}

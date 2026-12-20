import CryptoKit
import Foundation
import Security
import FachuanKit

/// 每个部署/账号一个设备私有密钥和一份原子档案。附件正文不进入档案；原始文件不在这里管理。
@MainActor
final class ProtectedDraftStorage: DraftStorage {
    typealias KeyProvider = (AccountNamespace, Bool) throws -> SymmetricKey
    private let directory: URL
    private let keyProvider: KeyProvider
    private var keys: [AccountNamespace: SymmetricKey] = [:]

    init(directory: URL? = nil, keyProvider: KeyProvider? = nil) {
        self.directory = directory ?? URL.applicationSupportDirectory
            .appending(path: Bundle.main.bundleIdentifier ?? "Fachuan")
            .appending(path: "Drafts-v1", directoryHint: .isDirectory)
        self.keyProvider = keyProvider ?? Self.keychainKey
    }

    func read(for account: AccountNamespace) throws -> Data? {
        let url = try file(for: account)
        let sealed: Data
        do { sealed = try Data(contentsOf: url) }
        catch CocoaError.fileReadNoSuchFile { return nil }
        let key = try key(for: account, create: false)
        return try AES.GCM.open(AES.GCM.SealedBox(combined: sealed), using: key,
                                authenticating: Data(account.identifier.utf8))
    }

    func write(_ data: Data, for account: AccountNamespace) throws {
        let url = try file(for: account)
        let key = try key(for: account, create: !FileManager.default.fileExists(atPath: url.path))
        let box = try AES.GCM.seal(data, using: key, authenticating: Data(account.identifier.utf8))
        guard let bytes = box.combined else { throw CocoaError(.fileWriteUnknown) }
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        var folder = directory
        var flags = URLResourceValues()
        flags.isExcludedFromBackup = true
        try folder.setResourceValues(flags)
        #if os(iOS)
        try bytes.write(to: url, options: [.atomic, .completeFileProtection])
        #else
        try bytes.write(to: url, options: [.atomic])
        #endif
    }

    private func file(for account: AccountNamespace) throws -> URL {
        guard account.isPersistent, account.identifier.count == 64,
              account.identifier.allSatisfy(\.isHexDigit) else { throw CocoaError(.fileWriteInvalidFileName) }
        return directory.appending(path: account.identifier)
    }

    private func key(for account: AccountNamespace, create: Bool) throws -> SymmetricKey {
        if let key = keys[account] { return key }
        let value = try keyProvider(account, create)
        keys[account] = value
        return value
    }

    private static func keychainKey(_ account: AccountNamespace, create: Bool) throws -> SymmetricKey {
        let base: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: "top.xlaw.fachuan.drafts.v1",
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
        guard status == errSecItemNotFound, create else { throw KeychainStoreError.unexpectedStatus(status) }
        let key = SymmetricKey(size: .bits256)
        var add = base
        add[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        add[kSecValueData as String] = key.withUnsafeBytes { Data($0) }
        let result = SecItemAdd(add as CFDictionary, nil)
        if result == errSecDuplicateItem { return try keychainKey(account, create: false) }
        guard result == errSecSuccess else { throw KeychainStoreError.unexpectedStatus(result) }
        return key
    }
}

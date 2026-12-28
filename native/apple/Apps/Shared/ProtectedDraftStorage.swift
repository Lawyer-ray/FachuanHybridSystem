import Foundation
import FachuanKit

/// 每个部署/账号一个设备私有密钥和一份加密草稿仓（MAC-03）。
///
/// 旧版把整账号草稿封成 `Drafts-v1/<64hex>` 单文件，副窗口只能 `storage: nil` 内存态；
/// 现在委托 `SQLiteDraftStorage`（WAL 行级加密，按 `draft_key` 独立 AAD 加密）：
/// - 主窗与任意副窗/标签页各持一个实例写不同 `draft_key` 零覆盖冲突；
/// - 首次打开自动把旧 `Drafts-v1/<64hex>` 解密导入 `Drafts-v2` 并保留 `.migrated-v2`；
/// - `evictMemoryKeys()` 屏锁驱逐内存密钥；`wipe(for:)` 连 `-wal`/`-shm` 与 Keychain 项彻底清零。
@MainActor
final class ProtectedDraftStorage: DraftStorage {
    typealias KeyProvider = SQLiteDraftStorage.KeyProvider

    private final class WeakStorageBox {
        weak var value: SQLiteDraftStorage?
        init(_ value: SQLiteDraftStorage) { self.value = value }
    }

    private let storage: SQLiteDraftStorage
    /// 副窗/标签页派生的同账号实例：屏锁驱逐与清除本机数据必须覆盖全部窗口的内存密钥。
    private var windowStorages: [WeakStorageBox] = []

    init(directory: URL? = nil, windowClaim: String? = "main", keyProvider: KeyProvider? = nil) {
        if let directory {
            storage = SQLiteDraftStorage(
                directory: directory,
                legacyDirectory: directory,
                windowClaim: windowClaim,
                keyProvider: keyProvider
            )
        } else {
            storage = SQLiteDraftStorage(windowClaim: windowClaim, keyProvider: keyProvider)
        }
    }

    /// 为同账号的副窗/标签页派生独立存储实例（同目录同密钥、独立 `windowClaim`，WAL 行级并发）。
    func makeWindowStorage(windowClaim: String) -> SQLiteDraftStorage {
        windowStorages.removeAll { $0.value == nil }
        let sibling = storage.makeSibling(windowClaim: windowClaim)
        windowStorages.append(WeakStorageBox(sibling))
        return sibling
    }

    /// 屏锁 / 切后台：只擦除内存里的密钥并在下次读写时从 Keychain 重取；磁盘密文与 Keychain 项保留。
    func evictMemoryKeys() {
        windowStorages.removeAll { $0.value == nil }
        storage.evictMemoryKeys()
        for box in windowStorages { box.value?.evictMemoryKeys() }
    }

    /// 彻底销毁某账号的本机草稿与密钥（账号注销 / 清除本机数据）：先删密文（含 -wal/-shm 与备份），
    /// 再删 Keychain 项，最后擦内存密钥；幂等。
    func wipe(for account: AccountNamespace) throws {
        windowStorages.removeAll { $0.value == nil }
        try storage.wipe(for: account)
        for box in windowStorages { try box.value?.wipe(for: account) }
        windowStorages.removeAll()
    }

    func read(for account: AccountNamespace) throws -> Data? {
        try storage.read(for: account)
    }

    func write(_ data: Data, for account: AccountNamespace) throws {
        try storage.write(data, for: account)
    }
}

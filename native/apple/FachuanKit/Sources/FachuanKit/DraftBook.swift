import CryptoKit
import Foundation
import Observation
import OSLog

/// 由应用提供设备私有存储；Kit 不读偏好，也不接触密钥。读失败和「尚无记录」不同。
@MainActor
public protocol DraftStorage: AnyObject {
    func read(for account: AccountNamespace) throws -> Data?
    func write(_ data: Data, for account: AccountNamespace) throws
}

@MainActor
@Observable
final class DraftBook {
    private struct Archive: Codable {
        var drafts: [DraftKey: ComposerDraft] = [:]
        var outbox: [SendSnapshot] = []
        var lastKey: DraftKey?
    }

    private let account: AccountNamespace
    private var archive = Archive()
    private var inFlight: Set<UUID> = []
    private(set) var selection: SelectionEpoch
    private(set) var isActive = true
    private(set) var memoryOnly = true
    @ObservationIgnored private var storage: (any DraftStorage)?
    @ObservationIgnored private var saveTask: Task<Void, Never>?
    @ObservationIgnored private var dirty = false
    private static let log = Logger(subsystem: FachuanLog.subsystem, category: FachuanLogCategory.store.rawValue)

    init(account: AccountNamespace, storage: (any DraftStorage)?) {
        self.account = account
        let key = DraftKey(account: account, destination: .local(UUID()), scope: .chat)
        selection = SelectionEpoch(key: key, login: UUID(), generation: UUID())
        if account.isPersistent, let storage {
            do {
                if let data = try storage.read(for: account) {
                    let restored = try JSONDecoder().decode(Archive.self, from: data)
                    guard restored.drafts.allSatisfy({ $0.key.account == account && $0.key == $0.value.key }),
                          restored.outbox.allSatisfy({ $0.draft.key.account == account }),
                          restored.lastKey == nil || restored.lastKey?.account == account else {
                        throw CocoaError(.fileReadCorruptFile)
                    }
                    archive = restored
                }
                self.storage = storage
                memoryOnly = false
            } catch {
                // 钥匙串锁定、文件损坏等情形绝不能用空档案覆盖原件。
                self.storage = nil
                // 只记失败类别（不记路径/正文），供 os_log/诊断排障：memoryOnly 降级不再静默。
                // R3-001：failureKind 只输出稳定枚举名（无路径/正文），以 .public 落日志才能在系统日志看到类别。
                Self.log.warning("draft_archive_open_failed kind=\(Self.failureKind(error), privacy: .public)")
            }
        }
        archive.drafts[key] = ComposerDraft(key: key)
    }

    var current: ComposerDraft { archive.drafts[selection.key]! }
    var owner: DraftOwner { DraftOwner(selection: selection, editorID: current.editorID) }
    var lastKey: DraftKey? { archive.lastKey }
    var localDrafts: [ComposerDraft] {
        archive.drafts.values.filter { draft in
            draft.key.sessionID == nil && draft.key != selection.key &&
                (!draft.isEmpty || draft.sendMode == .background || archive.outbox.contains { $0.draft.key == draft.key })
        }
    }
    var recoverable: [SendSnapshot] {
        archive.outbox.filter { $0.draft.key == selection.key && !inFlight.contains($0.id) }
    }

    func hasSubmission(for key: DraftKey) -> Bool {
        archive.outbox.contains { $0.draft.key == key && $0.intent.mode != .message && inFlight.contains($0.id) }
    }

    func hasSubmission(sessionID: String) -> Bool {
        archive.outbox.contains { $0.draft.key.sessionID == sessionID && inFlight.contains($0.id) }
    }

    func matches(_ epoch: SelectionEpoch) -> Bool { isActive && selection == epoch }
    func matches(_ expected: DraftOwner) -> Bool { isActive && owner == expected }

    func select(_ destination: DraftKey.Destination, scope: SessionScope?) {
        guard isActive else { return }
        let key = DraftKey(account: account, destination: destination, scope: scope)
        let previous = selection.key
        if archive.drafts[key] == nil { archive.drafts[key] = ComposerDraft(key: key) }
        selection = SelectionEpoch(key: key, login: selection.login, generation: UUID())
        if previous != key, let old = archive.drafts[previous], old.isEmpty, old.sendMode == .message,
           !archive.outbox.contains(where: { $0.draft.key == previous }) {
            archive.drafts.removeValue(forKey: previous)
        }
        if scope != nil { archive.lastKey = key; dirty = true }
        flush()
    }

    /// 创建回执一次迁移下一稿和本次待发快照，不接管其它操作，也不把焦点从别处抢回来。
    func bindLocal(_ local: DraftKey, to sessionID: String, scope: SessionScope, sendID: UUID? = nil) -> DraftKey? {
        let real = DraftKey(account: account, destination: .session(sessionID), scope: scope)
        guard isActive, local.account == account, local.sessionID == nil, local.matches(scope),
              archive.drafts[real] == nil, var draft = archive.drafts[local] else { return nil }
        if let sendID {
            guard inFlight.contains(sendID), let index = archive.outbox.firstIndex(where: {
                $0.id == sendID && $0.draft.key == local && $0.intent.mode == .message
            }) else { return nil }
            archive.outbox[index] = archive.outbox[index].bound(to: real)
        }
        draft.key = real
        archive.drafts[real] = draft
        archive.drafts[local] = archive.outbox.contains { $0.draft.key == local } ? ComposerDraft(key: local) : nil
        if selection.key == local {
            selection = SelectionEpoch(key: real, login: selection.login, generation: selection.generation)
        }
        if archive.lastKey == local { archive.lastKey = real }
        dirty = true
        flush()
        return real
    }

    func edit(_ expected: DraftOwner, _ change: (inout ComposerDraft) -> Void) {
        guard matches(expected), selection.key.kind != nil else { return }
        var draft = current
        change(&draft)
        guard draft != current else { return }
        draft.revision &+= 1
        archive.drafts[draft.key] = draft
        archive.lastKey = draft.key
        dirty = true
        // 打字期间合并磁盘写；切换、提交、退到后台和退登时同步封存。
        saveTask?.cancel()
        saveTask = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(250))
            guard !Task.isCancelled else { return }
            self?.flush()
        }
    }

    /// 唯一的编辑区交接点。先保留原稿，下一份有独立身份；回执永远不直接清空编辑区。
    func stage(_ snapshot: SendSnapshot) {
        let original = snapshot.draft
        archive.outbox.append(snapshot)
        inFlight.insert(snapshot.id)
        archive.drafts[original.key] = ComposerDraft(key: original.key, revision: original.revision &+ 1)
        archive.lastKey = original.key
        dirty = true
        flush()
    }

    func pending(_ id: UUID, for key: DraftKey) -> SendSnapshot? {
        archive.outbox.first { $0.id == id && $0.draft.key == key }
    }

    /// POST 可能送达时不能自动填回编辑器；否则再按一次发送就会悄悄换键。
    func hold(_ id: UUID) { inFlight.remove(id) }

    func resume(_ snapshot: SendSnapshot) -> Bool {
        guard isActive, snapshot.draft.key == selection.key,
              pending(snapshot.id, for: selection.key) == snapshot else { return false }
        return inFlight.insert(snapshot.id).inserted
    }

    /// 对账可以晚于本地订阅结束；仅匹配的操作可清理对应的快照。
    @discardableResult
    func finish(_ snapshot: SendSnapshot, confirmed: Bool) -> ComposerDraft? {
        let key = snapshot.draft.key
        guard isActive, let saved = pending(snapshot.id, for: key),
              saved.draft.revision == snapshot.draft.revision else { return nil }
        let wasActive = inFlight.remove(snapshot.id) != nil
        var restored: ComposerDraft?
        if confirmed {
            archive.outbox.removeAll { $0.id == snapshot.id }
        } else if wasActive, let editing = archive.drafts[key], editing.revision == snapshot.draft.revision &+ 1,
                  editing.isEmpty {
            restore(saved, replacing: editing)
            restored = archive.drafts[key]
        } // 已编辑下一稿时旧快照仍在待发区，交给用户取回。
        dirty = true
        flush()
        return restored
    }

    func recover(_ id: UUID) {
        guard isActive, current.isEmpty, let saved = recoverable.first(where: { $0.id == id }) else { return }
        restore(saved, replacing: current)
        dirty = true
        flush()
    }

    private func restore(_ snapshot: SendSnapshot, replacing editing: ComposerDraft) {
        var draft = snapshot.draft
        draft.revision = editing.revision &+ 1
        draft.editorID = UUID()
        archive.drafts[draft.key] = draft
        archive.outbox.removeAll { $0.id == snapshot.id }
    }

    func discardSession(_ id: String) {
        guard isActive else { return }
        if selection.key.sessionID == id { select(.local(UUID()), scope: .chat) }
        archive.drafts = archive.drafts.filter { $0.key.sessionID != id }
        for item in archive.outbox where item.draft.key.sessionID == id { inFlight.remove(item.id) }
        archive.outbox.removeAll { $0.draft.key.sessionID == id }
        if archive.lastKey?.sessionID == id { archive.lastKey = nil }
        dirty = true
        flush()
    }

    func flush() {
        saveTask?.cancel()
        saveTask = nil
        guard dirty, let storage, isActive else { return }
        do {
            var saved = archive
            saved.drafts = saved.drafts.filter { key, draft in
                key.kind != nil && (!draft.isEmpty || draft.sendMode == .background || saved.outbox.contains { $0.draft.key == key })
            }
            try storage.write(JSONEncoder().encode(saved), for: account)
            dirty = false
            memoryOnly = false
        } catch {
            memoryOnly = true
            Self.log.warning("draft_archive_write_failed kind=\(Self.failureKind(error), privacy: .public)")
        }
    }

    /// 脱敏错误分类：只输出稳定枚举名，不拿 `localizedDescription`（可能带路径）。
    /// internal 供单测直接钉住「AES 鉴权失败 = crypto_auth」等映射（R3-001）。
    static func failureKind(_ error: Error) -> String {
        if let keychain = error as? KeychainStoreError {
            switch keychain {
            case .unexpectedStatus(let status): return "keychain_\(status)"
            case .encodingFailed: return "encoding"
            }
        }
        if let crypto = error as? CryptoKitError {
            // AES.GCM.open 在密钥不配套（密文与 Keychain 密钥失配）/密文被改时抛 authenticationFailure；
            // 畸形 SealedBox 等归 crypto_other。都不带 localizedDescription。
            switch crypto {
            case .authenticationFailure: return "crypto_auth"
            default: return "crypto_other"
            }
        }
        if error is CocoaError { return "cocoa_\(((error as NSError).code))" }
        return "other"
    }

    func invalidate() {
        flush()
        isActive = false
        storage = nil
        inFlight.removeAll()
        let key = DraftKey(account: .temporary, destination: .local(UUID()), scope: nil)
        selection = SelectionEpoch(key: key, login: UUID(), generation: UUID())
        archive = Archive(drafts: [key: ComposerDraft(key: key)])
    }
}

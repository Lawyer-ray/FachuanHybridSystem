import CoreSpotlight
import CryptoKit
import Foundation
import UniformTypeIdentifiers
import FachuanKit

/// Spotlight 系统索引后端的最小抽象：生产走命名 `CSSearchableIndex`，测试注入内存假实现
/// （测试宿主绝不能触碰真实系统索引）。
@MainActor
protocol SpotlightIndexBackend: AnyObject {
    func index(_ items: [CSSearchableItem]) async throws
    func delete(identifiers: [String]) async throws
    func delete(domainIdentifiers: [String]) async throws
    func deleteAll() async throws
}

/// 生产实现：包一层 `CSSearchableIndex`，把 completionHandler 转成 async throws。
///
/// Swift 6 并发安全：CoreSpotlight 会在后台队列回调 completionHandler；若闭包继承
/// `@MainActor` 隔离，后台回调会被 actor 校验拦下并触发 `dispatch_assert_queue_fail` 闪退。
/// 四个系统调用统一经 `nonisolated static` 辅助函数发出，让 completion 闭包在非隔离
/// 上下文执行（与 `SpeechDictationController` / `ShareViewController` 同款桥接）。
@MainActor
final class SystemSpotlightBackend: SpotlightIndexBackend {
    private let index: CSSearchableIndex

    init(index: CSSearchableIndex) {
        self.index = index
    }

    func index(_ items: [CSSearchableItem]) async throws {
        let index = self.index
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            Self.indexAwait(index, items: items, continuation: continuation)
        }
    }

    func delete(identifiers: [String]) async throws {
        let index = self.index
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            Self.deleteAwait(index, identifiers: identifiers, continuation: continuation)
        }
    }

    func delete(domainIdentifiers: [String]) async throws {
        let index = self.index
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            Self.deleteDomainAwait(index, domainIdentifiers: domainIdentifiers, continuation: continuation)
        }
    }

    func deleteAll() async throws {
        let index = self.index
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            Self.deleteAllAwait(index, continuation: continuation)
        }
    }

    // MARK: - Nonisolated ObjC Callback Bridges (Swift 6 后台回调隔离守卫)

    private nonisolated static func indexAwait(
        _ index: CSSearchableIndex,
        items: [CSSearchableItem],
        continuation: CheckedContinuation<Void, Error>
    ) {
        index.indexSearchableItems(items) { error in
            resume(continuation, error: error)
        }
    }

    private nonisolated static func deleteAwait(
        _ index: CSSearchableIndex,
        identifiers: [String],
        continuation: CheckedContinuation<Void, Error>
    ) {
        index.deleteSearchableItems(withIdentifiers: identifiers) { error in
            resume(continuation, error: error)
        }
    }

    private nonisolated static func deleteDomainAwait(
        _ index: CSSearchableIndex,
        domainIdentifiers: [String],
        continuation: CheckedContinuation<Void, Error>
    ) {
        index.deleteSearchableItems(withDomainIdentifiers: domainIdentifiers) { error in
            resume(continuation, error: error)
        }
    }

    private nonisolated static func deleteAllAwait(
        _ index: CSSearchableIndex,
        continuation: CheckedContinuation<Void, Error>
    ) {
        index.deleteAllSearchableItems { error in
            resume(continuation, error: error)
        }
    }

    private nonisolated static func resume(
        _ continuation: CheckedContinuation<Void, Error>,
        error: Error?
    ) {
        if let error {
            continuation.resume(throwing: error)
        } else {
            continuation.resume()
        }
    }
}

/// CoreSpotlight 会话索引器（⌘Space 系统聚焦直搜会话标题）。
///
/// 隐私边界：
/// - 默认关闭，须由用户在设置页显式开启；
/// - 仅索引会话标题与固定归属描述，绝不索引对话正文、当事人敏感信息、`scopeName`（案名/合同名）或附件正文；
/// - 指纹表只持久化标题的 SHA-256 哈希与 `updatedAt`，**绝不把标题原文写入 UserDefaults**；
/// - 退登或关闭开关时清空整份索引；系统锁屏 / 隐私遮罩（切后台遮挡、生物识别锁）出现时清空当前账号域，
///   遮罩撤下后再重建；遮罩期间绝不写回；
/// - 生产使用命名索引 `top.xlaw.fachuan.sessions`，首次升级清理旧默认索引一次。
@MainActor
final class SpotlightIndexer {
    static let domainPrefix = "top.xlaw.fachuan.session."
    static let indexName = "top.xlaw.fachuan.sessions"
    static let maxIndexedSessions = 120
    static let indexBatchSize = 100
    static let fixedDescription = "法穿SI Copilot 对话"
    static let fixedKeywords = ["法穿SI Copilot"]
    static let legacyMigrationKey = "fachuan.spotlight.namedIndexMigrated.v1"
    static let indexedStateKey = "fachuan.spotlight.indexedFingerprints.v1"

    /// 单条会话进索引的最小指纹：标题哈希 + 更新时间。相等即视为无需 upsert。
    /// 隐私：`titleHash` 是 SHA-256 十六进制串，持久化到 UserDefaults 的只有它，不是标题原文。
    struct Fingerprint: Equatable, Codable {
        let titleHash: String
        let updatedAt: String
    }

    private struct PendingSync {
        let accountID: String
        let domain: String
        let desired: [String: Fingerprint]
        /// 仅驻留内存：identifier → 标题原文，用于本次 upsert 构造 `CSSearchableItem`，绝不落盘。
        let titles: [String: String]
    }

    private let index: any SpotlightIndexBackend
    private let legacyIndex: (any SpotlightIndexBackend)?
    private let defaults: UserDefaults
    private let debounce: Duration
    private let retryDelay: Duration
    private let maxAttempts: Int

    /// domain → (uniqueIdentifier → 指纹)；跨启动持久化，才能算出「上次索引过、这次已消失」的差集。
    private var indexedByDomain: [String: [String: Fingerprint]] = [:]
    private var maskedAccounts: Set<String> = []
    private var pendingSync: PendingSync?
    private var scheduledSyncTask: Task<Void, Never>?
    private var operationTail: Task<Void, Never>?
    /// 关闭态幂等：默认关闭时每次会话刷新都会调用 `sync(enabled: false)`，
    /// 不能每次都排一次整库 `deleteAll`；仅在进入关闭态后清一次，重新启用后复位。
    private var disabledStateCleared = false

    /// 生产默认构造：命名索引 + 旧默认索引迁移。
    convenience init() {
        self.init(
            index: SystemSpotlightBackend(index: CSSearchableIndex(name: Self.indexName)),
            legacyIndex: SystemSpotlightBackend(index: CSSearchableIndex.default())
        )
    }

    init(
        index: any SpotlightIndexBackend,
        legacyIndex: (any SpotlightIndexBackend)? = nil,
        defaults: UserDefaults = .standard,
        debounce: Duration = .milliseconds(350),
        retryDelay: Duration = .milliseconds(400),
        maxAttempts: Int = 3
    ) {
        self.index = index
        self.legacyIndex = legacyIndex
        self.defaults = defaults
        self.debounce = debounce
        self.retryDelay = retryDelay
        self.maxAttempts = maxAttempts
        if let data = defaults.data(forKey: Self.indexedStateKey) {
            if let decoded = try? JSONDecoder().decode([String: [String: Fingerprint]].self, from: data) {
                indexedByDomain = decoded
            } else {
                // 旧版指纹表（含 title 原文）或任何不兼容结构：整段丢弃并立刻抹掉磁盘残留，
                // 下次 sync 按当前会话列表全量重建。
                defaults.removeObject(forKey: Self.indexedStateKey)
                FachuanLog.record(.spotlight_state_reset, level: .info)
            }
        }
    }

    // MARK: - 对外入口（与 AppModel 现有调用签名保持一致）

    /// 会话列表刷新 / 设置开关 / 解锁恢复时调用。防抖合并多次刷新，按 diff 增量写索引。
    func sync(sessions: [AgentSession], accountID: String, enabled: Bool) {
        guard enabled else {
            clearForDisabledIfNeeded()
            return
        }
        disabledStateCleared = false
        // 锁屏/遮罩期间绝不写回索引，等 resume 再同步
        guard !maskedAccounts.contains(accountID) else { return }

        let domain = Self.domainPrefix + accountID
        let snapshot = Self.desiredSnapshot(sessions: sessions, accountID: accountID)
        let desired = snapshot.fingerprints
        let current = indexedByDomain[domain] ?? [:]

        if desired == current {
            if pendingSync?.domain == domain {
                pendingSync = nil
                scheduledSyncTask?.cancel()
                scheduledSyncTask = nil
            }
            return
        }

        pendingSync = PendingSync(
            accountID: accountID,
            domain: domain,
            desired: desired,
            titles: snapshot.titles
        )
        scheduledSyncTask?.cancel()
        scheduledSyncTask = Task { [weak self] in
            guard let self else { return }
            do {
                try await Task.sleep(for: self.debounce)
            } catch {
                return
            }
            self.flushPendingSync()
        }
    }

    /// Spotlight 关闭态幂等：首次进入关闭态（或刚由开启切回关闭）清一次整库，后续刷新直接跳过。
    private func clearForDisabledIfNeeded() {
        guard !disabledStateCleared else { return }
        clearAll()
    }

    /// 退登 / 关闭开关：取消在途同步，等在途操作结束后清空整份索引。
    func clearAll() {
        // 同步置位：同一刷新周期内连续调用 `sync(enabled: false)` 不会重复排队 deleteAll。
        disabledStateCleared = true
        pendingSync = nil
        scheduledSyncTask?.cancel()
        scheduledSyncTask = nil
        maskedAccounts.removeAll()
        enqueueOperation { [weak self] in
            guard let self else { return }
            await self.migrateLegacyIndexIfNeeded()
            let cleared = await self.performWithRetry { [index = self.index] in
                try await index.deleteAll()
            }
            self.indexedByDomain.removeAll()
            self.persistIndexedState()
            if cleared {
                FachuanLog.record(.spotlight_cleared, level: .info)
            } else {
                // 失败时复位：下次会话刷新（或下次关闭态同步）重试清理，避免残留索引无法自愈。
                self.disabledStateCleared = false
                FachuanLog.record(.spotlight_clear_failed, level: .warning)
            }
        }
    }

    /// 系统锁屏 / 生物识别锁定 / 隐私遮罩出现：只清当前账号域，并屏蔽后续 sync 写回。
    func maskForLock(accountID: String) {
        maskedAccounts.insert(accountID)
        if pendingSync?.accountID == accountID {
            pendingSync = nil
            scheduledSyncTask?.cancel()
            scheduledSyncTask = nil
        }
        let domain = Self.domainPrefix + accountID
        enqueueOperation { [weak self] in
            guard let self else { return }
            let masked = await self.performWithRetry { [index = self.index] in
                try await index.delete(domainIdentifiers: [domain])
            }
            if masked {
                self.indexedByDomain[domain] = nil
                self.persistIndexedState()
                FachuanLog.record(.spotlight_locked_masked, level: .info)
            } else {
                FachuanLog.record(.spotlight_locked_mask_failed, level: .warning)
            }
        }
    }

    /// 解锁且隐私遮罩已撤下：解除屏蔽并重建当前账号域。
    func resume(sessions: [AgentSession], accountID: String, enabled: Bool) {
        maskedAccounts.remove(accountID)
        sync(sessions: sessions, accountID: accountID, enabled: enabled)
    }

    /// 测试/生命周期等待：等当前排队的所有索引操作结束。
    func waitForPendingOperations() async {
        await scheduledSyncTask?.value
        await operationTail?.value
    }

    // MARK: - 串行队列与 diff

    private func enqueueOperation(_ operation: @escaping @MainActor @Sendable () async -> Void) {
        let previous = operationTail
        operationTail = Task { @MainActor in
            await previous?.value
            await operation()
        }
    }

    private func flushPendingSync() {
        scheduledSyncTask = nil
        enqueueOperation { [weak self] in
            guard let self, let pending = self.pendingSync else { return }
            self.pendingSync = nil
            guard !self.maskedAccounts.contains(pending.accountID) else { return }
            let current = self.indexedByDomain[pending.domain] ?? [:]
            guard pending.desired != current else { return }
            await self.applyDiff(pending: pending, current: current)
        }
    }

    private func applyDiff(pending: PendingSync, current: [String: Fingerprint]) async {
        await migrateLegacyIndexIfNeeded()

        let removed = current.keys.filter { pending.desired[$0] == nil }
        let changed = pending.desired.filter { current[$0.key] != $0.value }
        guard !removed.isEmpty || !changed.isEmpty else { return }

        // 1) 消失的会话按 uniqueIdentifier 精确删除，不再整域清空
        var deleteFailed = false
        if !removed.isEmpty {
            let ok = await performWithRetry { [index = self.index] in
                try await index.delete(identifiers: Array(removed))
            }
            if ok {
                for id in removed { indexedByDomain[pending.domain]?[id] = nil }
            } else {
                deleteFailed = true
            }
        }

        // 2) 新增/改名的会话分批 upsert（每批 ≤ 100）；标题只从内存快照取，不落盘
        var failedChanged: Set<String> = []
        var items: [CSSearchableItem] = []
        for (identifier, fingerprint) in changed {
            guard let title = pending.titles[identifier] else {
                failedChanged.insert(identifier)
                continue
            }
            items.append(Self.makeItem(
                identifier: identifier,
                domain: pending.domain,
                title: title,
                updatedAt: fingerprint.updatedAt
            ))
        }
        if !items.isEmpty {
            for batch in items.chunked(into: Self.indexBatchSize) {
                let ok = await performWithRetry { [index = self.index] in
                    try await index.index(batch)
                }
                if !ok {
                    for item in batch {
                        failedChanged.insert(item.uniqueIdentifier)
                    }
                }
            }
        }
        for (identifier, fingerprint) in changed where !failedChanged.contains(identifier) {
            indexedByDomain[pending.domain, default: [:]][identifier] = fingerprint
        }
        // 失败的 changed 条目清掉旧指纹，下次刷新按「新增」重试 upsert
        for identifier in failedChanged {
            indexedByDomain[pending.domain]?[identifier] = nil
        }
        persistIndexedState()

        // 诊断事件与键都必须在 DiagnosticSchema 注册（PR-8 封闭枚举 + 键白名单）：
        // 仅 `.spotlight_indexed` / `.spotlight_index_failed` 带唯一白名单键 `count`。
        if deleteFailed || !failedChanged.isEmpty {
            FachuanLog.record(.spotlight_index_failed, level: .warning, metadata: [
                "count": "\(failedChanged.count)"
            ])
        } else {
            FachuanLog.record(.spotlight_indexed, level: .debug, metadata: [
                "count": "\(changed.count)"
            ])
        }
    }

    @discardableResult
    private func performWithRetry(
        _ body: @escaping @MainActor @Sendable () async throws -> Void
    ) async -> Bool {
        for attempt in 0 ..< maxAttempts {
            do {
                try await body()
                return true
            } catch {
                if attempt < maxAttempts - 1 {
                    try? await Task.sleep(for: retryDelay * (1 << attempt))
                }
            }
        }
        return false
    }

    // MARK: - 旧默认索引迁移

    private func migrateLegacyIndexIfNeeded() async {
        guard !defaults.bool(forKey: Self.legacyMigrationKey) else { return }
        guard let legacyIndex else {
            defaults.set(true, forKey: Self.legacyMigrationKey)
            return
        }
        do {
            try await legacyIndex.deleteAll()
            defaults.set(true, forKey: Self.legacyMigrationKey)
            FachuanLog.record(.spotlight_legacy_index_cleared, level: .info)
        } catch {
            FachuanLog.record(.spotlight_legacy_clear_failed, level: .warning)
        }
    }

    private func persistIndexedState() {
        guard let data = try? JSONEncoder().encode(indexedByDomain) else { return }
        defaults.set(data, forKey: Self.indexedStateKey)
    }

    // MARK: - 期望快照与条目构造（隐私白名单）

    /// 只取按 `updatedAt` 倒序的前 120 条非空标题会话；不再按服务端返回顺序静默截断。
    static func desiredFingerprints(sessions: [AgentSession], accountID: String) -> [String: Fingerprint] {
        desiredSnapshot(sessions: sessions, accountID: accountID).fingerprints
    }

    /// 同时返回持久化指纹（只有标题哈希）与仅内存的标题表（用于构造索引条目）。
    static func desiredSnapshot(
        sessions: [AgentSession],
        accountID: String
    ) -> (fingerprints: [String: Fingerprint], titles: [String: String]) {
        guard !sessions.isEmpty else { return (fingerprints: [:], titles: [:]) }
        // 预解析一次时间戳，避免排序比较器里 O(n log n) 次重复解析（空列表在上面直接短路）。
        let sorted = sessions
            .map { (session: $0, date: parseDate($0.updatedAt)) }
            .sorted { lhs, rhs in
                // 先按解析后的时间比，解析失败再回退 ISO 字符串字典序；同时间用 sessionId 兜底。
                if let left = lhs.date, let right = rhs.date, left != right {
                    return left > right
                }
                if lhs.session.updatedAt != rhs.session.updatedAt {
                    return lhs.session.updatedAt > rhs.session.updatedAt
                }
                return lhs.session.sessionId < rhs.session.sessionId
            }
            .map { $0.session }
        var fingerprints: [String: Fingerprint] = [:]
        var titles: [String: String] = [:]
        for session in sorted {
            guard fingerprints.count < maxIndexedSessions else { break }
            let title = session.title.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !title.isEmpty else { continue }
            let id = identifier(accountID: accountID, sessionID: session.sessionId)
            fingerprints[id] = Fingerprint(titleHash: titleHash(title), updatedAt: session.updatedAt)
            titles[id] = title
        }
        return (fingerprints, titles)
    }

    /// 标题指纹：SHA-256 十六进制串。仅用于判断「标题是否变化」，不可逆推原文。
    static func titleHash(_ title: String) -> String {
        SHA256.hash(data: Data(title.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    /// 属性白名单：title + 固定描述 + 固定关键词 + 修改时间；不写 `scopeName` / 正文 / 附件。
    static func makeItem(identifier: String, domain: String, title: String, updatedAt: String) -> CSSearchableItem {
        let attrs = CSSearchableItemAttributeSet(contentType: .text)
        attrs.title = title
        attrs.contentDescription = fixedDescription
        attrs.keywords = fixedKeywords
        if let date = parseDate(updatedAt) {
            attrs.contentModificationDate = date
        }
        return CSSearchableItem(
            uniqueIdentifier: identifier,
            domainIdentifier: domain,
            attributeSet: attrs
        )
    }

    /// 复用 `SessionFilter.parseTimestamp` 的零分配 ISO-8601 快速解析：覆盖带/不带小数秒、
    /// `T`/空格分隔、`Z`/`±HH[:]MM` 偏移与无时区 UTC 回退，避免每次调用新建
    /// `ISO8601DateFormatter` / `DateFormatter`。
    static func parseDate(_ raw: String) -> Date? {
        SessionFilter.parseTimestamp(raw)
    }

    static func identifier(accountID: String, sessionID: String) -> String {
        "\(accountID)|\(sessionID)"
    }

    static func parseIdentifier(_ raw: String) -> (accountID: String, sessionID: String)? {
        let parts = raw.split(separator: "|", maxSplits: 1).map(String.init)
        guard parts.count == 2, !parts[0].isEmpty, !parts[1].isEmpty else { return nil }
        return (parts[0], parts[1])
    }
}

private extension Array {
    func chunked(into size: Int) -> [[Element]] {
        guard size > 0, count > size else { return isEmpty ? [] : [self] }
        return stride(from: 0, to: count, by: size).map { start in
            Array(self[start ..< Swift.min(start + size, count)])
        }
    }
}

/// Mac ↔ iPhone / iPad Handoff 协调器（`NSUserActivity`）。
enum HandoffCoordinator {
    static let viewSessionActivityType = "top.xlaw.fachuan.view-session"
    static let sessionIDKey = "sessionId"
    static let accountIDKey = "accountID"

    static func configure(_ activity: NSUserActivity, sessionID: String, accountID: String, title: String) {
        activity.title = title.isEmpty ? "法穿SI Copilot 对话" : title
        activity.isEligibleForHandoff = true
        activity.isEligibleForSearch = false
        activity.userInfo = [
            sessionIDKey: sessionID,
            accountIDKey: accountID
        ]
    }

    static func extractSessionRoute(from activity: NSUserActivity) -> (accountID: String, sessionID: String)? {
        guard activity.activityType == viewSessionActivityType,
              let info = activity.userInfo,
              let sessionID = info[sessionIDKey] as? String,
              let accountID = info[accountIDKey] as? String,
              !sessionID.isEmpty, !accountID.isEmpty else {
            return nil
        }
        return (accountID, sessionID)
    }
}

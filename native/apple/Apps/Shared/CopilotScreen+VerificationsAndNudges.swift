// MAC-20 / MAC-21 壳层接线：
// - 证据核验记录（EvidenceVerificationRecord）账号级加密落库 + 《证据三性质证表》导出（Markdown / CSV）；
// - 低频拉 `GET /api/v1/insight/nudges`，经 NudgeCircuitBreaker（连续 3 次忽略静音）后产出侧栏松鼠上下文。
// 本文件只提供扩展方法 / 模型 / 环境桥；`CopilotScreen` / `BotChatView` 的调用点见主控回报 snippet。
import Foundation
import Observation
import SwiftUI
import FachuanKit
import FachuanKitUI

// MARK: - 证据三性质证表导出（纯函数）

enum EvidenceCrossExaminationExport {
    static let documentTitle = "证据三性质证表"
    static let columns = ["序号", "来源", "分层", "版本", "核验结论", "质证批注", "核验人", "核验时间", "同步状态"]

    static func sorted(_ records: [EvidenceVerificationRecord]) -> [EvidenceVerificationRecord] {
        records.sorted { lhs, rhs in
            if lhs.scope != rhs.scope { return lhs.scope < rhs.scope }
            if lhs.sourceKey != rhs.sourceKey { return lhs.sourceKey < rhs.sourceKey }
            if lhs.time != rhs.time { return lhs.time < rhs.time }
            return lhs.decision.rawValue < rhs.decision.rawValue
        }
    }

    /// 生成《证据三性质证表》Markdown 文本；隐私锁开启时返回 `nil`（绝不输出核验正文）。
    static func markdown(
        records: [EvidenceVerificationRecord],
        isPrivacyShielded: Bool,
        scopeTitle: String = "",
        generatedAt: Date = Date()
    ) -> String? {
        guard !isPrivacyShielded else { return nil }
        let rows = sorted(records)
        var lines: [String] = ["# \(documentTitle)", ""]
        let trimmedScope = scopeTitle.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedScope.isEmpty {
            lines.append("- 归属：\(trimmedScope)")
        }
        lines.append("- 生成时间：\(formattedTimestamp(generatedAt))")
        lines.append("- 记录数：\(rows.count)")
        lines.append("")
        lines.append("| \(columns.joined(separator: " | ")) |")
        lines.append("| " + columns.map { _ in "---" }.joined(separator: " | ") + " |")
        for (index, record) in rows.enumerated() {
            let cells = rowValues(record, index: index + 1).map(markdownCell)
            lines.append("| " + cells.joined(separator: " | ") + " |")
        }
        return lines.joined(separator: "\n")
    }

    /// 生成《证据三性质证表》CSV 文本；隐私锁开启时返回 `nil`。
    static func csv(records: [EvidenceVerificationRecord], isPrivacyShielded: Bool) -> String? {
        guard !isPrivacyShielded else { return nil }
        let rows = sorted(records)
        var lines: [String] = [csvRow(columns)]
        for (index, record) in rows.enumerated() {
            lines.append(csvRow(rowValues(record, index: index + 1)))
        }
        return lines.joined(separator: "\n")
    }

    static func rowValues(_ record: EvidenceVerificationRecord, index: Int) -> [String] {
        [
            String(index),
            record.sourceKey,
            record.layer.label,
            record.version,
            record.decision.label,
            record.note,
            record.user,
            formattedTimestamp(record.time),
            record.localOnlyLabel ?? "已同步",
        ]
    }

    static func markdownCell(_ raw: String) -> String {
        raw.replacingOccurrences(of: "\\", with: "\\\\")
            .replacingOccurrences(of: "|", with: "\\|")
            .replacingOccurrences(of: "\r\n", with: "<br>")
            .replacingOccurrences(of: "\n", with: "<br>")
            .replacingOccurrences(of: "\r", with: "<br>")
    }

    static func csvRow(_ values: [String]) -> String {
        values.map(csvCell).joined(separator: ",")
    }

    static func csvCell(_ raw: String) -> String {
        let needsQuoting = raw.contains(",") || raw.contains("\"") || raw.contains("\n") || raw.contains("\r")
        let escaped = raw.replacingOccurrences(of: "\"", with: "\"\"")
        return needsQuoting ? "\"\(escaped)\"" : escaped
    }

    static func formattedTimestamp(_ date: Date) -> String {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.string(from: date)
    }
}

// MARK: - 核验记录加密落库台账（@MainActor @Observable）

/// 证据核验记录的本机台账：内存镜像 + 账号级加密落库（`EvidenceVerificationCache`）。
/// 同一 `(scope, sourceKey, version)` 与 SQLite 的 upsert 语义保持一致。
@MainActor
@Observable
final class EvidenceVerificationLedger {
    private(set) var recordsByKey: [String: [EvidenceVerificationRecord]] = [:]
    private(set) var loadedAccountID: String?

    var allRecords: [EvidenceVerificationRecord] {
        recordsByKey.values.flatMap { $0 }
    }

    func load(account: AccountNamespace) async {
        guard account.isPersistent else {
            recordsByKey = [:]
            loadedAccountID = account.identifier
            return
        }
        let loaded = await EvidenceVerificationCache().loadRecords(for: account)
        recordsByKey = Dictionary(grouping: loaded, by: \.sourceKey)
        loadedAccountID = account.identifier
    }

    /// 记录一条核验决定并立即加密落盘；返回更新后的内存镜像（便于壳层回填 `BotChatView`）。
    @discardableResult
    func record(
        _ record: EvidenceVerificationRecord,
        account: AccountNamespace
    ) async -> [String: [EvidenceVerificationRecord]] {
        upsertInMemory(record)
        await EvidenceVerificationCache().save(record, for: account)
        return recordsByKey
    }

    /// 把 `BotChatView.localVerificationRecords` 整份镜像落盘（同键覆盖写、幂等）。
    @discardableResult
    func persist(
        _ records: [String: [EvidenceVerificationRecord]],
        account: AccountNamespace
    ) async -> [String: [EvidenceVerificationRecord]] {
        recordsByKey = records
        let cache = EvidenceVerificationCache()
        for list in records.values {
            for record in list {
                await cache.save(record, for: account)
            }
        }
        loadedAccountID = account.identifier
        return recordsByKey
    }

    func clear() {
        recordsByKey = [:]
        loadedAccountID = nil
    }

    func exportMarkdown(isPrivacyShielded: Bool, generatedAt: Date = Date()) -> String? {
        EvidenceCrossExaminationExport.markdown(
            records: allRecords,
            isPrivacyShielded: isPrivacyShielded,
            generatedAt: generatedAt
        )
    }

    func exportCSV(isPrivacyShielded: Bool) -> String? {
        EvidenceCrossExaminationExport.csv(records: allRecords, isPrivacyShielded: isPrivacyShielded)
    }

    /// 复制到本机剪贴板（走 `FachuanPasteboard` 敏感级隐形信标；隐私锁时拒绝）。
    @discardableResult
    func copyMarkdownToPasteboard(isPrivacyShielded: Bool, generatedAt: Date = Date()) -> Bool {
        guard let markdown = exportMarkdown(isPrivacyShielded: isPrivacyShielded, generatedAt: generatedAt) else {
            return false
        }
        FachuanPasteboard.copy(markdown, sensitivity: .sensitive, respectHistoryOptOut: true)
        return true
    }

    private func upsertInMemory(_ record: EvidenceVerificationRecord) {
        var list = recordsByKey[record.sourceKey] ?? []
        if let index = list.firstIndex(where: {
            $0.scope == record.scope && $0.sourceKey == record.sourceKey && $0.version == record.version
        }) {
            list[index] = record
        } else {
            list.append(record)
        }
        recordsByKey[record.sourceKey] = list
    }
}

// MARK: - 松鼠主动态势低频拉取 + 三忽略静音熔断（MAC-21）

@MainActor
@Observable
final class SquirrelNudgeFeed {
    static let defaultMinimumRefreshInterval: TimeInterval = 120
    static let heartbeatInterval: Duration = .seconds(180)
    static let endpointPath = "insight/nudges"

    private(set) var accountKey: String
    private(set) var activeNudge: ProactiveNudge?
    private(set) var breaker: NudgeCircuitBreaker
    private(set) var showsMuteHint = false
    private(set) var muteHintText: String?
    private(set) var isPrivacyShielded = false
    private(set) var pendingVisibleCount = 0
    private(set) var lastFetchedAt: Date?

    @ObservationIgnored private let defaultsFactory: () -> UserDefaults
    @ObservationIgnored private var breakerStore: NudgeCircuitBreakerStore
    @ObservationIgnored private var cachedNudges: [ProactiveNudge] = []
    @ObservationIgnored private var dismissedKeys: Set<String> = []
    @ObservationIgnored private var isRefreshing = false
    /// 律师点了气泡主按钮后的业务落点（例如跳转案件 / 打开任务中心）；由壳层注入。
    @ObservationIgnored var onAction: ((ProactiveNudge) -> Void)?

    init(accountKey: String = "anonymous", defaultsFactory: @escaping () -> UserDefaults = { .standard }) {
        let normalized = Self.normalizedAccountKey(accountKey)
        self.accountKey = normalized
        self.defaultsFactory = defaultsFactory
        let store = NudgeCircuitBreakerStore(accountKey: normalized, defaultsFactory: defaultsFactory)
        self.breakerStore = store
        self.breaker = store.load()
    }

    static func normalizedAccountKey(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "anonymous" : trimmed
    }

    /// 低频门禁：从未拉过 / 距上次 ≥ 最小间隔 / 系统时钟回拨时允许再拉。
    static func shouldRefresh(
        lastFetchedAt: Date?,
        now: Date,
        minimumInterval: TimeInterval
    ) -> Bool {
        guard let lastFetchedAt else { return true }
        let interval = minimumInterval.isFinite ? max(minimumInterval, 0) : defaultMinimumRefreshInterval
        if now < lastFetchedAt { return true }
        return now.timeIntervalSince(lastFetchedAt) >= interval
    }

    /// 纯值过滤：隐私锁 / 墓碑 key / 静音类别 / 本次已收起 key 一律不展示。
    static func visibleNudges(
        from items: [ProactiveNudge],
        breaker: NudgeCircuitBreaker,
        dismissedKeys: Set<String> = []
    ) -> [ProactiveNudge] {
        items.filter { !dismissedKeys.contains($0.nudgeDedupeKey) && breaker.shouldPresent($0) }
    }

    func switchAccount(accountKey: String) {
        let normalized = Self.normalizedAccountKey(accountKey)
        guard normalized != self.accountKey else { return }
        self.accountKey = normalized
        let store = NudgeCircuitBreakerStore(accountKey: normalized, defaultsFactory: defaultsFactory)
        breakerStore = store
        breaker = store.load()
        if isPrivacyShielded {
            breaker.setPrivacyShielded(true)
        }
        cachedNudges = []
        dismissedKeys = []
        activeNudge = nil
        showsMuteHint = false
        muteHintText = nil
        pendingVisibleCount = 0
        lastFetchedAt = nil
    }

    func applyPrivacyShield(_ shielded: Bool) {
        if isPrivacyShielded != shielded {
            isPrivacyShielded = shielded
        }
        if breaker.isPrivacyShielded != shielded {
            breaker.setPrivacyShielded(shielded)
        }
        guard shielded else { return }
        guard activeNudge != nil || !cachedNudges.isEmpty || !dismissedKeys.isEmpty
            || showsMuteHint || pendingVisibleCount > 0 else { return }
        cachedNudges = []
        dismissedKeys = []
        activeNudge = nil
        showsMuteHint = false
        muteHintText = nil
        pendingVisibleCount = 0
    }

    /// 低频拉取 `GET /api/v1/insight/nudges`；失败静默（克制表达，下次心跳再试）。
    func refreshIfDue(
        client: APIClient?,
        isPrivacyShielded: Bool,
        now: Date = Date(),
        minimumInterval: TimeInterval = SquirrelNudgeFeed.defaultMinimumRefreshInterval
    ) async {
        applyPrivacyShield(isPrivacyShielded)
        guard !isPrivacyShielded, let client else { return }
        guard Self.shouldRefresh(lastFetchedAt: lastFetchedAt, now: now, minimumInterval: minimumInterval) else {
            return
        }
        guard !isRefreshing else { return }
        isRefreshing = true
        defer { isRefreshing = false }
        do {
            let list: ProactiveNudgeList = try await client.get(Self.endpointPath)
            guard !self.isPrivacyShielded else { return }
            apply(list, fetchedAt: now)
        } catch is CancellationError {
            return
        } catch {
            // 主动态势是锦上添花：网络/鉴权失败不弹错、不打断律师。
        }
    }

    func apply(_ list: ProactiveNudgeList, fetchedAt: Date = Date()) {
        lastFetchedAt = fetchedAt
        guard !isPrivacyShielded else {
            activeNudge = nil
            pendingVisibleCount = 0
            return
        }
        let visible = Self.visibleNudges(from: list.items, breaker: breaker, dismissedKeys: dismissedKeys)
        cachedNudges = visible
        pendingVisibleCount = visible.count
        if let current = activeNudge,
           visible.contains(where: { $0.nudgeDedupeKey == current.nudgeDedupeKey }),
           !showsMuteHint {
            return
        }
        activeNudge = visible.first
        showsMuteHint = false
        muteHintText = nil
    }

    func acceptActiveNudge() {
        guard let nudge = activeNudge else { return }
        breaker.accept(nudge)
        breakerStore.save(breaker)
        let action = onAction
        advance(after: nudge)
        action?(nudge)
    }

    func ignoreActiveNudge() {
        guard let nudge = activeNudge else { return }
        let outcome = breaker.ignore(nudge)
        breakerStore.save(breaker)
        if outcome.shouldShowMuteHint {
            // 触发自动静音那一次保留气泡一帧展示底部轻提示；隐私锁仍优先收起。
            showsMuteHint = true
            muteHintText = outcome.muteHintText
            cachedNudges.removeAll { $0.nudgeDedupeKey == nudge.nudgeDedupeKey }
            pendingVisibleCount = Self.visibleNudges(from: cachedNudges, breaker: breaker).count
            activeNudge = nudge
        } else {
            advance(after: nudge)
        }
    }

    func dismissActiveNudge() {
        guard let nudge = activeNudge else { return }
        dismissedKeys.insert(nudge.nudgeDedupeKey)
        advance(after: nudge)
    }

    /// 侧栏松鼠宿主的环境快照：隐私锁时 `nudge` 置空并收口。
    var sidebarContext: SquirrelNudgeContext {
        let shielded = isPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
        return SquirrelNudgeContext(
            nudge: shielded ? nil : activeNudge,
            breaker: breaker,
            isPrivacyShielded: shielded,
            showsMuteHint: shielded ? false : showsMuteHint,
            muteHintText: shielded ? nil : muteHintText,
            onAccept: { [weak self] in self?.acceptActiveNudge() },
            onIgnore: { [weak self] in self?.ignoreActiveNudge() },
            onDismiss: { [weak self] in self?.dismissActiveNudge() }
        )
    }

    private func advance(after nudge: ProactiveNudge) {
        showsMuteHint = false
        muteHintText = nil
        if let index = cachedNudges.firstIndex(where: { $0.nudgeDedupeKey == nudge.nudgeDedupeKey }) {
            cachedNudges.remove(at: index)
        }
        let visible = Self.visibleNudges(from: cachedNudges, breaker: breaker, dismissedKeys: dismissedKeys)
        cachedNudges = visible
        pendingVisibleCount = visible.count
        activeNudge = visible.first
    }
}

// MARK: - CopilotScreen 壳层桥（供主控接线）

@MainActor
extension CopilotScreen {
    /// 当前 `CopilotStore` 草稿所属账号命名空间（与草稿 / 工作区同源）。
    var verificationAccount: AccountNamespace {
        store.draft.key.account
    }

    var nudgeAccountKey: String {
        verificationAccount.identifier
    }

    /// 与主窗口同一登录凭据的 `APIClient`；缺 API 地址 / 凭据返回 nil（不发请求）。
    func ecosystemAPIClient() -> APIClient? {
        guard let apiURL = model.apiURL, let credentials = model.credentials else { return nil }
        return APIClient(
            baseURL: apiURL,
            tokenStore: credentials,
            session: model.session,
            monitor: model.networkMonitor
        )
    }

    func restoreVerificationLedger(_ ledger: EvidenceVerificationLedger) async {
        await ledger.load(account: verificationAccount)
    }

    func persistVerificationRecords(
        _ records: [String: [EvidenceVerificationRecord]],
        into ledger: EvidenceVerificationLedger
    ) async {
        await ledger.persist(records, account: verificationAccount)
    }

    func recordVerification(
        _ record: EvidenceVerificationRecord,
        into ledger: EvidenceVerificationLedger
    ) async {
        await ledger.record(record, account: verificationAccount)
    }

    func refreshSquirrelNudgesIfDue(feed: SquirrelNudgeFeed, now: Date = Date()) async {
        let shielded = model.isPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
        await feed.refreshIfDue(
            client: ecosystemAPIClient(),
            isPrivacyShielded: shielded,
            now: now
        )
    }

    /// 低频率心跳：打开 / 账号切换时立即尝试一次，之后按 `heartbeatInterval` 定时重试；
    /// 真正发请求仍被 `refreshIfDue` 的最小间隔（120s）节流。
    func runSquirrelNudgeHeartbeat(feed: SquirrelNudgeFeed) async {
        feed.switchAccount(accountKey: nudgeAccountKey)
        while !Task.isCancelled {
            await refreshSquirrelNudgesIfDue(feed: feed)
            do {
                try await Task.sleep(for: SquirrelNudgeFeed.heartbeatInterval)
            } catch {
                return
            }
        }
    }
}

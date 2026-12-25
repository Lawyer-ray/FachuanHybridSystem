import Foundation

// MARK: - 快照与恢复

/// 时间线只保存元数据，不保存正文；正文按需另取。
public struct SnapshotMetadata: Identifiable, Equatable, Sendable, Decodable {
    public var id: Int { seq }
    public var seq: Int
    public var sha256: String
    public var size: Int
    public var reason: String
    public var actorKind: String
    public var actorID: Int?
    public var createdAt: String

    public init(
        seq: Int,
        sha256: String,
        size: Int = 0,
        reason: String = "",
        actorKind: String = "",
        actorID: Int? = nil,
        createdAt: String = ""
    ) {
        self.seq = seq
        self.sha256 = sha256
        self.size = size
        self.reason = reason
        self.actorKind = actorKind
        self.actorID = actorID
        self.createdAt = createdAt
    }

    // `.convertFromSnakeCase` 把 actor_id / created_at 等转成 actorId / createdAt；
    // acronym 的尾段是小写开头的 Id（不是 ID），CodingKey rawValue 必须匹配它。
    private enum CodingKeys: String, CodingKey {
        case seq
        case sha256
        case size
        case reason
        case actorKind
        case actorID = "actorId"
        case createdAt
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        seq = try container.decode(Int.self, forKey: .seq)
        sha256 = try container.decodeIfPresent(String.self, forKey: .sha256) ?? ""
        size = try container.decodeIfPresent(Int.self, forKey: .size) ?? 0
        reason = try container.decodeIfPresent(String.self, forKey: .reason) ?? ""
        actorKind = try container.decodeIfPresent(String.self, forKey: .actorKind) ?? ""
        actorID = try container.decodeIfPresent(Int.self, forKey: .actorID)
        createdAt = try container.decodeIfPresent(String.self, forKey: .createdAt) ?? ""
    }

    public var isMetadataOnly: Bool { true }
    public var shortSHA: String { String(sha256.prefix(12)) }

    public var summaryText: String {
        var parts: [String] = ["v\(seq)"]
        if !reason.isEmpty { parts.append(reason) }
        if !actorKind.isEmpty {
            parts.append(actorID.map { "\(actorKind) #\($0)" } ?? actorKind)
        }
        if size > 0 { parts.append("\(size) 字节") }
        if !shortSHA.isEmpty { parts.append(shortSHA) }
        return parts.joined(separator: " · ")
    }
}

/// 与历史版本的对照只到段落级，不冒充全文 diff。
public struct SnapshotCompare: Equatable, Sendable, Decodable {
    public var found: Bool
    public var reason: String
    public var seq: Int
    public var totalParagraphs: Int
    public var changedParagraphs: Int
    public var unchanged: Bool
    public var changedIndices: [Int]
    public var oldSHA256: String

    public init(
        found: Bool,
        reason: String = "",
        seq: Int = 0,
        totalParagraphs: Int = 0,
        changedParagraphs: Int = 0,
        unchanged: Bool = true,
        changedIndices: [Int] = [],
        oldSHA256: String = ""
    ) {
        self.found = found
        self.reason = reason
        self.seq = seq
        self.totalParagraphs = totalParagraphs
        self.changedParagraphs = changedParagraphs
        self.unchanged = unchanged
        self.changedIndices = changedIndices
        self.oldSHA256 = oldSHA256
    }

    private enum CodingKeys: String, CodingKey {
        case found
        case reason
        case seq
        case totalParagraphs
        case changedParagraphs
        case unchanged
        case changedIndices
        case oldSHA256 = "oldSha256"
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        found = try container.decodeIfPresent(Bool.self, forKey: .found) ?? false
        reason = try container.decodeIfPresent(String.self, forKey: .reason) ?? ""
        seq = try container.decodeIfPresent(Int.self, forKey: .seq) ?? 0
        totalParagraphs = try container.decodeIfPresent(Int.self, forKey: .totalParagraphs) ?? 0
        changedParagraphs = try container.decodeIfPresent(Int.self, forKey: .changedParagraphs) ?? 0
        unchanged = try container.decodeIfPresent(Bool.self, forKey: .unchanged) ?? true
        changedIndices = try container.decodeIfPresent([Int].self, forKey: .changedIndices) ?? []
        oldSHA256 = try container.decodeIfPresent(String.self, forKey: .oldSHA256) ?? ""
    }

    public var isParagraphLevelOnly: Bool { true }

    public var summaryText: String {
        guard found else {
            let trimmed = reason.trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty ? "无法对照历史版本。" : "无法对照：\(trimmed)"
        }
        if unchanged || changedParagraphs == 0 {
            return "段落级对照：v\(seq) 共 \(totalParagraphs) 段，无段落改动。"
        }
        return "段落级对照：v\(seq) 共 \(totalParagraphs) 段，\(changedParagraphs) 段有改动。"
    }
}

public struct SnapshotRestoreReceipt: Equatable, Sendable, Decodable {
    public var restored: Bool
    public var reason: String
    public var seq: Int
    public var sha256: String
    /// 回滚前那一刻内容的快照号；再次恢复它即可撤销这次回滚。
    public var previousSeq: Int

    public init(
        restored: Bool,
        reason: String = "",
        seq: Int = 0,
        sha256: String = "",
        previousSeq: Int = 0
    ) {
        self.restored = restored
        self.reason = reason
        self.seq = seq
        self.sha256 = sha256
        self.previousSeq = previousSeq
    }

    private enum CodingKeys: String, CodingKey {
        case restored
        case reason
        case seq
        case sha256
        case previousSeq
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        restored = try container.decodeIfPresent(Bool.self, forKey: .restored) ?? false
        reason = try container.decodeIfPresent(String.self, forKey: .reason) ?? ""
        seq = try container.decodeIfPresent(Int.self, forKey: .seq) ?? 0
        sha256 = try container.decodeIfPresent(String.self, forKey: .sha256) ?? ""
        previousSeq = try container.decodeIfPresent(Int.self, forKey: .previousSeq) ?? 0
    }
}

public enum SnapshotRestorePlan: Equatable, Sendable {
    case ready(seq: Int)
    case readOnly(reason: String)
    case unavailable(reason: String)

    public var canRestore: Bool {
        if case .ready = self { return true }
        return false
    }

    public var seq: Int? {
        if case .ready(let seq) = self { return seq }
        return nil
    }

    public var message: String {
        switch self {
        case .ready(let seq): return "可恢复到 v\(seq)。"
        case .readOnly(let reason), .unavailable(let reason): return reason
        }
    }
}

public struct SnapshotTimelineModel: Equatable, Sendable {
    public private(set) var snapshots: [SnapshotMetadata]
    public private(set) var currentSeq: Int?
    /// 成功恢复后留下的 `previous_seq`，可直接作为下一次恢复目标。
    public private(set) var recoverySeq: Int?
    public private(set) var selectedSeq: Int?
    public private(set) var compare: SnapshotCompare?
    public private(set) var lastRestore: SnapshotRestoreReceipt?

    public init(
        snapshots: [SnapshotMetadata] = [],
        currentSeq: Int? = nil,
        recoverySeq: Int? = nil,
        selectedSeq: Int? = nil,
        compare: SnapshotCompare? = nil,
        lastRestore: SnapshotRestoreReceipt? = nil
    ) {
        let sorted = snapshots.sorted { $0.seq > $1.seq }
        self.snapshots = sorted
        self.currentSeq = currentSeq ?? sorted.map(\.seq).max()
        self.recoverySeq = recoverySeq
        self.selectedSeq = selectedSeq
        self.compare = compare
        self.lastRestore = lastRestore
    }

    public var isMetadataOnly: Bool { true }
    public var newestSeq: Int? { snapshots.map(\.seq).max() }

    /// 恢复只依赖版本是否存在与并发保护，不读取也不改变任何撤回/采纳决定。
    public var restoreDependsOnWithdrawDecision: Bool { false }

    public func snapshot(for seq: Int) -> SnapshotMetadata? {
        snapshots.first { $0.seq == seq }
    }

    public func isReadOnly(concurrencyProtected: Bool) -> Bool {
        !concurrencyProtected
    }

    public func restorePlan(for seq: Int, concurrencyProtected: Bool) -> SnapshotRestorePlan {
        guard concurrencyProtected else {
            return .readOnly(reason: "缺少并发保护：版本时间线保持只读，不能恢复。")
        }
        guard seq > 0 else {
            return .unavailable(reason: "版本号无效。")
        }
        let exists = snapshots.contains { $0.seq == seq } || recoverySeq == seq
        guard exists else {
            return .unavailable(reason: "找不到第 \(seq) 版快照。")
        }
        return .ready(seq: seq)
    }

    public func recoveryRestorePlan(concurrencyProtected: Bool) -> SnapshotRestorePlan {
        guard let recoverySeq, recoverySeq > 0 else {
            return .unavailable(reason: "没有可撤销恢复的 previous_seq。")
        }
        return restorePlan(for: recoverySeq, concurrencyProtected: concurrencyProtected)
    }

    public func selecting(_ seq: Int?) -> SnapshotTimelineModel {
        var next = self
        next.selectedSeq = seq.flatMap { snapshot(for: $0) }?.seq
        return next
    }

    public func applying(compare: SnapshotCompare) -> SnapshotTimelineModel {
        var next = self
        next.compare = compare
        return next
    }

    /// 恢复失败时原稿与时间线保持不动；成功时 currentSeq 指向目标版本，
    /// `previous_seq` 成为可再次恢复的版本。
    public func applyingRestoreReceipt(_ receipt: SnapshotRestoreReceipt) -> SnapshotTimelineModel {
        var next = self
        next.lastRestore = receipt
        guard receipt.restored, receipt.seq > 0 else {
            return next
        }
        next.currentSeq = receipt.seq
        next.recoverySeq = receipt.previousSeq > 0 ? receipt.previousSeq : nil
        return next
    }

    /// 刷新时间线后的状态合并（写回/手动刷新共用）：
    /// 1) 只有「此前在跟最新版」（currentSeq == 旧最新）且服务端出现更大 seq 时才把 currentSeq 推进到新最新；
    ///    恢复回执把 currentSeq 指向旧版（≠ max）时绝不推进——留底版不是当前版。
    /// 2) 用户没手选旧版本（selectedSeq 为 nil 或正指向旧 current）时，选中跟到新的当前版；
    ///    手选了别的旧版就保留用户的选择。
    /// 3) 选中项已不在新列表 → 清空；选中项发生变化 → 丢弃旧对照，避免摘要错配。
    public func applyingReload(_ items: [SnapshotMetadata]) -> SnapshotTimelineModel {
        let oldNewest = newestSeq
        let oldCurrent = currentSeq
        let oldSelected = selectedSeq
        guard !items.isEmpty else {
            return SnapshotTimelineModel(snapshots: [], recoverySeq: recoverySeq, lastRestore: lastRestore)
        }
        var next = SnapshotTimelineModel(
            snapshots: items,
            currentSeq: oldCurrent,
            recoverySeq: recoverySeq,
            selectedSeq: oldSelected,
            compare: compare,
            lastRestore: lastRestore
        )
        if let oldNewest, oldCurrent == oldNewest, let newNewest = next.newestSeq, newNewest > oldNewest {
            next.currentSeq = newNewest
            if oldSelected == nil || oldSelected == oldNewest {
                next.selectedSeq = newNewest
            }
        }
        if let selected = next.selectedSeq, next.snapshot(for: selected) == nil {
            next.selectedSeq = nil
        }
        if next.selectedSeq != oldSelected {
            next.compare = nil
        }
        return next
    }
}

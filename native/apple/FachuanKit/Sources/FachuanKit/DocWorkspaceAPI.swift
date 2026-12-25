import Foundation
import Observation

// MARK: - 文档工作区窄接口与快照时间线控制器（C2–C6）

public struct DocApplySpanRequest: Codable, Equatable, Sendable {
    public var kind: String
    public var ownerId: Int
    public var subpath: String
    public var selection: String
    public var suggested: String
    public var baseMtime: Double?
    public init(kind: String, ownerId: Int, subpath: String, selection: String, suggested: String, baseMtime: Double?) {
        self.kind = kind; self.ownerId = ownerId; self.subpath = subpath
        self.selection = selection; self.suggested = suggested; self.baseMtime = baseMtime
    }
}

public struct DocApplyBatchRequest: Codable, Equatable, Sendable {
    public struct Patch: Codable, Equatable, Sendable {
        public var selection: String
        public var suggested: String
        public init(selection: String, suggested: String) { self.selection = selection; self.suggested = suggested }
    }
    public var kind: String
    public var ownerId: Int
    public var subpath: String
    public var patches: [Patch]
    public var baseMtime: Double?
    public init(kind: String, ownerId: Int, subpath: String, patches: [Patch], baseMtime: Double?) {
        self.kind = kind; self.ownerId = ownerId; self.subpath = subpath
        self.patches = patches; self.baseMtime = baseMtime
    }
}

public struct DocSnapshotQuery: Equatable, Sendable {
    public var kind: String
    public var ownerId: Int
    public var subpath: String
    public var limit: Int?
    public init(kind: String, ownerId: Int, subpath: String, limit: Int? = 50) {
        self.kind = kind; self.ownerId = ownerId; self.subpath = subpath; self.limit = limit
    }
    public var query: [String: String] {
        var q = ["kind": kind, "owner_id": String(ownerId), "subpath": subpath]
        if let limit { q["limit"] = String(limit) }
        return q
    }
}

public struct DocRestoreRequest: Codable, Equatable, Sendable {
    public var kind: String
    public var ownerId: Int
    public var subpath: String
    public var seq: Int
    public init(kind: String, ownerId: Int, subpath: String, seq: Int) {
        self.kind = kind; self.ownerId = ownerId; self.subpath = subpath; self.seq = seq
    }
}

public struct DocApplyResponse: Codable, Equatable, Sendable {
    public var applied: Bool
    public var mode: String?
    public var reason: String?
    public var candidates: Int?
    public var how: String?
    public var author: String?
    /// 后端 `DocWriteResultOut.rev_ids` 是 `list[int]`；旧版误写 `[String]` 会让真实
    /// 成功回执在客户端解码失败（被当成失败/待核对）。
    public var revIds: [Int]?
    public var commentIds: [Int]?
    public var fileUrl: String?
    public var mirrorToCanvas: Bool?
    public var failedIndex: Int?
    public var count: Int?
    /// 后端为 `list[dict[str, Any]]`（含 index/reason），不是字符串数组。
    public var failures: [JSONValue]?
    public var wroteDisk: Bool?
    /// 后端为 `list[dict[str, str]]`（orig/sug），不是字符串数组。
    public var patches: [JSONValue]?
    /// 写回前旧内容的快照号（`previous_seq`，0 = 本次未产生快照）。
    /// `.convertFromSnakeCase` 解码后键为 `previousSeq`，CodingKeys 必须写 camelCase。
    public var previousSeq: Int?
    private enum CodingKeys: String, CodingKey {
        case applied, mode, reason, candidates, how, author, revIds, commentIds, fileUrl,
             mirrorToCanvas, failedIndex, count, failures, wroteDisk, patches, previousSeq
    }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        applied = try c.decode(Bool.self, forKey: .applied)
        mode = try c.decodeIfPresent(String.self, forKey: .mode)
        reason = try c.decodeIfPresent(String.self, forKey: .reason)
        candidates = try c.decodeIfPresent(Int.self, forKey: .candidates)
        how = try c.decodeIfPresent(String.self, forKey: .how)
        author = try c.decodeIfPresent(String.self, forKey: .author)
        revIds = try c.decodeIfPresent([Int].self, forKey: .revIds)
        commentIds = try c.decodeIfPresent([Int].self, forKey: .commentIds)
        fileUrl = try c.decodeIfPresent(String.self, forKey: .fileUrl)
        mirrorToCanvas = try c.decodeIfPresent(Bool.self, forKey: .mirrorToCanvas)
        failedIndex = try c.decodeIfPresent(Int.self, forKey: .failedIndex)
        count = try c.decodeIfPresent(Int.self, forKey: .count)
        failures = try c.decodeIfPresent([JSONValue].self, forKey: .failures)
        wroteDisk = try c.decodeIfPresent(Bool.self, forKey: .wroteDisk)
        patches = try c.decodeIfPresent([JSONValue].self, forKey: .patches)
        previousSeq = try c.decodeIfPresent(Int.self, forKey: .previousSeq)
    }
}

public struct DocSnapshotListResponse: Decodable, Equatable, Sendable {
    public var items: [SnapshotMetadata]
}

public struct DocCompareResponse: Decodable, Equatable, Sendable {
    public var found: Bool
    public var reason: String
    public var seq: Int
    public var totalParagraphs: Int
    public var changedParagraphs: Int
    public var unchanged: Bool
    public var changedIndices: [Int]
    public var oldSha256: String
}

public struct DocRestoreResponse: Decodable, Equatable, Sendable {
    public var restored: Bool
    public var reason: String
    public var seq: Int
    public var sha256: String
    public var previousSeq: Int
}

public struct DocPresenceMember: Decodable, Equatable, Sendable {
    public var userId: Int
    public var name: String
}

public struct DocPresenceList: Decodable, Equatable, Sendable {
    public var items: [DocPresenceMember]
    public var ttlSeconds: Int

    public init(items: [DocPresenceMember] = [], ttlSeconds: Int = 0) {
        self.items = items
        self.ttlSeconds = ttlSeconds
    }

    /// 是否有真实画布在注视这份文件（Web/OnlyOffice 登记的在场名单）。
    public var hasCanvasHolder: Bool { !items.isEmpty }
}

public struct CanvasStatePayload: Decodable, Equatable, Sendable {
    public var stale: Bool
    public var reason: String
    public var droppedAt: String?

    public init(stale: Bool = false, reason: String = "", droppedAt: String? = nil) {
        self.stale = stale
        self.reason = reason
        self.droppedAt = droppedAt
    }
}

public struct CanvasAckResponse: Decodable, Equatable, Sendable {
    public var ok: Bool
    public var reason: String?

    public init(ok: Bool, reason: String? = nil) {
        self.ok = ok
        self.reason = reason
    }
}

/// OnlyOffice 站内路径构造：与后端 `write_service.editor_source_path` 逐字同口径
/// （`/api/v1/{cases|contracts}/{id}/folder-file?subpath=<percent-encoded, safe=''>`），
/// 否则 `EditorSession.source_path` 对不上，画布状态/ack 会找不到会话。
public enum CanvasSourcePath {
    private static let unreserved: CharacterSet = {
        var set = CharacterSet()
        set.insert(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-~")
        return set
    }()

    public static func editorSourcePath(kind: String, ownerID: Int, subpath: String) -> String? {
        let normalized = kind.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let base: String
        switch normalized {
        case "case": base = "/api/v1/cases"
        case "contract": base = "/api/v1/contracts"
        default: return nil
        }
        guard ownerID > 0, let trusted = DocumentKey.trustedSubpath(subpath), trusted == subpath else { return nil }
        let encoded = trusted.addingPercentEncoding(withAllowedCharacters: unreserved) ?? ""
        return "\(base)/\(ownerID)/folder-file?subpath=\(encoded)"
    }
}

public struct SnapshotTimelineState: Equatable, Sendable {
    public var timeline: SnapshotTimelineModel
    public var isLoading: Bool
    public var isLoadingCompare: Bool
    public var restoringSeq: Int?
    public var errorMessage: String?
    public var notice: String?
    /// 恢复已被服务端验证并发保护（restore 内部 read mtime → capture → 带 expect_mtime 写）。
    public var concurrencyProtected: Bool

    public init(
        timeline: SnapshotTimelineModel = SnapshotTimelineModel(),
        isLoading: Bool = false,
        isLoadingCompare: Bool = false,
        restoringSeq: Int? = nil,
        errorMessage: String? = nil,
        notice: String? = nil,
        concurrencyProtected: Bool = true
    ) {
        self.timeline = timeline
        self.isLoading = isLoading
        self.isLoadingCompare = isLoadingCompare
        self.restoringSeq = restoringSeq
        self.errorMessage = errorMessage
        self.notice = notice
        self.concurrencyProtected = concurrencyProtected
    }
}

/// C6 快照时间线控制器：只通过 `DocWorkspaceAPI` 拉取元数据/段落级对照/显式确认后的恢复，
/// 恢复成功后再拉一次时间线校验新快照存在，不把“HTTP 200”当唯一成功证据。
@MainActor
@Observable
public final class SnapshotTimelineController {
    public private(set) var state = SnapshotTimelineState()
    private let api: any DocWorkspaceAPI
    private var target: (kind: String, ownerId: Int, subpath: String)?
    private var generation = UUID()

    public init(api: any DocWorkspaceAPI) {
        self.api = api
    }

    public func bind(kind: String, ownerId: Int, subpath: String) async {
        guard ownerId > 0, DocumentKey.trustedSubpath(subpath) == subpath else {
            target = nil
            generation = UUID()
            state = SnapshotTimelineState()
            return
        }
        let changed = target?.kind != kind || target?.ownerId != ownerId || target?.subpath != subpath
        target = (kind, ownerId, subpath)
        guard changed || state.timeline.snapshots.isEmpty else { return }
        await reload()
    }

    public func reload() async {
        guard let target else { return }
        let gen = generation
        state.isLoading = true
        state.errorMessage = nil
        do {
            let list = try await api.fetchSnapshots(DocSnapshotQuery(kind: target.kind, ownerId: target.ownerId, subpath: target.subpath))
            guard gen == generation else { return }
            // 写回/刷新后由纯函数推进 currentSeq 并自动选中新版本（见 SnapshotTimelineModel.applyingReload）。
            state.timeline = state.timeline.applyingReload(list.items)
            state.isLoading = false
        } catch {
            guard gen == generation else { return }
            state.isLoading = false
            state.errorMessage = "读取版本时间线失败：\(Self.describe(error))"
        }
    }

    public func select(_ seq: Int?) {
        state.timeline = state.timeline.selecting(seq)
        state.isLoadingCompare = false
        state.errorMessage = nil
    }

    public func compare(seq: Int) async {
        guard let target, seq > 0 else { return }
        let gen = generation
        state.isLoadingCompare = true
        state.errorMessage = nil
        do {
            let res = try await api.compare(kind: target.kind, ownerId: target.ownerId, subpath: target.subpath, seq: seq)
            guard gen == generation else { return }
            state.timeline = state.timeline.selecting(seq).applying(compare: SnapshotCompare(
                found: res.found,
                reason: res.reason,
                seq: res.seq,
                totalParagraphs: res.totalParagraphs,
                changedParagraphs: res.changedParagraphs,
                unchanged: res.unchanged,
                changedIndices: res.changedIndices,
                oldSHA256: res.oldSha256
            ))
            state.isLoadingCompare = false
        } catch {
            guard gen == generation else { return }
            state.isLoadingCompare = false
            state.errorMessage = "对照历史版本失败：\(Self.describe(error))"
        }
    }

    /// 显式确认后的恢复：失败/结果不明绝不宣称成功；成功后重拉时间线核对新快照。
    public func restore(seq: Int, confirmed: Bool) async {
        guard let target, seq > 0, confirmed else { return }
        let plan = state.timeline.restorePlan(for: seq, concurrencyProtected: state.concurrencyProtected)
        guard plan.canRestore else {
            state.errorMessage = plan.message
            return
        }
        let gen = generation
        state.restoringSeq = seq
        state.errorMessage = nil
        state.notice = nil
        do {
            let res = try await api.restoreSnapshot(DocRestoreRequest(kind: target.kind, ownerId: target.ownerId, subpath: target.subpath, seq: seq))
            guard gen == generation else { return }
            let receipt = SnapshotRestoreReceipt(
                restored: res.restored,
                reason: res.reason,
                seq: res.seq,
                sha256: res.sha256,
                previousSeq: res.previousSeq
            )
            state.restoringSeq = nil
            if !receipt.restored {
                state.timeline = state.timeline.applyingRestoreReceipt(receipt)
                state.errorMessage = "恢复失败：\(receipt.reason.isEmpty ? "服务端未确认恢复" : receipt.reason)"
                return
            }
            // 回读确认：恢复前内容被自动存为 previous_seq；时间线里必须能看到这一版。
            let verified: Bool
            do {
                let list = try await api.fetchSnapshots(DocSnapshotQuery(kind: target.kind, ownerId: target.ownerId, subpath: target.subpath))
                guard gen == generation else { return }
                verified = receipt.previousSeq > 0 && list.items.contains(where: { $0.seq == receipt.previousSeq })
                let timeline = SnapshotTimelineModel(
                    snapshots: list.items,
                    currentSeq: state.timeline.currentSeq,
                    recoverySeq: state.timeline.recoverySeq,
                    selectedSeq: state.timeline.selectedSeq,
                    compare: state.timeline.compare,
                    lastRestore: state.timeline.lastRestore
                )
                state.timeline = timeline.applyingRestoreReceipt(receipt)
            } catch {
                guard gen == generation else { return }
                state.timeline = state.timeline.applyingRestoreReceipt(receipt)
                state.notice = "已请求恢复，但回读时间线失败：请稍后点「刷新」核对（回退版 \(receipt.previousSeq)）。"
                return
            }
            if verified {
                state.notice = "已恢复到 v\(receipt.seq)；原稿留底为 v\(receipt.previousSeq)，可再次恢复撤销。"
            } else {
                state.notice = "服务端报告已恢复（v\(receipt.seq)），但未在时间线中看到留底版本 \(receipt.previousSeq)；请刷新核对。"
            }
        } catch {
            guard gen == generation else { return }
            state.restoringSeq = nil
            state.errorMessage = "恢复失败：\(Self.describe(error))（原文件未确认更改，请刷新核对）"
        }
    }

    public func reset() {
        generation = UUID()
        target = nil
        state = SnapshotTimelineState()
    }

    private static func describe(_ error: Error) -> String {
        if let apiError = error as? FachuanAPIError {
            if case .http(let status, let body) = apiError {
                if let data = body.data(using: .utf8),
                   let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                    if let detail = obj["detail"] as? String, !detail.isEmpty { return detail }
                }
                return apiError.errorDescription ?? "请求失败（HTTP \(status)）"
            }
            return apiError.errorDescription ?? error.localizedDescription
        }
        return error.localizedDescription
    }
}

/// 写回响应 + 成功响应的 HTTP 状态。`httpStatus` 只作辅助信息（如回执详情），
/// 绝不作为成功依据；非 2xx 在 `APIClient` 内已抛 `FachuanAPIError.http`。
public struct DocApplyHTTPResponse: Equatable, Sendable {
    public var response: DocApplyResponse
    public var httpStatus: Int?

    public init(response: DocApplyResponse, httpStatus: Int? = nil) {
        self.response = response
        self.httpStatus = httpStatus
    }
}

public protocol DocWorkspaceAPI: Sendable {
    func applySpan(_ request: DocApplySpanRequest) async throws -> DocApplyResponse
    func applyBatch(_ request: DocApplyBatchRequest) async throws -> DocApplyResponse
    /// 成功响应同时带回 HTTP 状态；默认实现回退为 nil（不破坏旧替身/调用方）。
    func applySpanWithStatus(_ request: DocApplySpanRequest) async throws -> DocApplyHTTPResponse
    func applyBatchWithStatus(_ request: DocApplyBatchRequest) async throws -> DocApplyHTTPResponse
    func fetchSnapshots(_ query: DocSnapshotQuery) async throws -> DocSnapshotListResponse
    func compare(kind: String, ownerId: Int, subpath: String, seq: Int) async throws -> DocCompareResponse
    func restoreSnapshot(_ request: DocRestoreRequest) async throws -> DocRestoreResponse
    /// 这份文件上当前用户画布是否落后于磁盘；写回前/后各查一次。
    func fetchCanvasState(fileURL: String) async throws -> CanvasStatePayload
    /// 画布在场名单（Web/OnlyOffice 登记心跳）；非空说明服务端会把写回标记为 `mirror_to_canvas=true`。
    func fetchPresence(kind: String, ownerId: Int, subpath: String) async throws -> DocPresenceList
    /// 仅真实持有画布且重放成功后由持有方调用；原生只读预览绝不能代发。
    func ackCanvas(fileURL: String) async throws -> CanvasAckResponse
}

public extension DocWorkspaceAPI {
    func applySpanWithStatus(_ request: DocApplySpanRequest) async throws -> DocApplyHTTPResponse {
        DocApplyHTTPResponse(response: try await applySpan(request), httpStatus: nil)
    }

    func applyBatchWithStatus(_ request: DocApplyBatchRequest) async throws -> DocApplyHTTPResponse {
        DocApplyHTTPResponse(response: try await applyBatch(request), httpStatus: nil)
    }
}

public struct LiveDocWorkspaceAPI: DocWorkspaceAPI {
    private let client: APIClient
    public init(client: APIClient) { self.client = client }
    public init(baseURL: URL, tokenStore: any RequestCredentials, session: URLSession = .shared) {
        self.client = APIClient(baseURL: baseURL, tokenStore: tokenStore, session: session)
    }
    public func applySpan(_ request: DocApplySpanRequest) async throws -> DocApplyResponse {
        try await applySpanWithStatus(request).response
    }
    public func applySpanWithStatus(_ request: DocApplySpanRequest) async throws -> DocApplyHTTPResponse {
        let result: (value: DocApplyResponse, httpStatus: Int) = try await client.postWithStatus(
            "doc-workspace/apply", body: request
        )
        return DocApplyHTTPResponse(response: result.value, httpStatus: result.httpStatus)
    }
    public func applyBatch(_ request: DocApplyBatchRequest) async throws -> DocApplyResponse {
        try await applyBatchWithStatus(request).response
    }
    public func applyBatchWithStatus(_ request: DocApplyBatchRequest) async throws -> DocApplyHTTPResponse {
        let result: (value: DocApplyResponse, httpStatus: Int) = try await client.postWithStatus(
            "doc-workspace/apply-batch", body: request
        )
        return DocApplyHTTPResponse(response: result.value, httpStatus: result.httpStatus)
    }
    public func fetchSnapshots(_ query: DocSnapshotQuery) async throws -> DocSnapshotListResponse {
        try await client.get("doc-workspace/snapshots", query: query.query)
    }
    public func compare(kind: String, ownerId: Int, subpath: String, seq: Int) async throws -> DocCompareResponse {
        try await client.get("doc-workspace/compare", query: ["kind": kind, "owner_id": String(ownerId), "subpath": subpath, "seq": String(seq)])
    }
    public func restoreSnapshot(_ request: DocRestoreRequest) async throws -> DocRestoreResponse {
        try await client.post("doc-workspace/snapshots/restore", body: request)
    }
    public func fetchCanvasState(fileURL: String) async throws -> CanvasStatePayload {
        try await client.get("onlyoffice/canvas-state", query: ["file_url": fileURL])
    }
    public func fetchPresence(kind: String, ownerId: Int, subpath: String) async throws -> DocPresenceList {
        try await client.get("doc-workspace/presence", query: [
            "kind": kind, "owner_id": String(ownerId), "subpath": subpath,
        ])
    }
    public func ackCanvas(fileURL: String) async throws -> CanvasAckResponse {
        struct Body: Encodable { let fileUrl: String }
        return try await client.post("onlyoffice/canvas-ack", body: Body(fileUrl: fileURL))
    }
}

#if os(macOS)
import Foundation
import Observation
import SwiftUI
import FachuanKit
import FachuanKitUI

// MARK: - `/cc` 速问利冲初筛：纯值计划与降级结论

/// `/cc` 输入在速问舱里的分流计划：`.passThrough` 照常走 LLM；`.inlineHint` 原地提示不检索；
/// `.run` 直调确定性利冲检索 `POST /api/v1/contracts/conflicts/check` 并渲染三色红绿灯卡。
enum QuickAskConflictCheckPlan: Equatable, Sendable {
    case passThrough
    case inlineHint(String)
    case run(entities: [String])
}

enum QuickAskConflictCheckPlanner {
    static let commandUsage =
        "/cc 主体名称（多个主体用空格、顿号或逗号分隔，最多 \(ConflictCheckCommandParser.maxEntityCount) 个）"

    static func plan(for text: String) -> QuickAskConflictCheckPlan {
        switch ConflictCheckCommandParser.parse(text) {
        case .notCommand:
            return .passThrough
        case .missingEntity:
            return .inlineHint("请在 /cc 后填写要查的主体名称，例如：/cc 某甲公司。\(commandUsage)")
        case .entityTooLong:
            return .inlineHint("单个主体名称超过 \(ConflictCheckCommandParser.maxEntityLength) 字上限，请检查是否误粘了整段案情后重试。")
        case .tooManyEntities:
            return .inlineHint("单次最多查询 \(ConflictCheckCommandParser.maxEntityCount) 个主体，请分批查询。")
        case .command(let command):
            return .run(entities: command.entities)
        }
    }

    static func entityLine(_ entities: [String]) -> String {
        entities.joined(separator: "、")
    }

    static func degradedAdvice(reason: String) -> String {
        let trimmed = reason.trimmingCharacters(in: .whitespacesAndNewlines)
        let detail = trimmed.isEmpty ? "未能完成利冲检索" : trimmed
        return "没查成：\(detail)。这不等于没有冲突，请到 OA「案件预检」手动检索一次。"
    }

    /// 任何失败都收敛成「黄灯 + 明确没查成」，绝不冒充绿灯。
    static func degradedResult(entities: [String], reason: String) -> ConflictCheckResult {
        ConflictCheckResult.fromBackend(
            entity: entityLine(entities), backendVerdict: "unknown",
            advice: degradedAdvice(reason: reason), hits: [], total: 0, degradedReason: reason
        )
    }

    static func failureReason(_ error: Error) -> String {
        let message = error.localizedDescription.trimmingCharacters(in: .whitespacesAndNewlines)
        return message.isEmpty ? "请求失败" : message
    }
}

// MARK: - 利冲检索传输（真实接口：POST /api/v1/contracts/conflicts/check）

struct QuickAskConflictCheckRequest: Encodable, Sendable {
    let names: [String]
    let side: String
}

/// 后端 `ConflictCheckOut` 线缆结构。`APIClient` 用 `FachuanJSON.decoder()`（`.convertFromSnakeCase`）：
/// JSON `project_name` 先变成 `projectName` 再匹配 CodingKeys，故属性用 camelCase；`apptype` 无下划线显式保留。
private struct QuickAskConflictCheckWireResponse: Decodable, Sendable {
    let verdict: String?
    let advice: String?
    let total: Int?
    let hits: [QuickAskConflictCheckWireHit]?
    let degradedReason: String?
}

private struct QuickAskConflictCheckWireHit: Decodable, Sendable {
    let role, projectName, projectNo, customerName, status: String?
    let managerName, relation, appType, cardNo, partyType: String?
    let statusOpen, managerIsMe: Bool?

    private enum CodingKeys: String, CodingKey {
        case role, projectName, projectNo, customerName, status, statusOpen, managerName, relation
        case appType = "apptype"
        case cardNo, partyType, managerIsMe
    }
}

struct QuickAskConflictCheckTransport: Sendable {
    typealias Check = @Sendable (_ entities: [String]) async throws -> ConflictCheckResult
    private let checkClosure: Check

    init(check: @escaping Check) { self.checkClosure = check }

    func check(entities: [String]) async throws -> ConflictCheckResult {
        try await checkClosure(entities)
    }

    /// 生产实现：复用与主窗口同一 `APIClient`（同 baseURL / 登录凭据 / URLSession / 网络监视器）。
    static func live(
        baseURL: URL,
        tokenStore: any RequestCredentials,
        session: URLSession = .shared,
        monitor: NetworkMonitor? = nil
    ) -> QuickAskConflictCheckTransport {
        let client = APIClient(baseURL: baseURL, tokenStore: tokenStore, session: session, monitor: monitor)
        return QuickAskConflictCheckTransport { entities in
            let payload = QuickAskConflictCheckRequest(names: entities, side: "PRINCIPAL")
            let wire: QuickAskConflictCheckWireResponse = try await client.post("contracts/conflicts/check", body: payload)
            let hits = (wire.hits ?? []).map { hit in
                ConflictCheckHit(
                    projectName: hit.projectName ?? "", projectNo: hit.projectNo ?? "",
                    customerName: hit.customerName ?? "", status: hit.status ?? "",
                    statusOpen: hit.statusOpen ?? false, managerName: hit.managerName ?? "",
                    relation: hit.relation ?? "", appType: hit.appType ?? "", cardNo: hit.cardNo ?? "",
                    role: hit.role ?? "", partyType: hit.partyType ?? "", managerIsMe: hit.managerIsMe ?? false
                )
            }
            return ConflictCheckResult.fromBackend(
                entity: QuickAskConflictCheckPlanner.entityLine(entities),
                backendVerdict: wire.verdict ?? "unknown", advice: wire.advice ?? "",
                hits: hits, total: wire.total ?? hits.count, degradedReason: wire.degradedReason
            )
        }
    }

    /// 没配好 API 地址 / 登录凭据时的 fail-closed：抛错由模型收敛成黄灯「没查成」。
    static let unavailable = QuickAskConflictCheckTransport { _ in
        throw FachuanAPIError.network("当前无法连接服务，请稍后重试。")
    }
}

// MARK: - @MainActor @Observable 状态模型

@MainActor
@Observable
final class QuickAskConflictCheckModel {
    enum State: Equatable {
        case idle
        case hint(String)
        case loading(entities: [String])
        case result(ConflictCheckResult, saved: Bool)
    }

    private(set) var state: State = .idle
    @ObservationIgnored private var runID = UUID()

    var isActive: Bool {
        if case .idle = state { return false }
        return true
    }

    var isLoading: Bool {
        if case .loading = state { return true }
        return false
    }

    /// 速问舱提交入口接管判断：返回 `true` 表示本次输入已被 `/cc` 管道处理，不应再走 LLM。
    @discardableResult
    func handle(text: String, isPrivacyBlocked: Bool, transport: QuickAskConflictCheckTransport) async -> Bool {
        switch QuickAskConflictCheckPlanner.plan(for: text) {
        case .passThrough:
            return false
        case .inlineHint(let hint):
            guard !isPrivacyBlocked else { reset(); return true }
            showHint(hint)
            return true
        case .run(let entities):
            guard !isPrivacyBlocked else { reset(); return true }
            await check(entities: entities, transport: transport)
            return true
        }
    }

    func showHint(_ hint: String) {
        runID = UUID()
        state = .hint(hint)
    }

    func startCheck(entities: [String], transport: QuickAskConflictCheckTransport) {
        Task { @MainActor [weak self] in await self?.check(entities: entities, transport: transport) }
    }

    func check(entities: [String], transport: QuickAskConflictCheckTransport) async {
        guard !entities.isEmpty else {
            showHint("请在 /cc 后填写要查的主体名称，例如：/cc 某甲公司。")
            return
        }
        let currentRun = UUID()
        runID = currentRun
        state = .loading(entities: entities)
        do {
            let checked = try await transport.check(entities: entities)
            guard runID == currentRun else { return }
            var resolved = checked
            if resolved.entity.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                resolved.entity = QuickAskConflictCheckPlanner.entityLine(entities)
            }
            state = .result(resolved, saved: false)
        } catch is CancellationError {
            return
        } catch {
            guard runID == currentRun else { return }
            if let apiError = error as? FachuanAPIError, case .cancelled = apiError { return }
            let reason = QuickAskConflictCheckPlanner.failureReason(error)
            state = .result(QuickAskConflictCheckPlanner.degradedResult(entities: entities, reason: reason), saved: false)
        }
    }

    /// 一键保存《利冲初筛核查留痕记录》：模型只记录已保存态，具体落点由调用方注入。
    @discardableResult
    func saveAuditRecord(
        operatorName: String = "",
        note: String = "",
        handler: ((ConflictCheckRecord) -> Void)? = nil
    ) -> ConflictCheckRecord? {
        guard case .result(let result, _) = state else { return nil }
        let record = result.makeRecord(operatorName: operatorName, note: note)
        state = .result(result, saved: true)
        handler?(record)
        return record
    }

    func reset() {
        runID = UUID()
        state = .idle
    }

    static func auditMarkdown(for record: ConflictCheckRecord) -> String {
        let ts = ISO8601DateFormatter().string(from: record.checkedAt)
        return "# 利益冲突初筛核查留痕记录\n\n- 核查主体：\(record.entity)\n- 核查结论：\(record.verdict.title)（\(record.verdict.shortLabel)）\n- 命中记录数：\(record.hitCount)\n- 处理建议：\(record.advice)\n- 核查时间：\(ts)\n"
    }
}

// MARK: - 速问舱接线入口（供主控在 `QuickAskPanelController.submit` 调用）

extension QuickAskPanelController {
    /// 识别 `/cc` 并启动利冲检索 / 原地提示。返回 `true` 表示本次输入已接管，不再走 LLM。
    @discardableResult
    func routeConflictCheckIfNeeded(
        model: AppModel,
        text: String,
        serviceKind: QuickAskServiceKind? = nil,
        conflictModel: QuickAskConflictCheckModel
    ) -> Bool {
        guard serviceKind == nil else { return false }
        switch QuickAskConflictCheckPlanner.plan(for: text) {
        case .passThrough:
            return false
        case .inlineHint(let hint):
            guard model.canUseQuickAsk else { conflictModel.reset(); return true }
            conflictModel.showHint(hint)
            return true
        case .run(let entities):
            guard model.canUseQuickAsk else { conflictModel.reset(); return true }
            conflictModel.startCheck(entities: entities, transport: conflictCheckTransport(for: model))
            return true
        }
    }

    func conflictCheckTransport(for model: AppModel) -> QuickAskConflictCheckTransport {
        guard let apiURL = model.apiURL, let credentials = model.credentials else { return .unavailable }
        return .live(baseURL: apiURL, tokenStore: credentials, session: model.session, monitor: model.networkMonitor)
    }
}

// MARK: - 三色红绿灯卡（独立 View，数据来自模型）

enum QuickAskConflictCheckPalette {
    static func foreground(for verdict: ConflictCheckVerdict) -> Color {
        switch verdict {
        case .green: return FachuanColor.statusGreenFg
        case .yellow: return FachuanColor.statusYellowFg
        case .red: return FachuanColor.statusRedFg
        }
    }

    static func background(for verdict: ConflictCheckVerdict) -> Color {
        switch verdict {
        case .green: return FachuanColor.statusGreenBg
        case .yellow: return FachuanColor.statusYellowBg
        case .red: return FachuanColor.statusRedBg
        }
    }
}

@MainActor
struct QuickAskConflictCheckPanel: View {
    let model: QuickAskConflictCheckModel
    let onSaveRecord: ((ConflictCheckRecord) -> Void)?
    let onDismiss: (() -> Void)?

    init(
        model: QuickAskConflictCheckModel,
        onSaveRecord: ((ConflictCheckRecord) -> Void)? = nil,
        onDismiss: (() -> Void)? = nil
    ) {
        self.model = model
        self.onSaveRecord = onSaveRecord
        self.onDismiss = onDismiss
    }

    var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            HStack(spacing: FachuanSpacing.sm) {
                Text("利冲初筛").fachuanFont(.meta, weight: .medium).foregroundStyle(FachuanColor.mutedForeground)
                Spacer(minLength: 0)
                Button("关闭") {
                    model.reset()
                    onDismiss?()
                }
                .controlSize(.small)
                .accessibilityLabel("关闭利冲初筛结果")
            }
            content
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .accessibilityIdentifier("quickAsk.conflictCheck")
    }

    @ViewBuilder
    private var content: some View {
        switch model.state {
        case .idle:
            EmptyView()
        case .hint(let hint):
            hintCard(hint)
        case .loading(let entities):
            loadingCard(entities: entities)
        case .result(let result, let saved):
            QuickAskConflictCheckCard(result: result, isSaved: saved) {
                _ = model.saveAuditRecord(handler: onSaveRecord)
            }
        }
    }

    private func hintCard(_ hint: String) -> some View {
        HStack(alignment: .top, spacing: FachuanSpacing.sm) {
            Image(systemName: "exclamationmark.triangle.fill")
                .fachuanFont(.small)
                .foregroundStyle(FachuanColor.statusYellowFg)
                .accessibilityHidden(true)
            Text(hint).fachuanFont(.small).foregroundStyle(FachuanColor.foreground)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .padding(FachuanSpacing.md).background(FachuanColor.statusYellowBg, in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous).strokeBorder(FachuanColor.border, lineWidth: 1))
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("quickAsk.conflictCheck.hint")
    }

    private func loadingCard(entities: [String]) -> some View {
        HStack(spacing: FachuanSpacing.sm) {
            ProgressView().controlSize(.small)
            VStack(alignment: .leading, spacing: 2) {
                Text("正在检索利益冲突…").fachuanFont(.small, weight: .medium).foregroundStyle(FachuanColor.foreground)
                Text(verbatim: QuickAskConflictCheckPlanner.entityLine(entities))
                    .fachuanFont(.micro).foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1).truncationMode(.middle)
            }
            Spacer(minLength: 0)
        }
        .padding(FachuanSpacing.md).background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous).strokeBorder(FachuanColor.border, lineWidth: 1))
        .accessibilityElement(children: .combine).accessibilityIdentifier("quickAsk.conflictCheck.loading")
    }
}

@MainActor
struct QuickAskConflictCheckCard: View {
    let result: ConflictCheckResult
    let isSaved: Bool
    let onSave: () -> Void

    private static let maxVisibleHits = 20

    private var foreground: Color { QuickAskConflictCheckPalette.foreground(for: result.verdict) }
    private var background: Color { QuickAskConflictCheckPalette.background(for: result.verdict) }

    var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            header
            if result.isDegraded { degradedNotice }
            Text(result.displayAdvice)
                .fachuanFont(.small).foregroundStyle(FachuanColor.foreground)
                .fixedSize(horizontal: false, vertical: true)
            if !result.hits.isEmpty { hitsSection }
            footer
        }
        .padding(FachuanSpacing.md).frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous).strokeBorder(FachuanColor.border, lineWidth: 1))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("quickAsk.conflictCheck.card")
    }

    private var header: some View {
        HStack(alignment: .center, spacing: FachuanSpacing.sm) {
            Image(systemName: result.verdict.symbolName)
                .fachuanFont(.title)
                .foregroundStyle(foreground)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(result.verdict.title).fachuanFont(.lead, weight: .semibold).foregroundStyle(FachuanColor.foreground)
                Text(verbatim: result.entity).fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground).lineLimit(1).truncationMode(.middle)
            }
            Spacer(minLength: 0)
            Text(result.verdict.shortLabel).fachuanFont(.micro, weight: .medium).foregroundStyle(foreground)
                .padding(.horizontal, FachuanSpacing.sm).padding(.vertical, FachuanSpacing.xs)
                .background(background, in: RoundedRectangle(cornerRadius: FachuanRadius.tag, style: .continuous))
        }
    }

    private var degradedNotice: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: "wifi.exclamationmark")
                .fachuanFont(.micro)
                .foregroundStyle(foreground)
                .accessibilityHidden(true)
            Text("本次利冲检索未完成，结果不代表没有冲突。").fachuanFont(.micro).foregroundStyle(foreground)
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.vertical, FachuanSpacing.xs)
        .background(background, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
    }

    private var hitsSection: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            Text("命中 \(max(result.total, result.hits.count)) 条")
                .fachuanFont(.meta, weight: .medium).foregroundStyle(FachuanColor.mutedForeground)
            ScrollView {
                VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                    ForEach(Array(result.hits.prefix(Self.maxVisibleHits))) { hit in hitRow(hit) }
                }
            }
            .frame(maxHeight: 150)
        }
    }

    private func hitRow(_ hit: ConflictCheckHit) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: FachuanSpacing.xs) {
                if !hit.role.isEmpty {
                    Text(verbatim: hit.role)
                        .fachuanFont(.micro, weight: .medium).foregroundStyle(foreground)
                        .padding(.horizontal, FachuanSpacing.xs).padding(.vertical, 2)
                        .background(background, in: RoundedRectangle(cornerRadius: FachuanRadius.tag, style: .continuous))
                }
                Text(verbatim: hit.projectName.isEmpty ? "未命名项目" : hit.projectName)
                    .fachuanFont(.small, weight: .medium).foregroundStyle(FachuanColor.foreground).lineLimit(1)
                Spacer(minLength: 0)
                if !hit.status.isEmpty {
                    Text(verbatim: hit.status)
                        .fachuanFont(.micro)
                        .foregroundStyle(hit.statusOpen ? FachuanColor.statusRedFg : FachuanColor.mutedForeground)
                }
            }
            let meta = Self.metadataLine(for: hit)
            if !meta.isEmpty {
                Text(verbatim: meta)
                    .fachuanFont(.micro).foregroundStyle(FachuanColor.mutedForeground).lineLimit(2)
            }
        }
        .padding(FachuanSpacing.sm).frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.background, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous).strokeBorder(FachuanColor.borderLight, lineWidth: 1))
    }

    private var footer: some View {
        HStack(spacing: FachuanSpacing.sm) {
            Text("正式结论以 OA 利冲审批为准").fachuanFont(.micro).foregroundStyle(FachuanColor.mutedForeground)
            Spacer(minLength: 0)
            Button(action: onSave) {
                Text(isSaved ? "已保存留痕" : "保存核查留痕").fachuanFont(.meta, weight: .medium)
            }
            .buttonStyle(.bordered).controlSize(.small).disabled(isSaved)
            .accessibilityLabel(isSaved ? "已保存利冲初筛核查留痕" : "保存利冲初筛核查留痕记录")
        }
    }

    static func metadataLine(for hit: ConflictCheckHit) -> String {
        var parts: [String] = []
        if !hit.customerName.isEmpty { parts.append(hit.customerName) }
        if !hit.partyType.isEmpty { parts.append("判决依据：\(hit.partyType)") }
        if !hit.managerName.isEmpty { parts.append("经办：\(hit.managerName)") }
        if !hit.projectNo.isEmpty { parts.append("编号：\(hit.projectNo)") }
        if !hit.appType.isEmpty { parts.append(hit.appType) }
        if !hit.relation.isEmpty { parts.append(hit.relation) }
        return parts.joined(separator: " · ")
    }
}
#endif

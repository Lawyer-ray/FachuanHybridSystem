// 按需多答选择器：值驱动的行模型 + 纯展示视图。
//
// 视图不持有 @State，也不自己改选择：selection / catalog 传进来，所有变更经外部回调
// 交回宿主（宿主负责写回 CopilotStore 或草稿）。选择器显式开放 1–3 栏：
// 未选 = 会话默认单答（1 次请求），选 1 栏 = 单答该后端，选 2–3 栏 = 多答；
// 达到 3 栏后余下可用后端置灰并给出禁用原因。每栏可再选模型与思考档位。
import SwiftUI
import FachuanKit

public struct MultiLanePickerRow: Identifiable, Equatable, Sendable {
    public let kind: String
    public let label: String
    public let isSelected: Bool
    public let isDefault: Bool
    public let model: String?
    public let thinkingLevel: String?
    public let modelOptions: [String]
    public let thinkingOptions: [String]
    /// 非 nil = 这一行当前不可操作；内容即展示给用户的禁用原因。
    public let disabledReason: String?
    /// 已选行的校验问题（不可用后端 / 模型或档位缺失等），用于把原因展示出来。
    public let issues: [MultiLaneIssue]

    public var id: String { kind }
    public var isEnabled: Bool { disabledReason == nil }
}

/// 选择器的值模型：可供测试与宿主直接读取（参与摘要、禁用原因、计划与拦截文案）。
public struct MultiLanePickerModel: Equatable, Sendable {
    public let rows: [MultiLanePickerRow]
    public let summary: String
    public let resolution: MultiLaneResolution
    public let selectedCount: Int
    public let maxPickerLanes: Int
    public let isBusy: Bool
    public let busyReason: String?

    public var plan: MultiLanePlan? { resolution.plan }
    public var canSend: Bool { !isBusy && resolution.canSend }
    public var blockMessage: String? {
        if isBusy { return busyReason ?? "当前不能修改参与方" }
        return resolution.blockingMessage
    }

    public static func build(
        selection: MultiLaneSelection,
        catalog: MultiLaneCatalog,
        hasMaterials: Bool = false,
        isBusy: Bool = false,
        busyReason: String? = nil,
        pickerLimit: Int = MultiLaneSelection.pickerLaneRange.upperBound
    ) -> MultiLanePickerModel {
        let resolution = selection.resolve(in: catalog, hasMaterials: hasMaterials)
        let limit = max(1, pickerLimit)
        let trimmedBusyReason = busyReason?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let busy = isBusy ? (trimmedBusyReason.isEmpty ? "本轮正在进行，结束前不能修改参与方" : trimmedBusyReason) : nil

        var uniqueSelected: [String] = []
        var seenSelected = Set<String>()
        for lane in selection.lanes {
            let kind = lane.kind.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !kind.isEmpty, seenSelected.insert(kind).inserted else { continue }
            uniqueSelected.append(kind)
        }
        let selectedCount = uniqueSelected.count

        func lane(for kind: String) -> MultiLaneChoice? {
            selection.lanes.first { $0.kind == kind }
        }
        let defaultKind: String? = {
            if let declared = catalog.defaultKind?.trimmingCharacters(in: .whitespacesAndNewlines),
               !declared.isEmpty {
                return declared
            }
            return catalog.backends.first { $0.available && catalog.isPermitted($0.kind) }?.kind
        }()

        var rows: [MultiLanePickerRow] = []
        var listed = Set<String>()
        for backend in catalog.backends {
            let kind = backend.kind.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !kind.isEmpty, listed.insert(kind).inserted else { continue }
            let choice = lane(for: kind)
            let selected = choice != nil
            let issues = resolution.issues.filter { $0.laneKind == kind }
            let disabledReason: String?
            if let busy {
                disabledReason = busy
            } else if selected {
                disabledReason = nil
            } else if !catalog.isPermitted(kind) {
                disabledReason = "当前账号无权限使用该后端"
            } else if !backend.available {
                let reason = backend.reason.trimmingCharacters(in: .whitespacesAndNewlines)
                disabledReason = reason.isEmpty ? "当前不可用" : "当前不可用：\(reason)"
            } else if selectedCount >= limit {
                disabledReason = "最多同时选择 \(limit) 栏；再选请先取消一栏"
            } else {
                disabledReason = nil
            }
            rows.append(MultiLanePickerRow(
                kind: kind,
                label: backend.label.isEmpty ? kind : backend.label,
                isSelected: selected,
                isDefault: kind == defaultKind,
                model: choice?.model,
                thinkingLevel: choice?.thinkingLevel,
                modelOptions: backend.models ?? [],
                thinkingOptions: backend.thinkingLevels ?? [],
                disabledReason: disabledReason,
                issues: issues
            ))
        }
        // 已选但清单里缺失的后端也要占一行并给出原因，不能静默丢掉这一栏。
        for kind in uniqueSelected where !listed.contains(kind) {
            let issues = resolution.issues.filter { $0.laneKind == kind }
            rows.append(MultiLanePickerRow(
                kind: kind,
                label: kind,
                isSelected: true,
                isDefault: false,
                model: lane(for: kind)?.model,
                thinkingLevel: lane(for: kind)?.thinkingLevel,
                modelOptions: [],
                thinkingOptions: [],
                disabledReason: busy ?? issues.first?.message ?? "后端清单中没有该后端",
                issues: issues
            ))
        }

        let summary: String
        if uniqueSelected.isEmpty {
            if let defaultKind {
                let label = catalog.backend(defaultKind)?.label ?? defaultKind
                summary = "本轮参与：会话默认（\(label)）"
            } else {
                summary = "本轮参与：无可用后端"
            }
        } else {
            let parts = uniqueSelected.map { kind -> String in
                var text = catalog.backend(kind)?.label ?? kind
                if let choice = lane(for: kind) {
                    if let model = choice.model, !model.isEmpty { text += " · \(model)" }
                    if let thinking = choice.thinkingLevel, !thinking.isEmpty { text += " · 思考 \(thinking)" }
                }
                return text
            }
            if parts.count == 1 {
                summary = "本轮参与：\(parts[0])"
            } else {
                summary = "本轮参与 \(parts.count) 栏：\(parts.joined(separator: "、"))"
            }
        }

        return MultiLanePickerModel(
            rows: rows,
            summary: summary,
            resolution: resolution,
            selectedCount: selectedCount,
            maxPickerLanes: limit,
            isBusy: isBusy,
            busyReason: busy
        )
    }
}

public struct MultiLanePickerView: View {
    public let selection: MultiLaneSelection
    public let catalog: MultiLaneCatalog
    public let hasMaterials: Bool
    public let isBusy: Bool
    public let busyReason: String?
    public let onToggle: (String) -> Void
    public let onSelectModel: (String, String?) -> Void
    public let onSelectThinkingLevel: (String, String?) -> Void

    public init(
        selection: MultiLaneSelection,
        catalog: MultiLaneCatalog,
        hasMaterials: Bool = false,
        isBusy: Bool = false,
        busyReason: String? = nil,
        onToggle: @escaping (String) -> Void,
        onSelectModel: @escaping (String, String?) -> Void,
        onSelectThinkingLevel: @escaping (String, String?) -> Void
    ) {
        self.selection = selection
        self.catalog = catalog
        self.hasMaterials = hasMaterials
        self.isBusy = isBusy
        self.busyReason = busyReason
        self.onToggle = onToggle
        self.onSelectModel = onSelectModel
        self.onSelectThinkingLevel = onSelectThinkingLevel
    }

    private var model: MultiLanePickerModel {
        MultiLanePickerModel.build(
            selection: selection,
            catalog: catalog,
            hasMaterials: hasMaterials,
            isBusy: isBusy,
            busyReason: busyReason
        )
    }

    public var body: some View {
        let model = self.model
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            Text(model.summary)
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.foreground)
                .accessibilityIdentifier("multiLane.summary")
            ForEach(model.rows) { row in
                rowView(row)
            }
            if let plan = model.plan {
                planView(plan)
            }
            if let block = model.blockMessage {
                Text(block)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.statusRedFg)
                    .accessibilityIdentifier("multiLane.block")
            }
        }
        .padding(FachuanSpacing.md)
        .background(FachuanColor.background)
    }

    private func rowView(_ row: MultiLanePickerRow) -> some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            Button {
                onToggle(row.kind)
            } label: {
                HStack(spacing: FachuanSpacing.xs) {
                    Image(systemName: row.isSelected ? "checkmark.square.fill" : "square")
                        .font(FachuanType.small)
                        .accessibilityHidden(true)
                    Text(row.label)
                        .font(FachuanType.body)
                        .foregroundStyle(FachuanColor.foreground)
                    if row.isDefault {
                        Text("默认")
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .padding(.horizontal, FachuanSpacing.xs)
                            .padding(.vertical, 1)
                            .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.tag))
                    }
                }
            }
            .buttonStyle(.plain)
            .disabled(!row.isEnabled)
            .accessibilityAddTraits(row.isSelected ? [.isSelected] : [])
            .accessibilityIdentifier("multiLane.row.\(row.kind)")
            if row.isSelected {
                HStack(spacing: FachuanSpacing.xs) {
                    modelMenu(row)
                    thinkingMenu(row)
                }
            }
            if let reason = row.disabledReason {
                Text(reason)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityIdentifier("multiLane.disabled.\(row.kind)")
            }
            ForEach(Array(row.issues.enumerated()), id: \.offset) { _, issue in
                Text(issue.message)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.statusRedFg)
            }
        }
        .padding(FachuanSpacing.sm)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
    }

    private func modelMenu(_ row: MultiLanePickerRow) -> some View {
        let current = row.model ?? ""
        var options = row.modelOptions
        if !current.isEmpty, !options.contains(current) { options.insert(current, at: 0) }
        return Menu {
            Button("平台默认") { onSelectModel(row.kind, nil) }
            ForEach(options, id: \.self) { option in
                Button(option) { onSelectModel(row.kind, option) }
            }
        } label: {
            Text(current.isEmpty ? "模型：平台默认" : "模型：\(current)")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(1)
        }
        .disabled(!row.isEnabled)
        .accessibilityIdentifier("multiLane.model.\(row.kind)")
    }

    private func thinkingMenu(_ row: MultiLanePickerRow) -> some View {
        let current = row.thinkingLevel ?? ""
        var options = row.thinkingOptions
        if !current.isEmpty, !options.contains(current) { options.insert(current, at: 0) }
        return Menu {
            Button("思考：平台默认") { onSelectThinkingLevel(row.kind, nil) }
            ForEach(options, id: \.self) { option in
                Button(option) { onSelectThinkingLevel(row.kind, option) }
            }
        } label: {
            Text(current.isEmpty ? "思考：平台默认" : "思考：\(current)")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(1)
        }
        .disabled(!row.isEnabled)
        .accessibilityIdentifier("multiLane.thinking.\(row.kind)")
    }

    private func planView(_ plan: MultiLanePlan) -> some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            Text(plan.summary)
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityIdentifier("multiLane.plan.participants")
            Text("请求数：\(plan.requestCount)")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityIdentifier("multiLane.plan.requests")
            if let notice = plan.materialsNotice {
                Text(notice)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.statusYellowFg)
                    .accessibilityIdentifier("multiLane.plan.materials")
            }
            if let notice = plan.extraReviewNotice {
                Text(notice)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityIdentifier("multiLane.plan.review")
            }
        }
        .padding(FachuanSpacing.sm)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
    }
}

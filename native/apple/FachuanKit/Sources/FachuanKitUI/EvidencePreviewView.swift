// 原件预览与核验记录：值驱动展示来源分层、预览状态、引用节选与核验动作。
// 全部内容由入参提供，不依赖 CopilotStore；未提供核验回调时动作禁用；本机记录必须带未同步标记。
import SwiftUI
import FachuanKit

public struct EvidencePreviewView: View {
    public let layer: VerificationLayer
    public let state: EvidencePreviewState?
    public let sourceName: String
    public let excerpt: String?
    public let anchor: EvidencePageAnchor?
    public let records: [EvidenceVerificationRecord]
    public let onRecord: ((VerificationDecision, String) -> Void)?
    /// 点「在原件中定位」时触发；未提供时按钮不渲染，无法定位的锚点按钮禁用。
    public let onLocate: (() -> Void)?

    @State private var note: String = ""

    public init(
        layer: VerificationLayer,
        state: EvidencePreviewState? = nil,
        sourceName: String = "",
        excerpt: String? = nil,
        anchor: EvidencePageAnchor? = nil,
        records: [EvidenceVerificationRecord] = [],
        onRecord: ((VerificationDecision, String) -> Void)? = nil,
        onLocate: (() -> Void)? = nil
    ) {
        self.layer = layer
        self.state = state
        self.sourceName = sourceName
        self.excerpt = excerpt
        self.anchor = anchor
        self.records = records
        self.onRecord = onRecord
        self.onLocate = onLocate
    }

    /// 只有调用方提供 `onRecord` 时才允许提交核验，避免看起来能记录却没有写入。
    var verificationActionsEnabled: Bool {
        onRecord != nil
    }

    /// 提供了定位回调且锚点本身可定位时，才允许「在原件中定位」。
    var canLocate: Bool {
        onLocate != nil && (anchor?.isLocatable ?? false)
    }

    /// 记录列表里是否存在仅本机、尚未同步的条目。
    var hasLocalOnlyRecords: Bool {
        records.contains { $0.isLocalOnly }
    }

    var trimmedExcerpt: String? {
        guard let excerpt else { return nil }
        let trimmed = excerpt.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.md) {
            header
            if let state {
                stateBanner(state)
            }
            if let anchor {
                anchorNote(anchor)
            }
            excerptSection
            verificationSection
            recordsSection
        }
        .padding(FachuanSpacing.lg)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.panel))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.panel)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
    }

    // MARK: - Sections

    private var header: some View {
        HStack(alignment: .top, spacing: FachuanSpacing.sm) {
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                HStack(spacing: FachuanSpacing.xs) {
                    Text(layer.label)
                        .font(FachuanType.micro.weight(.medium))
                        .foregroundStyle(layerColors(layer).fg)
                        .padding(.horizontal, FachuanSpacing.sm)
                        .padding(.vertical, 2)
                        .background(layerColors(layer).bg, in: Capsule())
                    if !trimmedSourceName.isEmpty {
                        Text(trimmedSourceName)
                            .font(FachuanType.lead)
                            .foregroundStyle(FachuanColor.foreground)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                }
                Text(layer.detail)
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
            if hasLocalOnlyRecords {
                Text("含本机未同步记录")
                    .font(FachuanType.micro.weight(.medium))
                    .foregroundStyle(FachuanColor.statusPurpleFg)
                    .padding(.horizontal, FachuanSpacing.sm)
                    .padding(.vertical, 2)
                    .background(FachuanColor.statusPurpleBg, in: Capsule())
            }
        }
    }

    private var trimmedSourceName: String {
        sourceName.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private func stateBanner(_ state: EvidencePreviewState) -> some View {
        let colors = stateColors(state)
        return HStack(alignment: .top, spacing: FachuanSpacing.sm) {
            Image(systemName: stateIcon(state))
                .font(FachuanType.small)
                .foregroundStyle(colors.fg)
            VStack(alignment: .leading, spacing: 2) {
                Text(state.title)
                    .font(FachuanType.body.weight(.medium))
                    .foregroundStyle(colors.fg)
                Text(state.message)
                    .font(FachuanType.meta)
                    .foregroundStyle(colors.fg)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }
        .padding(FachuanSpacing.sm)
        .background(colors.bg, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
    }

    private func anchorNote(_ anchor: EvidencePageAnchor) -> some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: "mappin.and.ellipse")
                .font(FachuanType.meta)
                .accessibilityHidden(true)
            Text(anchor.label)
                .font(FachuanType.meta)
            Spacer(minLength: 0)
            if onLocate != nil {
                Button("在原件中定位") { onLocate?() }
                    .buttonStyle(.bordered)
                    .controlSize(.mini)
                    .disabled(!canLocate)
                    .help(canLocate ? "读取原件并跳到引用位置" : "当前无法定位原件位置")
                    .accessibilityIdentifier("evidence.anchor.locate")
            }
        }
        .foregroundStyle(FachuanColor.mutedForeground)
    }

    private var excerptSection: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            HStack(spacing: FachuanSpacing.xs) {
                Text("回答引用节选")
                    .font(FachuanType.meta.weight(.medium))
                    .foregroundStyle(FachuanColor.foreground)
                Text("非原件全文")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(.horizontal, FachuanSpacing.xs)
                    .padding(.vertical, 1)
                    .background(FachuanColor.muted, in: Capsule())
                Spacer(minLength: 0)
            }
            if let trimmedExcerpt {
                ScrollView {
                    Text(trimmedExcerpt)
                        .font(FachuanType.small)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineSpacing(4)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxHeight: 180)
                .padding(FachuanSpacing.sm)
                .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
            } else {
                Text("未保存引用节选")
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(FachuanSpacing.sm)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
            }
        }
    }

    private var verificationSection: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            Text("核验动作")
                .font(FachuanType.meta.weight(.medium))
                .foregroundStyle(FachuanColor.foreground)
            TextField("备注（可选）", text: $note, axis: .vertical)
                .textFieldStyle(.plain)
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.foreground)
                .padding(FachuanSpacing.sm)
                .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
                .disabled(!verificationActionsEnabled)
            HStack(spacing: FachuanSpacing.sm) {
                ForEach(VerificationDecision.allCases, id: \.self) { decision in
                    Button(decision.label) {
                        onRecord?(decision, note.trimmingCharacters(in: .whitespacesAndNewlines))
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .tint(decisionColors(decision).fg)
                    .disabled(!verificationActionsEnabled)
                    .accessibilityLabel("核验结论：\(decision.label)")
                }
                Spacer(minLength: 0)
            }
            if !verificationActionsEnabled {
                Text("未提供核验回调，核验动作已禁用。")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
        }
    }

    private var recordsSection: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            HStack(spacing: FachuanSpacing.xs) {
                Text("核验记录（\(records.count)）")
                    .font(FachuanType.meta.weight(.medium))
                    .foregroundStyle(FachuanColor.foreground)
                Spacer(minLength: 0)
            }
            if records.isEmpty {
                Text("尚无核验记录")
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
            } else {
                VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                    ForEach(records.indices, id: \.self) { index in
                        recordRow(records[index], index: index)
                    }
                }
            }
        }
    }

    private func recordRow(_ record: EvidenceVerificationRecord, index: Int) -> some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            HStack(spacing: FachuanSpacing.xs) {
                Text(record.decision.label)
                    .font(FachuanType.micro.weight(.medium))
                    .foregroundStyle(decisionColors(record.decision).fg)
                    .padding(.horizontal, FachuanSpacing.xs)
                    .padding(.vertical, 1)
                    .background(decisionColors(record.decision).bg, in: Capsule())
                if let localOnlyLabel = record.localOnlyLabel {
                    Text(localOnlyLabel)
                        .font(FachuanType.micro.weight(.medium))
                        .foregroundStyle(FachuanColor.statusPurpleFg)
                        .padding(.horizontal, FachuanSpacing.xs)
                        .padding(.vertical, 1)
                        .background(FachuanColor.statusPurpleBg, in: Capsule())
                }
                Spacer(minLength: 0)
                // 核验记录时间：相对时间每分钟重算；悬停显示完整绝对时间（`timeText`）。
                TimelineView(.everyMinute) { context in
                    Text(fachuanRelativeDateTime(record.time, now: context.date))
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .monospacedDigit()
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                        .help(timeText(record.time))
                        .accessibilityIdentifier("evidence.record.time.\(index)")
                }
            }
            Text(recordMeta(record))
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(2)
            let trimmedNote = record.note.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmedNote.isEmpty {
                Text(trimmedNote)
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.foreground)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(FachuanSpacing.sm)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
    }

    // MARK: - Presentation helpers

    private func layerColors(_ layer: VerificationLayer) -> (bg: Color, fg: Color) {
        switch layer {
        case .citationSnapshot:
            return (FachuanColor.statusYellowBg, FachuanColor.statusYellowFg)
        case .authorizedFolderFile:
            return (FachuanColor.statusBlueBg, FachuanColor.statusBlueFg)
        case .verifiedVersionPage:
            return (FachuanColor.statusGreenBg, FachuanColor.statusGreenFg)
        case .unavailable:
            return (FachuanColor.statusRedBg, FachuanColor.statusRedFg)
        }
    }

    private func stateColors(_ state: EvidencePreviewState) -> (bg: Color, fg: Color) {
        switch state {
        case .noExcerpt:
            return (FachuanColor.muted, FachuanColor.mutedForeground)
        case .excerptOnly, .currentFileUnverifiedVersion, .versionChanged:
            return (FachuanColor.statusYellowBg, FachuanColor.statusYellowFg)
        case .noPermission, .corrupt:
            return (FachuanColor.statusRedBg, FachuanColor.statusRedFg)
        case .offline:
            return (FachuanColor.statusBlueBg, FachuanColor.statusBlueFg)
        }
    }

    private func stateIcon(_ state: EvidencePreviewState) -> String {
        switch state {
        case .noExcerpt: return "doc"
        case .excerptOnly: return "text.quote"
        case .currentFileUnverifiedVersion: return "questionmark.circle"
        case .versionChanged: return "clock.arrow.circlepath"
        case .noPermission: return "lock"
        case .offline: return "wifi.slash"
        case .corrupt: return "exclamationmark.triangle"
        }
    }

    private func decisionColors(_ decision: VerificationDecision) -> (bg: Color, fg: Color) {
        switch decision {
        case .support:
            return (FachuanColor.statusGreenBg, FachuanColor.statusGreenFg)
        case .oppose:
            return (FachuanColor.statusRedBg, FachuanColor.statusRedFg)
        case .needsMore:
            return (FachuanColor.statusYellowBg, FachuanColor.statusYellowFg)
        }
    }

    private func recordMeta(_ record: EvidenceVerificationRecord) -> String {
        var parts = [record.layer.label]
        let user = record.user.trimmingCharacters(in: .whitespacesAndNewlines)
        if !user.isEmpty { parts.append(user) }
        let scope = record.scope.trimmingCharacters(in: .whitespacesAndNewlines)
        if !scope.isEmpty { parts.append(scope) }
        let version = record.version.trimmingCharacters(in: .whitespacesAndNewlines)
        if !version.isEmpty { parts.append("版本 \(version)") }
        return parts.joined(separator: " · ")
    }

    private func timeText(_ date: Date) -> String {
        date.formatted(.dateTime.year().month().day().hour().minute())
    }
}

#Preview("Evidence preview") {
    ScrollView {
        VStack(spacing: FachuanSpacing.lg) {
            EvidencePreviewView(
                layer: .citationSnapshot,
                state: .excerptOnly,
                sourceName: "示例采购合同.pdf",
                excerpt: "第十二条 乙方逾期交付的，每日按合同总额的千分之三向甲方支付违约金。",
                anchor: .findInExcerpt("第十二条 乙方逾期交付的，每日按合同总额的千分之三向甲方支付违约金。"),
                records: [
                    EvidenceVerificationRecord(
                        layer: .citationSnapshot,
                        sourceKey: "contract:1:示例采购合同.pdf",
                        version: "v1",
                        scope: "第 12 条",
                        time: Date(timeIntervalSince1970: 1_780_000_000),
                        user: "示例律师",
                        decision: .needsMore,
                        note: "需要补看原件第 12 页。",
                        isLocalOnly: true
                    ),
                ],
                onRecord: { _, _ in }
            )
            EvidencePreviewView(
                layer: .verifiedVersionPage,
                state: nil,
                sourceName: "示例判决书.pdf",
                excerpt: "本院认为，示例节选。",
                anchor: .physicalPage(3),
                records: [],
                onRecord: nil
            )
        }
        .padding()
    }
    .background(FachuanColor.background)
}

// 写回确认面板：完全由 `WriteConfirmModel` 值驱动。
//
// 本视图不持有网络客户端、不在出现时拉取数据、也不自行提交写回；
// 只有门禁通过且用户点击确认时，才调用壳层注入的 `onConfirm`。
import SwiftUI
import FachuanKit

public struct WriteConfirmView: View {
    public let model: WriteConfirmModel
    public let onConfirm: () -> Void
    public let onCancel: (() -> Void)?

    public init(
        model: WriteConfirmModel,
        onConfirm: @escaping () -> Void = {},
        onCancel: (() -> Void)? = nil
    ) {
        self.model = model
        self.onConfirm = onConfirm
        self.onCancel = onCancel
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.lg) {
            header
            gateNotice
            detailCard
            footer
        }
        .padding(FachuanSpacing.lg)
        .background(FachuanColor.background)
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            Text("确认写回原文件")
                .font(FachuanType.title)
                .foregroundStyle(FachuanColor.foreground)
            HStack(spacing: FachuanSpacing.xs) {
                Image(systemName: model.canConfirm ? "checkmark.shield" : "lock.shield")
                    .accessibilityHidden(true)
                Text(model.gateStatusText)
            }
            .font(FachuanType.meta)
            .foregroundStyle(model.canConfirm ? FachuanColor.statusGreenFg : FachuanColor.statusYellowFg)
            .accessibilityIdentifier("writeConfirm.gateStatus")
            Text("写回默认关闭；门禁不通过时不能提交，视图自身不调用接口。")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
        }
    }

    @ViewBuilder
    private var gateNotice: some View {
        if let block = model.blockMessage {
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                Label("暂不能写回", systemImage: "exclamationmark.triangle")
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.statusYellowFg)
                Text(block)
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.statusYellowFg)
                    .fixedSize(horizontal: false, vertical: true)
                    .textSelection(.enabled)
            }
            .padding(FachuanSpacing.sm)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(FachuanColor.statusYellowBg, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.card)
                    .stroke(FachuanColor.statusYellowFg.opacity(0.4), lineWidth: 1)
            )
            .accessibilityIdentifier("writeConfirm.blockReason")
        } else if model.isSubmitting {
            Text("正在提交写回…")
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
        } else if model.requiresReopen {
            Text("本次提交结果尚未确认落盘；请关闭后重新打开成果区核对，再发起新的写回。")
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.statusYellowFg)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("writeConfirm.requiresReopen")
        }
        if let notice = model.outcomeNotice?.trimmingCharacters(in: .whitespacesAndNewlines), !notice.isEmpty {
            HStack(alignment: .top, spacing: FachuanSpacing.xs) {
                Image(systemName: "info.circle")
                    .font(FachuanType.small)
                    .accessibilityHidden(true)
                Text(notice)
                    .font(FachuanType.small)
                    .fixedSize(horizontal: false, vertical: true)
                    .textSelection(.enabled)
                Spacer(minLength: 0)
            }
            .foregroundStyle(FachuanColor.statusBlueFg)
            .padding(FachuanSpacing.sm)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(FachuanColor.statusBlueBg, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
            .accessibilityIdentifier("writeConfirm.outcomeNotice")
        }
    }

    private var detailCard: some View {
        VStack(alignment: .leading, spacing: 0) {
            detailRow("范围", model.scopeText)
            Divider().overlay(FachuanColor.border)
            detailRow("文件名", model.filenameText)
            Divider().overlay(FachuanColor.border)
            detailRow("原版本", model.originalVersionText)
            Divider().overlay(FachuanColor.border)
            detailRow("候选稿", model.candidateVersionText)
            Divider().overlay(FachuanColor.border)
            detailRow("采纳情况", model.adoptionText)
            Divider().overlay(FachuanColor.border)
            detailRow("差异摘要", model.diffSummaryText)
            Divider().overlay(FachuanColor.border)
            detailRow("影响编辑器", model.editorImpactText)
            Divider().overlay(FachuanColor.border)
            detailRow("能否恢复", model.recoverabilityText)
        }
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
        .accessibilityIdentifier("writeConfirm.details")
    }

    private func detailRow(_ label: String, _ value: String) -> some View {
        HStack(alignment: .top, spacing: FachuanSpacing.sm) {
            Text(label)
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .frame(minWidth: 72, alignment: .leading)
            Text(value)
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.foreground)
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.vertical, FachuanSpacing.sm)
    }

    private var footer: some View {
        HStack(spacing: FachuanSpacing.sm) {
            if let onCancel {
                Button("取消") { onCancel() }
                    .buttonStyle(.bordered)
                    .accessibilityIdentifier("writeConfirm.cancel")
            }
            Spacer(minLength: 0)
            Button(model.confirmButtonTitle) { onConfirm() }
                .buttonStyle(.borderedProminent)
                .tint(FachuanColor.primary)
                .disabled(!model.canConfirm)
                .accessibilityIdentifier("writeConfirm.confirm")
                .help(model.canConfirm ? "将修订写回原文件" : (model.blockMessage ?? "门禁未通过"))
        }
    }
}

#if DEBUG
#Preview("写回确认 · 默认关闭") {
    let preflight = WritePreflight(
        ownerKind: "contract",
        ownerID: 8,
        subpath: "1-一审/示例采购合同.docx",
        baseMtime: 1_734_000_000,
        candidateVersion: 3,
        adoptedCount: 2,
        unadoptedCount: 1,
        conflictCount: 0,
        mirrorToCanvas: true,
        hasCanvasHolder: true,
        formatSupported: true
    )
    WriteConfirmView(
        model: WriteConfirmModel(
            preflight: preflight,
            diffSummary: "段落级对照：共 12 段，2 段有改动。",
            canRestore: true
        )
    )
    .frame(width: 420)
}
#endif

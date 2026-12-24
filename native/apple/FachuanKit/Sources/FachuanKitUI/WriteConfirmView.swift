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
    /// C5：写回结果未确认时由宿主注入的「重新打开成果区核对」动作；默认 nil（预览与单测保持可用）。
    public let onReopenWorkspace: (() -> Void)?
    @State private var showReceipt = false
    @State private var copiedReceipt = false
    @State private var copyResetTask: Task<Void, Never>?

    public init(
        model: WriteConfirmModel,
        onConfirm: @escaping () -> Void = {},
        onCancel: (() -> Void)? = nil,
        onReopenWorkspace: (() -> Void)? = nil
    ) {
        self.model = model
        self.onConfirm = onConfirm
        self.onCancel = onCancel
        self.onReopenWorkspace = onReopenWorkspace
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
            HStack(alignment: .center, spacing: FachuanSpacing.sm) {
                Text("本次提交结果尚未确认落盘，确认键已锁定。")
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.statusYellowFg)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("writeConfirm.requiresReopen")
                Spacer(minLength: 0)
                if let onReopenWorkspace {
                    Button("重新打开成果区核对") { onReopenWorkspace() }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                        .accessibilityIdentifier("writeConfirm.reopenWorkspace")
                        .help("关闭面板、清除错误并重新打开成果区定位到该文件")
                }
            }
            .padding(FachuanSpacing.sm)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(FachuanColor.statusYellowBg, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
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
            if model.receipt != nil {
                Divider().overlay(FachuanColor.border)
                receiptSection
            }
        }
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
        .accessibilityIdentifier("writeConfirm.details")
    }

    private var receiptSection: some View {
        DisclosureGroup("回执详情", isExpanded: $showReceipt) {
            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array(model.receiptDetailRows.enumerated()), id: \.offset) { item in
                    if item.offset > 0 {
                        Divider().overlay(FachuanColor.border)
                    }
                    detailRow(item.element.label, item.element.value)
                }
                Text("HTTP 状态仅作辅助信息；成功与否以回执字段为准。")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, FachuanSpacing.sm)
                    .padding(.bottom, FachuanSpacing.xs)
                HStack(spacing: FachuanSpacing.sm) {
                    if model.receiptIsClientOnly {
                        Text("客户端记录：未收到服务端回执")
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    Spacer(minLength: 0)
                    if let copyText = model.receiptCopyText {
                        Button(copiedReceipt ? "已复制" : "复制回执") {
                            copyReceipt(copyText)
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                        .accessibilityIdentifier("writeConfirm.copyReceipt")
                        .help("复制回执字段（不含范围/文件名）；原因字段保留服务端原文（折叠空白、截断 200 字）")
                    }
                }
                .padding(.horizontal, FachuanSpacing.sm)
                .padding(.bottom, FachuanSpacing.sm)
            }
            .padding(.top, FachuanSpacing.xs)
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.vertical, FachuanSpacing.sm)
        .accessibilityIdentifier("writeConfirm.receiptDetails")
        .onDisappear {
            copyResetTask?.cancel()
            copyResetTask = nil
        }
    }

    private func copyReceipt(_ text: String) {
        fachuanCopyReceipt(text)
        copiedReceipt = true
        copyResetTask?.cancel()
        copyResetTask = Task { @MainActor in
            try? await Task.sleep(for: .seconds(1.5))
            guard !Task.isCancelled else { return }
            copiedReceipt = false
        }
    }

    private func detailRow(_ label: String, _ value: String) -> some View {
        HStack(alignment: .top, spacing: FachuanSpacing.sm) {
            Text(label)
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .frame(minWidth: 88, alignment: .leading)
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

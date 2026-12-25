import SwiftUI
import FachuanKit

// 菜单栏收款发票页签 · 右栏收款认领详情视图。

@MainActor
struct MenuBarPaymentDetailView: View {
    let payment: PaymentIntakeItem
    let store: MenuBarWorkbenchStore
    let theme: MenuBarTheme
    let actions: MenuBarActionHandlers

    @State private var selectedContractId: Int?
    @State private var note: String
    @State private var showContractPicker = false
    @State private var contractSearch = ""

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    init(
        payment: PaymentIntakeItem,
        store: MenuBarWorkbenchStore,
        theme: MenuBarTheme,
        actions: MenuBarActionHandlers
    ) {
        self.payment = payment
        self.store = store
        self.theme = theme
        self.actions = actions
        _selectedContractId = State(initialValue: payment.suggestedContractId)
        _note = State(initialValue: payment.decisionNote)
    }

    /// 原型：`.detail-scroll`（padding 18/20/14、gap 14）+ 底部常驻 `.detail-actions` 动作条。
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    header
                    remarkCard
                    candidateSection
                    if showContractPicker {
                        contractPicker
                    }
                    selectionSummary
                    noteField
                }
                .padding(.horizontal, 20)
                .padding(.top, 18)
                .padding(.bottom, 14)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .scrollIndicators(.hidden)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            actionBar
        }
    }

    /// 原型 `.detail-head`：hero 金额 22 mono/700 + 到账收款 tag；下方 meta 11.5 muted + 底 1pt hairline。
    private var header: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(MenuBarFinanceFormat.amountText(payment.amount))
                    .font(.system(size: 22, weight: .bold, design: .monospaced))
                    .foregroundStyle(theme.fg(for: colorScheme))
                    .lineLimit(1)
                MenuBarTag(
                    text: "到账收款",
                    foreground: theme.jadeFg(for: colorScheme),
                    background: theme.jadeBg(for: colorScheme)
                )
                Spacer(minLength: 0)
            }
            HStack(spacing: 8) {
                Text(MenuBarFinanceFormat.payerText(payment))
                    .font(.system(size: 11.5))
                    .foregroundStyle(theme.fgMuted(for: colorScheme))
                    .lineLimit(1)
                Spacer(minLength: 8)
                Text(MenuBarFinanceFormat.shortDate(payment.receivedAt))
                    .font(.system(size: 11.5).monospacedDigit())
                    .foregroundStyle(theme.fgMuted(for: colorScheme))
                    .lineLimit(1)
            }
        }
        .padding(.bottom, 12)
        .overlay(alignment: .bottom) {
            Rectangle().fill(theme.hairline(for: colorScheme)).frame(height: 1)
        }
    }

    /// 原型 `.kv-list`：72pt 键列 + 12 值列。
    private var remarkCard: some View {
        HStack(alignment: .top, spacing: 8) {
            Text("银行摘要")
                .font(.system(size: 11.5))
                .foregroundStyle(theme.fgSubtle(for: colorScheme))
                .frame(width: 72, alignment: .leading)
            Text(payment.bankRemark.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                ? "（无附言）"
                : payment.bankRemark)
                .font(.system(size: 12))
                .foregroundStyle(theme.fg(for: colorScheme))
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
    }

    /// 原型 `.cand-section`：sec-label 11/600 subtle + “归属项目”候选卡片。
    private var candidateSection: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Text("归属项目")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(theme.fgSubtle(for: colorScheme))
                Spacer(minLength: 0)
                Button(showContractPicker ? "收起" : "换个项目") {
                    showContractPicker.toggle()
                }
                .buttonStyle(MenuBarQuietButtonStyle(theme: theme, compact: true))
            }
            if payment.candidates.isEmpty {
                Text("没有自动匹配到项目，请点「换个项目」选择。")
                    .font(.system(size: 11))
                    .foregroundStyle(theme.fgMuted(for: colorScheme))
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                ForEach(payment.candidates) { candidate in
                    MenuBarFinancePickRow(
                        title: MenuBarFinanceFormat.candidateTitle(candidate),
                        subtitle: MenuBarFinanceFormat.reasonsText(candidate.reasons),
                        trailing: MenuBarFinanceFormat.candidateOutstandingText(candidate),
                        isSelected: selectedContractId == candidate.contractId,
                        theme: theme,
                        action: { selectedContractId = candidate.contractId }
                    )
                }
            }
        }
    }

    private var contractPicker: some View {
        MenuBarFinanceContractPicker(
            theme: theme,
            contracts: store.paymentSelectableContracts,
            selectedContractId: selectedContractId,
            onSelect: { contract in
                selectedContractId = contract.id
                showContractPicker = false
            },
            onSearch: { query in
                await store.loadPaymentSelectableContracts(search: query)
            },
            search: $contractSearch
        )
        .padding(8)
        .menuBarCard(theme: theme, cornerRadius: FachuanRadius.card, strong: true)
    }

    @ViewBuilder private var selectionSummary: some View {
        if let id = selectedContractId {
            HStack(spacing: 6) {
                Text("将认领到")
                    .font(.system(size: 11))
                    .foregroundStyle(FachuanColor.mutedForeground)
                Text(selectedContractName(for: id))
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(2)
                Spacer(minLength: 0)
            }
        } else {
            Text("请选择一个项目后再确认认领")
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(FachuanColor.statusYellowFg)
        }
    }

    private func selectedContractName(for id: Int) -> String {
        if let candidate = payment.candidates.first(where: { $0.contractId == id }) {
            return MenuBarFinanceFormat.candidateTitle(candidate)
        }
        if let contract = store.paymentSelectableContracts.first(where: { $0.id == id }) {
            return contract.name.isEmpty ? "项目 #\(id)" : contract.name
        }
        if payment.suggestedContractId == id, let name = payment.suggestedContractName, !name.isEmpty {
            return name
        }
        if payment.confirmedContractId == id, let name = payment.confirmedContractName, !name.isEmpty {
            return name
        }
        return "项目 #\(id)"
    }

    private var noteField: some View {
        MenuBarFinanceNoteField(placeholder: "备注（可选）", text: $note)
    }

    private var actionRow: some View {
        let busyConfirm = store.isFinanceBusy("paymentConfirm:\(payment.id)")
        let busyIgnore = store.isFinanceBusy("paymentIgnore:\(payment.id)")
        return HStack(spacing: 8) {
            Button {
                guard let contractId = selectedContractId else { return }
                let trimmed = note.trimmingCharacters(in: .whitespacesAndNewlines)
                Task { @MainActor in
                    _ = await store.confirmPaymentIntake(
                        intakeId: payment.id,
                        contractId: contractId,
                        note: trimmed.isEmpty ? nil : trimmed
                    )
                }
            } label: {
                Text(busyConfirm ? "确认中…" : "确认认领")
            }
            .buttonStyle(MenuBarPrimaryButtonStyle(theme: theme))
            .disabled(selectedContractId == nil || busyConfirm || busyIgnore)

            Button {
                Task { @MainActor in
                    _ = await store.ignorePaymentIntake(intakeId: payment.id)
                }
            } label: {
                Text(busyIgnore ? "忽略中…" : "忽略")
            }
            .buttonStyle(MenuBarQuietButtonStyle(theme: theme))
            .disabled(busyConfirm || busyIgnore)

            Spacer(minLength: 0)
        }
    }

    /// 原型 `.detail-actions`：顶部 1pt hairline，左主按钮 + 忽略（文字按钮），右原邮件（文字按钮）。
    private var actionBar: some View {
        VStack(spacing: 0) {
            Rectangle().fill(theme.hairline(for: colorScheme)).frame(height: 1)
            HStack(spacing: 8) {
                actionRow
                Spacer(minLength: 8)
                HStack(spacing: 2) {
                    Button("原邮件") {
                        guard payment.inboxMessageId > 0 else { return }
                        Task { @MainActor in
                            await store.selectTab(.inbox)
                            await store.selectInboxMessage(payment.inboxMessageId)
                        }
                    }
                    .buttonStyle(MenuBarQuietButtonStyle(theme: theme))
                    .disabled(payment.inboxMessageId <= 0)

                    Button("查看项目") {
                        guard let id = projectId else { return }
                        actions.openWebPath("/projects/\(id)")
                    }
                    .buttonStyle(MenuBarQuietButtonStyle(theme: theme))
                    .disabled(projectId == nil)
                }
            }
            .padding(.horizontal, 20)
            .padding(.top, 10)
            .padding(.bottom, 13)
        }
    }

    private var projectId: Int? {
        selectedContractId
            ?? payment.confirmedContractId
            ?? payment.suggestedContractId
            ?? payment.candidates.first?.contractId
    }
}

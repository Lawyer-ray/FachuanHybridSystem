import SwiftUI
import FachuanKit

// 菜单栏收款发票页签 · 右栏发票认领与红票冲销详情视图。

@MainActor
struct MenuBarInvoiceDetailView: View {
    let invoice: InvoiceIntakeItem
    let store: MenuBarWorkbenchStore
    let theme: MenuBarTheme
    let actions: MenuBarActionHandlers
    let onInvoiceDecided: @MainActor (Int, Int?) -> Void

    @State private var selectedContractId: Int?
    @State private var selectedPaymentId: Int?
    @State private var selectedNewIntakeId: Int?
    @State private var note: String
    @State private var showContractPicker = false
    @State private var contractSearch = ""

    @Environment(\.colorScheme) private var colorScheme

    init(
        invoice: InvoiceIntakeItem,
        store: MenuBarWorkbenchStore,
        theme: MenuBarTheme,
        actions: MenuBarActionHandlers,
        onInvoiceDecided: @escaping @MainActor (Int, Int?) -> Void
    ) {
        self.invoice = invoice
        self.store = store
        self.theme = theme
        self.actions = actions
        self.onInvoiceDecided = onInvoiceDecided
        _selectedContractId = State(initialValue: invoice.suggestedContractId)
        _selectedPaymentId = State(initialValue: invoice.suggestedPaymentId)
        _selectedNewIntakeId = State(initialValue: invoice.reatchGroup?.reissue?.intakeId)
        _note = State(initialValue: invoice.decisionNote)
    }

    /// 原型：`.detail-scroll`（18/20/14、gap 14）+ 底部常驻 `.detail-actions`。
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    header
                    if isRed {
                        redNoticeCard
                    }
                    metadataCard
                    if isRed {
                        redHandlingSection
                    } else if isReissueGroupMember {
                        reissueMemberNotice
                    } else {
                        blueCandidateSection
                        if showContractPicker {
                            contractPicker
                        }
                        paymentPickSection
                        selectionSummary
                    }
                    if !isBlockedOriginalMissing && !isComplexRedGroup && !isReissueGroupMember {
                        noteField
                    }
                }
                .padding(.horizontal, 20)
                .padding(.top, 18)
                .padding(.bottom, 14)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .scrollIndicators(.hidden)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            detailActionBar
        }
        .onChange(of: reissueCandidates.map(\.id)) { _, ids in
            if let selected = selectedNewIntakeId, !ids.contains(selected), redGroup?.reissue?.intakeId == nil {
                selectedNewIntakeId = nil
            }
        }
    }

    /// 原型 `.detail-actions` 容器：顶部 1pt hairline；左主按钮组，右文字按钮。
    private var detailActionBar: some View {
        VStack(spacing: 0) {
            Rectangle().fill(theme.hairline(for: colorScheme)).frame(height: 1)
            HStack(spacing: 8) {
                actionSection
                Spacer(minLength: 8)
                footerRow
            }
            .padding(.horizontal, 20)
            .padding(.top, 10)
            .padding(.bottom, 13)
        }
    }

    private var isRed: Bool { invoice.isRedInvoice }
    private var redGroup: RedGroup? { invoice.reatchGroup }
    private var isReissueGroupMember: Bool { !isRed && redGroup != nil }
    private var isBlockedOriginalMissing: Bool {
        isRed && redGroup != nil && redGroup?.original == nil
    }
    private var isComplexRedGroup: Bool {
        guard isRed, let group = redGroup else { return false }
        guard group.original != nil else { return false }
        if group.reissue != nil {
            return !MenuBarFinanceFormat.canReenact(group: group)
        }
        return false
    }
    private var redAmountValid: Bool {
        guard let value = MenuBarFinanceFormat.decimal(invoice.totalAmount) else { return false }
        return value < 0
    }
    private var reissueCandidates: [InvoiceIntakeItem] {
        store.invoiceIntakes.filter { candidate in
            candidate.id != invoice.id
                && !candidate.isRedInvoice
                && candidate.reatchGroup == nil
        }
    }
    private var redReenactTarget: Int? {
        if let id = redGroup?.reissue?.intakeId, id > 0 { return id }
        return selectedNewIntakeId
    }
    private var effectivePaymentId: Int? {
        guard selectedContractId == invoice.suggestedContractId else { return nil }
        return selectedPaymentId
    }
    private var projectId: Int? {
        selectedContractId
            ?? invoice.confirmedContractId
            ?? invoice.suggestedContractId
            ?? invoice.candidates.first?.contractId
            ?? invoice.offsetInvoice?.contractId
    }

    /// 原型 `.detail-head`：hero 22 mono/700 + 数电发票/红字冲红 tag；meta 11.5 muted + 底 1pt hairline。
    private var header: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(MenuBarFinanceFormat.amountText(
                    invoice.totalAmount,
                    empty: isRed ? "红票金额未识别" : "金额未识别"
                ))
                .font(.system(size: 22, weight: .bold, design: .monospaced))
                .foregroundStyle(isRed ? theme.redFg(for: colorScheme) : theme.fg(for: colorScheme))
                .lineLimit(1)
                MenuBarTag(
                    text: isRed ? "红字冲红" : "数电发票",
                    foreground: isRed ? theme.redFg(for: colorScheme) : theme.amberFg(for: colorScheme),
                    background: isRed ? theme.redBg(for: colorScheme) : theme.amberBg(for: colorScheme)
                )
                Spacer(minLength: 0)
            }
            HStack(spacing: 8) {
                Text(MenuBarFinanceFormat.buyerText(invoice))
                    .font(.system(size: 11.5))
                    .foregroundStyle(theme.fgMuted(for: colorScheme))
                    .lineLimit(2)
                Spacer(minLength: 8)
                if let date = invoice.invoiceDate, !date.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    Text(MenuBarFinanceFormat.shortDate(date))
                        .font(.system(size: 11.5).monospacedDigit())
                        .foregroundStyle(theme.fgMuted(for: colorScheme))
                        .lineLimit(1)
                }
            }
        }
        .padding(.bottom, 12)
        .overlay(alignment: .bottom) {
            Rectangle().fill(theme.hairline(for: colorScheme)).frame(height: 1)
        }
    }

    private var redNoticeCard: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Image(systemName: "exclamationmark.triangle.fill")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(FachuanColor.statusRedFg)
                    .accessibilityHidden(true)
                Text("红字发票")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(FachuanColor.statusRedFg)
                Spacer(minLength: 0)
            }
            redRow("被冲红蓝票号", invoice.redAgainstNumber.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                ? "未识别"
                : invoice.redAgainstNumber)
            if let offset = invoice.offsetInvoice {
                redRow("对应蓝票", MenuBarFinanceFormat.offsetSummary(offset))
            } else {
                redRow("对应蓝票", "原票不在系统里")
            }
            if !invoice.redConfirmationNo.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                redRow("红字确认单号", invoice.redConfirmationNo)
            }
        }
        .padding(8)
        .background(
            FachuanColor.statusRedBg,
            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                .strokeBorder(FachuanColor.statusRed.opacity(0.35), lineWidth: 0.75)
        )
    }

    private func redRow(_ label: String, _ value: String) -> some View {
        HStack(alignment: .top, spacing: 6) {
            Text(label)
                .font(.system(size: 11))
                .foregroundStyle(FachuanColor.statusRedFg)
                .frame(width: 72, alignment: .leading)
            Text(value)
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(FachuanColor.statusRedFg)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
    }

    private var metadataCard: some View {
        VStack(alignment: .leading, spacing: 5) {
            MenuBarSectionHeader("发票信息")
            metadataRow("发票号码", invoice.invoiceNumber.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                ? "未识别"
                : invoice.invoiceNumber, monospaced: true)
            metadataRow("项目编号", invoice.projectCode.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                ? "—"
                : invoice.projectCode)
            metadataRow("备注", invoice.remark.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                ? "—"
                : invoice.remark)
            let pickSummary = MenuBarFinanceFormat.paymentPickSummary(
                confidence: invoice.paymentPickConfidence,
                note: invoice.paymentPickNote
            )
            if let pickSummary {
                metadataRow("收款提示", pickSummary)
            }
        }
        .padding(8)
        .menuBarCard(theme: theme, cornerRadius: FachuanRadius.ctl)
    }

    private func metadataRow(_ label: String, _ value: String, monospaced: Bool = false) -> some View {
        HStack(alignment: .top, spacing: 6) {
            Text(label)
                .font(.system(size: 11))
                .foregroundStyle(FachuanColor.mutedForeground)
                .frame(width: 60, alignment: .leading)
            Text(value)
                .font(monospaced
                    ? .system(size: 11, design: .monospaced)
                    : .system(size: 11))
                .foregroundStyle(FachuanColor.foreground)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
    }

    // MARK: 蓝票

    private var blueCandidateSection: some View {
        VStack(alignment: .leading, spacing: 6) {
            MenuBarSectionHeader("匹配项目") {
                Button(showContractPicker ? "收起" : "换个项目") {
                    showContractPicker.toggle()
                }
                .buttonStyle(MenuBarQuietButtonStyle(theme: theme, compact: true))
            }
            if invoice.candidates.isEmpty {
                Text("没有自动匹配到项目，请点「换个项目」选择。")
                    .font(.system(size: 11))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                ForEach(invoice.candidates) { candidate in
                    MenuBarFinancePickRow(
                        title: MenuBarFinanceFormat.candidateTitle(candidate),
                        subtitle: MenuBarFinanceFormat.reasonsText(candidate.reasons),
                        trailing: MenuBarFinanceFormat.candidateOutstandingText(candidate),
                        isSelected: selectedContractId == candidate.contractId,
                        theme: theme,
                        action: {
                            let changed = selectedContractId != candidate.contractId
                            selectedContractId = candidate.contractId
                            if changed {
                                selectedPaymentId = nil
                            }
                        }
                    )
                }
            }
        }
    }

    private var contractPicker: some View {
        MenuBarFinanceContractPicker(
            theme: theme,
            contracts: store.invoiceSelectableContracts,
            selectedContractId: selectedContractId,
            onSelect: { contract in
                selectedContractId = contract.id
                selectedPaymentId = nil
                showContractPicker = false
            },
            onSearch: { query in
                await store.loadInvoiceSelectableContracts(search: query)
            },
            search: $contractSearch
        )
        .padding(8)
        .menuBarCard(theme: theme, cornerRadius: FachuanRadius.card, strong: true)
    }

    @ViewBuilder private var paymentPickSection: some View {
        if selectedContractId == invoice.suggestedContractId {
            if !invoice.paymentOptions.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    MenuBarSectionHeader("关联收款")
                    ForEach(invoice.paymentOptions) { option in
                        MenuBarFinancePickRow(
                            title: MenuBarFinanceFormat.paymentOptionTitle(option),
                            subtitle: option.note.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                                ? nil
                                : option.note,
                            trailing: nil,
                            isSelected: selectedPaymentId == option.id,
                            theme: theme,
                            action: { selectedPaymentId = option.id }
                        )
                    }
                }
            }
        } else if selectedContractId != nil {
            Text("已改挂其他项目，不再关联原预选收款。")
                .font(.system(size: 11))
                .foregroundStyle(FachuanColor.mutedForeground)
        }
    }

    @ViewBuilder private var selectionSummary: some View {
        if let id = selectedContractId {
            HStack(spacing: 6) {
                Text("将归档到")
                    .font(.system(size: 11))
                    .foregroundStyle(FachuanColor.mutedForeground)
                Text(selectedContractName(for: id))
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(2)
                Spacer(minLength: 0)
            }
        } else {
            Text("请选择一个项目后再确认归档")
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(FachuanColor.statusYellowFg)
        }
    }

    private func selectedContractName(for id: Int) -> String {
        if let candidate = invoice.candidates.first(where: { $0.contractId == id }) {
            return MenuBarFinanceFormat.candidateTitle(candidate)
        }
        if let contract = store.invoiceSelectableContracts.first(where: { $0.id == id }) {
            return contract.name.isEmpty ? "项目 #\(id)" : contract.name
        }
        if invoice.suggestedContractId == id, let name = invoice.suggestedContractName, !name.isEmpty {
            return name
        }
        if invoice.confirmedContractId == id, let name = invoice.confirmedContractName, !name.isEmpty {
            return name
        }
        return "项目 #\(id)"
    }

    // MARK: 红票

    @ViewBuilder private var redHandlingSection: some View {
        if isBlockedOriginalMissing {
            VStack(alignment: .leading, spacing: 8) {
                Text("原票不在系统里，需人工处理")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(FachuanColor.statusRedFg)
                Text("无法在菜单栏一键冲红，请到主窗口补录原票或人工处理。")
                    .font(.system(size: 11))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .fixedSize(horizontal: false, vertical: true)
                mainWindowProjectButton
            }
            .padding(8)
            .menuBarCard(theme: theme, cornerRadius: FachuanRadius.ctl, strong: true)
        } else if isComplexRedGroup {
            VStack(alignment: .leading, spacing: 8) {
                Text("该冲红重开组需在主窗口处理")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(FachuanColor.statusRedFg)
                Text("组内金额不一致或信息不完整，无法在菜单栏安全完成冲红重开。")
                    .font(.system(size: 11))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .fixedSize(horizontal: false, vertical: true)
                mainWindowProjectButton
            }
            .padding(8)
            .menuBarCard(theme: theme, cornerRadius: FachuanRadius.ctl, strong: true)
        } else {
            VStack(alignment: .leading, spacing: 8) {
                if let reissue = redGroup?.reissue, let newIntakeId = reissue.intakeId, newIntakeId > 0 {
                    HStack(spacing: 6) {
                        Text("重开新票")
                            .font(.system(size: 11))
                            .foregroundStyle(FachuanColor.mutedForeground)
                        Text(MenuBarFinanceFormat.groupItemSummary(reissue))
                            .font(.system(size: 12, weight: .medium))
                            .foregroundStyle(FachuanColor.foreground)
                            .lineLimit(2)
                        Spacer(minLength: 0)
                    }
                } else if !reissueCandidates.isEmpty {
                    Picker("重开新票", selection: $selectedNewIntakeId) {
                        Text("不指定（仅冲红）").tag(Optional<Int>.none)
                        ForEach(reissueCandidates) { candidate in
                            Text(MenuBarFinanceFormat.reissueCandidateLabel(candidate))
                                .tag(Optional(candidate.id))
                        }
                    }
                    .pickerStyle(.menu)
                    .font(.system(size: 12))
                } else {
                    Text("未找到其他待认领蓝票，只能「仅冲红」。")
                        .font(.system(size: 11))
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if !redAmountValid {
                    Text("红票金额未识别或不是负数，请先到主窗口重解析这张红票。")
                        .font(.system(size: 11))
                        .foregroundStyle(FachuanColor.statusRedFg)
                        .fixedSize(horizontal: false, vertical: true)
                    mainWindowProjectButton
                }
            }
            .padding(8)
            .menuBarCard(theme: theme, cornerRadius: FachuanRadius.ctl, strong: true)
        }
    }

    private var reissueMemberNotice: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(redGroup?.original == nil ? "原票不在系统里，需人工处理" : "该发票属于冲红重开组")
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(FachuanColor.statusRedFg)
            Text("同一组的红票与新蓝票需一起裁定，请在主窗口的项目页处理。")
                .font(.system(size: 11))
                .foregroundStyle(FachuanColor.mutedForeground)
                .fixedSize(horizontal: false, vertical: true)
            mainWindowProjectButton
        }
        .padding(8)
        .menuBarCard(theme: theme, cornerRadius: FachuanRadius.ctl, strong: true)
    }

    private var mainWindowProjectButton: some View {
        Button("在主窗口处理") {
            openProject()
        }
        .buttonStyle(MenuBarSecondaryButtonStyle(theme: theme, compact: true))
        .disabled(projectId == nil)
    }

    // MARK: 备注 / 动作

    private var noteField: some View {
        MenuBarFinanceNoteField(placeholder: "备注（可选）", text: $note)
    }

    @ViewBuilder private var actionSection: some View {
        if isRed {
            if !isBlockedOriginalMissing && !isComplexRedGroup {
                redActionRow
            }
        } else if !isReissueGroupMember {
            blueActionRow
        }
    }

    private var blueActionRow: some View {
        let busyConfirm = store.isFinanceBusy("invoiceConfirm:\(invoice.id)")
        let busyReject = store.isFinanceBusy("invoiceReject:\(invoice.id)")
        return HStack(spacing: 8) {
            Button {
                guard let contractId = selectedContractId else { return }
                let trimmed = note.trimmingCharacters(in: .whitespacesAndNewlines)
                Task { @MainActor in
                    let ok = await store.confirmInvoiceIntake(
                        intakeId: invoice.id,
                        contractId: contractId,
                        paymentId: effectivePaymentId,
                        note: trimmed.isEmpty ? nil : trimmed
                    )
                    if ok {
                        onInvoiceDecided(invoice.id, contractId)
                    }
                }
            } label: {
                Text(busyConfirm ? "确认中…" : "确认归档")
            }
            .buttonStyle(MenuBarPrimaryButtonStyle(theme: theme))
            .disabled(selectedContractId == nil || busyConfirm || busyReject)

            rejectButton(busy: busyReject || busyConfirm)
            Spacer(minLength: 0)
        }
    }

    private var redActionRow: some View {
        let busyReenact = store.isFinanceBusy("redReenact:\(invoice.id)")
        let busyRedOnly = store.isFinanceBusy("redOnly:\(invoice.id)")
        let busyReject = store.isFinanceBusy("invoiceReject:\(invoice.id)")
        let target = redReenactTarget
        let projectFallback = projectId ?? invoice.suggestedContractId ?? invoice.confirmedContractId
        return HStack(spacing: 8) {
            Button {
                guard redAmountValid, let newIntakeId = target else { return }
                let trimmed = note.trimmingCharacters(in: .whitespacesAndNewlines)
                Task { @MainActor in
                    let ok = await store.confirmRedReenact(
                        intakeId: invoice.id,
                        newIntakeId: newIntakeId,
                        note: trimmed.isEmpty ? nil : trimmed,
                        amountOverride: false
                    )
                    if ok {
                        onInvoiceDecided(invoice.id, projectFallback)
                    }
                }
            } label: {
                Text(busyReenact ? "提交中…" : "冲红并确认重开")
            }
            .buttonStyle(MenuBarPrimaryButtonStyle(theme: theme))
            .disabled(!redAmountValid || target == nil || busyReenact || busyRedOnly || busyReject)

            Button {
                guard redAmountValid else { return }
                let trimmed = note.trimmingCharacters(in: .whitespacesAndNewlines)
                Task { @MainActor in
                    let ok = await store.confirmRedOnly(
                        intakeId: invoice.id,
                        note: trimmed.isEmpty ? nil : trimmed
                    )
                    if ok {
                        onInvoiceDecided(invoice.id, projectFallback)
                    }
                }
            } label: {
                Text(busyRedOnly ? "提交中…" : "仅冲红")
            }
            .buttonStyle(MenuBarSecondaryButtonStyle(theme: theme))
            .disabled(!redAmountValid || busyReenact || busyRedOnly || busyReject)

            rejectButton(busy: busyReject || busyReenact || busyRedOnly)
        }
    }

    private func rejectButton(busy: Bool) -> some View {
        Button("忽略") {
            Task { @MainActor in
                _ = await store.rejectInvoiceIntake(intakeId: invoice.id)
            }
        }
        .buttonStyle(MenuBarQuietButtonStyle(theme: theme))
        .disabled(busy)
    }

    private var footerRow: some View {
        HStack(spacing: 2) {
            if isBlockedOriginalMissing || isComplexRedGroup || isReissueGroupMember {
                rejectButton(busy: store.isFinanceBusy("invoiceReject:\(invoice.id)"))
            }
            Button("原邮件") {
                openOriginalEmail()
            }
            .buttonStyle(MenuBarQuietButtonStyle(theme: theme))
            .disabled(invoice.inboxMessageId <= 0)
        }
    }

    private func openOriginalEmail() {
        guard invoice.inboxMessageId > 0 else { return }
        actions.openWebPath("/material-prep?message=\(invoice.inboxMessageId)")
    }

    private func openProject() {
        guard let id = projectId else { return }
        actions.openWebPath("/projects/\(id)")
    }
}

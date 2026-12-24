import SwiftUI
import FachuanKit

// 菜单栏工作台 · 收款发票页签（左 270pt 待认领列表 + 右 394pt 认领工作区）。
// 只消费 `MenuBarWorkbenchStore` 已有状态与动作，不直接发请求、不新增后端契约。

@MainActor
public struct MenuBarFinancePane: View {
    public let store: MenuBarWorkbenchStore
    public let theme: MenuBarTheme
    public let actions: MenuBarActionHandlers
    // 财务待认领接口没有发票原件下载方法（不会产出 `DownloadedFolderFile`）；
    // `onPreview` 保留为与其它页签一致的装配签名，确认后的文件通过项目页打开。
    private let onPreview: (DownloadedFolderFile) -> Void

    @State private var selectedConfirmedInvoiceId: Int?
    @State private var confirmedProjectIds: [Int: Int] = [:]
    @Environment(\.colorScheme) private var colorScheme

    public init(
        store: MenuBarWorkbenchStore,
        theme: MenuBarTheme,
        actions: MenuBarActionHandlers,
        onPreview: @escaping (DownloadedFolderFile) -> Void
    ) {
        self.store = store
        self.theme = theme
        self.actions = actions
        self.onPreview = onPreview
    }

    public var body: some View {
        // 原型 `.pane`：padding 12、双栏 gap 12；左 270 / 右占满剩余。
        HStack(alignment: .top, spacing: 12) {
            leftColumn
                .frame(width: 270, alignment: .topLeading)
                .frame(maxHeight: .infinity, alignment: .topLeading)
                .menuBarCard(theme: theme, cornerRadius: 12)
            rightColumn
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                .menuBarCard(theme: theme, cornerRadius: 12, strong: true)
        }
        .padding(12)
        .frame(maxHeight: .infinity, alignment: .top)
    }

    // MARK: - 左栏 · 筛选 / 计数 / 列表

    /// 原型 `.left-controls`：padding 10/10/6；`.filter-strip` 左三枚 `.f-pill`，右侧 11px subtle 计数。
    private var leftColumn: some View {
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: 7) {
                HStack(spacing: 4) {
                    HStack(spacing: 2) {
                        ForEach(MenuBarFinanceFilter.allCases) { filter in
                            MenuBarFilterPill(
                                title: filter.title,
                                selected: store.financeFilter == filter,
                                theme: theme
                            ) {
                                MainActor.assumeIsolated {
                                    selectedConfirmedInvoiceId = nil
                                    store.setFinanceFilter(filter)
                                }
                            }
                        }
                    }
                    Spacer(minLength: 4)
                    countHint
                }
                feedbackBanners
            }
            .padding(.horizontal, 10)
            .padding(.top, 10)
            .padding(.bottom, 6)
            listContent
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    /// 原型 `#finCountHint`：11px subtle 纯文字，不带颜色。
    private var countHint: some View {
        let pending = store.financePendingCount
        return HStack(spacing: 4) {
            if store.isLoadingFinance {
                ProgressView()
                    .controlSize(.mini)
                    .accessibilityLabel("正在加载收款发票")
            }
            Text(pending > 0 ? "\(pending) 项待认领" : "已全部处理")
                .font(.system(size: 11))
                .foregroundStyle(theme.fgSubtle(for: colorScheme))
                .lineLimit(1)
                .fixedSize()
        }
    }

    @ViewBuilder private var feedbackBanners: some View {
        MenuBarErrorBanner(
            message: store.lastError,
            onDismiss: {
                MainActor.assumeIsolated { store.clearFeedback() }
            }
        )
        if let info = store.lastInfo, !info.isEmpty {
            HStack(alignment: .top, spacing: 6) {
                Image(systemName: "checkmark.circle.fill")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(FachuanColor.statusGreenFg)
                    .accessibilityHidden(true)
                Text(info)
                    .font(.system(size: 11))
                    .foregroundStyle(FachuanColor.statusGreenFg)
                    .lineLimit(3)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
                Button {
                    store.clearFeedback()
                } label: {
                    Image(systemName: "xmark")
                        .font(.system(size: 10, weight: .bold))
                        .foregroundStyle(FachuanColor.statusGreenFg)
                        .accessibilityHidden(true)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("关闭提示")
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 6)
            .background(
                FachuanColor.statusGreenBg,
                in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
            )
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                    .strokeBorder(FachuanColor.statusGreen.opacity(0.35), lineWidth: 0.75)
            )
        }
    }

    @ViewBuilder private var listContent: some View {
        let payments = store.visiblePaymentIntakes
        let invoices = store.visibleInvoiceIntakes
        let confirmed = store.financeFilter == .payment ? [] : store.recentlyConfirmedInvoices
        if store.isLoadingFinance && payments.isEmpty && invoices.isEmpty && confirmed.isEmpty {
            VStack(spacing: 8) {
                ProgressView()
                Text("正在加载收款发票…")
                    .font(.system(size: 11))
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .padding(.top, 40)
        } else if payments.isEmpty && invoices.isEmpty && confirmed.isEmpty {
            MenuBarEmptyState(
                symbol: "tray",
                title: emptyListTitle,
                detail: store.financeFilter == .all ? "没有待认领的收款或发票" : nil
            )
            .padding(.top, 24)
            Spacer(minLength: 0)
        } else {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 2) {
                    if !payments.isEmpty {
                        sectionLabel("待认领收款", count: payments.count)
                        ForEach(payments) { item in
                            paymentRow(item)
                        }
                    }
                    if !invoices.isEmpty {
                        sectionLabel("待认领发票", count: invoices.count)
                        ForEach(invoices) { item in
                            invoiceRow(item)
                        }
                    }
                    if !confirmed.isEmpty {
                        sectionLabel("最近已绑定", count: confirmed.count)
                        ForEach(confirmed) { row in
                            confirmedRow(row)
                        }
                    }
                }
                .padding(.horizontal, 6)
                .padding(.top, 2)
                .padding(.bottom, 14)
            }
            .scrollIndicators(.hidden)
        }
    }

    private var emptyListTitle: String {
        switch store.financeFilter {
        case .all: return "暂无待认领"
        case .payment: return "暂无待认领收款"
        case .invoice: return "暂无待认领发票"
        }
    }

    private func sectionLabel(_ title: String, count: Int) -> some View {
        HStack(spacing: 6) {
            Text(title)
                .font(.system(size: 10.5, weight: .semibold))
                .foregroundStyle(theme.fgSubtle(for: colorScheme))
            Text("\(count)")
                .font(.system(size: 10.5, weight: .semibold).monospacedDigit())
                .foregroundStyle(theme.fgSubtle(for: colorScheme))
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 8)
        .padding(.top, 5)
        .padding(.bottom, 2)
    }

    private func paymentRow(_ item: PaymentIntakeItem) -> some View {
        let selected = store.financeSelection == .payment(item.id)
        let pending = item.status == "pending"
        return MenuBarFinanceRowButton(
            rowKey: "payment-\(item.id)",
            selected: selected,
            pending: pending,
            theme: theme,
            action: {
                selectedConfirmedInvoiceId = nil
                store.selectFinanceItem(.payment(item.id))
            }
        ) {
            VStack(alignment: .leading, spacing: 3) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(MenuBarFinanceFormat.amountText(item.amount))
                        .font(.system(size: 13, weight: .bold, design: .monospaced))
                        .foregroundStyle(theme.fg(for: colorScheme))
                        .lineLimit(1)
                    Spacer(minLength: 0)
                    Text(pending ? MenuBarFinanceFormat.shortDate(item.receivedAt) : "已处理")
                        .font(.system(size: 10.5).monospacedDigit())
                        .foregroundStyle(theme.fgSubtle(for: colorScheme))
                        .lineLimit(1)
                        .fixedSize()
                }
                HStack(spacing: 6) {
                    Text(MenuBarFinanceFormat.payerText(item))
                        .font(.system(size: 11))
                        .foregroundStyle(theme.fgMuted(for: colorScheme))
                        .lineLimit(1)
                    Spacer(minLength: 4)
                    MenuBarTag(
                        text: "收款",
                        foreground: theme.jadeFg(for: colorScheme),
                        background: theme.jadeBg(for: colorScheme)
                    )
                }
            }
            .padding(.leading, 12)
            .padding(.trailing, 10)
            .padding(.vertical, 9)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func invoiceRow(_ item: InvoiceIntakeItem) -> some View {
        let selected = store.financeSelection == .invoice(item.id)
        let red = item.isRedInvoice
        let pending = item.status == "pending"
        return MenuBarFinanceRowButton(
            rowKey: "invoice-\(item.id)",
            selected: selected,
            pending: pending,
            theme: theme,
            action: {
                selectedConfirmedInvoiceId = nil
                store.selectFinanceItem(.invoice(item.id))
            }
        ) {
            VStack(alignment: .leading, spacing: 3) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(MenuBarFinanceFormat.amountText(
                        item.totalAmount,
                        empty: red ? "红票金额未识别" : "金额未识别"
                    ))
                    .font(.system(size: 13, weight: .bold, design: .monospaced))
                    .foregroundStyle(red ? theme.redFg(for: colorScheme) : theme.fg(for: colorScheme))
                    .lineLimit(1)
                    Spacer(minLength: 0)
                    Text(pending ? MenuBarFinanceFormat.shortDate(item.invoiceDate) : "已处理")
                        .font(.system(size: 10.5).monospacedDigit())
                        .foregroundStyle(theme.fgSubtle(for: colorScheme))
                        .lineLimit(1)
                        .fixedSize()
                }
                HStack(spacing: 6) {
                    Text(MenuBarFinanceFormat.buyerText(item))
                        .font(.system(size: 11))
                        .foregroundStyle(theme.fgMuted(for: colorScheme))
                        .lineLimit(1)
                    Spacer(minLength: 4)
                    MenuBarTag(
                        text: red ? "红票" : "发票",
                        foreground: red ? theme.redFg(for: colorScheme) : theme.amberFg(for: colorScheme),
                        background: red ? theme.redBg(for: colorScheme) : theme.amberBg(for: colorScheme)
                    )
                }
            }
            .padding(.leading, 12)
            .padding(.trailing, 10)
            .padding(.vertical, 9)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func confirmedRow(_ row: ConfirmedInvoice) -> some View {
        let selected = selectedConfirmedInvoiceId == row.intakeId && store.financeSelection == nil
        return HStack(alignment: .top, spacing: 6) {
            Button {
                store.selectFinanceItem(nil)
                selectedConfirmedInvoiceId = row.intakeId
            } label: {
                VStack(alignment: .leading, spacing: 3) {
                    Text(row.displayFilename.isEmpty ? "发票文件已生成" : row.displayFilename)
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                    HStack(spacing: 6) {
                        if !row.buyerName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                            Text(row.buyerName)
                                .font(.system(size: 10))
                                .foregroundStyle(FachuanColor.mutedForeground)
                                .lineLimit(1)
                        }
                        if let amount = row.totalAmount, !amount.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                            Text(MenuBarFinanceFormat.amountText(amount))
                                .font(.system(size: 10, weight: .medium).monospacedDigit())
                                .foregroundStyle(FachuanColor.foreground)
                                .lineLimit(1)
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityAddTraits(selected ? [.isSelected] : [])

            VStack(alignment: .trailing, spacing: 4) {
                MenuBarTag(
                    text: "已绑定",
                    foreground: FachuanColor.statusGreenFg,
                    background: FachuanColor.statusGreenBg
                )
                Button("复制发票") {
                    Task { @MainActor in
                        _ = await store.copyInvoiceToClipboard(invoiceId: row.invoiceId)
                    }
                }
                .buttonStyle(MenuBarQuietButtonStyle(theme: theme, compact: true))
                .disabled(row.invoiceId <= 0)
            }
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 7)
        .menuBarCard(theme: theme, cornerRadius: FachuanRadius.ctl, selected: selected)
        .overlay(alignment: .leading) { selectedBar(selected: selected) }
    }

    @ViewBuilder private func selectedBar(selected: Bool) -> some View {
        if selected {
            Capsule()
                .fill(theme.accent(for: colorScheme))
                .frame(width: 3)
                .padding(.vertical, 6)
                .accessibilityHidden(true)
        }
    }

    // MARK: - 右栏 · 详情 / 空态

    private var selectedConfirmedInvoice: ConfirmedInvoice? {
        guard store.financeFilter != .payment, let id = selectedConfirmedInvoiceId else { return nil }
        if case .some = store.financeSelection { return nil }
        return store.recentlyConfirmedInvoices.first { $0.intakeId == id }
    }

    @ViewBuilder private var rightColumn: some View {
        if let confirmed = selectedConfirmedInvoice {
            ScrollView {
                MenuBarConfirmedInvoiceCard(
                    row: confirmed,
                    projectId: confirmedProjectIds[confirmed.intakeId],
                    theme: theme,
                    store: store,
                    actions: actions,
                    onSelect: nil
                )
                .padding(.horizontal, 20)
                .padding(.top, 18)
                .padding(.bottom, 14)
            }
            .scrollIndicators(.hidden)
        } else if let payment = store.selectedPaymentIntake {
            MenuBarPaymentDetailView(payment: payment, store: store, theme: theme, actions: actions)
                .id(payment.id)
        } else if let invoice = store.selectedInvoiceIntake {
            MenuBarInvoiceDetailView(
                invoice: invoice,
                store: store,
                theme: theme,
                actions: actions,
                onInvoiceDecided: { intakeId, contractId in
                    if let contractId {
                        confirmedProjectIds[intakeId] = contractId
                    }
                    selectedConfirmedInvoiceId = intakeId
                }
            )
            .id(invoice.id)
        } else if store.isLoadingFinance {
            VStack(spacing: 8) {
                ProgressView()
                Text("正在加载待认领…")
                    .font(.system(size: 11))
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .padding(.top, 60)
        } else {
            rightEmptyState
        }
    }

    private var rightEmptyState: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 10) {
                MenuBarEmptyState(
                    symbol: "creditcard",
                    title: "选择左侧待认领项",
                    detail: "点选一笔收款或一张发票，在这里确认归属与处理。"
                )
                if store.financeFilter != .payment, !store.recentlyConfirmedInvoices.isEmpty {
                    MenuBarSectionHeader("最近已绑定")
                    ForEach(store.recentlyConfirmedInvoices) { row in
                        MenuBarConfirmedInvoiceCard(
                            row: row,
                            projectId: confirmedProjectIds[row.intakeId],
                            theme: theme,
                            store: store,
                            actions: actions,
                            onSelect: {
                                store.selectFinanceItem(nil)
                                selectedConfirmedInvoiceId = row.intakeId
                            }
                        )
                    }
                }
            }
            .padding(.horizontal, 20)
            .padding(.top, 18)
            .padding(.bottom, 14)
        }
        .scrollIndicators(.hidden)
    }
}

// MARK: - 左栏行（原型 `.msg-item`：未处理左主色竖条，选中 surface-active 白底 + hairline）

@MainActor
private struct MenuBarFinanceRowButton<Label: View>: View {
    let rowKey: String
    let selected: Bool
    let pending: Bool
    let theme: MenuBarTheme
    let action: () -> Void
    @ViewBuilder let label: () -> Label

    @Environment(\.colorScheme) private var colorScheme
    @State private var hovering = false

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 8, style: .continuous)
        Button(action: action) { label() }
            .buttonStyle(.plain)
            .onHover { hovering = $0 }
            .contentShape(shape)
            .background(
                selected
                    ? theme.surfaceActive(for: colorScheme)
                    : (hovering ? theme.surfaceHover(for: colorScheme) : Color.clear),
                in: shape
            )
            .overlay(alignment: .leading) {
                if pending {
                    RoundedRectangle(cornerRadius: 1.5, style: .continuous)
                        .fill(theme.accent(for: colorScheme))
                        .frame(width: 2.5)
                        .padding(.vertical, 12)
                        .padding(.leading, 3.5)
                        .accessibilityHidden(true)
                }
            }
            .overlay {
                shape.strokeBorder(selected ? theme.hairline(for: colorScheme) : Color.clear, lineWidth: 1)
            }
            .accessibilityAddTraits(selected ? [.isSelected] : [])
    }
}

// MARK: - 通用可选行（候选 / 可选项目 / 收款选项）

@MainActor
private struct MenuBarFinancePickRow: View {
    let title: String
    let subtitle: String?
    let trailing: String?
    let isSelected: Bool
    let theme: MenuBarTheme
    let action: @MainActor () -> Void

    @Environment(\.colorScheme) private var colorScheme

    /// 原型 `.cand-opt`：圆角 9、padding 8/10、pane-card-strong 底；选中态主色描边 + 淡光晕。
    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 9, style: .continuous)
        Button {
            action()
        } label: {
            HStack(alignment: .top, spacing: 10) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(title)
                        .font(.system(size: 12.5, weight: .semibold))
                        .foregroundStyle(theme.fg(for: colorScheme))
                        .lineLimit(2)
                        .multilineTextAlignment(.leading)
                    if let subtitle, !subtitle.isEmpty {
                        Text(subtitle)
                            .font(.system(size: 11))
                            .foregroundStyle(theme.fgMuted(for: colorScheme))
                            .lineLimit(3)
                            .fixedSize(horizontal: false, vertical: true)
                            .multilineTextAlignment(.leading)
                    }
                }
                Spacer(minLength: 0)
                if let trailing, !trailing.isEmpty {
                    Text(trailing)
                        .font(.system(size: 11).monospacedDigit())
                        .foregroundStyle(theme.fgMuted(for: colorScheme))
                        .lineLimit(2)
                        .multilineTextAlignment(.trailing)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 8)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(theme.cardFillStrong(for: colorScheme), in: shape)
            .overlay(
                shape.strokeBorder(
                    isSelected ? theme.accent(for: colorScheme) : theme.borderColor(for: colorScheme),
                    lineWidth: 1
                )
            )
            .shadow(color: isSelected ? theme.accentSoft(for: colorScheme) : .clear, radius: 1.5)
            .contentShape(shape)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(accessibilityText)
        .accessibilityAddTraits(isSelected ? [.isSelected] : [])
    }

    private var accessibilityText: String {
        [title, subtitle, trailing]
            .compactMap { $0 }
            .filter { !$0.isEmpty }
            .joined(separator: "，")
    }
}

// MARK: - 「换个项目」搜索选择器

@MainActor
private struct MenuBarFinanceContractPicker: View {
    let theme: MenuBarTheme
    let contracts: [SelectableContract]
    let selectedContractId: Int?
    let onSelect: @MainActor (SelectableContract) -> Void
    let onSearch: @MainActor (String) async -> Void
    @Binding var search: String

    @State private var isLoading = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            MenuBarSearchField("搜索项目名称或建档号", text: $search)
            if isLoading {
                HStack(spacing: 6) {
                    ProgressView()
                        .controlSize(.mini)
                    Text("正在搜索项目…")
                        .font(.system(size: 11))
                        .foregroundStyle(FachuanColor.mutedForeground)
                    Spacer(minLength: 0)
                }
                .padding(.vertical, 4)
            } else if contracts.isEmpty {
                Text(search.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "暂无可选项目" : "没有匹配的项目")
                    .font(.system(size: 11))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(.vertical, 4)
            } else {
                LazyVStack(spacing: 5) {
                    ForEach(contracts) { contract in
                        MenuBarFinancePickRow(
                            title: contract.name.isEmpty ? "项目 #\(contract.id)" : contract.name,
                            subtitle: MenuBarFinanceFormat.contractHint(contract),
                            trailing: MenuBarFinanceFormat.contractOutstandingText(contract),
                            isSelected: selectedContractId == contract.id,
                            theme: theme,
                            action: { onSelect(contract) }
                        )
                    }
                }
            }
        }
        .task(id: search) {
            isLoading = true
            if !search.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                try? await Task.sleep(for: .milliseconds(200))
                if Task.isCancelled { return }
            }
            await onSearch(search)
            if !Task.isCancelled {
                isLoading = false
            }
        }
    }
}

// MARK: - 收款认领详情

@MainActor
private struct MenuBarPaymentDetailView: View {
    let payment: PaymentIntakeItem
    let store: MenuBarWorkbenchStore
    let theme: MenuBarTheme
    let actions: MenuBarActionHandlers

    @State private var selectedContractId: Int?
    @State private var note: String
    @State private var showContractPicker = false
    @State private var contractSearch = ""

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

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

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

// MARK: - 发票认领 / 红票处理详情

@MainActor
private struct MenuBarInvoiceDetailView: View {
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

    @Environment(\.colorScheme) private var colorScheme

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

// MARK: - 备注输入

@MainActor
private struct MenuBarFinanceNoteField: View {
    let placeholder: String
    @Binding var text: String

    var body: some View {
        TextField(placeholder, text: $text)
            .textFieldStyle(.plain)
            .font(.system(size: 12))
            .foregroundStyle(FachuanColor.foreground)
            .padding(.horizontal, 8)
            .frame(height: 28)
            .background(
                FachuanColor.card.opacity(0.80),
                in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
            )
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                    .strokeBorder(FachuanColor.border.opacity(0.9), lineWidth: 0.75)
            )
    }
}

// MARK: - 已绑定发票卡片

@MainActor
private struct MenuBarConfirmedInvoiceCard: View {
    let row: ConfirmedInvoice
    let projectId: Int?
    let theme: MenuBarTheme
    let store: MenuBarWorkbenchStore
    let actions: MenuBarActionHandlers
    let onSelect: (@MainActor () -> Void)?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(MenuBarFinanceFormat.amountText(row.totalAmount, empty: "金额未识别"))
                    .font(.system(size: onSelect == nil ? 21 : 13, weight: .semibold).monospacedDigit())
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Spacer(minLength: 0)
                MenuBarTag(
                    text: "已绑定",
                    foreground: FachuanColor.statusGreenFg,
                    background: FachuanColor.statusGreenBg
                )
            }
            if !row.buyerName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                Text(row.buyerName)
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(2)
            }
            VStack(alignment: .leading, spacing: 3) {
                Text("发票文件")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(FachuanColor.mutedForeground)
                Text(row.displayFilename.isEmpty ? "发票文件已生成" : row.displayFilename)
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(FachuanColor.foreground)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(8)
            .menuBarCard(theme: theme, cornerRadius: FachuanRadius.ctl)

            HStack(spacing: 8) {
                Button("复制发微信") {
                    Task { @MainActor in
                        _ = await store.copyInvoiceToClipboard(invoiceId: row.invoiceId)
                    }
                }
                .buttonStyle(MenuBarPrimaryButtonStyle(theme: theme, compact: onSelect != nil))
                .disabled(row.invoiceId <= 0)

                if let projectId {
                    Button("打开项目") {
                        actions.openWebPath("/projects/\(projectId)")
                    }
                    .buttonStyle(MenuBarSecondaryButtonStyle(theme: theme, compact: onSelect != nil))
                }

                Spacer(minLength: 0)

                if let onSelect {
                    Button("查看") {
                        onSelect()
                    }
                    .buttonStyle(MenuBarQuietButtonStyle(theme: theme, compact: true))
                }
            }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .menuBarCard(theme: theme, cornerRadius: FachuanRadius.card, strong: true)
    }
}

// MARK: - 纯展示格式化

private enum MenuBarFinanceFormat {
    static func trimmed(_ raw: String?) -> String {
        raw?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    }

    static func decimal(_ raw: String?) -> Double? {
        let text = trimmed(raw)
        guard !text.isEmpty else { return nil }
        return Double(text.replacingOccurrences(of: ",", with: ""))
    }

    static func amountText(_ raw: String?, empty: String = "—") -> String {
        let text = trimmed(raw)
        guard !text.isEmpty else { return empty }
        if text.contains("¥") || text.contains("￥") { return text }
        guard let value = decimal(text), value.isFinite else { return "¥\(text)" }
        let formatter = NumberFormatter()
        formatter.locale = Locale(identifier: "zh_CN")
        formatter.numberStyle = .decimal
        formatter.minimumFractionDigits = 2
        formatter.maximumFractionDigits = 2
        let formatted = formatter.string(from: NSNumber(value: value)) ?? text
        return "¥\(formatted)"
    }

    static func shortDate(_ raw: String?) -> String {
        let text = trimmed(raw)
        guard !text.isEmpty else { return "—" }
        guard text.count >= 10 else { return text }
        let prefix = String(text.prefix(10))
        let parts = prefix.split(separator: "-")
        if parts.count == 3, parts.allSatisfy({ $0.allSatisfy(\.isNumber) }) {
            return prefix
        }
        return text
    }

    static func payerText(_ item: PaymentIntakeItem) -> String {
        let display = trimmed(item.displayPayer)
        if !display.isEmpty { return display }
        let payer = trimmed(item.payerName)
        if !payer.isEmpty { return payer }
        return "付款人未识别"
    }

    static func buyerText(_ item: InvoiceIntakeItem) -> String {
        let buyer = trimmed(item.buyerName)
        return buyer.isEmpty ? "购买方未识别" : buyer
    }

    static func reasonsText(_ reasons: [String]) -> String? {
        let parts = reasons.map { trimmed($0) }.filter { !$0.isEmpty }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    static func candidateTitle(_ candidate: IntakeCandidate) -> String {
        let name = trimmed(candidate.contractName)
        return name.isEmpty ? "项目 #\(candidate.contractId)" : name
    }

    static func candidateOutstandingText(_ candidate: IntakeCandidate) -> String? {
        let amount = trimmed(candidate.outstandingAmount)
        guard !amount.isEmpty else { return nil }
        return "未收 \(amountText(amount))"
    }

    static func contractHint(_ contract: SelectableContract) -> String? {
        var parts: [String] = []
        let feeMode = trimmed(contract.feeMode)
        if !feeMode.isEmpty { parts.append(feeMode) }
        let expires = trimmed(contract.expiresNote)
        if !expires.isEmpty { parts.append(expires) }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    static func contractOutstandingText(_ contract: SelectableContract) -> String? {
        let amount = trimmed(contract.outstandingAmount)
        guard !amount.isEmpty else { return nil }
        return "尚欠 \(amountText(amount))"
    }

    static func paymentOptionTitle(_ option: PaymentOption) -> String {
        let amount = amountText(option.amount)
        let date = shortDate(option.receivedAt)
        return date == "—" ? amount : "\(amount) · \(date)"
    }

    static func paymentPickLabel(_ confidence: String?) -> String? {
        let value = trimmed(confidence)
        guard !value.isEmpty else { return nil }
        switch value {
        case "exact": return "已预选收款"
        case "amount_mismatch": return "金额与收款不符"
        case "ambiguous": return "多笔收款，请自选"
        case "no_payment": return "先开票后付款"
        case "red_offset": return "红字发票（冲销原票）"
        case "red_unmatched": return "红字发票，原票不在系统里"
        default: return value
        }
    }

    static func paymentPickSummary(confidence: String?, note: String) -> String? {
        let label = paymentPickLabel(confidence)
        let trimmedNote = trimmed(note)
        switch (label, trimmedNote.isEmpty) {
        case let (label?, false): return "\(label)（\(trimmedNote)）"
        case let (label?, true): return label
        case (nil, false): return trimmedNote
        default: return nil
        }
    }

    static func offsetSummary(_ offset: OffsetInvoice) -> String {
        var parts: [String] = []
        let number = trimmed(offset.invoiceNumber)
        parts.append(number.isEmpty ? "发票 #\(offset.id)" : number)
        if let amount = offset.totalAmount, !trimmed(amount).isEmpty {
            parts.append(amountText(amount))
        }
        let contract = trimmed(offset.contractName)
        if !contract.isEmpty { parts.append(contract) }
        return parts.joined(separator: " · ")
    }

    static func groupItemSummary(_ item: GroupItem) -> String {
        var parts: [String] = []
        let number = trimmed(item.invoiceNumber)
        if !number.isEmpty { parts.append(shortInvoiceNumber(number)) }
        if let amount = item.totalAmount, !trimmed(amount).isEmpty {
            parts.append(amountText(amount))
        }
        return parts.isEmpty ? "发票 #\(item.intakeId ?? item.invoiceId ?? 0)" : parts.joined(separator: " · ")
    }

    static func reissueCandidateLabel(_ candidate: InvoiceIntakeItem) -> String {
        var parts: [String] = []
        parts.append(shortInvoiceNumber(candidate.invoiceNumber))
        if let amount = candidate.totalAmount, !trimmed(amount).isEmpty {
            parts.append(amountText(amount))
        }
        let buyer = trimmed(candidate.buyerName)
        if !buyer.isEmpty { parts.append(buyer) }
        return parts.joined(separator: " · ")
    }

    static func shortInvoiceNumber(_ raw: String) -> String {
        let text = trimmed(raw)
        guard !text.isEmpty else { return "号码未识别" }
        return text.count > 6 ? "…\(text.suffix(6))" : text
    }

    static func canReenact(group: RedGroup) -> Bool {
        guard let original = group.original,
              let redAmount = decimal(group.red.totalAmount), redAmount < 0,
              let reissue = group.reissue,
              let newIntakeId = reissue.intakeId, newIntakeId > 0,
              let newAmount = decimal(reissue.totalAmount), newAmount > 0,
              let originalAmount = decimal(original.totalAmount) else {
            return false
        }
        return abs(newAmount - abs(originalAmount)) <= 0.005
    }
}

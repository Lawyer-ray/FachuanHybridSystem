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
    @State private var toast: MenuBarToastMessage?
    @State private var toastTask: Task<Void, Never>?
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
        // 成功/提示改为底部悬浮 toast（由根视图统一展示 store.lastInfo），不占布局高度。
        .overlay(alignment: .bottom) {
            MenuBarToastView(toast: toast, theme: theme)
                .padding(.bottom, 18)
                .allowsHitTesting(false)
        }
        .onDisappear { toastTask?.cancel() }
        .fachuanQuickLookOnSpace(
            isTextInputFocused: false,
            isPrivacyShielded: FachuanFilePreviewAccess.isPrivacyShielded(),
            hasSelection: fachuanInvoiceQuickLookTarget(store: store, selectedConfirmed: selectedConfirmedInvoice) != nil
        ) {
            fachuanRunInvoiceQuickLook(store: store, selectedConfirmed: selectedConfirmedInvoice)
        }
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
                .menuBarFont(11)
                .foregroundStyle(theme.fgSubtle(for: colorScheme))
                .lineLimit(1)
                .fixedSize()
        }
    }

    @ViewBuilder private var feedbackBanners: some View {
        MenuBarErrorBanner(
            message: store.lastError,
            onDismiss: { store.clearError() },
            onRetry: { Task { @MainActor in _ = await store.retryLastFailure() } }
        )
    }

    @ViewBuilder private var listContent: some View {
        let payments = store.visiblePaymentIntakes
        let invoices = store.visibleInvoiceIntakes
        let confirmed = store.financeFilter == .payment ? [] : store.recentlyConfirmedInvoices
        if store.isLoadingFinance && payments.isEmpty && invoices.isEmpty && confirmed.isEmpty {
            VStack(spacing: 8) {
                ProgressView()
                Text("正在加载收款发票…")
                    .menuBarFont(11)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .padding(.top, 40)
        } else if payments.isEmpty && invoices.isEmpty && confirmed.isEmpty {
            // 原型 `.empty-state { margin: auto; }`：在左栏剩余高度里水平+垂直居中。
            VStack {
                Spacer(minLength: 0)
                MenuBarEmptyState(
                    symbol: "tray",
                    title: emptyListTitle,
                    detail: store.financeFilter == .all ? "没有待认领的收款或发票" : nil
                )
                Spacer(minLength: 0)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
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
                .menuBarFont(10.5, weight: .semibold)
                .foregroundStyle(theme.fgSubtle(for: colorScheme))
            Text("\(count)")
                .menuBarFont(10.5, weight: .semibold, monospacedDigit: true)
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
                        .menuBarFont(13, weight: .bold, design: .monospaced)
                        .foregroundStyle(theme.fg(for: colorScheme))
                        .lineLimit(1)
                    Spacer(minLength: 0)
                    Text(pending ? MenuBarFinanceFormat.shortDate(item.receivedAt) : "已处理")
                        .menuBarFont(10.5, monospacedDigit: true)
                        .foregroundStyle(theme.fgSubtle(for: colorScheme))
                        .lineLimit(1)
                        .fixedSize()
                }
                HStack(spacing: 6) {
                    Text(MenuBarFinanceFormat.payerText(item))
                        .menuBarFont(11)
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
        .fachuanMenuBarPaymentContextMenu(
            item: item,
            capabilities: ContextMenuCapabilities(
                isLoggedIn: true, isStreaming: false, isPrivacyShielded: false,
                hasWeChatService: MacSharingBridge.isWeChatAvailable
            )
        ) { action in
            if action == "menubar.finance.openDetail" { store.selectFinanceItem(.payment(item.id)) }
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
                    .menuBarFont(13, weight: .bold, design: .monospaced)
                    .foregroundStyle(red ? theme.redFg(for: colorScheme) : theme.fg(for: colorScheme))
                    .lineLimit(1)
                    Spacer(minLength: 0)
                    Text(pending ? MenuBarFinanceFormat.shortDate(item.invoiceDate) : "已处理")
                        .menuBarFont(10.5, monospacedDigit: true)
                        .foregroundStyle(theme.fgSubtle(for: colorScheme))
                        .lineLimit(1)
                        .fixedSize()
                }
                HStack(spacing: 6) {
                    Text(MenuBarFinanceFormat.buyerText(item))
                        .menuBarFont(11)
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
        .fachuanMenuBarInvoiceContextMenu(
            item: item,
            capabilities: ContextMenuCapabilities(
                isLoggedIn: true, isStreaming: false, isPrivacyShielded: false,
                hasWeChatService: MacSharingBridge.isWeChatAvailable
            )
        ) { action in
            if action == "menubar.finance.openDetail" { store.selectFinanceItem(.invoice(item.id)) }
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
                        .menuBarFont(11, weight: .semibold)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                    HStack(spacing: 6) {
                        if !row.buyerName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                            Text(row.buyerName)
                                .menuBarFont(10)
                                .foregroundStyle(FachuanColor.mutedForeground)
                                .lineLimit(1)
                        }
                        if let amount = row.totalAmount, !amount.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                            Text(MenuBarFinanceFormat.amountText(amount))
                                .menuBarFont(10, weight: .medium, monospacedDigit: true)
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
                Button("复制") {
                    Task { @MainActor in
                        _ = await store.copyConfirmedInvoice(
                            invoiceId: row.invoiceId,
                            displayFilename: row.displayFilename,
                            intakeId: row.intakeId
                        )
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
                    .menuBarFont(11)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .padding(.top, 60)
        } else {
            rightEmptyState
        }
    }

    /// 空态：无最近已绑定卡片时在右栏**正中**（水平+垂直，原型 `.empty-state { margin: auto }`）；
    /// 有卡片时缩为顶部一段、下接卡片列表。
    @ViewBuilder
    private var rightEmptyState: some View {
        let hasRecent = store.financeFilter != .payment && !store.recentlyConfirmedInvoices.isEmpty
        if !hasRecent {
            VStack {
                Spacer(minLength: 0)
                MenuBarEmptyState(
                    symbol: "creditcard",
                    title: "选择左侧待认领项",
                    detail: "点选一笔收款或一张发票，在这里确认归属与处理。"
                )
                Spacer(minLength: 0)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    MenuBarEmptyState(
                        symbol: "creditcard",
                        title: "选择左侧待认领项",
                        detail: "点选一笔收款或一张发票，在这里确认归属与处理。"
                    )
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
                .padding(.horizontal, 20)
                .padding(.top, 18)
                .padding(.bottom, 14)
            }
            .scrollIndicators(.hidden)
        }
    }
}

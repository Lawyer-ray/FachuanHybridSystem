import Foundation

extension MenuBarWorkbenchStore {
    /// 切页或收起时只让在途列表失效，不打断代收、同步或用户提交的动作。
    func cancelTabLoads() {
        tabRequest = UUID()
        courtSmsListRequest = UUID()
        inboxListRequest = UUID()
        financeRequest = UUID()
        isLoadingCourtSms = false
        isLoadingCourtSmsCapability = false
        isLoadingCourtSmsCaseOptions = false
        isLoadingInbox = false
        isLoadingFinance = false
    }

    /// tab 为空时仅刷新角标。财务列表自己读取两项计数并展示错误，避免再发同样的请求。
    func refresh(tab: MenuBarTab?, allCounts: Bool, silent: Bool = false) async {
        guard !Task.isCancelled else { return }
        let request = UUID()
        if allCounts {
            isRefreshingCounts = true
            allCountsRequest = request
            for key in MenuBarTab.allCases { badgeRequests[key] = request }
        } else if let tab {
            badgeRequests[tab] = request
        }
        defer { if allCountsRequest == request { isRefreshingCounts = false } }
        async let badges: Void = refreshBadges(request: request, tab: tab)
        if let tab {
            tabRequest = request
            switch tab {
            case .courtSms:
                isLoadingCourtSmsCaseOptions = false
                async let capability: Void = loadCourtSmsCapabilityIfNeeded(request: request, silent: silent)
                await loadCourtSms(silent: silent)
                _ = await capability
                if !silent, tabRequest == request, isPanelVisible, !Task.isCancelled,
                   courtSmsCaseOptions.isEmpty, !isLoadingCourtSmsCaseOptions,
                   courtSmsItems.contains(where: \.isPendingManual) {
                    await loadCourtSmsCaseOptions()
                }
            case .inbox:
                await loadInbox(silent: silent)
            case .finance:
                await loadFinance(silent: silent)
            }
        }
        _ = await badges
    }

    private func loadCourtSmsCapabilityIfNeeded(request: UUID, silent: Bool) async {
        guard !silent, tabRequest == request, !Task.isCancelled else { return }
        await loadCourtSmsCapability()
    }

    /// 切页后其余角标仍有效；同一页签的新请求优先，防止慢响应回写旧值。
    private func refreshBadges(request: UUID, tab: MenuBarTab?) async {
        guard !Task.isCancelled else { return }
        let courtNeeded = badgeRequests[.courtSms] == request
        let inboxNeeded = badgeRequests[.inbox] == request
        let financeNeeded = tab != .finance && badgeRequests[.finance] == request
        async let court = courtNeeded ? try? api.fetchCourtSmsPendingManualCount() : nil
        async let inbox = inboxNeeded ? try? api.fetchInboxCounts(sourceType: MenuBarInboxSourceFilter.all.sourceTypeParam) : nil
        async let payment = financeNeeded ? try? api.fetchPaymentIntakeCount() : nil
        async let invoice = financeNeeded ? try? api.fetchInvoiceIntakeCount() : nil
        let (manual, inboxCount, paymentCount, invoiceCount) = await (court, inbox, payment, invoice)
        guard !Task.isCancelled else { return }
        if badgeRequests[.courtSms] == request, let manual {
            courtSmsManualCount = max(0, manual)
            courtSmsCountEstablished = true
        }
        if badgeRequests[.inbox] == request, let inboxCount { inboxCounts = inboxCount }
        if badgeRequests[.finance] == request {
            if let paymentCount { paymentPendingCount = max(0, paymentCount) }
            if let invoiceCount { invoicePendingCount = max(0, invoiceCount) }
        }
    }

    func refreshFinanceCounts() async {
        let request = UUID()
        // 认领等操作已在本地移除条目，旧列表不能再将它们加回。
        financeRequest = request
        isLoadingFinance = false
        badgeRequests[.finance] = request
        await refreshBadges(request: request, tab: nil)
    }
}

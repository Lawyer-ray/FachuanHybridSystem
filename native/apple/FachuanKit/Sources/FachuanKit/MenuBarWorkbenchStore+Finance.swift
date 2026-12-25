import Foundation

// 菜单栏工作台 · 收款 / 发票：待认领列表、确认/忽略/冲红裁定、项目搜索与剪贴板复制。

extension MenuBarWorkbenchStore {
    // MARK: 收款 / 发票 · 列表 / 计数

    func refreshFinanceCounts() async {
        let gen = generation
        async let paymentRequest = try? api.fetchPaymentIntakeCount()
        async let invoiceRequest = try? api.fetchInvoiceIntakeCount()
        let (payment, invoice) = await (paymentRequest, invoiceRequest)
        guard gen == generation else { return }
        if let payment { paymentPendingCount = max(0, payment) }
        if let invoice { invoicePendingCount = max(0, invoice) }
    }

    public func setFinanceFilter(_ filter: MenuBarFinanceFilter) {
        financeFilter = filter
    }

    public func selectFinanceItem(_ selection: MenuBarFinanceSelection?) {
        financeSelection = selection
    }

    public func loadFinance() async {
        let gen = generation
        let request = UUID()
        financeRequest = request
        isLoadingFinance = true
        defer { if gen == generation, financeRequest == request { isLoadingFinance = false } }

        async let paymentRequest = Self.capture { try await api.fetchPaymentIntakes(limit: config.financeLimit) }
        async let invoiceRequest = Self.capture { try await api.fetchInvoiceIntakes(limit: config.financeLimit) }
        async let paymentCountRequest = Self.capture { try await api.fetchPaymentIntakeCount() }
        async let invoiceCountRequest = Self.capture { try await api.fetchInvoiceIntakeCount() }
        let (payment, invoice, paymentCount, invoiceCount) = await (
            paymentRequest, invoiceRequest, paymentCountRequest, invoiceCountRequest
        )
        guard gen == generation, financeRequest == request, !Task.isCancelled else { return }

        var failureMessages: [String] = []
        if let value = payment.value { paymentIntakes = value }
        else if let error = payment.error, !(error is CancellationError) { failureMessages.append(MenuBarErrorMessage.message(for: error)) }
        if let value = invoice.value { invoiceIntakes = value }
        else if let error = invoice.error, !(error is CancellationError) { failureMessages.append(MenuBarErrorMessage.message(for: error)) }
        if let value = paymentCount.value { paymentPendingCount = max(0, value) }
        else if let error = paymentCount.error, !(error is CancellationError) { failureMessages.append(MenuBarErrorMessage.message(for: error)) }
        if let value = invoiceCount.value { invoicePendingCount = max(0, value) }
        else if let error = invoiceCount.error, !(error is CancellationError) { failureMessages.append(MenuBarErrorMessage.message(for: error)) }
        validateFinanceSelection()
        if let first = failureMessages.first {
            lastError = first
        } else {
            lastError = nil
        }
    }

    private static func capture<T: Sendable>(_ operation: @Sendable () async throws -> T) async -> (value: T?, error: Error?) {
        do {
            return (try await operation(), nil)
        } catch {
            return (nil, error)
        }
    }

    private func validateFinanceSelection() {
        switch financeSelection {
        case .payment(let id):
            if !paymentIntakes.contains(where: { $0.id == id }) { financeSelection = nil }
        case .invoice(let id):
            if !invoiceIntakes.contains(where: { $0.id == id }) { financeSelection = nil }
        case .none:
            break
        }
    }

    // MARK: 收款 / 发票 · 动作

    @discardableResult
    public func confirmPaymentIntake(intakeId: Int, contractId: Int? = nil, note: String? = nil) async -> Bool {
        let gen = generation
        let key = "paymentConfirm:\(intakeId)"
        guard financeBusyKeys.insert(key).inserted else { return false }
        defer { financeBusyKeys.remove(key) }
        do {
            let result = try await api.confirmPaymentIntake(intakeId: intakeId, contractId: contractId, note: note)
            guard gen == generation else { return false }
            guard result.success else {
                lastError = result.message.isEmpty ? "确认收款失败" : result.message
                return false
            }
            paymentIntakes.removeAll { $0.id == intakeId }
            paymentPendingCount = max(0, paymentPendingCount - 1)
            if financeSelection == .payment(intakeId) { financeSelection = nil }
            lastInfo = result.message.isEmpty ? "已确认并写入收款记录" : result.message
            lastError = nil
            await refreshFinanceCounts()
            return true
        } catch {
            guard gen == generation else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    @discardableResult
    public func ignorePaymentIntake(intakeId: Int, reason: String? = nil) async -> Bool {
        let gen = generation
        let key = "paymentIgnore:\(intakeId)"
        guard financeBusyKeys.insert(key).inserted else { return false }
        defer { financeBusyKeys.remove(key) }
        do {
            let result = try await api.ignorePaymentIntake(intakeId: intakeId, reason: reason)
            guard gen == generation else { return false }
            guard result.success else {
                lastError = result.message.isEmpty ? "忽略收款失败" : result.message
                return false
            }
            paymentIntakes.removeAll { $0.id == intakeId }
            paymentPendingCount = max(0, paymentPendingCount - 1)
            if financeSelection == .payment(intakeId) { financeSelection = nil }
            lastInfo = result.message.isEmpty ? "已忽略该条收款" : result.message
            lastError = nil
            await refreshFinanceCounts()
            return true
        } catch {
            guard gen == generation else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    @discardableResult
    public func confirmInvoiceIntake(
        intakeId: Int,
        contractId: Int? = nil,
        paymentId: Int? = nil,
        note: String? = nil
    ) async -> Bool {
        let gen = generation
        let key = "invoiceConfirm:\(intakeId)"
        guard financeBusyKeys.insert(key).inserted else { return false }
        defer { financeBusyKeys.remove(key) }
        let item = invoiceIntakes.first { $0.id == intakeId }
        do {
            let result = try await api.confirmInvoiceIntake(
                intakeId: intakeId, contractId: contractId, paymentId: paymentId, note: note
            )
            guard gen == generation else { return false }
            guard result.success else {
                lastError = result.message.isEmpty ? "确认发票失败" : result.message
                return false
            }
            finishInvoiceDecision(item: item, result: result, removedIds: [intakeId])
            await refreshFinanceCounts()
            return true
        } catch {
            guard gen == generation else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    @discardableResult
    public func rejectInvoiceIntake(intakeId: Int, reason: String? = nil) async -> Bool {
        let gen = generation
        let key = "invoiceReject:\(intakeId)"
        guard financeBusyKeys.insert(key).inserted else { return false }
        defer { financeBusyKeys.remove(key) }
        do {
            let result = try await api.rejectInvoiceIntake(intakeId: intakeId, reason: reason)
            guard gen == generation else { return false }
            guard result.success else {
                lastError = result.message.isEmpty ? "驳回发票失败" : result.message
                return false
            }
            invoiceIntakes.removeAll { $0.id == intakeId }
            invoicePendingCount = max(0, invoicePendingCount - 1)
            if financeSelection == .invoice(intakeId) { financeSelection = nil }
            lastInfo = result.message.isEmpty ? "已标记为无关发票" : result.message
            lastError = nil
            await refreshFinanceCounts()
            return true
        } catch {
            guard gen == generation else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    @discardableResult
    public func confirmRedOnly(intakeId: Int, note: String? = nil) async -> Bool {
        let gen = generation
        let key = "redOnly:\(intakeId)"
        guard financeBusyKeys.insert(key).inserted else { return false }
        defer { financeBusyKeys.remove(key) }
        let item = invoiceIntakes.first { $0.id == intakeId }
        do {
            let result = try await api.confirmRedOnly(intakeId: intakeId, note: note)
            guard gen == generation else { return false }
            guard result.success else {
                lastError = result.message.isEmpty ? "仅冲红失败" : result.message
                return false
            }
            finishInvoiceDecision(item: item, result: result, removedIds: [intakeId])
            await refreshFinanceCounts()
            return true
        } catch {
            guard gen == generation else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    @discardableResult
    public func confirmRedReenact(
        intakeId: Int,
        newIntakeId: Int? = nil,
        note: String? = nil,
        amountOverride: Bool = false
    ) async -> Bool {
        let gen = generation
        let key = "redReenact:\(intakeId)"
        guard financeBusyKeys.insert(key).inserted else { return false }
        defer { financeBusyKeys.remove(key) }
        let item = invoiceIntakes.first { $0.id == intakeId }
        do {
            let result = try await api.confirmRedReenact(
                intakeId: intakeId, newIntakeId: newIntakeId, note: note, amountOverride: amountOverride
            )
            guard gen == generation else { return false }
            guard result.success else {
                lastError = result.message.isEmpty ? "冲红重开失败" : result.message
                return false
            }
            var removed = [intakeId]
            if let newIntakeId, newIntakeId != intakeId { removed.append(newIntakeId) }
            finishInvoiceDecision(item: item, result: result, removedIds: removed)
            await refreshFinanceCounts()
            return true
        } catch {
            guard gen == generation else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    private func finishInvoiceDecision(item: InvoiceIntakeItem?, result: IntakeActionResult, removedIds: [Int]) {
        let removedSet = Set(removedIds)
        invoiceIntakes.removeAll { removedSet.contains($0.id) }
        invoicePendingCount = max(0, invoicePendingCount - removedIds.count)
        if case .invoice(let selected) = financeSelection, removedSet.contains(selected) {
            financeSelection = nil
        }
        let invoiceId = result.invoiceId ?? item?.invoiceId ?? 0
        let displayName = result.invoiceDisplayFilename.isEmpty
            ? (item?.invoiceDisplayFilename ?? "")
            : result.invoiceDisplayFilename
        if invoiceId > 0 || !displayName.isEmpty {
            let row = ConfirmedInvoice(
                intakeId: result.intakeId == 0 ? (item?.id ?? 0) : result.intakeId,
                invoiceId: invoiceId,
                buyerName: item?.buyerName ?? "",
                totalAmount: item?.totalAmount,
                displayFilename: displayName
            )
            recentlyConfirmedInvoices.removeAll { $0.intakeId == row.intakeId }
            recentlyConfirmedInvoices.insert(row, at: 0)
        }
        lastInfo = result.message.isEmpty ? "已处理该张发票" : result.message
        lastError = nil
    }

    @discardableResult
    public func syncPendingFinance(days: Int = 1) async -> Bool {
        let gen = generation
        let request = UUID()
        financeSyncRequest = request
        isSyncingFinance = true
        defer { if gen == generation, financeSyncRequest == request { isSyncingFinance = false } }
        do {
            let result = try await api.syncPendingFinance(days: days)
            guard gen == generation, financeSyncRequest == request else { return false }
            lastInfo = "已同步最近 \(result.days) 天：收款 +\(result.paymentCreated)，发票 +\(result.invoiceCreated)"
            lastError = nil
            await loadFinance()
            return true
        } catch {
            guard gen == generation, financeSyncRequest == request else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    // MARK: 收款 / 发票 · 选项目 / 复制发票

    public func loadPaymentSelectableContracts(search: String) async {
        let gen = generation
        let request = UUID()
        paymentContractRequest = request
        paymentContractSearch = search
        do {
            let rows = try await api.fetchSelectableContracts(search: search, limit: 50)
            guard gen == generation, paymentContractRequest == request else { return }
            paymentSelectableContracts = rows
        } catch {
            guard gen == generation, paymentContractRequest == request else { return }
            lastError = MenuBarErrorMessage.message(for: error)
        }
    }

    public func loadInvoiceSelectableContracts(search: String) async {
        let gen = generation
        let request = UUID()
        invoiceContractRequest = request
        invoiceContractSearch = search
        do {
            let rows = try await api.fetchInvoiceSelectableContracts(search: search, limit: 50)
            guard gen == generation, invoiceContractRequest == request else { return }
            invoiceSelectableContracts = rows
        } catch {
            guard gen == generation, invoiceContractRequest == request else { return }
            lastError = MenuBarErrorMessage.message(for: error)
        }
    }

    /// 确认后的重命名发票复制到系统剪贴板（Phase 2 可按 `invoiceId` 直接调用；不支持时降级复制文件名）。
    @discardableResult
    public func copyInvoiceToClipboard(invoiceId: Int) async -> InvoiceCopyReceipt? {
        let gen = generation
        do {
            let receipt = try await api.copyInvoiceToClipboard(invoiceId: invoiceId)
            guard gen == generation else { return nil }
            if receipt.success && receipt.copied > 0 {
                lastInfo = "已复制发票"
                lastError = nil
            } else {
                let reason = receipt.reason == "unsupported" ? "当前环境不支持复制文件本体" : (receipt.reason ?? "复制文件本体失败")
                lastError = reason
            }
            return receipt
        } catch {
            guard gen == generation else { return nil }
            lastError = MenuBarErrorMessage.message(for: error)
            return nil
        }
    }
}

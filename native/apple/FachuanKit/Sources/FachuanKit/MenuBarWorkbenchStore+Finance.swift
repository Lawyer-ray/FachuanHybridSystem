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

    public func loadFinance(silent: Bool = false) async {
        let gen = generation
        let request = UUID()
        financeRequest = request
        if !silent {
            isLoadingFinance = true
        }
        defer { if !silent, gen == generation, financeRequest == request { isLoadingFinance = false } }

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
            recordLoadFailure(first, silent: silent)
        } else {
            clearLoadFailure(silent: silent)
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
                recordFailure(
                    result.message.isEmpty ? "确认收款失败" : result.message,
                    retry: .confirmPayment(intakeId: intakeId, contractId: contractId, note: note)
                )
                return false
            }
            paymentIntakes.removeAll { $0.id == intakeId }
            paymentPendingCount = max(0, paymentPendingCount - 1)
            if financeSelection == .payment(intakeId) { financeSelection = nil }
            lastInfo = result.message.isEmpty ? "已确认并写入收款记录" : result.message
            lastError = nil
            lastFailureRetry = nil
            await refreshFinanceCounts()
            return true
        } catch {
            guard gen == generation else { return false }
            recordFailure(
                MenuBarErrorMessage.message(for: error),
                retry: .confirmPayment(intakeId: intakeId, contractId: contractId, note: note)
            )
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
                recordFailure(
                    result.message.isEmpty ? "忽略收款失败" : result.message,
                    retry: .ignorePayment(intakeId: intakeId, reason: reason)
                )
                return false
            }
            paymentIntakes.removeAll { $0.id == intakeId }
            paymentPendingCount = max(0, paymentPendingCount - 1)
            if financeSelection == .payment(intakeId) { financeSelection = nil }
            lastInfo = result.message.isEmpty ? "已忽略该条收款" : result.message
            lastError = nil
            lastFailureRetry = nil
            await refreshFinanceCounts()
            return true
        } catch {
            guard gen == generation else { return false }
            recordFailure(
                MenuBarErrorMessage.message(for: error),
                retry: .ignorePayment(intakeId: intakeId, reason: reason)
            )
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
                recordFailure(
                    result.message.isEmpty ? "确认发票失败" : result.message,
                    retry: .confirmInvoice(intakeId: intakeId, contractId: contractId, paymentId: paymentId, note: note)
                )
                return false
            }
            finishInvoiceDecision(item: item, result: result, removedIds: [intakeId])
            await refreshFinanceCounts()
            return true
        } catch {
            guard gen == generation else { return false }
            recordFailure(
                MenuBarErrorMessage.message(for: error),
                retry: .confirmInvoice(intakeId: intakeId, contractId: contractId, paymentId: paymentId, note: note)
            )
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
                recordFailure(
                    result.message.isEmpty ? "驳回发票失败" : result.message,
                    retry: .rejectInvoice(intakeId: intakeId, reason: reason)
                )
                return false
            }
            invoiceIntakes.removeAll { $0.id == intakeId }
            invoicePendingCount = max(0, invoicePendingCount - 1)
            if financeSelection == .invoice(intakeId) { financeSelection = nil }
            lastInfo = result.message.isEmpty ? "已标记为无关发票" : result.message
            lastError = nil
            lastFailureRetry = nil
            await refreshFinanceCounts()
            return true
        } catch {
            guard gen == generation else { return false }
            recordFailure(
                MenuBarErrorMessage.message(for: error),
                retry: .rejectInvoice(intakeId: intakeId, reason: reason)
            )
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
                recordFailure(
                    result.message.isEmpty ? "仅冲红失败" : result.message,
                    retry: .confirmRedOnly(intakeId: intakeId, note: note)
                )
                return false
            }
            finishInvoiceDecision(item: item, result: result, removedIds: [intakeId])
            await refreshFinanceCounts()
            return true
        } catch {
            guard gen == generation else { return false }
            recordFailure(
                MenuBarErrorMessage.message(for: error),
                retry: .confirmRedOnly(intakeId: intakeId, note: note)
            )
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
                recordFailure(
                    result.message.isEmpty ? "冲红重开失败" : result.message,
                    retry: .confirmRedReenact(intakeId: intakeId, newIntakeId: newIntakeId, note: note, amountOverride: amountOverride)
                )
                return false
            }
            var removed = [intakeId]
            if let newIntakeId, newIntakeId != intakeId { removed.append(newIntakeId) }
            finishInvoiceDecision(item: item, result: result, removedIds: removed)
            await refreshFinanceCounts()
            return true
        } catch {
            guard gen == generation else { return false }
            recordFailure(
                MenuBarErrorMessage.message(for: error),
                retry: .confirmRedReenact(intakeId: intakeId, newIntakeId: newIntakeId, note: note, amountOverride: amountOverride)
            )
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
        lastFailureRetry = nil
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
            lastFailureRetry = nil
            await loadFinance()
            return true
        } catch {
            guard gen == generation, financeSyncRequest == request else { return false }
            recordFailure(MenuBarErrorMessage.message(for: error), retry: .syncCurrentTab)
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
            recordFailure(MenuBarErrorMessage.message(for: error))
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
            recordFailure(MenuBarErrorMessage.message(for: error))
        }
    }

    // MARK: 收款 / 发票 · 本机剪贴板复制（AUDIT P1-5）

    /// 确认后的重命名发票复制到**本机**系统剪贴板（AUDIT P1-5）。
    ///
    /// 为什么不再调后端 `copy-to-clipboard`：那个端点用服务器进程的 NSPasteboard 写**服务器**
    /// （或开发机）剪贴板；远端 Linux/容器部署恒返回 `unsupported`，多人共用一台 Mac 服务端时
    /// 还会把发票写进服务器 GUI 会话。原生改为本机下载 + 本机 NSPasteboard（与法院文书/附件同口径）：
    ///
    /// ① 取发票落点：`GET contracts/finance/invoice-intake/{intakeId}` 的 `confirmed_contract_id`
    ///    + `invoice_folder_subpath`（合同文件夹里的重命名副本）；
    /// ② 下载原件：`GET contracts/{contractId}/folder-file?subpath=`（Bearer，受合同行级 ACL
    ///    保护，不把 JWT 放 query），写入受管临时目录 → `clipboard.writeFile` 写本机剪贴板；
    /// ③ 任一环节失败（没有落点 / 合同未绑定文件夹 / 网络失败 / 本机剪贴板不可用）自动降级：
    ///    把展示文件名写入本机剪贴板，并提示「已复制文件名」；若连写文本也失败，保留错误条与重试槽。
    @discardableResult
    public func copyConfirmedInvoice(
        invoiceId: Int,
        displayFilename: String,
        intakeId: Int? = nil
    ) async -> MenuBarInvoiceCopyOutcome {
        let gen = generation
        let key = "invoiceCopy:\(invoiceId)"
        guard financeBusyKeys.insert(key).inserted else {
            return .failed("正在复制发票…")
        }
        defer { financeBusyKeys.remove(key) }
        let trimmedDisplay = displayFilename.trimmingCharacters(in: .whitespacesAndNewlines)
        var fallbackName = trimmedDisplay
        var failureReason = "当前环境不支持复制文件本体"

        do {
            let resolvedIntakeId = intakeId ?? resolveConfirmedInvoiceIntakeId(invoiceId: invoiceId)
            guard let resolvedIntakeId, resolvedIntakeId > 0 else {
                throw FachuanAPIError.network("未找到这张发票的待认领记录")
            }
            let detail = try await api.fetchInvoiceIntakeDetail(intakeId: resolvedIntakeId)
            guard gen == generation else {
                return .failed("登录状态已失效，已取消复制")
            }
            if fallbackName.isEmpty {
                fallbackName = detail.invoiceDisplayFilename.trimmingCharacters(in: .whitespacesAndNewlines)
            }
            let contractId = detail.confirmedContractId ?? detail.suggestedContractId
            let subpath = detail.invoiceFolderSubpath.trimmingCharacters(in: .whitespacesAndNewlines)
            guard let contractId, contractId > 0, !subpath.isEmpty else {
                failureReason = "发票未镜像到合同文件夹"
                return await fallbackCopyFilename(
                    fallbackName.isEmpty ? "发票-\(invoiceId).pdf" : fallbackName,
                    reason: failureReason,
                    invoiceId: invoiceId,
                    displayFilename: displayFilename,
                    intakeId: intakeId,
                    generation: gen
                )
            }
            var file = try await api.fetchContractFolderFile(contractId: contractId, subpath: subpath)
            guard gen == generation else {
                return .failed("登录状态已失效，已取消复制")
            }
            if file.filename.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                file.filename = fallbackName.isEmpty ? "发票-\(invoiceId).pdf" : fallbackName
            }
            if clipboard.writeFile(file) {
                lastInfo = "已复制发票：\(file.filename)"
                lastError = nil
                lastFailureRetry = nil
                return .copiedFile
            }
            failureReason = "本机剪贴板不可用，无法写入文件本体"
            if fallbackName.isEmpty { fallbackName = file.filename }
        } catch {
            guard gen == generation else {
                return .failed("登录状态已失效，已取消复制")
            }
            if Task.isCancelled {
                return .failed("已取消")
            }
            failureReason = MenuBarErrorMessage.message(for: error)
        }

        return await fallbackCopyFilename(
            fallbackName.isEmpty ? "发票-\(invoiceId).pdf" : fallbackName,
            reason: failureReason,
            invoiceId: invoiceId,
            displayFilename: displayFilename,
            intakeId: intakeId,
            generation: gen
        )
    }

    /// 降级写文件名到本机剪贴板并更新反馈；仍失败则保留错误条与重试槽。
    private func fallbackCopyFilename(
        _ name: String,
        reason: String,
        invoiceId: Int,
        displayFilename: String,
        intakeId: Int?,
        generation gen: UInt64
    ) async -> MenuBarInvoiceCopyOutcome {
        guard gen == generation else {
            return .failed("登录状态已失效，已取消复制")
        }
        if clipboard.writeText(name) {
            lastInfo = "\(reason)，已复制文件名：\(name)"
            lastError = nil
            lastFailureRetry = nil
            return .copiedFilename(name)
        }
        let message = "\(reason)，且本机剪贴板不可用，复制失败"
        recordFailure(
            message,
            retry: .copyInvoice(invoiceId: invoiceId, displayFilename: displayFilename, intakeId: intakeId)
        )
        return .failed(message)
    }

    private func resolveConfirmedInvoiceIntakeId(invoiceId: Int) -> Int? {
        if let row = recentlyConfirmedInvoices.first(where: { $0.invoiceId == invoiceId }), row.intakeId > 0 {
            return row.intakeId
        }
        if let item = invoiceIntakes.first(where: { $0.invoiceId == invoiceId }) {
            return item.id
        }
        return nil
    }

    /// 旧入口（兼容既有调用/测试）：优先从最近已确认或待认领列表补全展示名与 intakeId，再走本机复制。
    /// 绝不调用后端 `copy-to-clipboard`（服务器剪贴板链路）。
    @discardableResult
    public func copyInvoiceToClipboard(invoiceId: Int) async -> InvoiceCopyReceipt? {
        let confirmed = recentlyConfirmedInvoices.first { $0.invoiceId == invoiceId }
        let intake = invoiceIntakes.first { $0.invoiceId == invoiceId }
        let outcome = await copyConfirmedInvoice(
            invoiceId: invoiceId,
            displayFilename: confirmed?.displayFilename ?? intake?.invoiceDisplayFilename ?? "",
            intakeId: confirmed?.intakeId ?? intake?.id
        )
        switch outcome {
        case .copiedFile:
            return InvoiceCopyReceipt(success: true, copied: 1, reason: nil)
        case .copiedFilename(let name):
            return InvoiceCopyReceipt(success: false, copied: 0, reason: "已复制文件名：\(name)")
        case .failed(let message):
            return InvoiceCopyReceipt(success: false, copied: 0, reason: message)
        }
    }
}

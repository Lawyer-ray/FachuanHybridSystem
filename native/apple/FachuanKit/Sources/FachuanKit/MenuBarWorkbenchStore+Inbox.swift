import Foundation

// 菜单栏工作台 · 收件箱：列表/筛选/分页、已读状态与就地动作。

extension MenuBarWorkbenchStore {
    // MARK: 收件箱 · 列表 / 计数 / 详情

    public func setInboxSourceFilter(_ filter: MenuBarInboxSourceFilter) async {
        guard inboxSourceFilter != filter else { return }
        inboxSourceFilter = filter
        clearInboxSelection()
        await loadInbox()
    }

    public func setInboxUnreadOnly(_ unreadOnly: Bool) async {
        guard inboxUnreadOnly != unreadOnly else { return }
        inboxUnreadOnly = unreadOnly
        clearInboxSelection()
        await loadInbox()
    }

    public func setInboxSearch(_ query: String) async {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard inboxSearch != trimmed else { return }
        inboxSearch = trimmed
        clearInboxSelection()
        await loadInbox()
    }

    private func clearInboxSelection() {
        inboxDetailRequest = UUID()
        inboxSelectedMessageId = nil
        inboxDetail = nil
        inboxContractMatch = nil
        isLoadingInboxDetail = false
    }

    public func loadInbox(silent: Bool = false) async {
        let gen = generation
        let request = UUID()
        inboxListRequest = request
        let filter = inboxSourceFilter
        let unreadOnly = inboxUnreadOnly
        let search = inboxSearch
        if !silent {
            isLoadingInbox = true
        }
        defer { if !silent, gen == generation, inboxListRequest == request { isLoadingInbox = false } }

        do {
            let rows = try await api.fetchInboxMessages(
                sourceType: filter.sourceTypeParam,
                unreadOnly: unreadOnly,
                search: search.isEmpty ? nil : search,
                limit: config.inboxPageSize,
                cursor: nil
            )
            guard gen == generation, inboxListRequest == request, !Task.isCancelled else { return }
            inboxMessages = rows
            inboxNextCursor = rows.count >= config.inboxPageSize ? Self.cursor(after: rows.last) : nil
            if let selected = inboxSelectedMessageId, !rows.contains(where: { $0.id == selected }) {
                clearInboxSelection()
            }
            clearLoadFailure(silent: silent)
            inboxReturnedFilings = [:]
            await loadReturnedFilings(for: rows.map(\.id), request: request, generation: gen)
        } catch {
            guard gen == generation, inboxListRequest == request, !Task.isCancelled else { return }
            recordLoadFailure(MenuBarErrorMessage.message(for: error), silent: silent)
        }
    }

    public func loadMoreInbox() async {
        let gen = generation
        guard !isLoadingMoreInbox, let cursor = inboxNextCursor, !cursor.isEmpty else { return }
        let request = inboxListRequest
        let filter = inboxSourceFilter
        let unreadOnly = inboxUnreadOnly
        let search = inboxSearch
        isLoadingMoreInbox = true
        defer { if gen == generation { isLoadingMoreInbox = false } }
        do {
            let rows = try await api.fetchInboxMessages(
                sourceType: filter.sourceTypeParam,
                unreadOnly: unreadOnly,
                search: search.isEmpty ? nil : search,
                limit: config.inboxPageSize,
                cursor: cursor
            )
            guard gen == generation, inboxListRequest == request, !Task.isCancelled else { return }
            let existing = Set(inboxMessages.map(\.id))
            inboxMessages.append(contentsOf: rows.filter { !existing.contains($0.id) })
            inboxNextCursor = rows.count >= config.inboxPageSize ? Self.cursor(after: rows.last) : nil
            await loadReturnedFilings(for: rows.map(\.id), request: request, generation: gen)
        } catch {
            guard gen == generation, !Task.isCancelled else { return }
            lastError = MenuBarErrorMessage.message(for: error)
        }
    }

    static func cursor(after row: InboxMessageRow?) -> String? {
        guard let row, !row.receivedAt.isEmpty else { return nil }
        return "\(row.receivedAt)|\(row.id)"
    }

    public func loadInboxCounts() async {
        let request = UUID()
        badgeRequests[.inbox] = request
        guard let counts = try? await api.fetchInboxCounts(sourceType: MenuBarInboxSourceFilter.all.sourceTypeParam),
              badgeRequests[.inbox] == request, !Task.isCancelled else { return }
        inboxCounts = counts
    }

    private func loadReturnedFilings(for messageIds: [Int], request: UUID, generation gen: UInt64) async {
        guard !messageIds.isEmpty else { return }
        guard let rows = try? await api.fetchReturnedFilings(messageIds: messageIds),
              gen == generation, inboxListRequest == request, !Task.isCancelled else { return }
        var map = inboxReturnedFilings
        for row in rows where messageIds.contains(row.inboxMessageId) {
            if let existing = map[row.inboxMessageId] {
                let rank: [String: Int] = ["filed": 0, "needs_confirm": 1, "failed": 2]
                let incomingRank = rank[row.status] ?? 3
                let existingRank = rank[existing.status] ?? 3
                if incomingRank < existingRank || (incomingRank == existingRank && row.id > existing.id) {
                    map[row.inboxMessageId] = row
                }
            } else {
                map[row.inboxMessageId] = row
            }
        }
        inboxReturnedFilings = map
    }

    public func selectInboxMessage(_ messageId: Int) async {
        let gen = generation
        let request = UUID()
        inboxDetailRequest = request
        inboxSelectedMessageId = messageId
        inboxDetail = nil
        inboxContractMatch = nil
        isLoadingInboxDetail = true
        defer { if gen == generation, inboxDetailRequest == request { isLoadingInboxDetail = false } }

        do {
            let detail = try await api.fetchInboxMessageDetail(messageId: messageId)
            guard gen == generation, inboxDetailRequest == request, inboxSelectedMessageId == messageId, !Task.isCancelled else { return }
            inboxDetail = detail
            updateRow(messageId: messageId) { row in
                row.isRead = detail.isRead
                row.hasAttachments = detail.hasAttachments
                row.attachmentCount = detail.attachmentCount
                row.attachments = detail.attachments
                row.convertedMessageId = detail.convertedMessageId
            }
            if !detail.isRead {
                await markInboxRead(messageId: messageId, read: true, request: request, generation: gen)
            }
            guard gen == generation, inboxDetailRequest == request, inboxSelectedMessageId == messageId, !Task.isCancelled else { return }
            if detail.sourceType == "imap" {
                await loadInboxContractMatch(messageId: messageId, request: request, generation: gen)
            }
        } catch {
            guard gen == generation, inboxDetailRequest == request, !Task.isCancelled else { return }
            lastError = MenuBarErrorMessage.message(for: error)
        }
    }

    private func loadInboxContractMatch(messageId: Int, request: UUID, generation gen: UInt64) async {
        do {
            let match = try await api.fetchInboxContractMatch(messageId: messageId)
            guard gen == generation, inboxDetailRequest == request, inboxSelectedMessageId == messageId else { return }
            inboxContractMatch = match
        } catch {
            guard gen == generation, inboxDetailRequest == request, inboxSelectedMessageId == messageId else { return }
            inboxContractMatch = nil
        }
    }

    /// 显式标已读 / 未读（也供点行自动标已读复用）。
    @discardableResult
    public func toggleInboxRead(messageId: Int, read: Bool) async -> Bool {
        await markInboxRead(messageId: messageId, read: read, request: nil, generation: generation)
    }

    @discardableResult
    private func markInboxRead(messageId: Int, read: Bool, request: UUID?, generation gen: UInt64) async -> Bool {
        let row = inboxMessages.first { $0.id == messageId }
        let detail = inboxDetail?.id == messageId ? inboxDetail : nil
        let wasRead = row?.isRead ?? detail?.isRead ?? false
        guard wasRead != read else { return true }
        let previousCounts = inboxCounts
        let previousRowRead = row?.isRead
        let previousDetailRead = detail?.isRead
        let previousDetailReadAt = detail?.readAt

        // 先乐观更新列表与计数，失败再回滚。
        updateRow(messageId: messageId) { $0.isRead = read }
        if inboxDetail?.id == messageId { inboxDetail?.isRead = read }
        adjustUnreadCount(delta: read ? -1 : 1)

        do {
            let result = try await api.setInboxReadState(messageId: messageId, read: read)
            guard gen == generation, !Task.isCancelled else { return false }
            guard request == nil || inboxDetailRequest == request else { return false }
            let effectiveRead = result.isRead
            updateRow(messageId: messageId) { $0.isRead = effectiveRead }
            if inboxDetail?.id == messageId {
                inboxDetail?.isRead = effectiveRead
                inboxDetail?.readAt = result.readAt
            }
            if effectiveRead != read {
                // 服务端推翻乐观值：恢复保守计数并根据实际差值修正。
                inboxCounts = previousCounts
                if effectiveRead != wasRead { adjustUnreadCount(delta: effectiveRead ? -1 : 1) }
            }
            if inboxUnreadOnly, effectiveRead {
                inboxMessages.removeAll { $0.id == messageId }
            }
            return true
        } catch {
            guard gen == generation else { return false }
            updateRow(messageId: messageId) { if let previousRowRead { $0.isRead = previousRowRead } }
            if inboxDetail?.id == messageId {
                if let previousDetailRead { inboxDetail?.isRead = previousDetailRead }
                inboxDetail?.readAt = previousDetailReadAt
            }
            inboxCounts = previousCounts
            if request == nil { lastError = MenuBarErrorMessage.message(for: error) }
            return false
        }
    }

    private func adjustUnreadCount(delta: Int) {
        badgeRequests[.inbox] = nil
        let total = max(inboxCounts.total, 0)
        let unread = min(total, max(0, inboxCounts.unread + delta))
        inboxCounts = InboxCounts(total: total, unread: unread)
    }

    private func updateRow(messageId: Int, _ mutate: (inout InboxMessageRow) -> Void) {
        guard let index = inboxMessages.firstIndex(where: { $0.id == messageId }) else { return }
        mutate(&inboxMessages[index])
    }

    // MARK: 收件箱 · 动作

    @discardableResult
    public func convertInboxMessage(messageId: Int) async -> Int? {
        let gen = generation
        let key = "convert:\(messageId)"
        guard inboxActionKeys.insert(key).inserted else { return nil }
        defer { inboxActionKeys.remove(key) }
        do {
            let result = try await api.convertInboxMessage(messageId: messageId)
            guard gen == generation else { return nil }
            updateRow(messageId: messageId) { $0.convertedMessageId = result.packId }
            lastInfo = "已转为材料包（#\(result.packId)）"
            lastError = nil
            return result.packId
        } catch {
            guard gen == generation else { return nil }
            lastError = MenuBarErrorMessage.message(for: error)
            return nil
        }
    }

    @discardableResult
    public func submitInboxMessageToSms(messageId: Int) async -> SubmitToSmsResult? {
        let gen = generation
        let key = "sms:\(messageId)"
        guard inboxActionKeys.insert(key).inserted else { return nil }
        defer { inboxActionKeys.remove(key) }
        do {
            let result = try await api.submitInboxMessageToSms(messageId: messageId)
            guard gen == generation else { return nil }
            lastSubmitToSmsResult = result
            lastInfo = result.created
                ? "已提交短信流程（\(result.attachmentCount) 份附件）"
                : "已存在对应法院短信记录（#\(result.smsId)）"
            lastError = nil
            await refreshCourtSmsAfterTerminal()
            return result
        } catch {
            guard gen == generation else { return nil }
            lastError = MenuBarErrorMessage.message(for: error)
            return nil
        }
    }

    @discardableResult
    public func archiveInboxMessage(messageId: Int) async -> Bool {
        let gen = generation
        let key = "archive:\(messageId)"
        guard inboxActionKeys.insert(key).inserted else { return false }
        defer { inboxActionKeys.remove(key) }
        do {
            let result = try await api.archiveInboxMessage(messageId: messageId)
            guard gen == generation else { return false }
            lastArchiveResult = result
            lastInfo = result.folderPath.isEmpty ? "已归档到本地文件夹" : "已归档到 \(result.folderPath)"
            lastError = nil
            return true
        } catch {
            guard gen == generation else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    @discardableResult
    public func fileInboxMessageToCase(messageId: Int) async -> Bool {
        let gen = generation
        let key = "fileToCase:\(messageId)"
        guard inboxActionKeys.insert(key).inserted else { return false }
        defer { inboxActionKeys.remove(key) }
        do {
            _ = try await api.fileInboxMessageToCase(messageId: messageId)
            guard gen == generation else { return false }
            lastInfo = "已开始拆分并存入卷宗…"
            lastError = nil
            let request = inboxListRequest
            await loadReturnedFilings(for: inboxMessages.map(\.id), request: request, generation: gen)
            return true
        } catch {
            guard gen == generation else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    @discardableResult
    public func confirmReturnedFiling(filingId: Int, caseId: Int? = nil, contractId: Int? = nil) async -> Bool {
        let gen = generation
        let key = "confirmFiling:\(filingId)"
        guard inboxActionKeys.insert(key).inserted else { return false }
        defer { inboxActionKeys.remove(key) }
        guard (caseId ?? 0) > 0 || (contractId ?? 0) > 0 else {
            lastError = "请选择目标案件或项目"
            return false
        }
        do {
            let filing = try await api.confirmReturnedFiling(filingId: filingId, caseId: caseId, contractId: contractId)
            guard gen == generation else { return false }
            inboxReturnedFilings[filing.inboxMessageId] = filing
            lastInfo = filing.status == "filed"
                ? "已存入\(filing.caseName.isEmpty ? "" : "《\(filing.caseName)》")卷宗"
                : filing.statusLabel
            lastError = nil
            return true
        } catch {
            guard gen == generation else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    public func fetchInboxAttachment(messageId: Int, partIndex: Int) async -> DownloadedFolderFile? {
        let gen = generation
        do {
            let file = try await api.fetchInboxAttachment(messageId: messageId, partIndex: partIndex)
            guard gen == generation else { return nil }
            return file
        } catch {
            guard gen == generation, !Task.isCancelled else { return nil }
            lastError = MenuBarErrorMessage.message(for: error)
            return nil
        }
    }

    @discardableResult
    public func syncInboxSources() async -> Bool {
        let gen = generation
        let request = UUID()
        inboxSyncRequest = request
        isSyncingInbox = true
        defer { if gen == generation, inboxSyncRequest == request { isSyncingInbox = false } }
        do {
            let result = try await api.syncInboxSources(days: config.inboxSyncDays)
            guard gen == generation, inboxSyncRequest == request else { return false }
            lastInfo = result.message.isEmpty ? "已提交收件源同步" : result.message
            lastError = nil
            await loadInbox()
            await loadInboxCounts()
            return true
        } catch {
            guard gen == generation, inboxSyncRequest == request else { return false }
            recordFailure(MenuBarErrorMessage.message(for: error), retry: .syncCurrentTab)
            return false
        }
    }
}

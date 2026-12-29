import Foundation

// 菜单栏工作台 · 法院短信：能力探测、代收轮询、材料提交、详情轮询与人工配案。

extension MenuBarWorkbenchStore {
    // MARK: 法院短信 · 能力 / 列表

    public func loadCourtSmsCapability() async {
        let request = tabRequest
        isLoadingCourtSmsCapability = true
        defer { if request == tabRequest { isLoadingCourtSmsCapability = false } }
        do {
            let capability = try await api.fetchCourtSmsCapability()
            guard request == tabRequest, !Task.isCancelled else { return }
            courtSmsCapability = capability
        } catch {
            guard request == tabRequest, !Task.isCancelled else { return }
            // 探测失败不挡收短信：按未知处理，真正提交时后端还会再判一次。
            courtSmsCapability = nil
        }
    }

    public func loadCourtSms(page: Int = 1, silent: Bool = false) async {
        let request = UUID()
        courtSmsListRequest = request
        if !silent {
            isLoadingCourtSms = true
        }
        defer { if !silent, request == courtSmsListRequest { isLoadingCourtSms = false } }
        do {
            let response = try await api.fetchCourtSmsList(page: page, pageSize: config.courtSmsPageSize)
            guard request == courtSmsListRequest, !Task.isCancelled else { return }
            courtSmsItems = response.items
            courtSmsTotal = max(0, response.count)
            if !courtSmsCountEstablished {
                // 首次只拿到列表、计数接口失败时用当前页兜底；一旦计数接口成功就只信它。
                courtSmsManualCount = response.items.filter(\.isPendingManual).count
            }
            clearLoadFailure(silent: silent)
        } catch {
            guard request == courtSmsListRequest, !Task.isCancelled else { return }
            recordLoadFailure(MenuBarErrorMessage.message(for: error), silent: silent)
        }
    }

    public func loadCourtSmsCaseOptions() async {
        let request = tabRequest
        isLoadingCourtSmsCaseOptions = true
        defer { if request == tabRequest { isLoadingCourtSmsCaseOptions = false } }
        do {
            let rows = try await api.fetchCourtSmsCaseOptions()
            guard request == tabRequest, !Task.isCancelled else { return }
            courtSmsCaseOptions = rows
        } catch {
            guard request == tabRequest, !Task.isCancelled else { return }
            lastError = MenuBarErrorMessage.message(for: error)
        }
    }

    // MARK: 法院短信 · 短信 + 后四位代收

    /// 前端同口径入口：能代收（正文非空 + 后四位正好 4 位）走代收；否则回退老路提交。
    /// 无插件机型（`capability.mode == "browser"`）缺后四位时直接拦住，不回退老路。
    @discardableResult
    public func submitCourtSms(content: String, digits: String?) async -> Bool {
        let trimmed = content.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            lastError = "先粘贴一条法院短信"
            return false
        }
        let normalized = CourtSmsClipboardDetector.normalizeTailDigits(digits ?? "")
        if CourtSmsClipboardDetector.digitsRequired(courtSmsCapability), normalized.count != 4 {
            lastError = "必填：手机号后四位"
            return false
        }
        if CourtSmsClipboardDetector.canCollect(text: trimmed, digits: normalized) {
            return await startCourtSmsCollect(content: trimmed, digits: normalized)
        }
        // 与 Web 同口径：回退老路时不带后四位（只有非 4 位才走到这里，带上会被 schema 422 拒）。
        return await submitCourtSmsLegacy(content: trimmed, digits: nil)
    }

    @discardableResult
    public func startCourtSmsCollect(content: String, digits: String) async -> Bool {
        let gen = generation
        let normalizedContent = content.trimmingCharacters(in: .whitespacesAndNewlines)
        let normalizedDigits = CourtSmsClipboardDetector.normalizeTailDigits(digits)
        guard !normalizedContent.isEmpty else {
            lastError = "先粘贴一条法院短信"
            return false
        }
        guard normalizedDigits.count == 4 else {
            lastError = "手机号后四位应是 4 位"
            return false
        }

        collectEpoch &+= 1
        let epoch = collectEpoch
        collectTask?.cancel()
        collectTask = nil
        courtSmsCollect = CourtSmsCollectState(phase: .starting, status: "")
        lastError = nil

        do {
            let start = try await api.startCourtSmsCollect(content: normalizedContent, digits: normalizedDigits)
            guard gen == generation, epoch == collectEpoch, !Task.isCancelled else { return false }
            guard !start.jobId.isEmpty else {
                courtSmsCollect.phase = .failed
                lastError = "收短信任务没排上，请稍后重试"
                return false
            }
            courtSmsCollect = CourtSmsCollectState(
                phase: .running,
                jobId: start.jobId,
                status: "queued",
                mode: start.mode
            )
            startCollectPolling(jobId: start.jobId, epoch: epoch, generation: gen)
            return true
        } catch {
            guard gen == generation, epoch == collectEpoch else { return false }
            let message = MenuBarErrorMessage.message(for: error)
            courtSmsCollect.phase = .failed
            courtSmsCollect.jobId = nil
            courtSmsCollect.status = ""
            courtSmsCollect.message = message
            lastError = message
            return false
        }
    }

    func startCollectPolling(jobId: String, epoch: UInt64, generation gen: UInt64) {
        collectTask?.cancel()
        collectTask = nil
        // 面板隐藏时不启动轮询：状态保留 `.running` + jobId，重新展开由 `resumeAfterVisible()` 续跑。
        guard isPanelVisible else { return }
        collectTask = Task { [weak self] in
            await self?.pollCollect(jobId: jobId, epoch: epoch, generation: gen)
        }
    }

    private func pollCollect(jobId: String, epoch: UInt64, generation gen: UInt64) async {
        for i in 0..<config.maxCollectPolls {
            if Task.isCancelled { return }
            try? await Task.sleep(for: config.collectPollInterval)
            guard gen == generation, epoch == collectEpoch, !Task.isCancelled else { return }

            do {
                let status = try await api.fetchCourtSmsCollectStatus(jobId: jobId)
                guard gen == generation, epoch == collectEpoch, !Task.isCancelled else { return }
                courtSmsCollect.status = status.status
                courtSmsCollect.mode = status.mode
                courtSmsCollect.imported = status.imported
                courtSmsCollect.skipped = status.skipped
                courtSmsCollect.failed = status.failed

                if status.status == "done" {
                    courtSmsCollect.phase = .done
                    courtSmsCollect.message = status.message
                    if let first = status.imported.first {
                        lastInfo = status.message.isEmpty
                            ? "收到 \(status.imported.count) 条法院送达"
                            : status.message
                        await refreshCourtSmsAfterTerminal()
                        guard gen == generation, epoch == collectEpoch else { return }
                        openCourtSmsDetail(first.smsId)
                    } else {
                        lastInfo = status.message.isEmpty ? "没有新的送达" : status.message
                        await refreshCourtSmsAfterTerminal()
                    }
                    return
                }
                if status.status == "failed" {
                    courtSmsCollect.phase = .failed
                    courtSmsCollect.message = status.message
                    lastError = status.message.isEmpty ? "收短信失败" : status.message
                    return
                }
                if status.status == "queued", i >= config.queueHintAfterPolls {
                    courtSmsCollect.message = "后台任务队列没在运行（qcluster），先 make q 再试"
                } else {
                    courtSmsCollect.message = status.message
                }
            } catch {
                guard gen == generation, epoch == collectEpoch, !Task.isCancelled else { return }
                // 404（任务过期）或网络抖动：继续轮询到上限，由超时兜底收尾。
                courtSmsCollect.message = MenuBarErrorMessage.message(for: error)
            }
        }
        guard gen == generation, epoch == collectEpoch, !Task.isCancelled else { return }
        courtSmsCollect.phase = .failed
        courtSmsCollect.message = "等太久了还没结果，稍后到「历史」里看看"
        lastError = courtSmsCollect.message
    }

    // MARK: 法院短信 · 老路提交 / 材料上传 / 详情轮询

    @discardableResult
    public func submitCourtSmsLegacy(content: String, digits: String? = nil) async -> Bool {
        let gen = generation
        let trimmed = content.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            lastError = "先粘贴一条法院短信"
            return false
        }
        cancelDetailPolling()
        let epoch = detailEpoch
        courtSmsDetail = nil
        courtSmsMaxStage = 0
        courtSmsFlow = CourtSmsFlowState(phase: .submitting, source: .sms)
        lastError = nil

        do {
            let response = try await api.submitCourtSms(content: trimmed, digits: digits)
            guard gen == generation, epoch == detailEpoch, !Task.isCancelled else { return false }
            guard response.success, let data = response.data else {
                let message = response.message?.isEmpty == false ? response.message! : "短信提交失败，请稍后重试"
                failCourtSmsSubmit(message)
                return false
            }
            courtSmsFlow = CourtSmsFlowState(
                phase: .processing,
                outcome: nil,
                smsId: data.id,
                source: .sms,
                stage: 0
            )
            startDetailPolling(smsId: data.id, epoch: epoch, generation: gen)
            return true
        } catch {
            guard gen == generation, epoch == detailEpoch else { return false }
            failCourtSmsSubmit(MenuBarErrorMessage.message(for: error))
            return false
        }
    }

    @discardableResult
    public func submitCourtSmsMaterials(files: [OutgoingAttachment], note: String? = nil) async -> Bool {
        let gen = generation
        guard !files.isEmpty else {
            lastError = "先拖入或选择案件材料"
            return false
        }
        cancelDetailPolling()
        let epoch = detailEpoch
        courtSmsDetail = nil
        courtSmsMaxStage = 0
        courtSmsFlow = CourtSmsFlowState(phase: .submitting, source: .material)
        lastError = nil

        do {
            let response = try await api.uploadCourtSmsMaterials(files: files, note: note)
            guard gen == generation, epoch == detailEpoch, !Task.isCancelled else { return false }
            guard response.success, let data = response.data else {
                let message = response.message?.isEmpty == false ? response.message! : "材料提交失败，请稍后重试"
                failCourtSmsSubmit(message)
                return false
            }
            courtSmsFlow = CourtSmsFlowState(
                phase: .processing,
                outcome: nil,
                smsId: data.id,
                source: .material,
                stage: 0,
                materialIntake: data.materials
            )
            startDetailPolling(smsId: data.id, epoch: epoch, generation: gen)
            return true
        } catch {
            guard gen == generation, epoch == detailEpoch else { return false }
            failCourtSmsSubmit(MenuBarErrorMessage.message(for: error))
            return false
        }
    }

    private func failCourtSmsSubmit(_ message: String) {
        courtSmsFlow.phase = .done
        courtSmsFlow.outcome = .failed
        courtSmsFlow.submitError = message
        lastError = message
    }

    /// 从历史列表点开一条记录：拉详情并轮询到终态。
    public func openCourtSmsDetail(_ smsId: Int) {
        let gen = generation
        cancelDetailPolling()
        let epoch = detailEpoch
        courtSmsDetail = nil
        courtSmsMaxStage = 0
        courtSmsFlow = CourtSmsFlowState(
            phase: .processing,
            outcome: nil,
            smsId: smsId,
            source: .sms,
            stage: 0
        )
        startDetailPolling(smsId: smsId, epoch: epoch, generation: gen)
    }

    func cancelDetailPolling() {
        detailEpoch &+= 1
        detailTask?.cancel()
        detailTask = nil
    }

    func startDetailPolling(smsId: Int, epoch: UInt64, generation gen: UInt64) {
        detailTask?.cancel()
        detailTask = nil
        // 同上：隐藏期间只保留 `.processing` + smsId，不发起 2s 详情轮询。
        guard isPanelVisible else { return }
        detailTask = Task { [weak self] in
            await self?.pollDetail(smsId: smsId, epoch: epoch, generation: gen)
        }
    }

    private func pollDetail(smsId: Int, epoch: UInt64, generation gen: UInt64) async {
        var queryErrors = 0
        for _ in 0..<config.maxDetailPolls {
            if Task.isCancelled { return }
            guard gen == generation, epoch == detailEpoch else { return }
            do {
                let detail = try await api.fetchCourtSmsDetail(smsId: smsId)
                guard gen == generation, epoch == detailEpoch, !Task.isCancelled else { return }
                queryErrors = 0
                applyCourtSmsDetail(detail)
                let info = CourtSmsPipeline.stageInfo(for: detail.status)
                if let terminal = info.terminal {
                    courtSmsFlow.phase = .done
                    courtSmsFlow.outcome = terminal
                    courtSmsFlow.stage = courtSmsMaxStage
                    if terminal == .failed, let error = detail.errorMessage, !error.isEmpty {
                        lastError = error
                    }
                    await refreshCourtSmsAfterTerminal()
                    return
                }
            } catch {
                guard gen == generation, epoch == detailEpoch, !Task.isCancelled else { return }
                queryErrors += 1
                if queryErrors >= config.maxDetailErrors {
                    courtSmsFlow.phase = .timeout
                    return
                }
            }
            try? await Task.sleep(for: config.detailPollInterval)
        }
        guard gen == generation, epoch == detailEpoch, !Task.isCancelled else { return }
        courtSmsFlow.phase = .timeout
    }

    private func applyCourtSmsDetail(_ detail: CourtSmsDetail) {
        courtSmsDetail = detail
        let info = CourtSmsPipeline.stageInfo(for: detail.status)
        courtSmsMaxStage = max(courtSmsMaxStage, info.stage)
        courtSmsFlow.stage = courtSmsMaxStage
        if let index = courtSmsItems.firstIndex(where: { $0.id == detail.id }) {
            courtSmsItems[index].status = detail.status
            courtSmsItems[index].caseName = detail.caseRef?.name
            courtSmsItems[index].errorMessage = detail.errorMessage
        }
    }

    /// 人工分配案件：成功后回到 processing 继续轮询到终态。
    @discardableResult
    public func assignCourtSmsCase(smsId: Int, caseId: Int) async -> Bool {
        let gen = generation
        guard caseId > 0 else {
            lastError = "请先选择案件"
            return false
        }
        guard !courtSmsFlow.actionBusy else { return false }
        courtSmsFlow.actionBusy = true
        defer { if gen == generation { courtSmsFlow.actionBusy = false } }
        do {
            let result = try await api.assignCourtSmsCase(smsId: smsId, caseId: caseId)
            guard gen == generation, !Task.isCancelled else { return false }
            guard result.success else {
                lastError = "指定案件失败"
                return false
            }
            lastError = nil
            let epoch = detailEpoch
            courtSmsFlow.phase = .processing
            courtSmsFlow.outcome = nil
            courtSmsFlow.smsId = smsId
            courtSmsFlow.stage = 0
            startDetailPolling(smsId: smsId, epoch: epoch, generation: gen)
            return true
        } catch {
            guard gen == generation, !Task.isCancelled else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    @discardableResult
    public func retryCourtSms(smsId: Int) async -> Bool {
        let gen = generation
        guard !courtSmsFlow.actionBusy else { return false }
        courtSmsFlow.actionBusy = true
        defer { if gen == generation { courtSmsFlow.actionBusy = false } }
        do {
            _ = try await api.retryCourtSms(smsId: smsId)
            guard gen == generation, !Task.isCancelled else { return false }
            lastError = nil
            cancelDetailPolling()
            let epoch = detailEpoch
            courtSmsMaxStage = 0
            courtSmsDetail = nil
            courtSmsFlow = CourtSmsFlowState(
                phase: .processing,
                outcome: nil,
                smsId: smsId,
                source: .sms,
                stage: 0
            )
            startDetailPolling(smsId: smsId, epoch: epoch, generation: gen)
            return true
        } catch {
            guard gen == generation, !Task.isCancelled else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    func refreshCourtSmsAfterTerminal() async {
        let request = UUID()
        courtSmsListRequest = request
        badgeRequests[.courtSms] = request
        isLoadingCourtSms = false
        async let listRequest = try? api.fetchCourtSmsList(page: 1, pageSize: config.courtSmsPageSize)
        async let countRequest = try? api.fetchCourtSmsPendingManualCount()
        let (list, count) = await (listRequest, countRequest)
        guard !Task.isCancelled else { return }
        if courtSmsListRequest == request, let list {
            courtSmsItems = list.items
            courtSmsTotal = max(0, list.count)
        }
        if badgeRequests[.courtSms] == request, let count {
            courtSmsManualCount = max(0, count)
            courtSmsCountEstablished = true
        }
    }

    /// 下载单件文书二进制（Phase 2 UI 写入受管临时目录 → 预览或写入系统剪贴板）。
    public func downloadCourtSmsDocument(smsId: Int, refIndex: Int) async -> DownloadedFolderFile? {
        let gen = generation
        do {
            let file = try await api.fetchCourtSmsDocument(smsId: smsId, refIndex: refIndex)
            guard gen == generation else { return nil }
            return file
        } catch {
            guard gen == generation, !Task.isCancelled else { return nil }
            lastError = MenuBarErrorMessage.message(for: error)
            return nil
        }
    }
}

import Foundation
import FachuanKit
import FachuanKitUI

extension CopilotScreen {
    func openWriteConfirm(request: WorkspaceWriteBackRequest, store: CopilotStore) {
        let token = UUID()
        writePreflightToken = token
        pendingWritePatches = request.patches
        let formatSupported = request.subpath.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || request.isDocx
        let preflight = WritePreflight(
            ownerKind: request.ownerKind,
            ownerID: request.ownerID,
            subpath: request.subpath,
            baseMtime: request.baseMtime,
            candidateVersion: request.candidateVersion,
            adoptedCount: request.adoptedCount,
            unadoptedCount: request.unadoptedCount,
            conflictCount: request.conflictCount,
            mirrorToCanvas: false,
            hasCanvasHolder: false,
            formatSupported: formatSupported
        )
        let settings = DocWriteSettings(writeBackEnabled: model.settings.docWriteBackEnabled)
        writeConfirmModel = WriteConfirmModel(
            preflight: preflight,
            settings: settings,
            diffSummary: request.diffSummary,
            canRestore: preflight.hasFileAnchor && request.baseMtime != nil
        )
        if preflight.hasFileAnchor {
            Task { @MainActor in
                if request.baseMtime == nil {
                    await resolveFolderBaseMtimeIfNeeded(
                        token: token,
                        ownerKind: request.ownerKind,
                        ownerID: request.ownerID,
                        subpath: request.subpath,
                        store: store
                    )
                }
                await resolveCanvasPresenceIfNeeded(
                    token: token,
                    ownerKind: request.ownerKind,
                    ownerID: request.ownerID,
                    subpath: request.subpath
                )
            }
        }
    }

    @MainActor
    private func resolveCanvasPresenceIfNeeded(
        token: UUID,
        ownerKind: String,
        ownerID: Int,
        subpath: String
    ) async {
        let localDirty = WebBridgeHostAdapter.shared.relay.isOnlyOfficeDirty(
            ownerKind: ownerKind, ownerId: ownerID, subpath: subpath
        )
        var hasHolder = localDirty
        if let api = model.docWorkspaceAPI,
           let presence = try? await api.fetchPresence(kind: ownerKind, ownerId: ownerID, subpath: subpath) {
            hasHolder = hasHolder || presence.hasCanvasHolder
        }
        guard writePreflightToken == token, var current = writeConfirmModel else { return }
        if hasHolder {
            current.preflight.hasCanvasHolder = true
            current.preflight.mirrorToCanvas = true
            writeConfirmModel = current
        }
    }

    @MainActor
    private func resolveFolderBaseMtimeIfNeeded(
        token: UUID,
        ownerKind: String,
        ownerID: Int,
        subpath: String,
        store: CopilotStore
    ) async {
        let scopeKind: SessionScope.Kind = ownerKind == "case" ? .caseGroup : .contract
        let scope = SessionScope(kind: scopeKind, refId: ownerID)
        let parts = subpath.split(separator: "/")
        let parentDir = parts.count > 1 ? parts.dropLast().joined(separator: "/") : ""
        guard let entries = await store.loadFolderEntries(scope: scope, subpath: parentDir),
              writePreflightToken == token,
              var current = writeConfirmModel else { return }
        if let entry = entries.files.first(where: { $0.subpath == subpath || $0.name == parts.last.map(String.init) }),
           let mtime = DocWriteTimestampParser.parseEpochSeconds(entry.modifiedAt) {
            current.preflight.baseMtime = mtime
            current.originalVersion = "基准 \(entry.modifiedAt)"
            current.canRestore = true
            writeConfirmModel = current
        }
    }

    @MainActor
    func submitWriteBack(store: CopilotStore) async {
        guard let wm = writeConfirmModel, wm.canConfirm,
              !pendingWritePatches.isEmpty,
              let api = model.docWorkspaceAPI else { return }
        var updating = wm
        updating.isSubmitting = true
        writeConfirmModel = updating
        do {
            let response: DocApplyResponse
            let httpStatus: Int?
            if pendingWritePatches.count == 1, let patch = pendingWritePatches.first {
                let result = try await api.applySpanWithStatus(DocApplySpanRequest(
                    kind: wm.preflight.ownerKind,
                    ownerId: wm.preflight.ownerID,
                    subpath: wm.preflight.subpath,
                    selection: patch.selection,
                    suggested: patch.suggested,
                    baseMtime: wm.preflight.baseMtime
                ))
                response = result.response
                httpStatus = result.httpStatus
            } else {
                let result = try await api.applyBatchWithStatus(DocApplyBatchRequest(
                    kind: wm.preflight.ownerKind,
                    ownerId: wm.preflight.ownerID,
                    subpath: wm.preflight.subpath,
                    patches: pendingWritePatches,
                    baseMtime: wm.preflight.baseMtime
                ))
                response = result.response
                httpStatus = result.httpStatus
            }
            // httpStatus 从成功响应的 HTTPURLResponse 补传；仅作辅助，不参与成功判定。
            let receipt = WriteReceipt(response: response, httpStatus: httpStatus)
            let outcome = WriteReceiptInterpreter.interpret(receipt)
            if outcome == .written {
                writeConfirmModel = nil
                pendingWritePatches = []
                _ = WebBridgeHostAdapter.shared.notifyOnlyOfficeDirty(
                    ownerKind: wm.preflight.ownerKind,
                    ownerId: wm.preflight.ownerID,
                    subpath: wm.preflight.subpath,
                    dirty: true
                )
                await snapshotController?.reload()
            } else {
                // 落盘成功但要求重放画布（awaitingEditor）也不得再次提交同一批修订；
                // 其余（仅画布 / 待核对 / 失败）同样保留面板并展示真实回执，
                // 同时锁住确认键，避免盲重发。
                writeConfirmModel = lockedWriteConfirm(after: wm, notice: outcome.message, receipt: receipt)
                if outcome.isDiskWriteConfirmed {
                    pendingWritePatches = []
                    _ = WebBridgeHostAdapter.shared.notifyOnlyOfficeDirty(
                        ownerKind: wm.preflight.ownerKind,
                        ownerId: wm.preflight.ownerID,
                        subpath: wm.preflight.subpath,
                        dirty: true
                    )
                    await snapshotController?.reload()
                }
            }
        } catch {
            // 结果未知（超时 / 断网 / 409 冲突）：不允许直接再点确认造成第二次写入，
            // 必须关闭面板重新从成果区发起并经服务端版本校验。
            let notice = "写回请求失败：\(error.localizedDescription)。为避免重复写入，请重新打开成果区核对后再提交。"
            let httpStatus: Int?
            if let apiError = error as? FachuanAPIError,
               case .http(let status, _) = apiError {
                httpStatus = status
            } else {
                httpStatus = nil
            }
            let clientReceipt = WriteReceipt(
                applied: false,
                mode: "",
                wroteDisk: false,
                mirrorToCanvas: false,
                reason: error.localizedDescription,
                httpStatus: httpStatus
            )
            writeConfirmModel = lockedWriteConfirm(
                after: wm,
                notice: notice,
                receipt: clientReceipt,
                receiptIsClientOnly: true
            )
            // lane1（W31-02）: 不给 store.errorMessage 重复写（面板内 outcomeNotice 已展示同一句）
        }
    }

    private func lockedWriteConfirm(
        after wm: WriteConfirmModel,
        notice: String,
        receipt: WriteReceipt? = nil,
        receiptIsClientOnly: Bool = false
    ) -> WriteConfirmModel {
        var locked = wm
        locked.isSubmitting = false
        locked.outcomeNotice = notice
        locked.requiresReopen = true
        locked.receipt = receipt
        locked.receiptIsClientOnly = receiptIsClientOnly
        return locked
    }

    /// C5：写回受阻后的唯一出路：关面板 → 清错误横幅 → 刷新时间线 → 重新打开成果区定位到该文件锚点。
    @MainActor
    func reopenWorkspaceForVerification(store: CopilotStore) async {
        guard !isReopeningWorkspace else { return }
        isReopeningWorkspace = true
        defer { isReopeningWorkspace = false }
        let preflight = writeConfirmModel?.preflight
        writeConfirmModel = nil
        pendingWritePatches = []
        store.dismissError()
        await snapshotController?.reload()
        guard let preflight, preflight.hasFileAnchor else { return }
        let normalizedKind = preflight.ownerKind.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard let ownerKind = WorkspaceOwnerKind(rawValue: normalizedKind) else { return }
        workspaceReopenRequest = WorkspaceReopenRequest(
            ownerKind: ownerKind.rawValue,
            ownerID: preflight.ownerID,
            subpath: preflight.subpath
        )
    }

    @MainActor
    func bindSnapshotAnchor(_ anchor: (ownerKind: String, ownerId: Int, subpath: String)?) {
        guard let anchor, let api = model.docWorkspaceAPI else {
            snapshotAnchorKey = nil
            snapshotController?.reset()
            return
        }
        let key = "\(anchor.ownerKind):\(anchor.ownerId):\(anchor.subpath)"
        if snapshotController == nil {
            snapshotController = SnapshotTimelineController(api: api)
        }
        guard snapshotAnchorKey != key else { return }
        snapshotAnchorKey = key
        let controller = snapshotController
        Task { @MainActor in
            await controller?.bind(kind: anchor.ownerKind, ownerId: anchor.ownerId, subpath: anchor.subpath)
        }
    }
}

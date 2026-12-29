import Foundation

extension MenuBarWorkbenchStore {
    /// 拉取待认领发票原件（供右键菜单发微信 / 导出副本使用）。
    public func fetchInvoiceFile(intakeId: Int) async -> DownloadedFolderFile? {
        let gen = generation
        do {
            let detail = try await api.fetchInvoiceIntakeDetail(intakeId: intakeId)
            guard gen == generation else { return nil }
            let contractId = detail.confirmedContractId ?? detail.suggestedContractId
            let subpath = detail.invoiceFolderSubpath.trimmingCharacters(in: .whitespacesAndNewlines)
            guard let contractId, contractId > 0, !subpath.isEmpty else { return nil }
            var file = try await api.fetchContractFolderFile(contractId: contractId, subpath: subpath)
            guard gen == generation else { return nil }
            if file.filename.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                let fallback = detail.invoiceDisplayFilename.trimmingCharacters(in: .whitespacesAndNewlines)
                file.filename = fallback.isEmpty ? "发票-\(intakeId).pdf" : fallback
            }
            return file
        } catch {
            return nil
        }
    }
}

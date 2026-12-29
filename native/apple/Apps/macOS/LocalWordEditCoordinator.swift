// MAC-10：本地 Word 编辑会话壳层协调器与状态条。
// 职责：承接成果区 `FachuanLocalWordEditContext`，写入受管沙箱并创建 `LocalDocumentEditSession`，
// 唤起系统默认编辑器（Word/WPS/Pages），检测 SHA-256 真实变更后提供「同步回案卷库 / 另存副本 / 结束」。
#if os(macOS)
import AppKit
import Foundation
import Observation
import SwiftUI
import FachuanKit
import FachuanKitUI

private struct FolderSaveReceipt: Decodable {
    let subpath: String?
    let name: String?
    let size: Int?
    let modifiedAt: String?

    enum CodingKeys: String, CodingKey {
        case subpath, name, size
        case modifiedAt = "modified_at"
    }
}

private struct FolderUploadReceipt: Decodable {
    struct Entry: Decodable {
        let name: String?
        let subpath: String?
    }
    let saved: [Entry]?
}

@MainActor
@Observable
public final class LocalWordEditCoordinator {
    /// 供退登 / 应用退出清理全部活动沙箱会话的弱引用表。
    private static var liveInstances = NSHashTable<LocalWordEditCoordinator>.weakObjects()

    public static func endAllActiveSessions() {
        for instance in liveInstances.allObjects {
            instance.endActiveSession()
        }
    }

    public private(set) var activeState: LocalDocumentEditState?
    public private(set) var activeFileURL: URL?
    public private(set) var isLoading = false
    public private(set) var isSyncing = false
    public private(set) var statusMessage: String?
    public private(set) var errorMessage: String?

    /// 回写成功回调（用于通知 OnlyOffice 画布刷新，MAC-06 协同）。
    @ObservationIgnored public var onSyncedToServer: ((_ ownerKind: String, _ ownerID: Int, _ subpath: String) -> Void)?

    @ObservationIgnored private var session: LocalDocumentEditSession?
    @ObservationIgnored private var latestData: Data?
    @ObservationIgnored private var currentBaseMTime: Double?

    public init() {
        Self.liveInstances.add(self)
    }

    public var isActive: Bool { session != nil || isLoading }
    public var hasUnsyncedChange: Bool { activeState?.hasExternalChange == true && latestData != nil }

    /// 启动一次本地编辑会话：复用已加载字节或按锚点下载原件 → 落受管沙箱 → 启动 FSEvents 监听 → 唤起 Word。
    public func startEditing(
        context: FachuanLocalWordEditContext,
        download: @escaping @MainActor (String, Int, String) async throws -> DownloadedFolderFile
    ) {
        guard !isLoading else { return }
        endActiveSession()
        isLoading = true
        errorMessage = nil
        statusMessage = "正在准备本地编辑沙箱…"

        Task { @MainActor [weak self] in
            guard let self else { return }
            defer { self.isLoading = false }
            do {
                let data: Data
                let filename: String
                let lastModified: String?
                if let loaded = context.loadedData, !loaded.isEmpty {
                    data = loaded
                    filename = context.filename
                    lastModified = context.loadedLastModified
                } else {
                    let downloaded = try await download(context.ownerKind, context.ownerID, context.subpath)
                    data = downloaded.data
                    filename = downloaded.filename.isEmpty ? context.filename : downloaded.filename
                    lastModified = downloaded.lastModified
                }
                let mtime = lastModified.flatMap { DocWriteTimestampParser.parseEpochSeconds($0) }
                let created = try LocalDocumentEditSession(
                    account: context.accountIdentifier,
                    ownerKind: context.ownerKind,
                    ownerID: context.ownerID,
                    subpath: context.subpath,
                    filename: filename,
                    data: data,
                    serverBaseMTime: mtime,
                    onExternalChange: { [weak self] change in
                        guard let self else { return }
                        self.activeState = change.state
                        self.latestData = change.newData
                        self.errorMessage = nil
                        self.statusMessage = "检测到本地 Word 已保存变更（第 \(change.state.changeCount) 次）"
                    },
                    onError: { [weak self] message in
                        self?.errorMessage = message
                    }
                )
                self.session = created
                self.activeState = created.state
                self.activeFileURL = created.fileURL
                self.latestData = data
                self.currentBaseMTime = mtime
                self.statusMessage = "已在本地打开「\(created.filename)」，保存后将自动提醒同步"
                created.openInDefaultEditor()
            } catch {
                self.errorMessage = "启动本地 Word 编辑失败：\(error.localizedDescription)"
                self.statusMessage = nil
            }
        }
    }

    public func reopenInEditor() {
        session?.openInDefaultEditor()
    }

    public func revealInFinder() {
        guard let url = activeFileURL else { return }
        NSWorkspace.shared.activateFileViewerSelecting([url])
    }

    /// 导出本地最新修改稿到用户指定目录（不改案卷库原件）。
    public func saveCopyViaPanel() {
        guard let data = latestData, let state = activeState else { return }
        if let saved = fachuanSaveData(data, suggestedName: state.filename) {
            statusMessage = "已另存本地修改稿：\(saved)"
        }
    }

    /// 把本地最新修改稿同步回项目/案件文件夹：
    /// - 开启原位覆盖（`overwriteExisting == true`）：走 `{cases|contracts}/{id}/folder-save` 带 `expect_mtime` 乐观锁；
    /// - 非覆盖模式：走 `{cases|contracts}/{id}/folder-upload`（不覆盖原文件，同名自动加序号）。
    public func syncBackToFolder(using client: APIClient, overwriteExisting: Bool) async {
        guard let session, let state = activeState, let data = latestData, !isSyncing else { return }
        isSyncing = true
        errorMessage = nil
        defer { isSyncing = false }

        let mime = Self.mimeType(for: state.filename)
        do {
            let syncedSubpath: String
            if overwriteExisting {
                var query: [String: String] = ["subpath": state.subpath]
                if let mtime = currentBaseMTime {
                    query["expect_mtime"] = String(mtime)
                }
                let savePath: String
                switch state.ownerKind {
                case "case":
                    savePath = "cases/\(state.ownerID)/folder-save"
                default:
                    savePath = "contracts/\(state.ownerID)/folder-save"
                }
                let receipt: FolderSaveReceipt = try await client.upload(
                    savePath,
                    query: query,
                    fieldName: "file",
                    filename: state.filename,
                    mime: mime,
                    data: data
                )
                if let modifiedAt = receipt.modifiedAt,
                   let newMTime = DocWriteTimestampParser.parseEpochSeconds(modifiedAt) {
                    currentBaseMTime = newMTime
                }
                syncedSubpath = receipt.subpath ?? state.subpath
            } else {
                let parentDir = Self.parentDirectory(of: state.subpath)
                let query = parentDir.isEmpty ? [:] : ["subpath": parentDir]
                let uploadPath: String
                switch state.ownerKind {
                case "case":
                    uploadPath = "cases/\(state.ownerID)/folder-upload"
                default:
                    uploadPath = "contracts/\(state.ownerID)/folder-upload"
                }
                let receipt: FolderUploadReceipt = try await client.upload(
                    uploadPath,
                    query: query,
                    fieldName: "files",
                    filename: state.filename,
                    mime: mime,
                    data: data
                )
                syncedSubpath = receipt.saved?.first?.subpath ?? state.subpath
            }
            session.acknowledgeSynced()
            activeState = session.state
            statusMessage = overwriteExisting
                ? "已原位同步回案卷库"
                : "已作为新副本上传到案卷目录"
            onSyncedToServer?(state.ownerKind, state.ownerID, syncedSubpath)
        } catch let error as FachuanAPIError {
            if case .http(let status, _) = error, status == 409 {
                errorMessage = "服务端文件已被他人更新（409 冲突），请另存为新副本或重新打开原件核对"
            } else {
                errorMessage = "同步回案卷库失败：\(error.localizedDescription)"
            }
        } catch {
            errorMessage = "同步回案卷库失败：\(error.localizedDescription)"
        }
    }

    public func endActiveSession() {
        session?.endSession()
        session = nil
        activeState = nil
        activeFileURL = nil
        latestData = nil
        currentBaseMTime = nil
        statusMessage = nil
        errorMessage = nil
    }

    nonisolated static func parentDirectory(of subpath: String) -> String {
        let parts = subpath.split(separator: "/")
        guard parts.count > 1 else { return "" }
        return parts.dropLast().joined(separator: "/")
    }

    nonisolated static func mimeType(for filename: String) -> String {
        switch (filename as NSString).pathExtension.lowercased() {
        case "docx":
            return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        case "doc":
            return "application/msword"
        case "pdf":
            return "application/pdf"
        default:
            return "application/octet-stream"
        }
    }
}

/// 成果区本地 Word 编辑热追踪底部浮动条（隐私遮罩开启时隐藏）。
struct LocalWordEditStatusBar: View {
    let coordinator: LocalWordEditCoordinator
    let allowOverwrite: Bool
    let apiClientProvider: () -> APIClient?

    var body: some View {
        HStack(spacing: FachuanSpacing.sm) {
            Image(systemName: coordinator.hasUnsyncedChange ? "doc.badge.clock" : "doc.text")
                .font(.system(size: 13, weight: .medium))
                .foregroundStyle(coordinator.hasUnsyncedChange ? FachuanColor.statusYellowFg : FachuanColor.statusBlueFg)
                .accessibilityHidden(true)

            VStack(alignment: .leading, spacing: 2) {
                if let state = coordinator.activeState {
                    Text("本地 Word 编辑：\(state.filename)")
                        .fachuanFont(.small, weight: .medium)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                }
                if let error = coordinator.errorMessage, !error.isEmpty {
                    Text(error)
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.statusRedFg)
                        .lineLimit(2)
                } else if let status = coordinator.statusMessage, !status.isEmpty {
                    Text(status)
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(1)
                }
            }

            Spacer(minLength: 0)

            if coordinator.isLoading || coordinator.isSyncing {
                ProgressView().controlSize(.small)
            } else if coordinator.activeState != nil {
                Button("重新打开") { coordinator.reopenInEditor() }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                Button("访达") { coordinator.revealInFinder() }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                if coordinator.hasUnsyncedChange {
                    Button(allowOverwrite ? "同步回原件" : "上传新副本") {
                        guard let client = apiClientProvider() else { return }
                        Task { await coordinator.syncBackToFolder(using: client, overwriteExisting: allowOverwrite) }
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                    .accessibilityIdentifier("liveedit.syncBack")

                    Button("另存…") { coordinator.saveCopyViaPanel() }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                }
                Button("结束编辑") { coordinator.endActiveSession() }
                    .buttonStyle(.plain)
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityIdentifier("liveedit.end")
            } else if coordinator.errorMessage != nil {
                Button("关闭") { coordinator.endActiveSession() }
                    .buttonStyle(.plain)
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
        }
        .padding(.horizontal, FachuanSpacing.md)
        .padding(.vertical, FachuanSpacing.sm)
        .background(FachuanColor.card)
        .overlay(alignment: .top) {
            Rectangle().fill(FachuanColor.border).frame(height: 1)
        }
        .accessibilityIdentifier("liveedit.statusBar")
    }
}
#endif

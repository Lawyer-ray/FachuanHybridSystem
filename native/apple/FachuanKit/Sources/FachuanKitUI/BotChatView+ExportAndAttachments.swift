// BotChatView 会话导出、整段复制与附件导入/拖拽/粘贴校验。
import Foundation
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit

extension BotChatView {
    /// 历史附件下载结果：`id` 用于 sheet(item:) 每次点击重建预览（同文件重复点击也重新弹）。
    struct DownloadedAttachmentPreview: Identifiable {
        let id = UUID()
        let file: DownloadedFolderFile
        let name: String
    }

    /// 注入给 `MessageUserBubbleView` 环境的历史附件下载入口。
    /// 只有同时拿到下载回调与当前会话 ID 时才可点：没有会话归属就不能拼下载路径，
    /// 也不能把 attachment_id 拿去别的会话试。
    var attachmentDownloadHandlerValue: AttachmentDownloadHandler? {
        guard onDownloadAttachment != nil, let sessionId = currentSessionId, !sessionId.isEmpty else { return nil }
        return AttachmentDownloadHandler { ref in
            beginAttachmentDownload(ref, sessionId: sessionId)
        }
    }

    /// 点击历史附件 chip：按当前会话 + attachment_id 下载原件，成功后弹原生预览。
    /// 失败只写一行提示（不把响应体/文件名当日志输出）；会话在下载途中切换则丢弃结果。
    func beginAttachmentDownload(_ ref: SentAttachmentRef, sessionId: String) {
        guard let loader = onDownloadAttachment else { return }
        let attachmentId = ref.attachmentId
        guard !attachmentId.isEmpty else { return }
        guard attachmentDownloadTask == nil else { return }
        attachmentNotice = nil
        let epochSession = sessionId
        attachmentDownloadTask = Task { @MainActor in
            defer { attachmentDownloadTask = nil }
            do {
                let file = try await loader(epochSession, attachmentId)
                guard !Task.isCancelled, currentSessionId == epochSession else { return }
                let displayName = file.filename.isEmpty ? ref.name : file.filename
                previewAttachment = DownloadedAttachmentPreview(file: file, name: displayName)
            } catch is CancellationError {
                return
            } catch {
                guard !Task.isCancelled, currentSessionId == epochSession else { return }
                attachmentNotice = "下载附件「\(ref.name)」失败：\(AttachmentDownloadFailureText.message(for: error))"
            }
        }
    }

    /// 切会话/切草稿/视图消失时取消在飞下载并清预览（避免把上一个会话的附件留在新会话下）。
    func resetAttachmentDownloadState() {
        attachmentDownloadTask?.cancel()
        attachmentDownloadTask = nil
        previewAttachment = nil
    }

    /// 导出前停在选择条上的请求参数（当前会话还有更早历史未加载时出现）。
    struct SessionExportPrompt: Equatable {
        var format: SessionExportFormat
        var includeThinking: Bool
        var includeTools: Bool
        var jsonMode: SessionJSONExportMode
    }

    var pendingSensitiveCopyBinding: Binding<Bool> {
        Binding(
            get: { pendingSensitiveCopy != nil },
            set: { presented in if !presented { pendingSensitiveCopy = nil } }
        )
    }

    /// 「复制整段答复」：与导出同源（`SessionExporter` 的可见性/脱敏/范围说明），不另写格式。
    /// 含思考或工具调用记录时先弹确认，避免无意把内部推理粘贴到外部文档。
    func copySession(markdown: Bool, includeThinking: Bool = false, includeTools: Bool = false) {
        let options = SessionExportOptions(includeThinking: includeThinking, includeTools: includeTools)
        let payload = SessionExporter.clipboardPayload(messages, markdown: markdown, options: options)
        guard payload.preflight.loadedCount > 0 else {
            exportNotice = "当前没有可复制的答复。"
            return
        }
        if payload.requiresSensitiveConfirmation {
            pendingSensitiveCopy = payload
            return
        }
        finishCopy(payload)
    }

    func finishCopy(_ payload: SessionExporter.SessionClipboardPayload) {
        fachuanCopy(payload.text)
        let scope = payload.preflight.completeness == .complete ? "完整" : "部分记录（partial）"
        let sensitive = payload.preflight.includesSensitiveData ? "，含思考与工具" : ""
        exportNotice = "已复制整段答复：\(payload.preflight.loadedCount) 条消息，\(scope)\(sensitive)；已附范围与脱敏说明"
    }

    /// 导出入口：
    /// - 先清理上次崩溃/强杀残留的超时导出临时文件（`SessionExportTemporaryFiles.cleanup`）；
    /// - `hasOlder == true`（还有更早历史没加载）时先停在选择条，让律师选「先加载全部历史再导出」或「仍然导出部分记录」；
    /// - `hasOlder == false`（已确认无更早历史）直接导出并标注 `.complete`，不再无条件 partial。
    func exportSession(
        format: SessionExportFormat,
        includeThinking: Bool = false,
        includeTools: Bool = false,
        jsonMode: SessionJSONExportMode = .full
    ) {
        _ = SessionExportTemporaryFiles.cleanup()
        let prompt = SessionExportPrompt(
            format: format,
            includeThinking: includeThinking,
            includeTools: includeTools,
            jsonMode: jsonMode
        )
        if hasOlder {
            // 上一轮全量导出残留先清掉，避免旧状态机继续驱动翻页。
            fullExportWatchdog?.cancel()
            fullExportWatchdog = nil
            fullExport = nil
            fullExportRequest = nil
            exportPrompt = prompt
            exportNotice = "当前仅已加载 \(messages.count) 条消息，更早历史未加载；请选择「先加载全部历史再导出」或「仍然导出部分记录」。"
            return
        }
        exportPrompt = nil
        performExport(prompt, completeness: .complete, rangeNotice: nil)
    }

    /// 选择条：有待加载更早历史时给出全量导出/部分导出两条路；全量翻页中显示进度与停止。
    @ViewBuilder
    var exportAssistantBar: some View {
        if let running = fullExport, let request = fullExportRequest {
            HStack(spacing: FachuanSpacing.xs) {
                if isLoadingOlder {
                    ProgressView().controlSize(.mini)
                } else {
                    Image(systemName: "arrow.down.circle")
                        .font(FachuanType.micro)
                        .accessibilityHidden(true)
                }
                Text("正在加载更早历史并准备导出 \(request.format == .markdown ? "Markdown" : (request.format == .plainText ? "纯文本" : "JSON"))：已加载 \(messages.count) 条，已请求 \(running.pagesRequested) 页…")
                    .font(FachuanType.meta)
                    .lineLimit(2)
                Spacer(minLength: 0)
                Button("停止全量导出") { cancelFullExport() }
                    .font(FachuanType.meta)
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .accessibilityIdentifier("bot.export.full.cancel")
            }
            .foregroundStyle(FachuanColor.statusBlueFg)
            .padding(.horizontal, FachuanSpacing.lg)
            .padding(.vertical, 4)
            .frame(maxWidth: layoutPolicy.maxReadingWidth, alignment: .leading)
            .accessibilityIdentifier("bot.export.fullProgress")
        } else if let prompt = exportPrompt {
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                Text("当前会话还有更早历史未加载：当前仅 \(messages.count) 条已加载，直接导出会标注为部分记录（partial）。")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.statusYellowFg)
                    .fixedSize(horizontal: false, vertical: true)
                HStack(spacing: FachuanSpacing.sm) {
                    Button("先加载全部历史再导出") {
                        startFullExport(prompt)
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(FachuanColor.primary)
                    .controlSize(.small)
                    .disabled(onLoadOlder == nil || isLoadingOlder || isLoadingHistory || isStreaming)
                    .accessibilityIdentifier("bot.export.full.loadAll")

                    Button("仍然导出部分记录") {
                        exportPrompt = nil
                        performExport(prompt, completeness: .partial, rangeNotice: nil)
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .accessibilityIdentifier("bot.export.partialNow")

                    Button("取消") {
                        exportPrompt = nil
                        exportNotice = nil
                    }
                    .buttonStyle(.plain)
                    .controlSize(.small)
                    .accessibilityIdentifier("bot.export.prompt.cancel")

                    Spacer(minLength: 0)
                }
            }
            .padding(.horizontal, FachuanSpacing.lg)
            .padding(.vertical, FachuanSpacing.xs)
            .frame(maxWidth: layoutPolicy.maxReadingWidth, alignment: .leading)
            .frame(maxWidth: .infinity)
            .accessibilityIdentifier("bot.export.prompt")
        }
    }

    /// 启动「导出全部会话（加载全部历史）」：初始化翻页状态机并立即请求第一页更早历史。
    func startFullExport(_ prompt: SessionExportPrompt) {
        guard onLoadOlder != nil else {
            exportNotice = "当前界面未提供加载更早历史回调，无法全量导出；可仍然导出部分记录。"
            return
        }
        fullExportWatchdog?.cancel()
        fullExportWatchdog = nil
        exportPrompt = prompt
        fullExportRequest = prompt
        fullExport = SessionFullExportState(loadedMessages: messages)
        advanceFullExportIfNeeded()
    }

    /// 壳层在 messages / hasOlder / isLoadingOlder 变化时推进全量导出状态机。
    func advanceFullExportIfNeeded() {
        guard var state = fullExport, let request = fullExportRequest else { return }
        let action = state.observe(
            messages: messages,
            hasOlder: hasOlder,
            isLoadingOlder: isLoadingOlder
        )
        fullExport = state
        switch action {
        case .requestOlder:
            exportNotice = "正在加载更早历史…（已加载 \(messages.count) 条）"
            onLoadOlder?()
            scheduleFullExportWatchdog()
        case .waiting:
            break
        case .ready:
            fullExportWatchdog?.cancel()
            fullExportWatchdog = nil
            let range = state.range
            fullExport = nil
            fullExportRequest = nil
            exportPrompt = nil
            performExport(request, completeness: range.completeness, rangeNotice: range.scopeNotice)
        case .failed(let reason):
            fullExportWatchdog?.cancel()
            fullExportWatchdog = nil
            fullExport = nil
            fullExportRequest = nil
            // 保留 exportPrompt，律师仍可手动选择「仍然导出部分记录」。
            exportNotice = "全量导出未完成：\(reason)当前仅已加载 \(messages.count) 条，未写出文件。"
        }
    }

    /// 单次请求看门狗：防 store 拒绝翻页（如流式中）或网络挂起让状态机永远停在 loading。
    private func scheduleFullExportWatchdog() {
        fullExportWatchdog?.cancel()
        fullExportWatchdog = Task { @MainActor in
            try? await Task.sleep(nanoseconds: 15_000_000_000)
            guard !Task.isCancelled, var state = fullExport else { return }
            let action = state.timeout()
            fullExport = state
            guard case .failed(let reason) = action else { return }
            fullExport = nil
            fullExportRequest = nil
            exportNotice = "全量导出未完成：\(reason)当前仅已加载 \(messages.count) 条，未写出文件。"
        }
    }

    func cancelFullExport() {
        fullExportWatchdog?.cancel()
        fullExportWatchdog = nil
        fullExport = nil
        fullExportRequest = nil
        exportNotice = "已停止全量导出，未写出文件；可重新选择导出方式。"
    }

    /// 会话/草稿归属切换时清掉导出选择条与翻页状态。
    func resetFullExportState(notice: String?) {
        fullExportWatchdog?.cancel()
        fullExportWatchdog = nil
        fullExport = nil
        fullExportRequest = nil
        exportPrompt = nil
        if let notice { exportNotice = notice }
    }

    /// 真正写出导出文件（保持既有 macOS NSSavePanel / iOS 分享路径与回调删临时文件逻辑）。
    /// - `completeness`: 已确认无更早历史或全量翻页收口后为 `.complete`，其余为 `.partial`；
    /// - `rangeNotice`: 全量导出时复用 `ExportRangeModel.scopeNotice`。
    func performExport(
        _ request: SessionExportPrompt,
        completeness: ExportCompleteness,
        rangeNotice: String?
    ) {
        let options = SessionExportOptions(
            includeThinking: request.includeThinking,
            includeTools: request.includeTools,
            completeness: completeness,
            rangeNotice: rangeNotice
        )
        let preflight = SessionExporter.preflight(messages, options: options)
        exportNotice = [preflight.rangeNotice, preflight.sensitivityNotice].compactMap { $0 }.joined(separator: " ")
        let text: String
        switch request.format {
        case .markdown: text = SessionExporter.toMarkdown(messages, options: options)
        case .plainText: text = SessionExporter.toPlainText(messages, options: options)
        case .json: text = SessionExporter.toJSON(messages, mode: request.jsonMode, options: options)
        }
        #if os(macOS)
        // macOS 直接写律师选定的路径，不产生临时文件；不清理用户文件。
        let panel = NSSavePanel()
        panel.nameFieldStringValue = SessionExporter.filename(messages, format: request.format)
        panel.isExtensionHidden = false
        panel.canCreateDirectories = true
        if panel.runModal() == .OK, let url = panel.url {
            do {
                try text.write(to: url, atomically: true, encoding: .utf8)
                exportNotice = "已导出\(preflight.completeness == .complete ? "完整" : "部分")记录：\(url.lastPathComponent)"
            } catch {
                exportNotice = "导出失败：\(error.localizedDescription)"
            }
        }
        #else
        // iOS：写到临时目录并调起系统分享；分享结束后删除本应用生成的临时文件。
        var url = SessionExportTemporaryFiles.temporaryURL(filename: SessionExporter.filename(messages, format: request.format))
        if (try? text.write(to: url, atomically: true, encoding: .utf8)) != nil {
            // 含案件正文的明文临时文件不进 iCloud/iTunes 备份。
            var values = URLResourceValues()
            values.isExcludedFromBackup = true
            try? url.setResourceValues(values)
            let activity = UIActivityViewController(activityItems: [url], applicationActivities: nil)
            activity.completionWithItemsHandler = { (_: UIActivity.ActivityType?, _: Bool, _: [Any]?, _: Error?) in
                _ = SessionExportTemporaryFiles.removeTemporaryFile(at: url)
            }
            if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first,
               let root = scene.windows.first?.rootViewController {
                root.present(activity, animated: true)
            }
        }
        #endif
    }

    /// 旧面板的关闭事件不能关闭下一份草稿的面板，迟到的错误也不能在新上下文显示。
    var presentingImporter: Binding<Bool> {
        guard let owner = input.owner else { return .constant(false) }
        return Binding(get: { importerOwner == owner }, set: { presented in
            if !presented, importerOwner == owner { importerOwner = nil }
        })
    }

    func handleImport(_ result: Result<[URL], Error>) {
        guard input.isCurrent() else { return }
        switch result {
        case .success(let urls): addAttachments(from: urls)
        case .failure: attachmentNotice = "无法读取所选文件，请重新选择。"
        }
    }

    #if os(macOS)
    func handleDrop(_ providers: [NSItemProvider]) -> Bool {
        let files = providers.filter { $0.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) }
        guard input.scopeConfirmed, !files.isEmpty else { return false }
        // 捕获当前输入的回调；顺序读取，不让多个 provider 并发修改同一个数组。
        Task { @MainActor in
            var urls: [URL] = []
            for provider in files {
                let url: URL? = await withCheckedContinuation { continuation in
                    Self.loadDroppedFileURL(from: provider) { resolved in
                        continuation.resume(returning: resolved)
                    }
                }
                guard input.isCurrent(), !Task.isCancelled else { return }
                if let url, url.isFileURL { urls.append(url) }
            }
            addAttachments(from: urls, unreadable: files.count - urls.count)
        }
        return true
    }

    /// Swift 6：`NSItemProvider.loadObject` 在 XPC 后台队列回调，同步 `nonisolated static` 包装避免继承 `@MainActor` 崩溃。
    nonisolated private static func loadDroppedFileURL(
        from provider: NSItemProvider,
        completion: @escaping @Sendable (URL?) -> Void
    ) {
        provider.loadObject(ofClass: NSURL.self) { item, _ in
            completion(item as? URL)
        }
    }
    #endif

    func addAttachments(from urls: [URL], unreadable: Int = 0) {
        var loaded: [OutgoingAttachment] = []
        var rejected: [String] = unreadable > 0 ? ["有 \(unreadable) 个文件无法读取，请重新选择。"] : []
        for url in urls {
            guard url.isFileURL else { rejected.append("仅支持本地文件"); continue }
            let scoped = url.startAccessingSecurityScopedResource()
            defer { if scoped { url.stopAccessingSecurityScopedResource() } }
            let filename = url.lastPathComponent
            let ext = url.pathExtension.lowercased()
            guard Self.allowedExtensions.contains(ext) else {
                rejected.append("\(filename)：不支持的格式")
                continue
            }
            if let size = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize),
               size > Self.maxAttachmentBytes {
                rejected.append("\(filename)：超过 \(Self.maxAttachmentLimitText)")
                continue
            }
            guard let data = try? Data(contentsOf: url), data.count <= Self.maxAttachmentBytes else {
                rejected.append("\(filename)：无法读取或超过 \(Self.maxAttachmentLimitText)")
                continue
            }
            loaded.append(OutgoingAttachment(filename: filename, mime: Self.mime(forExtension: ext), data: data))
        }
        appendAttachments(loaded, rejected: rejected)
    }

    /// 剪贴板图片：同样过格式/体量预检，再追加到待发附件
    func addPastedAttachment(_ attachment: OutgoingAttachment) {
        guard input.isCurrent() else { return }
        let ext = (attachment.filename as NSString).pathExtension.lowercased()
        guard Self.allowedExtensions.contains(ext) else {
            attachmentNotice = "\(attachment.filename)：不支持的格式"
            return
        }
        guard attachment.data.count <= Self.maxAttachmentBytes else {
            attachmentNotice = "\(attachment.filename)：超过 \(Self.maxAttachmentLimitText)"
            return
        }
        appendAttachments([attachment], rejected: [])
    }

    /// 被拒的附件必须说出原因：静默 `continue` 会让律师以为自己选上了。
    private func appendAttachments(_ loaded: [OutgoingAttachment], rejected: [String]) {
        if !loaded.isEmpty { input.addAttachments(loaded) }
        attachmentNotice = rejected.isEmpty ? nil : rejected.joined(separator: "；")
    }

    private static let allowedExtensions = DraftAttachment.allowedExtensions
    private static let maxAttachmentBytes = DraftAttachment.maxBytes
    private static let maxAttachmentLimitText = "20MB"
    private static func mime(forExtension ext: String) -> String {
        switch ext {
        case "pdf": return "application/pdf"
        case "docx": return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        case "doc": return "application/msword"
        case "png": return "image/png"
        case "jpg", "jpeg": return "image/jpeg"
        case "tif", "tiff": return "image/tiff"
        case "txt": return "text/plain"
        default: return "application/octet-stream"
        }
    }

    #if os(iOS)
    /// iOS 分享：把下载件写到受管预览临时目录（`PreviewTempDirectory`，0700）再弹系统分享，
    /// 分享结束/取消后删目录；不进备份（`.completeFileProtection`）。
    func shareDownloadedAttachment(_ file: DownloadedFolderFile) {
        var createdDir: URL?
        do {
            let dir = try PreviewTempDirectory.makeDirectory()
            createdDir = dir
            let safeName = (file.filename as NSString).lastPathComponent
            let target = dir.appendingPathComponent(safeName.isEmpty ? "attachment.bin" : safeName)
            try file.data.write(to: target, options: [.atomic, .completeFileProtection])
            let activity = UIActivityViewController(activityItems: [target], applicationActivities: nil)
            activity.completionWithItemsHandler = { _, _, _, _ in
                PreviewTempDirectory.remove(containing: target)
            }
            if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first,
               let root = scene.windows.first?.rootViewController {
                root.present(activity, animated: true)
            }
        } catch {
            if let createdDir { try? FileManager.default.removeItem(at: createdDir) }
            attachmentNotice = "无法准备分享文件，请重试。"
        }
    }
    #endif
}

/// 历史附件下载失败文案：优先用后端 4xx 的 `message`/`detail`（如「文件不存在或已失效」），
/// 其余走 `FachuanAPIError` 的统一描述（不回显响应体）。
/// 独立于 `BotChatView`（非主线程隔离纯函数），供视图与单测直接调用。
public enum AttachmentDownloadFailureText {
    public static func message(for error: Error) -> String {
        if error is CancellationError { return "已取消" }
        if let apiError = error as? FachuanAPIError {
            switch apiError {
            case .http(let status, let body):
                if let detail = serverMessage(from: body), !detail.isEmpty { return detail }
                if status == 404 { return "文件不存在或已失效" }
                return apiError.errorDescription ?? "下载失败"
            default:
                return apiError.errorDescription ?? "下载失败"
            }
        }
        return error.localizedDescription
    }

    private static func serverMessage(from body: String) -> String? {
        guard let data = body.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        if let message = object["message"] as? String, !message.isEmpty { return message }
        if let detail = object["detail"] as? String, !detail.isEmpty { return detail }
        return nil
    }
}

/// 历史附件原生预览 sheet：顶栏文件名 + iOS「分享」/「关闭」，主体复用 `NativeFilePreviewView`
/// （PDF / 纯文本 / 可抽取文档 / Quick Look 全覆盖；危险格式已由下载层禁内联）。
struct DownloadedAttachmentPreviewSheet: View {
    let item: BotChatView.DownloadedAttachmentPreview
    let onShare: ((DownloadedFolderFile) -> Void)?
    let onClose: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            HStack(spacing: FachuanSpacing.xs) {
                Image(systemName: "paperclip")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
                Text(item.name)
                    .font(FachuanType.small.weight(.medium))
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                    .truncationMode(.middle)
                Spacer(minLength: 0)
                #if os(iOS)
                if let onShare {
                    Button("分享") { onShare(item.file) }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                        .accessibilityIdentifier("bot.attachment.preview.share")
                }
                #endif
                Button("关闭") { onClose() }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .accessibilityLabel("关闭附件预览")
                    .accessibilityIdentifier("bot.attachment.preview.close")
            }
            NativeFilePreviewView(file: item.file)
                #if os(macOS)
                .frame(minHeight: 420, maxHeight: .infinity)
                #endif
        }
        .padding(FachuanSpacing.md)
        #if os(macOS)
        .frame(minWidth: 620, minHeight: 520)
        #endif
        .background(FachuanColor.background)
    }
}

#if os(macOS)
import AppKit
import Foundation
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit
import FachuanKitUI

// MARK: - NSServices 四语义法律动作（MAC-05）

/// `NSServices` 四个法律动作：`Info.plist` `NSServices` 的 `NSMessage` / `NSMenuItem.default`
/// 与本枚举逐字对应（`test_release_preflight.py` + `QuickAskStreamingTests` 双向断言）。
enum QuickAskServiceKind: String, CaseIterable, Sendable {
    case review
    case clauseRisk
    case rewriteClause
    case courtSms

    /// 右键「服务」菜单标题。
    var menuTitle: String {
        switch self {
        case .review: return "发送到法穿SI Copilot 审阅"
        case .clauseRisk: return "法穿：审查选中条款风险"
        case .rewriteClause: return "法穿：改写为我方有利条款"
        case .courtSms: return "法穿：解析法院送达短信"
        }
    }

    /// `Info.plist` `NSMessage` 对应的 `@objc` selector。
    var messageName: String {
        switch self {
        case .review: return "handleFachuanService"
        case .clauseRisk: return "handleFachuanClauseRiskService"
        case .rewriteClause: return "handleFachuanRewriteClauseService"
        case .courtSms: return "handleFachuanCourtSmsService"
        }
    }

    /// 进入速问舱时自动带入的前缀指令（审阅 = 原文直投）。
    func prompt(for selection: String) -> String {
        let trimmed = selection.trimmingCharacters(in: .whitespacesAndNewlines)
        switch self {
        case .review: return trimmed
        case .clauseRisk: return "请审查以下条款的法律风险，逐项指出风险点、法律依据与修改建议：\n\n\(trimmed)"
        case .rewriteClause: return "请将以下条款改写为对我方有利的表述，并给出改写前后对照：\n\n\(trimmed)"
        case .courtSms: return "请解析以下法院送达短信的关键信息（法院、案号、时间、应办事项与期限）：\n\n\(trimmed)"
        }
    }
}

/// C-12：NSServices 与热键同源门禁纯函数（`canUseQuickAsk` 已含登录/遮罩，再叠加
/// `isPrivacyShielded` 纵深防御），任一为假即拒绝发起请求或展示缓存回答。
enum QuickAskServiceGate {
    static func allows(canUseQuickAsk: Bool, isPrivacyShielded: Bool) -> Bool {
        canUseQuickAsk && !isPrivacyShielded
    }
}

extension Notification.Name {
    /// MAC-05：NSServices 请求进入速问悬浮舱（userInfo: `["kind": QuickAskServiceKind.rawValue, "text": String]`）。
    static let fachuanQuickAskService = Notification.Name("fachuanQuickAskService")
}

/// App 壳层（`FachuanApp`）注入的运行时桥：本文件不直接持有 `AppModel`，默认 fail-closed
/// （未注入时所有服务均被拒绝）。壳层启动时注入 `model.canUseQuickAsk` / `model.isPrivacyShielded`。
@MainActor
enum FachuanServiceAccess {
    static var canUseQuickAsk: @MainActor () -> Bool = { false }
    static var isPrivacyShielded: @MainActor () -> Bool = { true }
    /// 已过门禁的投递出口：默认投递 `.fachuanQuickAskService` 通知（壳层 `.onReceive` 后调
    /// `QuickAskPanelController.shared.presentService(...)`）；壳层也可直接覆盖为同步调用。
    static var deliver: @MainActor (QuickAskServiceKind, String) -> Void = { kind, text in
        NotificationCenter.default.post(
            name: .fachuanQuickAskService,
            object: nil,
            userInfo: ["kind": kind.rawValue, "text": text]
        )
    }

    static var allowsServiceRequests: Bool {
        QuickAskServiceGate.allows(canUseQuickAsk: canUseQuickAsk(), isPrivacyShielded: isPrivacyShielded())
    }

    /// 统一投递：门禁不通过或空白文本一律丢弃（不弹窗、不记录文本），返回是否已投递。
    @discardableResult
    static func submit(kind: QuickAskServiceKind, text: String) -> Bool {
        guard allowsServiceRequests else { return false }
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return false }
        deliver(kind, trimmed)
        return true
    }
}

/// 从 `NSPasteboard` 读取的 NSServices / 剪贴板载荷（Sendable，可安全跨 Task 捕获）。
struct FachuanServicePayload: Equatable, Sendable {
    let text: String?
    let urls: [URL]

    static func read(from pboard: NSPasteboard) -> FachuanServicePayload {
        let found = pboard.readObjects(
            forClasses: [NSURL.self],
            options: [.urlReadingFileURLsOnly: true]
        ) as? [URL] ?? []
        let raw = pboard.string(forType: .string)?.trimmingCharacters(in: .whitespacesAndNewlines)
        return FachuanServicePayload(text: (raw?.isEmpty ?? true) ? nil : raw, urls: found.filter(\.isFileURL))
    }
}

/// macOS 系统级 `NSServices` 服务提供者（MAC-05 四动作矩阵）：
/// 四个 `@objc` handler 均先过 `FachuanServiceAccess.allowsServiceRequests`（与 `canUseQuickAsk` /
/// `isPrivacyShielded` 同源门禁），锁屏 / 未登录 / 遮罩时不投递任何内容。
final class FachuanServicesProvider: NSObject, @unchecked Sendable {
    static let shared = FachuanServicesProvider()

    /// 保留兼容：选中文本/文件右键「发送到法穿SI Copilot 审阅」（沿用既有主窗生态入口语义）。
    @objc func handleFachuanService(
        _ pboard: NSPasteboard,
        userData: String?,
        error: AutoreleasingUnsafeMutablePointer<NSString?>
    ) {
        let payload = FachuanServicePayload.read(from: pboard)
        Task { @MainActor in
            guard FachuanServiceAccess.allowsServiceRequests else { return }
            if !payload.urls.isEmpty {
                let files = payload.urls
                let intake = await Task.detached(priority: .userInitiated) {
                    AttachmentIntake.load(from: files)
                }.value
                if !intake.loaded.isEmpty {
                    NotificationCenter.default.post(
                        name: .fachuanSharedAttachmentsFromEcosystem,
                        object: nil,
                        userInfo: ["attachments": intake.loaded]
                    )
                }
            }
            if let text = payload.text, !text.isEmpty {
                NotificationCenter.default.post(
                    name: .fachuanQuickPromptFromEcosystem,
                    object: nil,
                    userInfo: ["text": text, "autoSend": false]
                )
            }
            NSApp.activate()
        }
    }

    /// 法穿：审查选中条款风险（直接拉起速问舱原地流式输出，不跳主窗打断 Word 阅读）。
    @objc func handleFachuanClauseRiskService(
        _ pboard: NSPasteboard, userData: String?, error: AutoreleasingUnsafeMutablePointer<NSString?>
    ) { deliver(.clauseRisk, from: pboard) }

    /// 法穿：改写为我方有利条款（原地出改写稿供 ⌘C 一键复制替换）。
    @objc func handleFachuanRewriteClauseService(
        _ pboard: NSPasteboard, userData: String?, error: AutoreleasingUnsafeMutablePointer<NSString?>
    ) { deliver(.rewriteClause, from: pboard) }

    /// 法穿：解析法院送达短信（速问舱法院短信解析流程）。
    @objc func handleFachuanCourtSmsService(
        _ pboard: NSPasteboard, userData: String?, error: AutoreleasingUnsafeMutablePointer<NSString?>
    ) { deliver(.courtSms, from: pboard) }

    private func deliver(_ kind: QuickAskServiceKind, from pboard: NSPasteboard) {
        let text = FachuanServicePayload.read(from: pboard).text ?? ""
        Task { @MainActor in
            _ = FachuanServiceAccess.submit(kind: kind, text: text)
        }
    }
}

// MARK: - 速问舱附属：剪贴板 / 拖入准入 / 轻量提示条（与 NSServices 同属 macOS 系统入口）

/// 一键复制纯净结论 / 改写结论（速问 ⌘C 同源）：去首尾空白；整段被单个 Markdown 代码围栏包住时剥掉围栏，
/// 方便直接粘贴进 Word / 微信。
enum QuickAskCopyPolicy {
    static func cleaned(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        let lines = trimmed.components(separatedBy: .newlines)
        guard lines.count >= 2,
              lines.first?.hasPrefix("```") == true,
              lines.last?.trimmingCharacters(in: .whitespaces) == "```" else {
            return trimmed
        }
        return lines.dropFirst().dropLast().joined(separator: "\n")
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

/// 剪贴板兜底读取：Finder 文件优先、其次纯文本、最后位图（截图，受 `maxBytes` 约束）。
@MainActor
enum QuickAskClipboard {
    static func fileURLs(from pasteboard: NSPasteboard) -> [URL] {
        FachuanServicePayload.read(from: pasteboard).urls
    }

    static func text(from pasteboard: NSPasteboard) -> String? {
        FachuanServicePayload.read(from: pasteboard).text
    }

    static func image(maxBytes: Int) -> OutgoingAttachment? {
        let pasteboard = NSPasteboard.general
        let candidates: [(NSPasteboard.PasteboardType, String, String)] = [
            (.png, "png", "image/png"),
            (.tiff, "tiff", "image/tiff"),
            (NSPasteboard.PasteboardType("public.jpeg"), "jpg", "image/jpeg"),
        ]
        for (type, ext, mime) in candidates {
            if let data = pasteboard.data(forType: type), !data.isEmpty, data.count <= maxBytes {
                let filename = "paste-\(Int(Date().timeIntervalSince1970)).\(ext)"
                return OutgoingAttachment(filename: filename, mime: mime, data: data)
            }
        }
        return nil
    }
}

/// 拖入/粘贴文件的统一准入收集器（`NSItemProvider` 回调在后台 XPC 队列，统一 `nonisolated static`）。
enum QuickAskDropCollector {
    struct DroppedImageKind: Sendable {
        let typeIdentifier: String
        let ext: String
        let mime: String
    }

    /// 展开 `NSItemProvider`（文件 URL / 图片），文件走统一 `AttachmentIntake` 准入。
    @MainActor
    static func collect(_ providers: [NSItemProvider]) async -> (loaded: [OutgoingAttachment], rejected: [String]) {
        var urls: [URL] = []
        var images: [OutgoingAttachment] = []
        for provider in providers {
            if provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
                let url: URL? = await withCheckedContinuation { continuation in
                    loadDroppedURL(from: provider) { continuation.resume(returning: $0) }
                }
                if let url, url.isFileURL { urls.append(url) }
                continue
            }
            if let kind = imageKind(for: provider) {
                let data: Data? = await withCheckedContinuation { continuation in
                    loadDroppedImageData(from: provider, typeIdentifier: kind.typeIdentifier) {
                        continuation.resume(returning: $0)
                    }
                }
                if let data, !data.isEmpty, data.count <= DraftAttachment.maxBytes {
                    let filename = "drop-\(Int(Date().timeIntervalSince1970)).\(kind.ext)"
                    images.append(OutgoingAttachment(filename: filename, mime: kind.mime, data: data))
                }
            }
        }
        var loaded = images
        var rejected: [String] = []
        if !urls.isEmpty {
            let files = urls
            let result = await Task.detached(priority: .userInitiated) {
                AttachmentIntake.load(from: files)
            }.value
            loaded.append(contentsOf: result.loaded)
            rejected.append(contentsOf: result.rejected)
        }
        return (loaded, rejected)
    }

    nonisolated static func imageKind(for provider: NSItemProvider) -> DroppedImageKind? {
        if provider.hasItemConformingToTypeIdentifier(UTType.png.identifier) {
            return DroppedImageKind(typeIdentifier: UTType.png.identifier, ext: "png", mime: "image/png")
        }
        if provider.hasItemConformingToTypeIdentifier(UTType.jpeg.identifier) {
            return DroppedImageKind(typeIdentifier: UTType.jpeg.identifier, ext: "jpg", mime: "image/jpeg")
        }
        if provider.hasItemConformingToTypeIdentifier(UTType.tiff.identifier) {
            return DroppedImageKind(typeIdentifier: UTType.tiff.identifier, ext: "tiff", mime: "image/tiff")
        }
        return nil
    }

    nonisolated static func loadDroppedURL(
        from provider: NSItemProvider,
        completion: @escaping @Sendable (URL?) -> Void
    ) {
        provider.loadObject(ofClass: NSURL.self) { item, _ in
            completion(item as? URL)
        }
    }

    nonisolated static func loadDroppedImageData(
        from provider: NSItemProvider,
        typeIdentifier: String,
        completion: @escaping @Sendable (Data?) -> Void
    ) {
        provider.loadDataRepresentation(forTypeIdentifier: typeIdentifier) { data, _ in
            completion(data)
        }
    }
}

/// 面板内短提示条（听写权限/设备报错、附件拒收、速问失败共用）。
struct QuickAskNoticeBar: View {
    let message: String
    let icon: String
    var onClose: (() -> Void)? = nil

    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: icon)
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(FachuanColor.statusYellowFg)
                .accessibilityHidden(true)
            Text(verbatim: message)
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.statusYellowFg)
                .lineLimit(2)
            Spacer(minLength: 0)
            if let onClose {
                Button(action: onClose) {
                    Image(systemName: "xmark")
                        .font(.system(size: 9, weight: .semibold))
                        .foregroundStyle(FachuanColor.statusYellowFg)
                        .frame(width: 20, height: 20)
                        .contentShape(Rectangle())
                        .accessibilityHidden(true)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("关闭提示")
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(FachuanColor.statusYellowBg, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
    }
}

/// 折叠态附件条：横向胶囊（最多展示 3 个 + 溢出计数），避免撑破 176pt 初始高度。
struct QuickAskAttachmentStrip: View {
    let attachments: [OutgoingAttachment]
    let onRemove: (String) -> Void

    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                ForEach(Array(attachments.prefix(3))) { file in
                    HStack(spacing: 4) {
                        Image(systemName: "paperclip")
                            .font(.system(size: 10, weight: .medium))
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .accessibilityHidden(true)
                        Text(file.filename)
                            .font(FachuanType.small)
                            .foregroundStyle(FachuanColor.foreground)
                            .lineLimit(1)
                        Button("移除") { onRemove(file.id) }
                            .controlSize(.mini)
                            .accessibilityLabel("移除附件 \(file.filename)")
                    }
                    .padding(.horizontal, 8)
                    .padding(.vertical, 4)
                    .background(
                        FachuanColor.card.opacity(reduceTransparency ? 1 : 0.85),
                        in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: FachuanRadius.ctl).stroke(FachuanColor.border, lineWidth: 1)
                    )
                }
                if attachments.count > 3 {
                    Text("另有 \(attachments.count - 3) 个附件")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
            }
        }
    }
}
#endif

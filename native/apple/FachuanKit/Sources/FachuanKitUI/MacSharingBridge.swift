// MAC-01：微信官方共享直投 + 文件剪贴板兜底 + 系统分享选择器。
// AppKit 真实现仅在 macOS 编译；iOS 退化为 no-op（FachuanKitUI 为双端 target）。
import Foundation
#if os(macOS)
import AppKit
#elseif os(iOS)
import CoreGraphics
#endif

@MainActor
public enum MacSharingBridge {
    /// 微信 Mac 版内建共享服务标识（官方 `NSSharingService`）。
    public static let weChatServiceIdentifier = "com.tencent.xinWeChat.WeChatMacShare"

    /// 微信官方共享渠道是否可用（未安装微信时为 false）。
    public static var isWeChatAvailable: Bool {
        #if os(macOS)
        NSSharingService(named: weChatServiceName) != nil
        #else
        false
        #endif
    }

    #if os(macOS)
    public static let weChatServiceName = NSSharingService.Name(weChatServiceIdentifier)
    #endif

    /// 微信直投回退计划（纯值）：
    /// - 空数组或含非文件 URL → `.unavailable`；
    /// - 微信可用 → `.weChat`；不可用 → `.copyFallback`（写 fileURLs 到剪贴板供 ⌘V）。
    public enum WeChatFallbackPlan: Equatable, Sendable {
        case weChat
        case copyFallback
        case unavailable
    }

    /// `weChatAvailable` 可注入（默认取本机微信共享服务存在性），便于无微信环境单测三条分支。
    public static func weChatFallbackPlan(
        fileURLs: [URL],
        weChatAvailable: Bool? = nil
    ) -> WeChatFallbackPlan {
        guard !fileURLs.isEmpty, fileURLs.allSatisfy(\.isFileURL) else { return .unavailable }
        let available = weChatAvailable ?? isWeChatAvailable
        return available ? .weChat : .copyFallback
    }

    public static func canShareToWeChat(items: [Any]) -> Bool {
        #if os(macOS)
        guard !items.isEmpty else { return false }
        return NSSharingService(named: weChatServiceName)?.canPerform(withItems: items) == true
        #else
        return false
        #endif
    }

    /// 直投微信：服务不存在或无法处理时返回 false（调用方据此回退剪贴板，不弹错误）。
    @discardableResult
    public static func shareToWeChat(fileURLs: [URL]) -> Bool {
        #if os(macOS)
        let urls = fileURLs.filter(\.isFileURL)
        guard !urls.isEmpty,
              let service = NSSharingService(named: weChatServiceName),
              service.canPerform(withItems: urls) else { return false }
        service.perform(withItems: urls)
        return true
        #else
        return false
        #endif
    }

    /// 剪贴板兜底：写 fileURLs 并附 Concealed / Transient 标记（剪贴板历史工具不入库）。
    @discardableResult
    public static func copyFilesToPasteboard(_ urls: [URL]) -> Bool {
        #if os(macOS)
        let fileURLs = urls.filter(\.isFileURL)
        guard !fileURLs.isEmpty else { return false }
        let pasteboard = NSPasteboard.general
        pasteboard.clearContents()
        let items: [NSPasteboardWriting] = fileURLs.map { url in
            let item = NSPasteboardItem()
            _ = item.setString(url.absoluteString, forType: .fileURL)
            _ = item.setData(Data(), forType: NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType"))
            _ = item.setData(Data(), forType: NSPasteboard.PasteboardType("org.nspasteboard.TransientType"))
            return item
        }
        if pasteboard.writeObjects(items) { return true }
        pasteboard.clearContents()
        return pasteboard.writeObjects(fileURLs as [NSURL])
        #else
        return false
        #endif
    }

    /// 把内存文件字节写入 0700/0600 临时目录并直投微信（微信不可用或 `preferWeChat == false` 时回退剪贴板）。
    @discardableResult
    public static func deliverData(_ data: Data, filename: String, preferWeChat: Bool) -> Bool {
        #if os(macOS)
        guard !data.isEmpty, !FachuanFilePreviewAccess.isPrivacyShielded() else { return false }
        let safeName = (filename as NSString).lastPathComponent
        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent("fachuan-share-\(UUID().uuidString)", isDirectory: true)
        do {
            try FileManager.default.createDirectory(
                at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700]
            )
            let url = dir.appendingPathComponent(safeName.isEmpty ? "document.bin" : safeName)
            try data.write(to: url, options: [.atomic])
            try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
            if preferWeChat, shareToWeChat(fileURLs: [url]) { return true }
            return copyFilesToPasteboard([url])
        } catch {
            try? FileManager.default.removeItem(at: dir)
            return false
        }
        #else
        return false
        #endif
    }

    #if os(macOS)
    /// 系统分享选择器（原生兜底入口）。持有当前 picker 防止展示期间被提前释放。
    public static func presentSharingPicker(for items: [Any], relativeTo rect: NSRect, of view: NSView) {
        guard !items.isEmpty else { return }
        let picker = NSSharingServicePicker(items: items)
        activePicker = picker
        picker.show(relativeTo: rect, of: view, preferredEdge: .minY)
    }

    private static var activePicker: NSSharingServicePicker?
    #else
    /// iOS：无 AppKit 分享选择器，退化为 no-op。
    public static func presentSharingPicker(for items: [Any], relativeTo rect: CGRect, of view: AnyObject) {}
    #endif
}

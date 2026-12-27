import Foundation
#if os(macOS)
import AppKit
#elseif os(iOS)
import UIKit
#endif

/// 本机剪贴板写入桥（可注入替身，便于无 GUI 的单测钉住「复制文件本体 / 降级复制文件名」事实）。
/// 默认实现写**本机** NSPasteboard / UIPasteboard；绝不把发票文件交给远端服务器写入服务器剪贴板。
public struct MenuBarClipboardBridge: Sendable {
    public var writeFile: @MainActor @Sendable (DownloadedFolderFile) -> Bool
    public var writeText: @MainActor @Sendable (String) -> Bool

    public init(
        writeFile: @escaping @MainActor @Sendable (DownloadedFolderFile) -> Bool,
        writeText: @escaping @MainActor @Sendable (String) -> Bool
    ) {
        self.writeFile = writeFile
        self.writeText = writeText
    }

    /// 生产实现：文件先落 `MenuBarTemporaryFiles` 受管目录，再写本机系统剪贴板（file-url）。
    public static let system = MenuBarClipboardBridge(
        writeFile: { file in
            guard let url = try? MenuBarTemporaryFiles.store(file) else { return false }
            #if os(macOS)
            let pasteboard = NSPasteboard.general
            pasteboard.clearContents()
            return pasteboard.writeObjects([url as NSURL])
            #elseif os(iOS)
            UIPasteboard.general.string = file.filename
            return true
            #else
            return false
            #endif
        },
        writeText: { text in
            #if os(macOS)
            let pasteboard = NSPasteboard.general
            pasteboard.clearContents()
            return pasteboard.setString(text, forType: .string)
            #elseif os(iOS)
            UIPasteboard.general.string = text
            return true
            #else
            return false
            #endif
        }
    )

    /// 测试/无剪贴板环境替身：全部返回失败，不触碰系统剪贴板。
    public static let unavailable = MenuBarClipboardBridge(
        writeFile: { _ in false },
        writeText: { _ in false }
    )
}

/// 菜单栏工作台受管临时文件目录：下载的法院文书 / 收件箱附件先落到这里，
/// 供 QuickLook 预览或写入系统剪贴板；退出登录/切换账号时由 `AppModel` 整目录清空。
public enum MenuBarTemporaryFiles {
    public static let directoryName = "fachuan-menubar-downloads"

    public static func directoryURL() -> URL {
        FileManager.default.temporaryDirectory
            .appendingPathComponent(directoryName, isDirectory: true)
    }

    /// 安全落盘一份下载件并返回文件 URL。文件名只取末段并清除分隔符/控制字符，绝不越出受管目录。
    @discardableResult
    public static func store(_ file: DownloadedFolderFile) throws -> URL {
        let directory = directoryURL()
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let filename = sanitizedFilename(file.filename)
        let url = directory.appendingPathComponent(filename, isDirectory: false)
        try file.data.write(to: url, options: .atomic)
        return url
    }

    public static func cleanup() {
        try? FileManager.default.removeItem(at: directoryURL())
    }

    static func sanitizedFilename(_ raw: String) -> String {
        let last = (raw as NSString).lastPathComponent
        let cleaned = last
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "\\", with: "_")
            .replacingOccurrences(of: "\0", with: "")
            .replacingOccurrences(of: ":", with: "_")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if cleaned.isEmpty || cleaned == "." || cleaned == ".." {
            return "download"
        }
        return cleaned
    }
}

/// 退出前收尾钩子（AUDIT P2-8）：先同步 flush 主/副 store 草稿，再清受管临时文件；幂等。
/// 纯逻辑、可注入闭包，避免单测启动真实 `NSApplication`。
@MainActor
public final class AppTerminationHooks {
    private var ran = false

    public init() {}

    /// 是否已执行过收尾（幂等保护）。
    public var hasRun: Bool { ran }

    /// 执行退出收尾：`flush` 严格先于 `cleanup`；默认只执行一次（重复调用返回 false）。
    @discardableResult
    public func run(
        force: Bool = false,
        flush: @MainActor () -> Void,
        cleanup: @MainActor () -> Void
    ) -> Bool {
        guard !ran || force else { return false }
        ran = true
        flush()
        cleanup()
        return true
    }

    /// 测试用：重置幂等标记。
    public func resetForTesting() { ran = false }
}

/// 退出时一次性清空本应用在系统临时目录产生的导出文件（`法穿问答-*.{md,txt,json}`）。
/// 只调用现有 `SessionExportTemporaryFiles.cleanup(olderThan: 0)`，不碰任何用户文件。
@MainActor
public enum SessionExportTerminationCleanup {
    @discardableResult
    public static func runNow(directory: URL = FileManager.default.temporaryDirectory, now: Date = Date()) -> [URL] {
        SessionExportTemporaryFiles.cleanup(directory: directory, now: now, olderThan: 0)
    }
}

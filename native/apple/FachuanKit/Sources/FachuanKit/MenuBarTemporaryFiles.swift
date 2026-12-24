import Foundation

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

import Foundation
import PDFKit
import UniformTypeIdentifiers
import FachuanKit
#if os(macOS)
import AppKit
#endif

/// MAC-17：证据册工厂真实 PDF / 图片文件导入（替代旧占位空页追加）。
@MainActor
enum EvidenceBinderFileImporter {
    static let supportedTypes: [UTType] = [.pdf, .png, .jpeg, .tiff, .heic, .bmp, .gif]

    /// 弹出系统文件选择框（支持多选 PDF 与图片），按真实页数展开为 `BinderEvidenceItem`。
    static func pickEvidenceItems() -> [BinderEvidenceItem] {
        #if os(macOS)
        let panel = NSOpenPanel()
        panel.title = "选择要编入证据册的 PDF 或图片"
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = true
        panel.allowedContentTypes = supportedTypes
        guard panel.runModal() == .OK else { return [] }
        return panel.urls.compactMap { makeItem(from: $0) }
        #else
        return []
        #endif
    }

    /// 把本机文件 URL 转成 `BinderEvidenceItem`（PDF 自动拆每页；图片单页）。
    static func makeItem(from url: URL) -> BinderEvidenceItem? {
        guard let data = try? Data(contentsOf: url), !data.isEmpty else { return nil }
        let title = url.deletingPathExtension().lastPathComponent
        return makeItem(title: title.isEmpty ? url.lastPathComponent : title, filename: url.lastPathComponent, data: data)
    }

    /// 把已加载字节（如成果区当前预览的原件）转为 `BinderEvidenceItem`。
    static func makeItem(title: String, filename: String, data: Data) -> BinderEvidenceItem? {
        guard !data.isEmpty else { return nil }
        let ext = (filename as NSString).pathExtension.lowercased()
        if ext == "pdf" {
            guard let doc = PDFDocument(data: data), doc.pageCount > 0 else { return nil }
            let pages = (0..<doc.pageCount).map { BinderPage.pdf(data, pageIndex: $0) }
            return BinderEvidenceItem(title: title, source: filename, pages: pages)
        }
        return BinderEvidenceItem(title: title, source: filename, pages: [.image(data)])
    }
}

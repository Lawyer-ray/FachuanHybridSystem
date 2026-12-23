import Foundation
import Testing

/// PR-1 源码守卫：用测试钉住两条可机检的 VoiceOver 契约。
/// 1) 流式完成播报只允许 `MessageActions.streamingCompletionAnnouncement` 一个出口；
/// 2) 图标三分类落地点：被审计文件里每个 `Image(systemName:)` 必须带 `.accessibilityHidden(true)`
///    （装饰/状态图标，文字已由相邻 Text 承担）或 `.accessibilityLabel(...)`（图标本身承担语义）。
@Suite("A11y 源码守卫（PR-1）")
struct SourceGuardTests {
    /// `.../native/apple/FachuanKit/Tests/FachuanKitTests/SourceGuardTests.swift` → `.../native/apple`
    private static let appleRoot: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent() // FachuanKitTests
        .deletingLastPathComponent() // Tests
        .deletingLastPathComponent() // FachuanKit
        .deletingLastPathComponent() // apple

    private static let uiDir = "FachuanKit/Sources/FachuanKitUI"

    /// 本轮逐个审计的 11 个文件（PR-1 之前完全没有 accessibilityLabel / accessibilityHidden）。
    private static let auditedFiles = [
        "\(uiDir)/WriteConfirmView.swift",
        "\(uiDir)/MemoryNoteEditorView.swift",
        "\(uiDir)/CaseContextSheet.swift",
        "\(uiDir)/SnapshotTimelineView.swift",
        "\(uiDir)/SelectableMarkdownView.swift",
        "\(uiDir)/NativeFilePreviewView.swift",
        "\(uiDir)/MultiLanePickerView.swift",
        "\(uiDir)/EvidenceView.swift",
        "\(uiDir)/DraftPreviewView.swift",
        "\(uiDir)/BotUsageFooter.swift",
        "Apps/macOS/QuickAskPanelController.swift",
    ]

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: Self.appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    private func swiftFiles(under relativeDir: String) throws -> [String] {
        let dir = Self.appleRoot.appendingPathComponent(relativeDir)
        guard let enumerator = FileManager.default.enumerator(at: dir, includingPropertiesForKeys: nil) else {
            return []
        }
        return enumerator
            .compactMap { $0 as? URL }
            .filter { $0.pathExtension == "swift" }
            .map { $0.path }
            .sorted()
    }

    private func isRealSystemImageLine(_ line: String) -> Bool {
        // `UIImage(systemName:)` 是 UIKit 菜单/图片构造，不属于 SwiftUI Image 视图。
        line.contains("Image(systemName:") && !line.contains("UIImage(systemName:")
    }

    /// 取 `Image(systemName:)` 所在行及其紧随的 `.modifier` 链，返回链文本。
    private func modifierChain(in lines: [String], at index: Int) -> String {
        let indent = lines[index].prefix { $0 == " " || $0 == "\t" }.count
        var chain = [lines[index]]
        var cursor = index + 1
        while cursor < lines.count && cursor < index + 12 {
            let line = lines[cursor]
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            let lineIndent = line.prefix { $0 == " " || $0 == "\t" }.count
            if trimmed.isEmpty { break }
            if lineIndent < indent { break }
            if lineIndent == indent && !trimmed.hasPrefix(".") { break }
            if lineIndent > indent && !trimmed.hasPrefix(".") { break }
            chain.append(line)
            cursor += 1
        }
        return chain.joined(separator: "\n")
    }

    // MARK: - 1. VoiceOver 单一出口

    @Test("MessageRow 流式完成播报只保留 MessageActions 单一出口")
    func streamingAnnouncementHasSingleExit() throws {
        let text = try source("\(Self.uiDir)/MessageRow.swift")
        let onChangeCount = text.components(separatedBy: ".onChange(of: message.streaming)").count - 1
        #expect(onChangeCount == 1, "MessageRow 只允许一个 streaming onChange，避免重复播报")
        #expect(!text.contains("法穿已完成回复"), "内联播报文案应删除，统一走 MessageActions 纯函数")
        #expect(text.contains("MessageActions.streamingCompletionAnnouncement("))
        #expect(text.contains("AccessibilityNotification.Announcement(announcement).post()"))
    }

    // MARK: - 2. 图标三分类：每个 Image(systemName:) 要么 hidden，要么有 label

    @Test("被审计的 11 个文件：每个 Image(systemName:) 都声明 accessibilityHidden 或 accessibilityLabel")
    func auditedIconsAreClassified() throws {
        var checkedIcons = 0
        for relativePath in Self.auditedFiles {
            let text = try source(relativePath)
            let lines = text.components(separatedBy: .newlines)
            for (index, line) in lines.enumerated() where isRealSystemImageLine(line) {
                checkedIcons += 1
                let chain = modifierChain(in: lines, at: index)
                let classified = chain.contains(".accessibilityHidden(true)")
                    || chain.contains(".accessibilityLabel(")
                #expect(
                    classified,
                    "\(relativePath):\(index + 1) 图标缺少 accessibilityHidden(true) 或 accessibilityLabel：\(line.trimmingCharacters(in: .whitespaces))"
                )
            }
        }
        #expect(checkedIcons >= 13, "11 个文件至少应覆盖 13 处 SwiftUI 图标（SelectableMarkdownView 为 UIAction 豁免）")
    }

    @Test("SelectableMarkdownView 的 UIAction 图标由 title 提供可读名称")
    func uiactionImageUsesTitleAsLabel() throws {
        let text = try source("\(Self.uiDir)/SelectableMarkdownView.swift")
        #expect(text.contains("UIAction(title: \"引用到输入框\", image: UIImage(systemName:"))
    }

    @Test("MultiLanePickerView 隐藏勾选图标后仍用 isSelected trait 表达选中态")
    func multiLaneKeepsSelectedTrait() throws {
        let text = try source("\(Self.uiDir)/MultiLanePickerView.swift")
        #expect(text.contains(".accessibilityAddTraits(row.isSelected ? [.isSelected] : [])"))
    }

    // MARK: - 3. 棘轮：不允许再出现「整文件零无障碍修饰」的图标文件

    @Test("FachuanKitUI 与 Apps/macOS 不再存在含 Image(systemName:) 却零无障碍修饰的文件")
    func noNewIconFileWithoutAccessibilityModifiers() throws {
        var offenders: [String] = []
        for dir in [Self.uiDir, "Apps/macOS"] {
            for path in try swiftFiles(under: dir) {
                let text = try String(contentsOfFile: path, encoding: .utf8)
                let lines = text.components(separatedBy: .newlines)
                guard lines.contains(where: isRealSystemImageLine) else { continue }
                let hasAnyModifier = text.contains(".accessibilityHidden(true)")
                    || text.contains(".accessibilityLabel(")
                if !hasAnyModifier {
                    offenders.append(URL(fileURLWithPath: path).lastPathComponent)
                }
            }
        }
        #expect(offenders.isEmpty, "以下文件含图标但没有任何无障碍修饰：\(offenders.joined(separator: ", "))")
    }
}

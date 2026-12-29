// MAC-08：Markdown 表格卡 / 代码卡转发到专业法律渲染块
// （LegalTableView / LPRCalculatorCardView / LegalDiagramCardView）。
// 解析失败回退原普通代码块；导出与另存均做隐私锁同源阻断；AppKit 仅在 macOS 编译。
import Foundation
import SwiftUI
import FachuanKit
#if os(macOS)
import AppKit
#endif

// MARK: - 块分支转发（MarkdownContentView.swift 仅 1 行调用）

extension EquatableMarkdownBlockView {
    /// `.table` 分支转发：保留 `[Kn]` 行内渲染能力，顶栏接入 `.xlsx` 导出。
    func legalTableBlock(header: [String], rows: [[String]]) -> some View {
        LegalMarkdownTableView(
            header: header,
            rows: rows,
            streaming: streaming,
            inline: { renderCache.inlineAttributed($0, knownCitations: knownCitations) }
        )
    }

    /// `.code` 分支转发：`fachuan-lpr` / `fachuan-timeline` / `fachuan-relations` 渲染专业卡片，
    /// 其他语言或内容解析失败回退原普通代码块（带右键菜单）。
    func legalCodeBlock(language: String, content: String) -> some View {
        LegalMarkdownCodeBlockView(
            language: language,
            content: content,
            streaming: streaming,
            renderCache: renderCache,
            textScale: textScale,
            onCitationTap: onCitationTap
        )
    }
}

// MARK: - 纯值解析与文件名

enum LegalMarkdownExport {
    static let suggestedTableFileName = "表格导出.xlsx"
    private static let scriptExtensions: [String: String] = [
        "swift": "swift", "python": "py", "py": "py", "javascript": "js", "js": "js",
        "typescript": "ts", "ts": "ts", "json": "json", "bash": "sh", "sh": "sh",
        "shell": "sh", "zsh": "zsh", "sql": "sql", "html": "html", "css": "css",
        "xml": "xml", "yaml": "yml", "yml": "yml", "markdown": "md", "md": "md",
    ]

    static func scriptFileName(language: String) -> String {
        let token = language.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return "代码块.\(scriptExtensions[token] ?? "txt")"
    }
}

enum LegalMarkdownBlockParser {
    enum SpecialBlock {
        case lpr(LPRCalculatorSeed)
        case timeline(LegalTimeline)
        case relations(LegalRelationGraph)
        case plain
    }

    /// 语言标识取围栏首 token（忽略大小写）；解析不出结构化内容时统一回退 `.plain`。
    static func specialBlock(language: String, content: String) -> SpecialBlock {
        let token = language
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .split(whereSeparator: { $0 == " " || $0 == "\t" })
            .first
            .map(String.init)?
            .lowercased() ?? ""
        switch token {
        case "fachuan-lpr":
            guard let seed = parseLPRSeed(content) else { return .plain }
            return .lpr(seed)
        case "fachuan-timeline":
            guard let timeline = LegalDiagramParser.parseTimeline(content) else { return .plain }
            return .timeline(timeline)
        case "fachuan-relations":
            guard let graph = LegalDiagramParser.parseRelations(content) else { return .plain }
            return .relations(graph)
        default:
            return .plain
        }
    }

    /// `LPRCalculatorSeed.parse` 对非法 JSON 会静默回退默认种子；这里先验证可解码，坏块才能回退普通代码块。
    static func parseLPRSeed(_ content: String) -> LPRCalculatorSeed? {
        let trimmed = content.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, let data = trimmed.data(using: .utf8),
              (try? JSONDecoder().decode(LPRCalculateRequest.self, from: data)) != nil else { return nil }
        return LPRCalculatorSeed.parse(trimmed)
    }
}

// MARK: - 导出落盘（macOS 系统存盘面板 / iOS 系统分享）

@MainActor
private func fachuanSaveLegalExport(_ data: Data, suggestedName: String) -> String? {
    #if os(macOS)
    let panel = NSSavePanel()
    panel.nameFieldStringValue = suggestedName
    panel.canCreateDirectories = true
    guard panel.runModal() == .OK, let url = panel.url else { return nil }
    do {
        try data.write(to: url, options: .atomic)
        return url.lastPathComponent
    } catch {
        return nil
    }
    #else
    return fachuanSaveData(data, suggestedName: suggestedName)
    #endif
}

// MARK: - 表格卡（LegalTableView）

struct LegalMarkdownTableView: View {
    let header: [String]
    let rows: [[String]]
    let streaming: Bool
    let inline: (String) -> AttributedString
    @Environment(\.fachuanPrivacyShielded) private var environmentPrivacyShielded

    var body: some View {
        let privacyBlocked = environmentPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
        let exportAction: (() -> Void)? = privacyBlocked ? nil : {
            let data = XLSXExporter.fromMarkdownTable(header: header, rows: rows)
            _ = fachuanSaveLegalExport(data, suggestedName: LegalMarkdownExport.suggestedTableFileName)
        }
        LegalTableView(
            header: header,
            rows: rows,
            streaming: streaming,
            inline: inline,
            onExportXLSX: exportAction
        )
    }
}

// MARK: - 代码卡（LPR 验算 / 时间轴 / 关系图 / 普通代码块）

struct LegalMarkdownCodeBlockView: View {
    let language: String
    let content: String
    let streaming: Bool
    let renderCache: MarkdownRenderCache
    let textScale: CGFloat
    let onCitationTap: ((Int) -> Void)?
    @Environment(\.fachuanPrivacyShielded) private var environmentPrivacyShielded
    @State private var copied = false
    @State private var copyResetTask: Task<Void, Never>?

    var body: some View {
        let privacyBlocked = environmentPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
        switch LegalMarkdownBlockParser.specialBlock(language: language, content: content) {
        case .lpr(let seed):
            LPRLiveCalculatorCardHost(
                seed: seed,
                privacyBlocked: privacyBlocked,
                onExportXLSX: { data in
                    guard !privacyBlocked else { return }
                    _ = fachuanSaveLegalExport(data, suggestedName: LPRInterestExport.suggestedFileName)
                }
            )
        case .timeline(let timeline):
            diagramCard(kind: .timeline(timeline), privacyBlocked: privacyBlocked)
        case .relations(let graph):
            diagramCard(kind: .relations(graph), privacyBlocked: privacyBlocked)
        case .plain:
            plainCodeBlock(privacyBlocked: privacyBlocked)
        }
    }

    @MainActor
    private func diagramCard(kind: LegalDiagramKind, privacyBlocked: Bool) -> some View {
        LegalDiagramCardView(
            kind: kind,
            onCitationTap: onCitationTap,
            onExport: { payload in
                guard !privacyBlocked else { return }
                _ = fachuanSaveLegalExport(payload.data, suggestedName: payload.suggestedName)
            }
        )
    }

    @MainActor
    private func plainCodeBlock(privacyBlocked: Bool) -> some View {
        let capabilities = ContextMenuCapabilities(
            isLoggedIn: true,
            isStreaming: streaming,
            isPrivacyShielded: privacyBlocked
        )
        let host = highlightedAttributed()
        let pieces = LongCodeBlockView.pieces(of: host, code: content)
        return VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            HStack(spacing: FachuanSpacing.sm) {
                if !language.isEmpty {
                    Text(language)
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
                Spacer(minLength: 0)
                Button(copied ? "已复制" : "复制") {
                    guard !privacyBlocked else { return }
                    fachuanCopy(content)
                    copied = true
                    copyResetTask?.cancel()
                    copyResetTask = Task { @MainActor in
                        try? await Task.sleep(for: .seconds(1.5))
                        guard !Task.isCancelled else { return }
                        copied = false
                    }
                }
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .buttonStyle(.plain)
                .accessibilityLabel("复制代码")
            }
            LongCodeBlockView(
                pieces: pieces,
                lineCount: MarkdownCodeLayout.lineCount(content),
                wraps: MarkdownCodeLayout.wraps(code: content, language: language),
                streaming: streaming,
                collapsible: MarkdownCodeLayout.shouldCollapse(content)
            )
        }
        .padding(FachuanSpacing.md)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .fachuanCodeBlockContextMenu(
            code: content,
            canSaveAsScript: true,
            capabilities: capabilities
        ) { action in
            handleCodeMenu(action, privacyBlocked: privacyBlocked)
        }
        .onDisappear {
            copyResetTask?.cancel()
            copyResetTask = nil
        }
    }

    /// 流式或超长（>20k 字符）不高亮：用空语言走缓存得到纯等宽文本（保留 textScale 缩放）；
    /// 非流式且不超长才用真语言 tokenize。
    @MainActor
    private func highlightedAttributed() -> AttributedString {
        let allowHighlight = MarkdownCodeLayout.shouldHighlight(
            code: content,
            language: language,
            streaming: streaming
        )
        return renderCache.highlightedCode(
            content,
            language: allowHighlight ? language : "",
            textScale: textScale
        )
    }

    @MainActor
    private func handleCodeMenu(_ action: String, privacyBlocked: Bool) {
        guard !privacyBlocked else { return }
        switch action {
        case "code.copy":
            fachuanCopy(content)
        case "code.saveAsScript":
            let data = Data(content.utf8)
            _ = fachuanSaveLegalExport(
                data,
                suggestedName: LegalMarkdownExport.scriptFileName(language: language)
            )
        default:
            break
        }
    }
}

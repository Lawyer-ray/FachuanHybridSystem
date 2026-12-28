import Foundation
import SwiftUI
import FachuanKit
#if os(macOS)
import AppKit
#endif

// MARK: - SkillDraft 纯值

public struct SkillValidationIssue: Equatable, Sendable, Identifiable {
    public let field: String
    public let message: String
    public var id: String { "\(field):\(message)" }
    public init(field: String, message: String) {
        self.field = field
        self.message = message
    }
}

/// MAC-06：Skill Markdown 编辑器草稿（对齐 `/api/v1/agent/skills` 契约；规则同
/// `backend/apps/agent/services/skills/validation.py`，最终以服务端 422 为准）。
public struct SkillDraft: Codable, Equatable, Sendable, Identifiable {
    public static let maxTitleLength = 64
    public static let maxDescriptionLength = 400
    public static let maxBodyBytes = 32 * 1024
    public static let allowedScopes = ["lawyer", "team", "law_firm"]
    /// 前端内置命令与已知内置技能名（服务端 `RESERVED_COMMANDS ∪ builtin_names()` 的客户端预检）。
    public static let reservedNames: Set<String> = [
        "compact", "help", "skill", "model", "clear", "new", "status", "review", "manage-skills",
        "deadline-queries", "list-projection", "materials-parsing", "web-research",
        "contract-review", "case-brief",
    ]

    public var key: String?
    public var name: String
    public var title: String
    public var description: String
    public var body: String
    public var scope: String
    public var version: Int
    public var reviewStatus: String

    public var id: String { key ?? "new-skill" }
    public var isEditingExisting: Bool { key != nil }

    public init(
        key: String? = nil, name: String = "", title: String = "", description: String = "",
        body: String = "", scope: String = "lawyer", version: Int = 0, reviewStatus: String = "none"
    ) {
        self.key = key
        self.name = name
        self.title = title
        self.description = description
        self.body = body
        self.scope = scope
        self.version = version
        self.reviewStatus = reviewStatus
    }

    public init(from skill: SkillOut, body: String) {
        self.init(
            key: skill.key, name: skill.name, title: skill.title, description: skill.description,
            body: body, scope: skill.scope, version: skill.version, reviewStatus: skill.reviewStatus
        )
    }

    /// 与 `SkillInstallSheet` 一致的提交前归一化：slug 收紧、描述折成单行、正文统一换行并去 BOM。
    public var normalized: SkillDraft {
        var copy = self
        copy.key = key?.trimmingCharacters(in: .whitespacesAndNewlines)
        copy.name = SkillMarkdownParser.sanitizeSlug(name)
        copy.title = title.trimmingCharacters(in: .whitespacesAndNewlines)
        copy.description = description
            .replacingOccurrences(of: "\u{FEFF}", with: "")
            .split(whereSeparator: { $0.isNewline || $0 == "\t" })
            .joined(separator: " ")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        copy.body = body
            .replacingOccurrences(of: "\u{FEFF}", with: "")
            .replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\r", with: "\n")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let normalizedScope = scope.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        copy.scope = Self.allowedScopes.contains(normalizedScope) ? normalizedScope : "lawyer"
        return copy
    }

    /// 名称是否已是规范 slug：小写字母/数字/连字符，首尾非连字符、无连续连字符、1–64 位。
    public static func isValidSlug(_ value: String) -> Bool {
        !value.isEmpty && value.count <= 64 && SkillMarkdownParser.sanitizeSlug(value) == value
    }

    public var bodyByteCount: Int { normalized.body.utf8.count }

    public var validationIssues: [SkillValidationIssue] {
        let clean = normalized
        var issues: [SkillValidationIssue] = []
        if clean.name.isEmpty {
            issues.append(.init(field: "name", message: "技能名不能为空"))
        } else if Self.reservedNames.contains(clean.name) {
            issues.append(.init(field: "name", message: "「\(clean.name)」是保留名，请换一个"))
        }
        let rawScope = scope.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if !rawScope.isEmpty, !Self.allowedScopes.contains(rawScope) {
            issues.append(.init(field: "scope", message: "只支持个人、团队或所内作用域"))
        }
        if clean.title.isEmpty { issues.append(.init(field: "title", message: "显示名不能为空")) } else if clean.title.count > Self.maxTitleLength { issues.append(.init(field: "title", message: "显示名不能超过 \(Self.maxTitleLength) 字")) }
        if description.contains(where: { $0 == "\n" || $0 == "\r" }) {
            issues.append(.init(field: "description", message: "描述必须是单行（会写进系统提示）"))
        }
        if clean.description.isEmpty { issues.append(.init(field: "description", message: "描述不能为空（它决定 AI 什么时候用这个技能）")) } else if clean.description.count > Self.maxDescriptionLength { issues.append(.init(field: "description", message: "描述不能超过 \(Self.maxDescriptionLength) 字")) }
        if clean.body.isEmpty { issues.append(.init(field: "body", message: "正文不能为空")) } else if clean.body.utf8.count > Self.maxBodyBytes { issues.append(.init(field: "body", message: "正文不能超过 \(Self.maxBodyBytes / 1024) KB")) }
        return issues
    }

    public var canSave: Bool { validationIssues.isEmpty }
}

// MARK: - SkillEditorSheet

/// MAC-06：原生 Skill Markdown 编辑器（行号等宽编辑 + GFM 预览）。
/// `onSave` 对接技能保存/提审接口，服务端返回的 PII / 安全闸门错误经 `errorMessage` 展示。
public struct SkillEditorSheet: View {
    private enum PreviewMode: String, CaseIterable, Identifiable {
        case edit, preview
        var id: String { rawValue }
    }

    @State private var draft: SkillDraft
    @State private var mode: PreviewMode = .edit
    @State private var isSaving = false
    @State private var errorMessage: String?
    public let onSave: @MainActor (SkillDraft) async throws -> Void
    public let onCancel: (() -> Void)?
    @Environment(\.dismiss) private var dismiss

    public init(
        draft: SkillDraft = SkillDraft(),
        onSave: @escaping @MainActor (SkillDraft) async throws -> Void,
        onCancel: (() -> Void)? = nil
    ) {
        _draft = State(initialValue: draft)
        self.onSave = onSave
        self.onCancel = onCancel
    }

    private var slugPreview: String { draft.normalized.name }
    private var issues: [SkillValidationIssue] { draft.validationIssues }
    public var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            divider
            ScrollView {
                VStack(alignment: .leading, spacing: FachuanSpacing.lg) {
                    if let errorMessage { errorBanner(errorMessage) }
                    HStack(alignment: .top, spacing: FachuanSpacing.md) {
                        titleField
                        nameField
                    }
                    descriptionField
                    bodySection
                    if !issues.isEmpty { issueList }
                }
                .padding(FachuanSpacing.xl)
            }
            divider
            footer
        }
        .background(FachuanColor.background)
        #if os(macOS)
        .frame(width: 720, height: 680)
        #endif
    }
    private var header: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            Text(draft.isEditingExisting ? "编辑技能" : "新建技能")
                .font(FachuanType.title).foregroundStyle(FachuanColor.foreground)
            Text("填写触发说明与 Markdown 操作规程，保存后可在对话中用 /skill:\(slugPreview.isEmpty ? "名称" : slugPreview) 调用。")
                .font(FachuanType.small).foregroundStyle(FachuanColor.mutedForeground)
        }
        .padding(.horizontal, FachuanSpacing.xl).padding(.top, FachuanSpacing.lg).padding(.bottom, FachuanSpacing.md)
    }
    private var divider: some View {
        Rectangle().fill(FachuanColor.borderLight).frame(height: 0.75)
    }
    private func errorBanner(_ message: String) -> some View {
        HStack(alignment: .top, spacing: FachuanSpacing.sm) {
            Image(systemName: "exclamationmark.triangle.fill")
                .font(FachuanType.small).accessibilityHidden(true)
            Text(message).font(FachuanType.small).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .foregroundStyle(FachuanColor.statusRedFg).padding(FachuanSpacing.sm)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.statusRedBg, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
        .accessibilityIdentifier("skillEditor.error")
    }
    private var titleField: some View {
        fieldBlock(label: "显示名称", hint: "最多 \(SkillDraft.maxTitleLength) 字") {
            TextField("例如：并购尽调清单审查", text: $draft.title)
                .modifier(SkillFieldStyle())
                .disabled(isSaving)
                .accessibilityIdentifier("skillEditor.title")
        }
    }
    private var nameField: some View {
        fieldBlock(label: "命令标识", hint: slugPreview.isEmpty ? "小写字母、数字和连字符" : "调用命令：/skill:\(slugPreview)") {
            TextField("例如：ma-dd-review", text: $draft.name)
                .modifier(SkillFieldStyle(monospaced: true))
                .disabled(draft.isEditingExisting || isSaving)
                .accessibilityIdentifier("skillEditor.name")
        }
    }
    private var descriptionField: some View {
        fieldBlock(label: "触发说明（单行）", hint: "决定 AI 在什么场景自动启用该技能") {
            TextField("例如：审查并购交易尽调清单与风险披露事项时使用", text: $draft.description)
                .modifier(SkillFieldStyle())
                .disabled(isSaving)
                .accessibilityIdentifier("skillEditor.description")
        }
    }
    private var bodySection: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            HStack(alignment: .center, spacing: FachuanSpacing.sm) {
                Text("技能正文（Markdown）")
                    .font(FachuanType.small.weight(.medium)).foregroundStyle(FachuanColor.foreground)
                Spacer(minLength: 0)
                Text("\(draft.bodyByteCount) / \(SkillDraft.maxBodyBytes) 字节")
                    .font(FachuanType.micro).foregroundStyle(FachuanColor.mutedForeground).monospacedDigit()
                Picker("编辑视图", selection: $mode) {
                    Text("编辑").tag(PreviewMode.edit)
                    Text("预览").tag(PreviewMode.preview)
                }
                .pickerStyle(.segmented).labelsHidden().frame(width: 136)
                .accessibilityIdentifier("skillEditor.mode")
            }
            Group {
                switch mode {
                case .edit:
                    LineNumberedMarkdownEditor(text: $draft.body)
                        .accessibilityIdentifier("skillEditor.body")
                case .preview:
                    MarkdownContentView(text: draft.normalized.body, streaming: false)
                        .padding(FachuanSpacing.md).frame(maxWidth: .infinity, alignment: .leading)
                        .accessibilityIdentifier("skillEditor.preview")
                }
            }
            .frame(minHeight: 280, maxHeight: 320)
            .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
            .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card).stroke(FachuanColor.border, lineWidth: 0.75))
            .clipShape(RoundedRectangle(cornerRadius: FachuanRadius.card))
        }
    }
    private var issueList: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            ForEach(issues) { issue in
                HStack(alignment: .top, spacing: FachuanSpacing.xs) {
                    Image(systemName: "exclamationmark.circle.fill")
                        .font(FachuanType.micro).accessibilityHidden(true)
                    Text(issue.message).font(FachuanType.micro).fixedSize(horizontal: false, vertical: true)
                }
                .foregroundStyle(FachuanColor.statusRedFg)
            }
        }
        .accessibilityIdentifier("skillEditor.issues")
    }
    private var footer: some View {
        HStack(spacing: FachuanSpacing.sm) {
            Button("取消") {
                if let onCancel { onCancel() } else { dismiss() }
            }
            .keyboardShortcut(.cancelAction).disabled(isSaving)
            Spacer(minLength: 0)
            Button {
                submit()
            } label: {
                HStack(spacing: FachuanSpacing.xs) {
                    if isSaving { ProgressView().controlSize(.mini) }
                    Text(isSaving ? "保存中…" : "保存")
                }
            }
            .buttonStyle(.borderedProminent)
            .disabled(isSaving || !draft.canSave)
            .accessibilityIdentifier("skillEditor.save")
        }
        .padding(.horizontal, FachuanSpacing.xl).padding(.vertical, FachuanSpacing.md)
    }
    private func fieldBlock<Content: View>(
        label: String, hint: String, @ViewBuilder content: () -> Content
    ) -> some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            HStack(alignment: .firstTextBaseline) {
                Text(label).font(FachuanType.small.weight(.medium)).foregroundStyle(FachuanColor.foreground)
                Spacer(minLength: 0)
                Text(hint).font(FachuanType.micro).foregroundStyle(FachuanColor.mutedForeground).lineLimit(1)
            }
            content()
        }
    }
    private func submit() {
        let payload = draft.normalized
        guard payload.canSave, !isSaving else { return }
        errorMessage = nil
        isSaving = true
        Task { @MainActor in
            do {
                try await onSave(payload)
                dismiss()
            } catch {
                errorMessage = error.localizedDescription
                isSaving = false
            }
        }
    }
}

private struct SkillFieldStyle: ViewModifier {
    var monospaced = false
    func body(content: Content) -> some View {
        content
            .textFieldStyle(.plain)
            .font(monospaced ? FachuanType.font(.body, design: .monospaced) : FachuanType.body)
            .foregroundStyle(FachuanColor.foreground)
            .padding(.horizontal, FachuanSpacing.sm).frame(height: 32)
            .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
            .overlay(RoundedRectangle(cornerRadius: FachuanRadius.ctl).strokeBorder(FachuanColor.border, lineWidth: 0.75))
    }
}

// MARK: - 行号等宽编辑器（macOS AppKit / iOS 轻量回落）

#if os(macOS)
private struct LineNumberedMarkdownEditor: NSViewRepresentable {
    @Binding var text: String

    func makeCoordinator() -> Coordinator { Coordinator(text: $text) }

    func makeNSView(context: Context) -> NSScrollView {
        let scrollView = NSScrollView()
        scrollView.hasVerticalScroller = true
        scrollView.hasHorizontalScroller = false
        scrollView.autohidesScrollers = true
        scrollView.borderType = .noBorder
        scrollView.drawsBackground = false
        let contentSize = scrollView.contentSize
        let textView = NSTextView(frame: NSRect(origin: .zero, size: contentSize))
        textView.isRichText = false
        textView.isEditable = true
        textView.isSelectable = true
        textView.isVerticallyResizable = true
        textView.isHorizontallyResizable = false
        textView.autoresizingMask = [.width]
        textView.minSize = NSSize(width: 0, height: contentSize.height)
        textView.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        textView.textContainer?.containerSize = NSSize(width: contentSize.width, height: CGFloat.greatestFiniteMagnitude)
        textView.textContainer?.widthTracksTextView = true
        textView.font = NSFont.monospacedSystemFont(ofSize: FachuanType.scaledSize(.body), weight: .regular)
        textView.drawsBackground = false
        textView.textColor = NSColor(FachuanColor.foreground)
        textView.insertionPointColor = NSColor(FachuanColor.foreground)
        textView.textContainerInset = NSSize(width: 10, height: 8)
        textView.isAutomaticQuoteSubstitutionEnabled = false
        textView.isAutomaticDashSubstitutionEnabled = false
        textView.isAutomaticTextReplacementEnabled = false
        textView.isAutomaticSpellingCorrectionEnabled = false
        textView.delegate = context.coordinator
        textView.string = text
        scrollView.documentView = textView
        let ruler = LineNumberRulerView(scrollView: scrollView, textView: textView)
        scrollView.verticalRulerView = ruler
        scrollView.hasVerticalRuler = true
        scrollView.rulersVisible = true
        context.coordinator.textView = textView
        context.coordinator.ruler = ruler
        return scrollView
    }

    func updateNSView(_ scrollView: NSScrollView, context: Context) {
        context.coordinator.text = $text
        guard let textView = context.coordinator.textView else { return }
        if textView.string != text { textView.string = text }
        context.coordinator.ruler?.needsDisplay = true
    }

    @MainActor
    final class Coordinator: NSObject, NSTextViewDelegate {
        var text: Binding<String>
        weak var textView: NSTextView?
        weak var ruler: LineNumberRulerView?

        init(text: Binding<String>) { self.text = text }

        func textDidChange(_ notification: Notification) {
            guard let textView = notification.object as? NSTextView else { return }
            if text.wrappedValue != textView.string { text.wrappedValue = textView.string }
            ruler?.needsDisplay = true
        }
    }
}

@MainActor
private final class LineNumberRulerView: NSRulerView {
    private weak var textView: NSTextView?
    private static let ruleWidth: CGFloat = 40

    init(scrollView: NSScrollView, textView: NSTextView) {
        self.textView = textView
        super.init(scrollView: scrollView, orientation: .verticalRuler)
        clientView = textView
        ruleThickness = Self.ruleWidth
        scrollView.contentView.postsBoundsChangedNotifications = true
        NotificationCenter.default.addObserver(
            self, selector: #selector(scrollDidChange(_:)), name: NSView.boundsDidChangeNotification, object: scrollView.contentView
        )
    }

    required init(coder: NSCoder) { fatalError("LineNumberRulerView 仅程序化创建") }

    @objc private func scrollDidChange(_ notification: Notification) { needsDisplay = true }

    override func drawHashMarksAndLabels(in rect: NSRect) {
        guard let textView, let layoutManager = textView.layoutManager,
              let textContainer = textView.textContainer else { return }
        NSColor(FachuanColor.card).setFill()
        rect.fill()
        let visibleRect = scrollView?.contentView.bounds ?? bounds
        let textInset = textView.textContainerInset
        let relativePoint = convert(NSPoint.zero, from: textView)
        let nsString = textView.string as NSString
        var lineStarts: [Int] = [0]
        if nsString.length > 0 {
            for index in 0..<nsString.length where nsString.character(at: index) == 10 {
                lineStarts.append(index + 1)
            }
        }
        let attributes: [NSAttributedString.Key: Any] = [
            .font: NSFont.monospacedDigitSystemFont(ofSize: max(10, FachuanType.scaledSize(.meta)), weight: .regular),
            .foregroundColor: NSColor(FachuanColor.mutedForeground),
        ]
        let visibleGlyphs = layoutManager.glyphRange(forBoundingRect: visibleRect, in: textContainer)
        var glyphIndex = visibleGlyphs.location
        while glyphIndex < NSMaxRange(visibleGlyphs) {
            var effective = NSRange()
            let lineRect = layoutManager.lineFragmentRect(forGlyphAt: glyphIndex, effectiveRange: &effective)
            let next = NSMaxRange(effective)
            guard next > glyphIndex else { break }
            let charIndex = layoutManager.characterIndexForGlyph(at: glyphIndex)
            if let lineNumber = Self.lineNumber(at: charIndex, lineStarts: lineStarts) {
                let label = "\(lineNumber)" as NSString
                let size = label.size(withAttributes: attributes)
                let y = relativePoint.y + lineRect.minY + textInset.height
                label.draw(at: NSPoint(x: Self.ruleWidth - size.width - 8, y: y), withAttributes: attributes)
            }
            glyphIndex = next
        }
    }

    private static func lineNumber(at charIndex: Int, lineStarts: [Int]) -> Int? {
        var low = 0, high = lineStarts.count
        while low < high {
            let mid = (low + high) / 2
            if lineStarts[mid] < charIndex { low = mid + 1 } else { high = mid }
        }
        return low < lineStarts.count && lineStarts[low] == charIndex ? low + 1 : nil
    }
}
#else
private struct LineNumberedMarkdownEditor: View {
    @Binding var text: String

    var body: some View {
        HStack(alignment: .top, spacing: 0) {
            Text(lineNumbers)
                .font(FachuanType.font(.meta, design: .monospaced))
                .foregroundStyle(FachuanColor.mutedForeground)
                .multilineTextAlignment(.trailing)
                .padding(.vertical, FachuanSpacing.sm)
                .padding(.horizontal, FachuanSpacing.xs)
            TextEditor(text: $text)
                .font(FachuanType.font(.body, design: .monospaced))
                .scrollContentBackground(.hidden)
                .padding(FachuanSpacing.xs)
        }
    }

    private var lineNumbers: String {
        (1...max(1, text.components(separatedBy: "\n").count)).map(String.init).joined(separator: "\n")
    }
}
#endif

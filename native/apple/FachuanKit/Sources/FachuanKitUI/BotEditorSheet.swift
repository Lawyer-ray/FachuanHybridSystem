import Foundation
import SwiftUI
import FachuanKit

// MARK: - BotDraft 纯值

public struct BotValidationIssue: Equatable, Sendable, Identifiable {
    public let field: String
    public let message: String

    public var id: String { "\(field):\(message)" }

    public init(field: String, message: String) {
        self.field = field
        self.message = message
    }
}

/// MAC-06：原生轻量 Bot 编辑器草稿（与后端 `/api/v1/agent/bots` 的 `BotIn` 同口径）。
/// 校验规则对齐 `backend/apps/agent/services/bot_service.py` 与 `AgentBot` 字段长度。
public struct BotDraft: Codable, Equatable, Sendable, Identifiable {
    public static let maxNameLength = 60
    public static let maxModelLength = 100
    public static let maxAgentKindLength = 32
    public static let maxInstructionsLength = 4000
    public static let maxSkills = 12
    public static let allowedScopeOrigins = ["global", "contract", "case"]
    public static let allowedApprovalTiers = ["ask_all", "ask_risky", "observe_only"]
    public static let defaultAgentKind = "pi"
    public static let defaultScopeOrigin = "global"
    public static let defaultApprovalTier = "ask_risky"

    public var botId: String?
    public var name: String
    public var model: String
    public var agentKind: String
    public var scopeOrigin: String
    public var scopeRefId: Int?
    public var scopeTitle: String
    public var instructions: String
    public var approvalTier: String
    public var skills: [String]
    public var isBuiltin: Bool

    public var id: String { botId ?? "new-bot" }

    public init(
        botId: String? = nil,
        name: String = "",
        model: String = "",
        agentKind: String = BotDraft.defaultAgentKind,
        scopeOrigin: String = BotDraft.defaultScopeOrigin,
        scopeRefId: Int? = nil,
        scopeTitle: String = "",
        instructions: String = "",
        approvalTier: String = BotDraft.defaultApprovalTier,
        skills: [String] = [],
        isBuiltin: Bool = false
    ) {
        self.botId = botId
        self.name = name
        self.model = model
        self.agentKind = agentKind
        self.scopeOrigin = scopeOrigin
        self.scopeRefId = scopeRefId
        self.scopeTitle = scopeTitle
        self.instructions = instructions
        self.approvalTier = approvalTier
        self.skills = skills
        self.isBuiltin = isBuiltin
    }

    public init(from summary: AgentBotSummary) {
        self.init(
            botId: summary.botId,
            name: summary.name,
            model: summary.model,
            agentKind: summary.agentKind.isEmpty ? Self.defaultAgentKind : summary.agentKind,
            scopeOrigin: summary.scopeOrigin.isEmpty ? Self.defaultScopeOrigin : summary.scopeOrigin,
            scopeRefId: summary.scopeRefId,
            scopeTitle: summary.scopeTitle,
            instructions: summary.instructions,
            approvalTier: summary.approvalTier.isEmpty ? Self.defaultApprovalTier : summary.approvalTier,
            skills: summary.skills,
            isBuiltin: summary.isBuiltin
        )
    }

    /// 提交前的无争议收敛：去首尾空白、统一换行、技能去重、空枚举回落默认值。
    /// 未知的非空枚举值不在这里悄悄改写，留给 `validationIssues` 明确报错。
    public var normalized: BotDraft {
        var copy = self
        copy.botId = botId?.trimmingCharacters(in: .whitespacesAndNewlines)
        copy.name = name.trimmingCharacters(in: .whitespacesAndNewlines)
        copy.model = model.trimmingCharacters(in: .whitespacesAndNewlines)
        let kind = agentKind.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        copy.agentKind = kind.isEmpty ? Self.defaultAgentKind : kind
        let origin = scopeOrigin.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        copy.scopeOrigin = origin.isEmpty ? Self.defaultScopeOrigin : origin
        let tier = approvalTier.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        copy.approvalTier = tier.isEmpty ? Self.defaultApprovalTier : tier
        copy.scopeTitle = scopeTitle.trimmingCharacters(in: .whitespacesAndNewlines)
        copy.instructions = instructions
            .replacingOccurrences(of: "\u{FEFF}", with: "")
            .replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\r", with: "\n")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        var seen = Set<String>()
        copy.skills = skills.compactMap { raw in
            let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty, seen.insert(trimmed).inserted else { return nil }
            return trimmed
        }
        if copy.skills.count > Self.maxSkills {
            copy.skills = Array(copy.skills.prefix(Self.maxSkills))
        }
        return copy
    }

    public var validationIssues: [BotValidationIssue] {
        let clean = normalized
        var issues: [BotValidationIssue] = []
        if clean.name.isEmpty {
            issues.append(BotValidationIssue(field: "name", message: "Bot 名称不能为空"))
        } else if clean.name.count > Self.maxNameLength {
            issues.append(BotValidationIssue(field: "name", message: "Bot 名称不能超过 \(Self.maxNameLength) 字"))
        }
        if !Self.allowedScopeOrigins.contains(clean.scopeOrigin) {
            issues.append(BotValidationIssue(field: "scope_origin", message: "适用范围只能是全局、项目或案件"))
        } else if clean.scopeOrigin == "global" {
            if clean.scopeRefId != nil {
                issues.append(BotValidationIssue(field: "scope_ref_id", message: "全局 Bot 不能指定案件或项目"))
            }
        } else if let refId = clean.scopeRefId {
            if refId <= 0 {
                issues.append(BotValidationIssue(field: "scope_ref_id", message: "范围 id 必须大于 0"))
            }
        } else {
            issues.append(BotValidationIssue(field: "scope_ref_id", message: "案件或项目 Bot 必须指定范围 id"))
        }
        if clean.agentKind.isEmpty || clean.agentKind.count > Self.maxAgentKindLength {
            issues.append(BotValidationIssue(field: "agent_kind", message: "后端标识不能为空且不能超过 \(Self.maxAgentKindLength) 字"))
        }
        if !Self.allowedApprovalTiers.contains(clean.approvalTier) {
            issues.append(BotValidationIssue(field: "approval_tier", message: "未知的审批档位"))
        }
        if clean.model.count > Self.maxModelLength {
            issues.append(BotValidationIssue(field: "model", message: "模型名不能超过 \(Self.maxModelLength) 字"))
        }
        if clean.instructions.count > Self.maxInstructionsLength {
            issues.append(BotValidationIssue(field: "instructions", message: "附加指令不能超过 \(Self.maxInstructionsLength) 字"))
        }
        return issues
    }

    public var canSave: Bool { validationIssues.isEmpty }

    public static func approvalTierLabel(_ tier: String) -> String {
        switch tier {
        case "ask_all": return "每次都问"
        case "ask_risky": return "只问有风险的"
        case "observe_only": return "只观察不动手"
        default: return tier
        }
    }

    public static func scopeOriginLabel(_ origin: String) -> String {
        switch origin {
        case "global": return "全局"
        case "contract": return "项目"
        case "case": return "案件"
        default: return origin
        }
    }
}

// MARK: - BotEditorSheet

/// MAC-06：原生轻量 Bot 编辑器（加载/保存由主控注入 `onSave` 对接 `/api/v1/agent/bots` CRUD）。
public struct BotEditorSheet: View {
    @State private var draft: BotDraft
    @State private var isSaving = false
    @State private var errorMessage: String?

    public let agentKindOptions: [String]
    public let onSave: @MainActor (BotDraft) async throws -> Void
    public let onCancel: (() -> Void)?

    @Environment(\.dismiss) private var dismiss

    public init(
        draft: BotDraft = BotDraft(),
        agentKindOptions: [String] = ["pi", "dsh"],
        onSave: @escaping @MainActor (BotDraft) async throws -> Void,
        onCancel: (() -> Void)? = nil
    ) {
        _draft = State(initialValue: draft)
        var options = agentKindOptions
        let current = draft.normalized.agentKind
        if !options.contains(current) { options.insert(current, at: 0) }
        self.agentKindOptions = options
        self.onSave = onSave
        self.onCancel = onCancel
    }

    private var issues: [BotValidationIssue] { draft.validationIssues }

    public var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            divider
            ScrollView {
                VStack(alignment: .leading, spacing: FachuanSpacing.lg) {
                    if draft.isBuiltin { builtinNotice }
                    if let errorMessage { errorBanner(errorMessage) }
                    nameField
                    HStack(alignment: .top, spacing: FachuanSpacing.md) {
                        agentKindField
                        modelField
                    }
                    approvalTierField
                    scopeField
                    instructionsField
                    if !draft.skills.isEmpty {
                        Text("已预装技能：\(draft.skills.count) 项")
                            .font(FachuanType.meta)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    if !issues.isEmpty { issueList }
                }
                .padding(FachuanSpacing.xl)
            }
            divider
            footer
        }
        .background(FachuanColor.background)
        #if os(macOS)
        .frame(width: 640, height: 620)
        #endif
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            Text(draft.botId == nil ? "新建 Bot" : "编辑 Bot")
                .font(FachuanType.title)
                .foregroundStyle(FachuanColor.foreground)
            Text("配置原生 Bot 的后端、模型、审批档位与附加指令。")
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.mutedForeground)
        }
        .padding(.horizontal, FachuanSpacing.xl)
        .padding(.top, FachuanSpacing.lg)
        .padding(.bottom, FachuanSpacing.md)
    }

    private var divider: some View {
        Rectangle()
            .fill(FachuanColor.borderLight)
            .frame(height: 0.75)
    }

    private var builtinNotice: some View {
        HStack(alignment: .top, spacing: FachuanSpacing.sm) {
            Image(systemName: "lock.fill")
                .font(FachuanType.small)
                .accessibilityHidden(true)
            Text("内置 Bot 仅可调整后端、模型与审批档位。")
                .font(FachuanType.small)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .foregroundStyle(FachuanColor.statusYellowFg)
        .padding(FachuanSpacing.sm)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.statusYellowBg, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
        .accessibilityIdentifier("botEditor.builtinNotice")
    }

    private func errorBanner(_ message: String) -> some View {
        HStack(alignment: .top, spacing: FachuanSpacing.sm) {
            Image(systemName: "exclamationmark.triangle.fill")
                .font(FachuanType.small)
                .accessibilityHidden(true)
            Text(message)
                .font(FachuanType.small)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .foregroundStyle(FachuanColor.statusRedFg)
        .padding(FachuanSpacing.sm)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.statusRedBg, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
        .accessibilityIdentifier("botEditor.error")
    }

    private var nameField: some View {
        fieldBlock(label: "名称", hint: "最多 \(BotDraft.maxNameLength) 字") {
            TextField("例如：合同审查专家", text: $draft.name)
                .modifier(BotFieldStyle())
                .disabled(draft.isBuiltin || isSaving)
                .accessibilityIdentifier("botEditor.name")
        }
    }

    private var agentKindField: some View {
        fieldBlock(label: "后端", hint: "Agent 后端") {
            Picker("后端", selection: $draft.agentKind) {
                ForEach(agentKindOptions, id: \.self) { kind in
                    Text(kind).tag(kind)
                }
            }
            .pickerStyle(.menu)
            .labelsHidden()
            .disabled(isSaving)
            .accessibilityIdentifier("botEditor.agentKind")
        }
    }

    private var modelField: some View {
        fieldBlock(label: "模型", hint: "留空由服务端选择默认模型") {
            TextField("留空由服务端选择默认模型", text: $draft.model)
                .modifier(BotFieldStyle())
                .disabled(isSaving)
                .accessibilityIdentifier("botEditor.model")
        }
    }

    private var approvalTierField: some View {
        fieldBlock(label: "审批档位", hint: "动手前问到什么程度") {
            Picker("审批档位", selection: $draft.approvalTier) {
                ForEach(BotDraft.allowedApprovalTiers, id: \.self) { tier in
                    Text(BotDraft.approvalTierLabel(tier)).tag(tier)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .disabled(isSaving)
            .accessibilityIdentifier("botEditor.approvalTier")
        }
    }

    private var scopeField: some View {
        fieldBlock(label: "适用范围", hint: "由 Bot 创建入口决定，只读展示") {
            HStack(spacing: FachuanSpacing.sm) {
                Text(BotDraft.scopeOriginLabel(draft.normalized.scopeOrigin))
                    .font(FachuanType.small.weight(.medium))
                    .foregroundStyle(FachuanColor.foreground)
                    .padding(.horizontal, FachuanSpacing.sm)
                    .padding(.vertical, FachuanSpacing.xs)
                    .background(FachuanColor.secondary, in: RoundedRectangle(cornerRadius: FachuanRadius.tag))
                if !draft.scopeTitle.isEmpty {
                    Text(draft.scopeTitle)
                        .font(FachuanType.body)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(1)
                }
                Spacer(minLength: 0)
            }
            .frame(minHeight: 32, alignment: .leading)
            .accessibilityIdentifier("botEditor.scope")
        }
    }

    private var instructionsField: some View {
        fieldBlock(
            label: "附加指令",
            hint: "\(draft.instructions.count) / \(BotDraft.maxInstructionsLength)"
        ) {
            ZStack(alignment: .topLeading) {
                TextEditor(text: $draft.instructions)
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.foreground)
                    .scrollContentBackground(.hidden)
                    .padding(FachuanSpacing.sm)
                    .frame(minHeight: 140)
                    .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
                    .overlay(
                        RoundedRectangle(cornerRadius: FachuanRadius.card)
                            .stroke(FachuanColor.border, lineWidth: 0.75)
                    )
                    .disabled(draft.isBuiltin || isSaving)
                    .accessibilityIdentifier("botEditor.instructions")
                if draft.instructions.isEmpty {
                    Text("写清你希望该 Bot 固定遵守的口径与输出要求。")
                        .font(FachuanType.body)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(.horizontal, FachuanSpacing.md)
                        .padding(.vertical, FachuanSpacing.md)
                        .allowsHitTesting(false)
                }
            }
        }
    }

    private var issueList: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            ForEach(issues) { issue in
                HStack(alignment: .top, spacing: FachuanSpacing.xs) {
                    Image(systemName: "exclamationmark.circle.fill")
                        .font(FachuanType.micro)
                        .accessibilityHidden(true)
                    Text(issue.message)
                        .font(FachuanType.micro)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .foregroundStyle(FachuanColor.statusRedFg)
            }
        }
        .accessibilityIdentifier("botEditor.issues")
    }

    private var footer: some View {
        HStack(spacing: FachuanSpacing.sm) {
            Button("取消") {
                if let onCancel { onCancel() } else { dismiss() }
            }
            .keyboardShortcut(.cancelAction)
            .disabled(isSaving)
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
            .accessibilityIdentifier("botEditor.save")
        }
        .padding(.horizontal, FachuanSpacing.xl)
        .padding(.vertical, FachuanSpacing.md)
    }

    private func fieldBlock<Content: View>(
        label: String,
        hint: String,
        @ViewBuilder content: () -> Content
    ) -> some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            HStack(alignment: .firstTextBaseline) {
                Text(label)
                    .font(FachuanType.small.weight(.medium))
                    .foregroundStyle(FachuanColor.foreground)
                Spacer(minLength: 0)
                Text(hint)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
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

private struct BotFieldStyle: ViewModifier {
    func body(content: Content) -> some View {
        content
            .textFieldStyle(.plain)
            .font(FachuanType.body)
            .foregroundStyle(FachuanColor.foreground)
            .padding(.horizontal, FachuanSpacing.sm)
            .frame(height: 32)
            .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                    .strokeBorder(FachuanColor.border, lineWidth: 0.75)
            )
    }
}

// MAC-06 编辑器入口宿主：把 `SkillEditorSheet` / `BotEditorSheet` 的弹层状态封装成可复用的入口按钮，
// 让 `SkillDrawerSheet` 与 `ChatHeaderBar` 只需挂 1–4 行即可打开对应编辑器（两处旧文件不涨行数水位）。
import Foundation
import SwiftUI
import FachuanKit

// MARK: - SkillEditorActionHost

/// 「技能编辑器」入口按钮 + `SkillEditorSheet` 弹层。
///
/// 三种保存来源（按优先级）：
/// 1. `onSave`：编辑既有技能时直接注入（`SkillDraft` 带 `key`）；
/// 2. `onCreateSkill`：复用技能抽屉的既有新建回调，内部把 `SkillDraft` 归一化成 `SkillCreateRequest`；
/// 3. 都缺省时仍可打开编辑器，仅保存时明确报「当前环境不支持保存技能」（不静默失败）。
/// `onSaved` 只在走 `onCreateSkill` 新建成功时回调（供宿主弹「已安装」提示）。
public struct SkillEditorActionHost: View {
    private let draft: SkillDraft
    private let label: String
    private let helpText: String
    private let onCreateSkill: ((SkillCreateRequest) async throws -> SkillOut)?
    private let onSave: (@MainActor (SkillDraft) async throws -> Void)?
    private let onSaved: (@MainActor (SkillOut) -> Void)?

    @State private var isPresenting = false
    @Environment(\.fachuanPrivacyShielded) private var environmentPrivacyShielded

    public init(
        draft: SkillDraft = SkillDraft(),
        label: String = "技能编辑器",
        helpText: String = "用 Markdown 编辑器新建技能（带行号与 GFM 预览）",
        onCreateSkill: ((SkillCreateRequest) async throws -> SkillOut)? = nil,
        onSave: (@MainActor (SkillDraft) async throws -> Void)? = nil,
        onSaved: (@MainActor (SkillOut) -> Void)? = nil
    ) {
        self.draft = draft
        self.label = label
        self.helpText = helpText
        self.onCreateSkill = onCreateSkill
        self.onSave = onSave
        self.onSaved = onSaved
    }

    public var body: some View {
        let blocked = environmentPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
        Group {
            if !blocked {
                Button {
                    isPresenting = true
                } label: {
                    HStack(spacing: 5) {
                        Image(systemName: "square.and.pencil")
                            .font(.system(size: 11, weight: .medium))
                            .accessibilityHidden(true)
                        Text(label)
                            .fachuanFont(.small, weight: .medium)
                    }
                    .foregroundStyle(FachuanColor.foreground)
                    .padding(.horizontal, 11)
                    .frame(height: 30)
                    .background(
                        FachuanColor.card,
                        in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                            .strokeBorder(FachuanColor.border, lineWidth: 0.75)
                    )
                }
                .buttonStyle(.plain)
                .fachuanInteractivePointer()
                .help(helpText)
                .accessibilityLabel(entryAccessibilityLabel)
                .accessibilityIdentifier("skills.editorEntry")
                .sheet(isPresented: $isPresenting) {
                    SkillEditorSheet(draft: draft, onSave: resolvedSave)
                }
            }
        }
        .onChange(of: blocked) { _, isBlocked in
            if isBlocked { isPresenting = false }
        }
    }

    private var entryAccessibilityLabel: String {
        label.isEmpty ? "打开 Markdown 技能编辑器" : "打开\(label)"
    }

    private var resolvedSave: @MainActor (SkillDraft) async throws -> Void {
        if let onSave { return onSave }
        if let onCreateSkill {
            return { draft in
                let clean = draft.normalized
                let created = try await onCreateSkill(
                    SkillCreateRequest(
                        name: clean.name,
                        title: clean.title,
                        description: clean.description,
                        body: clean.body,
                        scope: clean.scope
                    )
                )
                onSaved?(created)
            }
        }
        return { _ in throw FachuanAPIError.network("当前环境不支持保存技能") }
    }
}

// MARK: - BotEditorActionHost

/// 聊天顶栏的「编辑专业 Bot」入口 + `BotEditorSheet` 弹层。
///
/// 会话绑定了专业 Bot 就带入该 Bot 草稿；未绑定但已有 Bot 清单时开一份新 Bot 草稿（清单为空则不显示入口）。
/// `onSave` 缺省（原生 API 尚未接入 Bot CRUD）时编辑器仍可打开，保存时明确提示不支持。
public struct BotEditorActionHost: View {
    private let bots: [AgentBotSummary]
    private let boundBotID: String?
    private let onSave: (@MainActor (BotDraft) async throws -> Void)?
    private let onSaved: (@MainActor (BotDraft) -> Void)?

    @State private var isPresenting = false
    @State private var isHovered = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.fachuanPrivacyShielded) private var environmentPrivacyShielded

    public init(
        bots: [AgentBotSummary],
        boundBotID: String?,
        onSave: (@MainActor (BotDraft) async throws -> Void)? = nil,
        onSaved: (@MainActor (BotDraft) -> Void)? = nil
    ) {
        self.bots = bots
        self.boundBotID = boundBotID
        self.onSave = onSave
        self.onSaved = onSaved
    }

    /// 打开编辑器时的初始草稿：绑定 Bot 优先，其次新草稿；清单为空且未绑定时不给入口。
    private var initialDraft: BotDraft? {
        if let boundBot { return BotDraft(from: boundBot) }
        return bots.isEmpty ? nil : BotDraft()
    }

    private var boundBot: AgentBotSummary? {
        let bound = (boundBotID ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !bound.isEmpty else { return nil }
        return bots.first { $0.botId == bound }
    }

    public var body: some View {
        let blocked = environmentPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
        let draft = initialDraft
        Group {
            if let draft, !blocked {
                Button {
                    isPresenting = true
                } label: {
                    Image(systemName: "slider.horizontal.3")
                        .font(FachuanType.small)
                        .foregroundStyle(isHovered ? FachuanColor.foreground : FachuanColor.mutedForeground)
                        .frame(width: 28, height: 28)
                        .background(
                            isHovered ? FachuanColor.sidebarHover : Color.clear,
                            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                        )
                        .contentShape(Rectangle())
                        .accessibilityHidden(true)
                }
                .buttonStyle(.plain)
                #if os(macOS)
                .onHover { isHovered = $0 }
                #endif
                .animation(FachuanMotion.animation(.easeOut(duration: 0.12), reduceMotion: reduceMotion), value: isHovered)
                .help("编辑专业 Bot")
                .accessibilityLabel("编辑专业 Bot")
                .accessibilityIdentifier("bot.topBar.editBot")
                .sheet(isPresented: $isPresenting) {
                    BotEditorSheet(draft: draft, onSave: resolvedSave)
                }
            }
        }
        .onChange(of: blocked) { _, isBlocked in
            if isBlocked { isPresenting = false }
        }
    }

    private var resolvedSave: @MainActor (BotDraft) async throws -> Void {
        guard let onSave else {
            return { _ in throw FachuanAPIError.network("当前环境不支持保存 Bot") }
        }
        guard let onSaved else { return onSave }
        return { draft in
            try await onSave(draft)
            onSaved(draft)
        }
    }
}

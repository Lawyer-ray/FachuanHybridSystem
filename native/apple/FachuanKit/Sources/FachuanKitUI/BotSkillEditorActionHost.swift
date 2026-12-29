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

// MARK: - Runtime Environment Bridges (Bot CRUD & Skill Edit/Duplicate)

public struct FachuanBotSaveHandler: Sendable {
    public let save: @MainActor @Sendable (BotDraft) async throws -> Void
    public init(save: @escaping @MainActor @Sendable (BotDraft) async throws -> Void) {
        self.save = save
    }
}

public struct FachuanSkillManageBridge: Sendable {
    public let fetchDetail: @MainActor @Sendable (String) async throws -> SkillDetailOut
    public let update: @MainActor @Sendable (String, SkillUpdateRequest) async throws -> SkillDetailOut
    public let duplicate: @MainActor @Sendable (String) async throws -> SkillDetailOut

    public init(
        fetchDetail: @escaping @MainActor @Sendable (String) async throws -> SkillDetailOut,
        update: @escaping @MainActor @Sendable (String, SkillUpdateRequest) async throws -> SkillDetailOut,
        duplicate: @escaping @MainActor @Sendable (String) async throws -> SkillDetailOut
    ) {
        self.fetchDetail = fetchDetail
        self.update = update
        self.duplicate = duplicate
    }
}

private struct FachuanBotSaveHandlerKey: EnvironmentKey {
    static let defaultValue: FachuanBotSaveHandler? = nil
}

private struct FachuanSkillManageBridgeKey: EnvironmentKey {
    static let defaultValue: FachuanSkillManageBridge? = nil
}

public extension EnvironmentValues {
    var fachuanBotSaveHandler: FachuanBotSaveHandler? {
        get { self[FachuanBotSaveHandlerKey.self] }
        set { self[FachuanBotSaveHandlerKey.self] = newValue }
    }

    var fachuanSkillManageBridge: FachuanSkillManageBridge? {
        get { self[FachuanSkillManageBridgeKey.self] }
        set { self[FachuanSkillManageBridgeKey.self] = newValue }
    }
}

/// 技能行内编辑 / 复制为我的按钮（不涨 `SkillDrawerSheet` 行数，复用 `SkillEditorSheet`）。
public struct SkillRowManageButtons: View {
    public let skill: SkillOut
    public let isHovered: Bool
    public let onStatusNotice: ((String, Bool) -> Void)?

    @Environment(\.fachuanSkillManageBridge) private var bridge
    @Environment(\.fachuanPrivacyShielded) private var privacyShielded
    @State private var editingDraft: SkillDraft?
    @State private var isLoading = false

    public init(skill: SkillOut, isHovered: Bool, onStatusNotice: ((String, Bool) -> Void)? = nil) {
        self.skill = skill
        self.isHovered = isHovered
        self.onStatusNotice = onStatusNotice
    }

    public var body: some View {
        let blocked = privacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
        if let bridge, !blocked {
            HStack(spacing: 4) {
                if skill.canEdit || skill.editable {
                    Button {
                        guard !isLoading else { return }
                        isLoading = true
                        Task { @MainActor in
                            defer { isLoading = false }
                            do {
                                let detail = try await bridge.fetchDetail(skill.key)
                                editingDraft = SkillDraft(
                                    key: detail.key,
                                    name: detail.name,
                                    title: detail.title,
                                    description: detail.description,
                                    body: detail.body,
                                    scope: detail.scope,
                                    version: detail.version,
                                    reviewStatus: skill.reviewStatus
                                )
                            } catch {
                                onStatusNotice?(error.localizedDescription, true)
                            }
                        }
                    } label: {
                        Image(systemName: "pencil")
                            .font(.system(size: 12, weight: .regular))
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .frame(width: 26, height: 26)
                            .accessibilityHidden(true)
                    }
                    .buttonStyle(.plain)
                    .fachuanInteractivePointer()
                    .opacity(isHovered ? 1 : 0.45)
                    .disabled(isLoading)
                    .accessibilityLabel("编辑技能 \(skill.title.isEmpty ? skill.name : skill.title)")
                    .help("编辑该技能正文与说明")
                } else if skill.scope == "builtin" {
                    Button {
                        guard !isLoading else { return }
                        isLoading = true
                        Task { @MainActor in
                            defer { isLoading = false }
                            do {
                                let copy = try await bridge.duplicate(skill.key)
                                onStatusNotice?("已复制为个人技能「\(copy.title.isEmpty ? copy.name : copy.title)」（/skill:\(copy.name)）", false)
                            } catch {
                                onStatusNotice?(error.localizedDescription, true)
                            }
                        }
                    } label: {
                        Image(systemName: "doc.on.doc")
                            .font(.system(size: 11.5, weight: .regular))
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .frame(width: 26, height: 26)
                            .accessibilityHidden(true)
                    }
                    .buttonStyle(.plain)
                    .fachuanInteractivePointer()
                    .opacity(isHovered ? 1 : 0.4)
                    .disabled(isLoading)
                    .accessibilityLabel("复制内置技能 \(skill.title.isEmpty ? skill.name : skill.title) 为个人技能")
                    .help("复制为我的个人技能进行自定义修改")
                }
            }
            .sheet(item: $editingDraft) { draft in
                SkillEditorSheet(draft: draft) { updated in
                    let clean = updated.normalized
                    guard let key = clean.key else {
                        throw FachuanAPIError.network("缺少技能标识")
                    }
                    let saved = try await bridge.update(
                        key,
                        SkillUpdateRequest(
                            title: clean.title,
                            description: clean.description,
                            body: clean.body,
                            version: max(1, clean.version)
                        )
                    )
                    onStatusNotice?("已保存技能「\(saved.title.isEmpty ? saved.name : saved.title)」", false)
                }
            }
        }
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
    @Environment(\.fachuanBotSaveHandler) private var environmentBotSaveHandler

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
        let effectiveSave = onSave ?? environmentBotSaveHandler?.save
        guard let effectiveSave else {
            return { _ in throw FachuanAPIError.network("当前环境不支持保存 Bot") }
        }
        guard let onSaved else { return effectiveSave }
        return { draft in
            try await effectiveSave(draft)
            onSaved(draft)
        }
    }
}

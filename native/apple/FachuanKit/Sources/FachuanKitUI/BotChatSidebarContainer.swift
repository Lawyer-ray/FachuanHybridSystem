// BotChatView 侧栏 Equatable 隔离容器与空态快捷提示预设。
import Foundation
import SwiftUI
import FachuanKit

/// 空态快捷卡：已有草稿时只预填（`prompt` 是给模型的完整问法，`label` 是卡面标题，`subtitle` 是简明动作说明）。
public struct QuickPromptCard: Identifiable, Equatable, Sendable {
    public let id: String
    public let icon: String
    public let label: String
    public let subtitle: String
    public let prompt: String

    public init(id: String, icon: String, label: String, subtitle: String = "", prompt: String) {
        self.id = id
        self.icon = icon
        self.label = label
        self.subtitle = subtitle
        self.prompt = prompt
    }
}

extension BotChatView {
    /// 通用空态两张卡：只给律师日常真实会问的短场景，不展示任何虚构统计。
    public static let generalQuickPrompts: [QuickPromptCard] = [
        QuickPromptCard(id: "followups", icon: "tray", label: "今日待跟进",
                        subtitle: "梳理今日待办事项与优先顺序",
                        prompt: "我今天有哪些需要跟进的事项？"),
        QuickPromptCard(id: "deadlines", icon: "calendar", label: "到期期限",
                        subtitle: "按紧急程度排查近两周关键期限",
                        prompt: "近两周有哪些到期的期限？按紧急程度排一下。"),
    ]

    /// 本案/本委托内三张卡：优先围绕已绑定材料提问。
    public static let scopeQuickPrompts: [QuickPromptCard] = [
        QuickPromptCard(id: "evidence-gaps", icon: "list.bullet", label: "核对证据缺口",
                        subtitle: "对照已绑定材料梳理待补证据",
                        prompt: "结合本案已绑定材料核对证据链缺口，列出还需要补充的证据与材料。"),
        QuickPromptCard(id: "timeline", icon: "clock", label: "整理时间线",
                        subtitle: "提取关键节点并标注对应证据",
                        prompt: "根据本案材料整理关键事件时间线，并标注对应证据。"),
        QuickPromptCard(id: "draft-terms", icon: "doc.text", label: "起草条款",
                        subtitle: "结合案卷起草可用条款与依据",
                        prompt: "结合本案材料，起草一段可直接使用的条款或文书段落，并标明依据。"),
    ]

    /// 有业务范围用本委托/本案那套，否则用通用那套。
    public static func quickPrompts(for scope: SessionScope?) -> [QuickPromptCard] {
        scope == nil ? generalQuickPrompts : scopeQuickPrompts
    }

    /// BOT 首页快捷启动卡片：在既有两条高频待办基础上补全「合同审查 / 起草合同」形成 2×2 平衡网格，
    /// 同时保持 `generalQuickPrompts` 静态集合不变以兼容既有单测契约。
    private static let extraHomeQuickPrompts: [QuickPromptCard] = [
        QuickPromptCard(id: "contract-review", icon: "doc.text.magnifyingglass", label: "合同审查",
                        subtitle: "排查违约责任、付款与争议条款风险",
                        prompt: "我准备发你一份合同，请帮我从违约责任、付款条件与争议解决角度做风险审查。"),
        QuickPromptCard(id: "contract-draft", icon: "square.and.pencil", label: "起草合同",
                        subtitle: "确认核心交易要素，生成可用初稿",
                        prompt: "帮我起草一份结构清晰、可直接使用的合同初稿，先向我确认核心交易要素。"),
    ]

    static func homeQuickPrompts(for scope: SessionScope?) -> [QuickPromptCard] {
        guard scope == nil || scope?.kind == .chat else { return scopeQuickPrompts }
        return generalQuickPrompts + extraHomeQuickPrompts
    }
}

/// 将 `SessionListView` 隔在 `Equatable` 值边界之后：
/// 流式 33ms 更新消息文本时，会话列表、归属、待办/运行集合均未变化，直接跳过 161+ 条侧栏重建。
struct EquatableSessionListContainer: View, Equatable {
    let sessions: [AgentSession]
    let scopeOptions: [ScopeOption]
    let currentSessionId: String?
    let userName: String?
    let selectedScope: SessionScope
    let pendingSessionIds: Set<String>
    let runningSessionIds: Set<String>
    let accountKey: String?
    let windowToken: UUID?
    let usageSummary: UsageSummary?
    let networkStatus: NetworkStatusModel?
    let skillsCount: Int
    let intakeCount: Int
    let activeSection: SessionSidebarSection
    let draftSelectionGeneration: UUID?
    let hasFolderLoader: Bool
    let hasRename: Bool
    let hasLogout: Bool
    let hasRefresh: Bool
    let hasSettings: Bool

    let onSelect: (String) -> Void
    let onNewSession: (SessionScope) -> Void
    let onDelete: (String) -> Void
    let onRename: ((String, String) -> Void)?
    let onLogout: (() -> Void)?
    let onSelectScope: (SessionScope) -> Void
    let onOpenTaskCenter: () -> Void
    let onLoadFolder: ((SessionScope, String) async -> FolderEntries)?
    let onRefresh: (() async -> Void)?
    let onOpenSettings: (() -> Void)?
    let onNetworkRecheck: (() -> Void)?
    let onNetworkDismiss: (() -> Void)?
    let onOpenSkills: () -> Void
    let onOpenCommandPaletteHost: (() -> Void)?

    nonisolated static func == (lhs: Self, rhs: Self) -> Bool {
        lhs.sessions == rhs.sessions
            && lhs.scopeOptions == rhs.scopeOptions
            && lhs.currentSessionId == rhs.currentSessionId
            && lhs.userName == rhs.userName
            && lhs.selectedScope == rhs.selectedScope
            && lhs.pendingSessionIds == rhs.pendingSessionIds
            && lhs.runningSessionIds == rhs.runningSessionIds
            && lhs.accountKey == rhs.accountKey
            && lhs.windowToken == rhs.windowToken
            && lhs.usageSummary == rhs.usageSummary
            && lhs.networkStatus == rhs.networkStatus
            && lhs.skillsCount == rhs.skillsCount
            && lhs.intakeCount == rhs.intakeCount
            && lhs.activeSection == rhs.activeSection
            && lhs.draftSelectionGeneration == rhs.draftSelectionGeneration
            && lhs.hasFolderLoader == rhs.hasFolderLoader
            && lhs.hasRename == rhs.hasRename
            && lhs.hasLogout == rhs.hasLogout
            && lhs.hasRefresh == rhs.hasRefresh
            && lhs.hasSettings == rhs.hasSettings
    }

    var body: some View {
        SessionListView(
            sessions: sessions,
            scopeOptions: scopeOptions,
            currentSessionId: currentSessionId,
            userName: userName,
            selectedScope: selectedScope,
            onSelect: onSelect,
            onNewSession: onNewSession,
            onDelete: onDelete,
            onRename: onRename,
            onLogout: onLogout,
            onSelectScope: onSelectScope,
            pendingSessionIds: pendingSessionIds,
            runningSessionIds: runningSessionIds,
            onOpenTaskCenter: onOpenTaskCenter,
            onLoadFolder: onLoadFolder,
            accountKey: accountKey,
            windowToken: windowToken,
            usageSummary: usageSummary,
            onRefresh: onRefresh,
            onOpenSettings: onOpenSettings,
            networkStatus: networkStatus,
            onNetworkRecheck: onNetworkRecheck,
            onNetworkDismiss: onNetworkDismiss,
            skillsCount: skillsCount,
            onOpenSkills: onOpenSkills,
            intakeCount: intakeCount,
            activeSection: activeSection,
            onOpenCommandPaletteHost: onOpenCommandPaletteHost
        )
    }
}

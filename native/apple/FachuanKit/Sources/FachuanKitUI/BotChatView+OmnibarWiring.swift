// MAC-04：把拼音 ⌘K Omnibar 接到 BotChatView 的真实配置与动作。
// 快照只从 `BotChatConfiguration` 读取真实数据/回调；onPick 只做导航、切换与技能开关，
// 不执行审批、删除或写回等破坏性动作。
import Foundation
import SwiftUI
import FachuanKit

#if os(macOS)
extension BotChatView {
    /// macOS ⌘K 浮层：6 分组 Omnibar（快捷动作 / 归属 / 会话 / 案卷 / Agent / 技能）。
    @ViewBuilder
    var macOSOmnibarOverlay: some View {
        let loader: (@MainActor () async -> FolderEntries)? = {
            guard let onLoadFolder, let refId = selectedScope.refId, refId > 0 else { return nil }
            let scope = selectedScope
            return { await onLoadFolder(scope, "") }
        }()
        BotOmnibarOverlayHost(
            snapshot: macOSOmnibarSnapshot,
            scopeLabel: omnibarScopeLabel,
            loadCaseFiles: loader,
            onPick: { item in
                handleOmnibarPick(item)
            },
            onDismiss: {
                FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.12)) {
                    showCommandPaletteOverlay = false
                }
            }
        )
        .transition(.opacity)
        .zIndex(50)
    }

    // MARK: - Snapshot

    var macOSOmnibarSnapshot: OmnibarSnapshot {
        OmnibarSnapshot(items:
            omnibarQuickActionItems
                + omnibarScopeItems
                + omnibarSessionItems
                + omnibarCaseFileItems
                + omnibarAgentItems
                + omnibarSkillItems
        )
    }

    private var omnibarScopeLabel: String {
        let title = selectedScope.title.trimmingCharacters(in: .whitespacesAndNewlines)
        if !title.isEmpty { return title }
        switch selectedScope.kind {
        case .chat: return "通用对话"
        case .contract: return "项目"
        case .caseGroup: return "案件"
        }
    }

    private var omnibarQuickActionItems: [OmnibarItem] {
        var items: [OmnibarItem] = [
            OmnibarItem(
                id: "quick.newSession",
                title: selectedScope.kind == .chat ? "新建会话" : "在「\(omnibarScopeLabel)」新建会话",
                subtitle: "按当前归属新建会话",
                group: .quickActions,
                systemImage: "square.and.pencil",
                shortcutHint: "⌘N",
                keywords: ["new", "session"]
            ),
            OmnibarItem(
                id: "quick.taskCenter",
                title: "打开任务中心",
                subtitle: "查看待处理与后台运行任务",
                group: .quickActions,
                systemImage: "checklist",
                shortcutHint: "⇧⌘T",
                keywords: ["task", "tasks", "job"]
            ),
        ]
        if onLoadFolder != nil, selectedScope.refId != nil {
            items.append(OmnibarItem(
                id: "quick.folder",
                title: "打开案卷文件夹",
                subtitle: "浏览「\(omnibarScopeLabel)」绑定的案件 / 合同材料",
                group: .quickActions,
                systemImage: "folder",
                keywords: ["folder", "files", "materials"]
            ))
        }
        items.append(OmnibarItem(
            id: "quick.skills",
            title: "技能抽屉",
            subtitle: "管理已启用的法律技能",
            group: .quickActions,
            systemImage: "sparkles",
            keywords: ["skill", "skills"]
        ))
        return items
    }

    private var omnibarScopeItems: [OmnibarItem] {
        scopeOptions.compactMap { option in
            guard let scope = SessionFilter.scope(from: option) else { return nil }
            let isCase = option.kind == "case"
            let current = scope == selectedScope
            return OmnibarItem(
                id: "scope.\(option.id)",
                title: option.name,
                subtitle: "\(isCase ? "案件" : "合同") · \(current ? "当前归属" : "切换归属")",
                group: .scopeSwitch,
                systemImage: isCase ? "folder.fill" : "folder",
                keywords: [option.kind, option.status ?? ""].filter { !$0.isEmpty }
            )
        }
    }

    private var omnibarSessionItems: [OmnibarItem] {
        let archived = omnibarArchivedSessionIDs
        return SessionFilter.sortedByUpdatedAtDesc(sessions.filter { !archived.contains($0.sessionId) })
            .map { session in
                let title = session.title.trimmingCharacters(in: .whitespacesAndNewlines)
                let status = SessionFilter.rowStatus(
                    for: session,
                    pendingSessionIds: pendingSessionIds,
                    runningSessionIds: runningSessionIds
                )
                let scopeName = session.scopeName?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                var subtitleParts: [String] = []
                if let status { subtitleParts.append(status.label) }
                if !scopeName.isEmpty { subtitleParts.append(scopeName) }
                if session.sessionId == currentSessionId { subtitleParts.append("当前会话") }
                return OmnibarItem(
                    id: "session.\(session.sessionId)",
                    title: title.isEmpty ? "新会话" : title,
                    subtitle: subtitleParts.joined(separator: " · "),
                    group: .sessionSearch,
                    systemImage: status?.systemImage ?? "bubble.left",
                    keywords: [scopeName, session.llmModel, session.agentKind].filter { !$0.isEmpty }
                )
            }
    }

    private var omnibarArchivedSessionIDs: Set<String> {
        let localKey = (accountKey ?? userName ?? "anonymous").trimmingCharacters(in: .whitespacesAndNewlines)
        return SessionLocalStore(accountKey: localKey.isEmpty ? "anonymous" : localKey).load().archivedIDs
    }

    private var omnibarCaseFileItems: [OmnibarItem] {
        guard onLoadFolder != nil, selectedScope.refId != nil else { return [] }
        return [
            OmnibarItem(
                id: "caseFiles.openFolder",
                title: "打开案卷文件夹…",
                subtitle: "当前归属：\(omnibarScopeLabel)",
                group: .caseFiles,
                systemImage: "doc",
                keywords: ["file", "files", "folder", "materials"]
            ),
        ]
    }

    private var omnibarAgentItems: [OmnibarItem] {
        // Agent / 模型 / 思考强度切换与 Composer 下拉同口径：流式 / 插话 / 载入历史中不可切换。
        guard !isStreaming, !isSteering, !isLoadingHistory else { return [] }
        let availableBackends = backends.filter(\.available)
        let currentBackend = availableBackends.first { $0.kind == selectedBackend } ?? availableBackends.first
        let backendLabel = currentBackend?.label ?? selectedBackend ?? ""
        var items: [OmnibarItem] = []

        if onSelectBackend != nil {
            for backend in availableBackends {
                let isCurrent = backend.kind == selectedBackend
                items.append(OmnibarItem(
                    id: "agent.backend.\(backend.kind)",
                    title: backend.label.isEmpty ? backend.kind : backend.label,
                    subtitle: isCurrent
                        ? "当前 Agent"
                        : "切换 Agent" + (backend.description.isEmpty ? "" : " · \(backend.description)"),
                    group: .agentOptions,
                    systemImage: "cpu",
                    keywords: [backend.kind, "agent", "backend"]
                ))
            }
        }
        if onSelectModel != nil, let models = currentBackend?.models, !models.isEmpty {
            for model in models {
                let isCurrent = model == selectedModel
                items.append(OmnibarItem(
                    id: "agent.model.\(model)",
                    title: model,
                    subtitle: (isCurrent ? "当前模型" : "切换模型")
                        + (backendLabel.isEmpty ? "" : " · \(backendLabel)"),
                    group: .agentOptions,
                    systemImage: "cube",
                    keywords: ["model"]
                ))
            }
        }
        if onSelectThinkingLevel != nil {
            let explicitLevels = currentBackend?.thinkingLevels ?? []
            let levels = explicitLevels.isEmpty ? ["off", "low", "high", "xhigh", "max"] : explicitLevels
            for level in levels {
                let isCurrent = level == selectedThinkingLevel
                items.append(OmnibarItem(
                    id: "agent.thinking.\(level)",
                    title: omnibarThinkingLabel(level),
                    subtitle: (isCurrent ? "当前思考强度" : "切换思考强度")
                        + (backendLabel.isEmpty ? "" : " · \(backendLabel)"),
                    group: .agentOptions,
                    systemImage: "slider.horizontal.3",
                    keywords: [level, "thinking", "reasoning"]
                ))
            }
        }
        if !selectedAgents.isEmpty, onSelectAgents != nil {
            items.append(OmnibarItem(
                id: "agent.singleLane",
                title: "切回单栏回复",
                subtitle: "当前为多栏并排（\(selectedAgents.count) 栏）",
                group: .agentOptions,
                systemImage: "rectangle.split.2x1",
                keywords: ["single", "lane"]
            ))
        }
        return items
    }

    private var omnibarSkillItems: [OmnibarItem] {
        var items: [OmnibarItem] = []
        if onToggleSkill != nil {
            for skill in skills {
                let scopeLabel = SkillDrawerSheet.scopeLabel(skill.scope)
                items.append(OmnibarItem(
                    id: "skill.toggle.\(skill.key)",
                    title: SkillDrawerSheet.displayTitle(for: skill),
                    subtitle: "\(scopeLabel) · \(skill.enabled ? "已启用，回车停用" : "未启用，回车启用")",
                    group: .skills,
                    systemImage: SkillDrawerSheet.displayIcon(for: skill),
                    keywords: [skill.key, skill.name, scopeLabel, skill.enabled ? "enabled" : "disabled"]
                ))
            }
        }
        if items.isEmpty {
            items.append(OmnibarItem(
                id: "skills.openDrawer",
                title: "管理技能与安装…",
                subtitle: "打开技能抽屉",
                group: .skills,
                systemImage: "wand.and.stars",
                keywords: ["skill", "skills", "install"]
            ))
        }
        return items
    }

    private func omnibarThinkingLabel(_ level: String) -> String {
        switch level {
        case "": return "默认思考"
        case "off": return "关闭思考"
        case "low": return "轻度思考"
        case "medium": return "中度思考"
        case "high": return "深度思考"
        case "xhigh": return "极深思考"
        case "max": return "最大思考"
        default: return level
        }
    }

    // MARK: - Dispatch

    func handleOmnibarPick(_ item: OmnibarItem) {
        guard !FachuanFilePreviewAccess.isPrivacyShielded() else { return }
        switch item.id {
        case "quick.newSession":
            activeDetailSection = .chat
            onNewSession(selectedScope)
        case "quick.taskCenter":
            openTaskCenterView()
        case "quick.folder", "caseFiles.openFolder":
            guard onLoadFolder != nil, selectedScope.refId != nil else { return }
            activeDetailSection = .chat
            showFolderSheet = true
        case "quick.skills", "skills.openDrawer":
            handleManageSkills()
        case "agent.singleLane":
            guard !isStreaming, !isSteering, !isLoadingHistory else { return }
            onSelectAgents?([])
        default:
            handleOmnibarPrefixedPick(item)
        }
    }

    private func handleOmnibarPrefixedPick(_ item: OmnibarItem) {
        if item.id.hasPrefix("caseFile.") {
            let subpath = String(item.id.dropFirst("caseFile.".count))
            guard let ownerId = selectedScope.refId, ownerId > 0 else { return }
            let ownerKind = selectedScope.kind == .caseGroup ? "case" : "contract"
            let isFolder = item.systemImage == "folder"
            activeDetailSection = .chat
            _ = input.pickMention(MentionCandidate(
                kind: isFolder ? "folder" : "document",
                label: item.title,
                sublabel: subpath,
                subpath: subpath,
                ownerKind: ownerKind,
                ownerId: ownerId
            ))
            return
        }
        if item.id.hasPrefix("session.") {
            guard let session = sessions.first(where: { "session.\($0.sessionId)" == item.id }) else { return }
            activeDetailSection = .chat
            onSelectSession(session.sessionId)
            return
        }
        if item.id.hasPrefix("scope.") {
            guard let option = scopeOptions.first(where: { "scope.\($0.id)" == item.id }),
                  let scope = SessionFilter.scope(from: option) else { return }
            activeDetailSection = .chat
            onSelectScope?(scope)
            return
        }
        if item.id.hasPrefix("skill.toggle.") {
            let key = String(item.id.dropFirst("skill.toggle.".count))
            guard let skill = skills.first(where: { $0.key == key }) else { return }
            onToggleSkill?(key, !skill.enabled)
            return
        }
        guard !isStreaming, !isSteering, !isLoadingHistory else { return }
        if item.id.hasPrefix("agent.backend.") {
            let kind = String(item.id.dropFirst("agent.backend.".count))
            guard !kind.isEmpty, kind != selectedBackend else { return }
            onSelectBackend?(kind)
            return
        }
        if item.id.hasPrefix("agent.model.") {
            let model = String(item.id.dropFirst("agent.model.".count))
            guard !model.isEmpty, model != selectedModel else { return }
            onSelectModel?(model)
            return
        }
        if item.id.hasPrefix("agent.thinking.") {
            let level = String(item.id.dropFirst("agent.thinking.".count))
            guard level != selectedThinkingLevel else { return }
            onSelectThinkingLevel?(level)
        }
    }
}

/// 浮层宿主：单独读取隐私遮罩环境，隐私锁生效时不渲染 Omnibar（与 App 根遮罩同源）；
/// 唤起时异步懒加载当前案卷真实文件列表，支持 ⌘K 直接检索并 `@` 引用真实案卷文件。
private struct BotOmnibarOverlayHost: View {
    let snapshot: OmnibarSnapshot
    let scopeLabel: String
    let loadCaseFiles: (@MainActor () async -> FolderEntries)?
    let onPick: (OmnibarItem) -> Void
    let onDismiss: () -> Void

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.fachuanPrivacyShielded) private var environmentPrivacyShielded
    @State private var loadedFileItems: [OmnibarItem] = []

    private var isPrivacyShielded: Bool {
        environmentPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
    }

    private var effectiveSnapshot: OmnibarSnapshot {
        guard !loadedFileItems.isEmpty else { return snapshot }
        return OmnibarSnapshot(items: snapshot.items + loadedFileItems)
    }

    var body: some View {
        if isPrivacyShielded {
            Color.clear
        } else {
            ZStack(alignment: .top) {
                Color.black.opacity(colorScheme == .dark ? 0.36 : 0.14)
                    .ignoresSafeArea()
                    .contentShape(Rectangle())
                    .onTapGesture { onDismiss() }

                OmnibarPaletteView(
                    snapshot: effectiveSnapshot,
                    onPick: onPick,
                    onDismiss: onDismiss
                )
                .fachuanFloatingCard(cornerRadius: FachuanRadius.panel)
                .padding(.top, 84)
                .padding(.horizontal, 24)
            }
            .task {
                guard let loadCaseFiles else { return }
                let listing = await loadCaseFiles()
                guard !Task.isCancelled, listing.browsable else { return }
                let folderItems = listing.folders.prefix(20).map { dir in
                    OmnibarItem(
                        id: "caseFile.\(dir.subpath)",
                        title: dir.name,
                        subtitle: "\(scopeLabel) · 文件夹，回车引用",
                        group: .caseFiles,
                        systemImage: "folder",
                        keywords: [dir.subpath]
                    )
                }
                let fileItems = listing.files.prefix(60).map { file in
                    let ext = (file.name as NSString).pathExtension.lowercased()
                    return OmnibarItem(
                        id: "caseFile.\(file.subpath)",
                        title: file.name,
                        subtitle: "\(scopeLabel) · 案卷材料，回车引用",
                        group: .caseFiles,
                        systemImage: "doc.text",
                        keywords: [file.subpath, ext].filter { !$0.isEmpty }
                    )
                }
                loadedFileItems = folderItems + fileItems
            }
        }
    }
}
#endif

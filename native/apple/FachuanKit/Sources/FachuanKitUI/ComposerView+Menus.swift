// ComposerView 的 `@` 引用与 `/` 命令菜单状态机、去抖查询、键盘导航与选词回填。
import SwiftUI
import FachuanKit

extension ComposerView {
    /// 正在显示的菜单对应的 token；Esc 关掉的同一个 token 签名不再弹。
    var activeMenuToken: MentionToken? {
        guard let menuToken else { return nil }
        if let dismissed = dismissedTokenSignature, dismissed == ComposerCursor.tokenSignature(menuToken) { return nil }
        if menuToken.trigger == "@", mentionCandidates.isEmpty, onMentionQuery == nil { return nil }
        return menuToken
    }

    var slashSourceItems: [SlashItem] {
        if let slashItems { return slashItems }
        return SlashCommand.items(
            skills: skills,
            hasSession: hasSession,
            compactionEnabled: compactionEnabled
        )
    }

    var visibleSlashItems: [SlashItem] {
        guard let token = activeMenuToken, token.trigger == "/" else { return [] }
        return SlashCommand.filter(slashSourceItems, query: token.query)
    }

    @ViewBuilder
    func menu(_ token: MentionToken) -> some View {
        if token.trigger == "@" {
            if mentionItems.isEmpty {
                mentionNotice
            } else {
                MentionMenuView(
                    items: mentionItems,
                    selectedIndex: mentionIndex,
                    onHover: { mentionIndex = $0 },
                    onPick: { index in
                        guard mentionItems.indices.contains(index) else { return }
                        pickMention(mentionItems[index], token: token)
                    }
                )
            }
        } else {
            SlashMenuView(
                items: visibleSlashItems,
                selectedIndex: slashIndex,
                onHover: { slashIndex = $0 },
                onPick: { index in
                    let items = visibleSlashItems
                    guard items.indices.contains(index) else { return }
                    pickSlash(items[index], token: token)
                }
            )
        }
    }

    private var mentionNotice: some View {
        let notice = mentionStatus.notice ?? "没有匹配的引用对象 · 试试案件名或文件名"
        let icon: String = {
            switch mentionStatus {
            case .loading: return "magnifyingglass"
            case .offline: return "wifi.slash"
            case .unreachable: return "wifi.exclamationmark"
            case .forbidden: return "lock"
            default: return "at"
            }
        }()
        return HStack(spacing: FachuanSpacing.xs) {
            if case .loading = mentionStatus {
                ProgressView().controlSize(.mini)
            } else {
                Image(systemName: icon)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
            }
            Text(notice)
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(2)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, FachuanSpacing.md)
        .padding(.vertical, FachuanSpacing.sm)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
        .shadow(color: Color.black.opacity(0.08), radius: 6, x: 0, y: 2)
        .accessibilityLabel(notice)
    }

    /// 草稿/选区变化后重新识别 token；`@` 查询 150ms 去抖，并用 query+caret+草稿代次丢弃旧响应。
    func refreshMenus() {
        mentionQueryTask?.cancel()
        queryGate.invalidate()
        let token = ComposerCursor.token(text: text, selection: editorSelection)
        guard let token else {
            menuToken = nil
            dismissedTokenSignature = nil
            mentionItems = []
            mentionStatus = .idle
            mentionIndex = 0
            slashIndex = 0
            return
        }
        let signature = ComposerCursor.tokenSignature(token)
        if let dismissed = dismissedTokenSignature, dismissed != signature {
            dismissedTokenSignature = nil
        }
        menuToken = token
        guard signature != dismissedTokenSignature else {
            mentionStatus = .idle
            return
        }
        if token.trigger == "@" {
            slashIndex = 0
            if let queryProvider = onMentionQuery {
                mentionItems = []
                mentionIndex = 0
                mentionStatus = .loading(query: token.query)
                let query = token.query
                let caret = token.end
                let start = token.start
                let generation = mentionDraftGeneration
                let scope = mentionScope
                let errorText = mentionErrorText
                let ticket = queryGate.begin(query: query, caretUTF16: caret, draftGeneration: generation)
                mentionQueryTask = Task { @MainActor in
                    try? await Task.sleep(nanoseconds: Mention.queryDebounceNanoseconds)
                    guard !Task.isCancelled else { return }
                    let result = await queryProvider(query)
                    guard !Task.isCancelled,
                          queryGate.accepts(ticket, query: query, caretUTF16: caret, draftGeneration: generation),
                          let live = menuToken,
                          live.trigger == "@", live.start == start, live.query == query, live.end == caret,
                          editorSelection.isCollapsed, editorSelection.location == caret,
                          !editorSelection.isMarked
                    else { return }
                    let ordered = Mention.prioritize(MentionMenuModel.ordered(result), scope: scope)
                    mentionItems = ordered
                    mentionIndex = 0
                    mentionStatus = Mention.menuStatus(
                        candidates: ordered, isOffline: networkPathStatus == .unsatisfied,
                        transportFailure: transportFailureKind, errorText: errorText, query: query
                    )
                }
            } else {
                let filtered = MentionMenuModel.filter(mentionCandidates, query: token.query)
                let ordered = Mention.prioritize(filtered, scope: mentionScope)
                mentionItems = ordered
                mentionIndex = 0
                mentionStatus = Mention.menuStatus(
                    candidates: ordered, isOffline: networkPathStatus == .unsatisfied,
                    transportFailure: transportFailureKind, errorText: mentionErrorText, query: token.query
                )
            }
        } else {
            mentionItems = []
            mentionStatus = .idle
            mentionIndex = 0
            slashIndex = 0
        }
    }

    private func applyInsertion(_ insertion: String, token: MentionToken) {
        if let edit = ComposerCursor.replaceToken(text: text, selection: editorSelection, token: token, with: insertion) {
            text = edit.text
            editorSelection = edit.selection
            editorBridge.requestSelection(edit.selection)
        } else {
            let result = Mention.insert(text: text, token: token, insertText: insertion)
            text = result.text
            let selection = ComposerSelection(location: result.caretUTF16, length: 0)
            editorSelection = selection
            editorBridge.requestSelection(selection)
        }
    }

    private func pickMention(_ candidate: MentionCandidate, token: MentionToken) {
        guard onPickMention?(candidate) != false else { dismissMenu(); return }
        applyInsertion("@\(candidate.label) ", token: token)
        closeMenu()
    }

    private func pickSlash(_ item: SlashItem, token: MentionToken) {
        guard !item.disabled else { return }
        if item.kind == "skill" {
            applyInsertion("/skill:\(item.id) ", token: token)
        } else if item.id == "compact" {
            applyInsertion("", token: token)
            onCompact?()
        } else if item.id == "manage-skills" {
            applyInsertion("", token: token)
            onManageSkills?()
        } else {
            applyInsertion("/\(item.id) ", token: token)
        }
        closeMenu()
    }

    func closeMenu() {
        mentionQueryTask?.cancel()
        queryGate.invalidate()
        menuToken = nil
        mentionItems = []
        mentionStatus = .idle
        mentionIndex = 0
        slashIndex = 0
        dismissedTokenSignature = nil
    }

    func dismissMenu() {
        dismissedTokenSignature = ComposerCursor.tokenSignature(menuToken)
        closeMenu(keepDismissed: true)
    }

    private func closeMenu(keepDismissed: Bool) {
        mentionQueryTask?.cancel()
        queryGate.invalidate()
        menuToken = nil
        mentionItems = []
        mentionStatus = .idle
        mentionIndex = 0
        slashIndex = 0
        if !keepDismissed { dismissedTokenSignature = nil }
    }

    func moveSelection(in token: MentionToken, step: Int) {
        if token.trigger == "@" {
            let count = mentionItems.count
            guard count > 0 else { return }
            mentionIndex = (mentionIndex + step + count) % count
        } else {
            let items = visibleSlashItems
            guard !items.isEmpty else { return }
            var next = slashIndex
            for _ in 0..<items.count {
                next = (next + step + items.count) % items.count
                if !items[next].disabled { break }
            }
            slashIndex = next
        }
    }

    func pickSelection(in token: MentionToken) {
        if token.trigger == "@" {
            guard mentionItems.indices.contains(mentionIndex) else { return }
            pickMention(mentionItems[mentionIndex], token: token)
        } else {
            let items = visibleSlashItems
            guard items.indices.contains(slashIndex) else { return }
            pickSlash(items[slashIndex], token: token)
        }
    }
}

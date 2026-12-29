import Foundation
import SwiftUI
import FachuanKit

// 菜单栏工作台「收件箱」页签：左 270pt 搜索/筛选/时间分组列表 + 右 394pt 详情与就地动作。
// 只消费 `MenuBarWorkbenchStore` 的公开状态与动作，不依赖 AppModel / CopilotStore。

public struct MenuBarInboxPane: View {
    let store: MenuBarWorkbenchStore
    let theme: MenuBarTheme
    let actions: MenuBarActionHandlers
    let onPreview: (DownloadedFolderFile) -> Void

    @Environment(\.colorScheme) var colorScheme
    @State var searchText = ""
    @State var searchTask: Task<Void, Never>?
    @State var hoveredMessageId: Int?
    @State var attachmentDownloads: Set<String> = []
    @State var pickedReturnedCandidate: String?
    @State var readToggleBusyMessageId: Int?
    @State var toast: MenuBarToastMessage?
    @State var toastTask: Task<Void, Never>?

    public init(
        store: MenuBarWorkbenchStore,
        theme: MenuBarTheme,
        actions: MenuBarActionHandlers,
        onPreview: @escaping (DownloadedFolderFile) -> Void
    ) {
        self.store = store
        self.theme = theme
        self.actions = actions
        self.onPreview = onPreview
    }

    public var body: some View {
        // 原型 `.pane`：padding 12、双栏 gap 12；左 270 / 右占满剩余（688-24-270-12 = 382）。
        HStack(spacing: 12) {
            leftPanel
                .frame(width: 270)
                .frame(maxHeight: .infinity, alignment: .topLeading)
                .menuBarCard(theme: theme, cornerRadius: 12)
            rightPanel
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                .menuBarCard(theme: theme, cornerRadius: 12, strong: true)
        }
        .padding(12)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        // 仅展示页内临时提示（如复制附件）；store.lastInfo 由根视图统一做底部 toast。
        .overlay(alignment: .bottom) {
            MenuBarToastView(toast: toast, theme: theme)
                .padding(.bottom, 18)
                .allowsHitTesting(false)
        }
        .onAppear {
            if searchText != store.inboxSearch {
                searchText = store.inboxSearch
            }
        }
        .onChange(of: searchText) { _, newValue in
            scheduleSearch(newValue)
        }
        .onChange(of: store.inboxSelectedMessageId) { _, _ in
            pickedReturnedCandidate = nil
        }
        .onDisappear {
            searchTask?.cancel()
            toastTask?.cancel()
        }
        .fachuanQuickLookOnSpace(
            isTextInputFocused: false,
            isPrivacyShielded: FachuanFilePreviewAccess.isPrivacyShielded(),
            hasSelection: quickLookAttachment != nil
        ) {
            triggerQuickLook()
        }
    }

    @MainActor
    var quickLookAttachment: InboxAttachment? {
        guard let detail = store.inboxDetail, detail.id == store.inboxSelectedMessageId else { return nil }
        return detail.attachments.first
    }

    /// MAC-02：空格速览当前邮件详情首件附件（焦点在搜索框/编辑器时由 QuickLookFocusGuard 原样放行）。
    @MainActor
    func triggerQuickLook() {
        guard !FachuanFilePreviewAccess.isPrivacyShielded(),
              let detail = store.inboxDetail, detail.id == store.inboxSelectedMessageId,
              let attachment = detail.attachments.first else { return }
        let messageId = detail.id
        let partIndex = attachment.partIndex
        let fallbackName = attachment.displayName
        Task { @MainActor in
            guard let file = await store.fetchInboxAttachment(messageId: messageId, partIndex: partIndex) else { return }
            guard !FachuanFilePreviewAccess.isPrivacyShielded() else { return }
            let trimmed = file.filename.trimmingCharacters(in: .whitespacesAndNewlines)
            _ = QuickLookLocalPreview.shared.present(
                data: file.data,
                filename: trimmed.isEmpty ? fallbackName : trimmed
            )
        }
    }

    // MARK: - Left column (270pt)

    /// 原型 `.left-controls`：padding 10/10/6、gap 7；搜索 29pt 高。
    private var leftPanel: some View {
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: 7) {
                MenuBarSearchField("搜索一张网、邮箱…", text: $searchText)
                HStack(spacing: 2) {
                    sourcePicker
                    Spacer(minLength: 0)
                    unreadToggle
                }
            }
            .padding(.horizontal, 10)
            .padding(.top, 10)
            .padding(.bottom, 6)
            inboxList
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    /// 原型 `.filter-pills`：全部 / 一张网 / 邮箱 三枚轻胶囊（无底色，选中白底）。
    private var sourcePicker: some View {
        HStack(spacing: 2) {
            ForEach(MenuBarInboxSourceFilter.allCases) { filter in
                MenuBarFilterPill(
                    title: filter.title,
                    selected: store.inboxSourceFilter == filter,
                    theme: theme
                ) {
                    Task { @MainActor in
                        await store.setInboxSourceFilter(filter)
                    }
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("收件来源")
    }

    /// 原型 `#inboxUnreadBtn`：`.f-pill`，开启态 `.accent-active`（淡蓝底 + accent 字）。
    private var unreadToggle: some View {
        let active = store.inboxUnreadOnly
        return MenuBarFilterPill(title: "未读", selected: active, accented: active, theme: theme) {
            Task { @MainActor in
                await store.setInboxUnreadOnly(!active)
            }
        }
        .accessibilityLabel("只看未读")
    }

    @ViewBuilder
    private var inboxList: some View {
        if store.isLoadingInbox && store.inboxMessages.isEmpty {
            VStack(spacing: 8) {
                ProgressView()
                    .controlSize(.small)
                    .accessibilityLabel("正在加载收件箱")
                Text("正在加载收件箱…")
                    .menuBarFont(11)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else if store.inboxMessages.isEmpty {
            MenuBarEmptyState(symbol: "tray", title: emptyTitle, detail: emptyDetail)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 2) {
                    ForEach(inboxSections) { section in
                        groupHeader(section.group, count: section.rows.count)
                        ForEach(section.rows) { row in
                            messageRow(row)
                        }
                    }
                    if store.inboxNextCursor != nil {
                        loadMoreButton
                    }
                }
                .padding(.horizontal, 6)
                .padding(.top, 2)
                .padding(.bottom, 14)
            }
            .scrollIndicators(.hidden)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private var loadMoreButton: some View {
        HStack {
            Spacer(minLength: 0)
            Button {
                Task { @MainActor in
                    await store.loadMoreInbox()
                }
            } label: {
                Text(store.isLoadingMoreInbox ? "加载中…" : "加载更多")
            }
            .buttonStyle(MenuBarSecondaryButtonStyle(theme: theme, compact: true))
            .disabled(store.isLoadingMoreInbox)
            Spacer(minLength: 0)
        }
        .padding(.top, 8)
        .padding(.bottom, 4)
    }

    /// 原型 `.list-group`：10.5/600 subtle、padding 7/8/3。
    private func groupHeader(_ group: InboxTimeGroup, count: Int) -> some View {
        HStack(spacing: 4) {
            Text(group.title)
                .menuBarFont(10.5, weight: .semibold)
                .foregroundStyle(theme.fgSubtle(for: colorScheme))
            Text("\(count)")
                .menuBarFont(10.5, weight: .medium, monospacedDigit: true)
                .foregroundStyle(theme.fgSubtle(for: colorScheme))
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 8)
        .padding(.top, 7)
        .padding(.bottom, 3)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isHeader)
    }

    /// 原型 `.msg-item`：圆角 8、padding 9/10/9/12；未读左侧 2.5pt 主色竖条 + 标题 650；
    /// 选中态 `surface-active` 白底 + hairline 内描边（不是蓝底）。
    private func messageRow(_ row: InboxMessageRow) -> some View {
        let selected = store.inboxSelectedMessageId == row.id
        let hovering = hoveredMessageId == row.id
        let shape = RoundedRectangle(cornerRadius: 8, style: .continuous)
        return Button {
            Task { @MainActor in
                await store.selectInboxMessage(row.id)
            }
        } label: {
            messageRowLabel(row)
        }
        .buttonStyle(.plain)
        .onHover { isHovering in
            if isHovering {
                hoveredMessageId = row.id
            } else if hoveredMessageId == row.id {
                hoveredMessageId = nil
            }
        }
        .contentShape(shape)
        .background(
            selected
                ? theme.surfaceActive(for: colorScheme)
                : (hovering ? theme.surfaceHover(for: colorScheme) : Color.clear),
            in: shape
        )
        .overlay(alignment: .leading) {
            if row.isUnread {
                RoundedRectangle(cornerRadius: 1.5, style: .continuous)
                    .fill(theme.accent(for: colorScheme))
                    .frame(width: 2.5)
                    .padding(.vertical, 12)
                    .padding(.leading, 3.5)
                    .accessibilityHidden(true)
            }
        }
        .overlay {
            shape.strokeBorder(selected ? theme.hairline(for: colorScheme) : Color.clear, lineWidth: 1)
        }
        .accessibilityElement(children: .combine)
        .accessibilityLabel(rowAccessibilityLabel(row))
        .accessibilityAddTraits(selected ? [.isSelected] : [])
        .fachuanMenuBarInboxContextMenu(
            row: row,
            capabilities: ContextMenuCapabilities(
                isLoggedIn: true, isStreaming: false,
                isPrivacyShielded: FachuanFilePreviewAccess.isPrivacyShielded(),
                hasWeChatService: MacSharingBridge.isWeChatAvailable
            )
        ) { action in
            handleInboxContextAction(action, row: row)
        }
    }


    /// MAC-01：收件箱行级右键动作（选中 / 标已读 / 复制主题 / 转材料包 / 归档 / 发送到微信或剪贴板）。
    private func handleInboxContextAction(_ action: String, row: InboxMessageRow) {
        switch action {
        case "menubar.inbox.openDetail":
            Task { @MainActor in await store.selectInboxMessage(row.id) }
        case "menubar.inbox.toggleRead":
            Task { @MainActor in
                _ = await store.toggleInboxRead(messageId: row.id, read: row.isUnread)
            }
        case "menubar.inbox.copySubject":
            fachuanCopy(row.subject)
        case "menubar.inbox.convertToPack":
            Task { @MainActor in _ = await store.convertInboxMessage(messageId: row.id) }
        case "menubar.inbox.archiveToFolder":
            Task { @MainActor in _ = await store.archiveInboxMessage(messageId: row.id) }
        case "menubar.inbox.sendToWeChat", "menubar.inbox.copyFileToClipboard":
            Task { @MainActor in
                if let downloaded = await store.fetchInboxAttachment(messageId: row.id, partIndex: 0) {
                    _ = MacSharingBridge.deliverData(
                        downloaded.data,
                        filename: downloaded.filename,
                        preferWeChat: action == "menubar.inbox.sendToWeChat"
                    )
                } else {
                    await store.selectInboxMessage(row.id)
                }
            }
        default:
            break
        }
    }

    /// 原型 `.msg-subject` 12.5/650（未读）/500；`.msg-time` 10.5 subtle；来源标签在第二行行尾。
    private func messageRowLabel(_ row: InboxMessageRow) -> some View {
        let tag = sourceTagColors(row.sourceType)
        let subject = displaySubject(row.subject)
        let sender = senderDisplay(row.sender, fallback: row.sourceName)
        let time = rowTimeText(row.receivedAt)
        return VStack(alignment: .leading, spacing: 3) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                // MAC-20：立案退回补正（urgency_tag=filing_correction）红色高优徽标。
                if let badge = urgencyBadge(for: row.urgencyTag) {
                    FilingCorrectionUrgencyBadge(badge: badge)
                }
                Text(subject)
                    .menuBarFont(12.5, weight: row.isUnread ? .semibold : .medium)
                    .foregroundStyle(theme.fg(for: colorScheme))
                    .lineLimit(1)
                    .multilineTextAlignment(.leading)
                Spacer(minLength: 0)
                if !time.isEmpty {
                    Text(time)
                        .menuBarFont(10.5, monospacedDigit: true)
                        .foregroundStyle(theme.fgSubtle(for: colorScheme))
                        .lineLimit(1)
                        .fixedSize()
                }
            }
            HStack(spacing: 6) {
                Text(sender)
                    .menuBarFont(11)
                    .foregroundStyle(theme.fgMuted(for: colorScheme))
                    .lineLimit(1)
                Spacer(minLength: 4)
                MenuBarTag(
                    text: InboxDisplay.sourceLabel(row.sourceType),
                    foreground: tag.foreground,
                    background: tag.background
                )
            }
        }
        .padding(.leading, 12)
        .padding(.trailing, 10)
        .padding(.vertical, 9)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func rowAccessibilityLabel(_ row: InboxMessageRow) -> String {
        var parts: [String] = []
        if row.isUnread { parts.append("未读") }
        parts.append(displaySubject(row.subject))
        parts.append(InboxDisplay.sourceLabel(row.sourceType))
        let sender = senderDisplay(row.sender, fallback: row.sourceName)
        if !sender.isEmpty { parts.append(sender) }
        let time = rowTimeText(row.receivedAt)
        if !time.isEmpty { parts.append(time) }
        return parts.joined(separator: "，")
    }
}

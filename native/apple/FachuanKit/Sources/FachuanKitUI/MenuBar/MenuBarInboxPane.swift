import Foundation
import SwiftUI
import FachuanKit

// 菜单栏工作台「收件箱」页签：左 270pt 搜索/筛选/时间分组列表 + 右 394pt 详情与就地动作。
// 只消费 `MenuBarWorkbenchStore` 的公开状态与动作，不依赖 AppModel / CopilotStore。

public struct MenuBarInboxPane: View {
    private let store: MenuBarWorkbenchStore
    private let theme: MenuBarTheme
    private let actions: MenuBarActionHandlers
    private let onPreview: (DownloadedFolderFile) -> Void

    @Environment(\.colorScheme) private var colorScheme
    @State private var searchText = ""
    @State private var searchTask: Task<Void, Never>?
    @State private var hoveredMessageId: Int?
    @State private var attachmentDownloads: Set<String> = []
    @State private var pickedReturnedCandidate: String?
    @State private var readToggleBusyMessageId: Int?
    @State private var localFeedback: String?
    @State private var feedbackClearTask: Task<Void, Never>?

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
            feedbackClearTask?.cancel()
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
                    .font(.system(size: 11))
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
                .font(.system(size: 10.5, weight: .semibold))
                .foregroundStyle(theme.fgSubtle(for: colorScheme))
            Text("\(count)")
                .font(.system(size: 10.5, weight: .medium).monospacedDigit())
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
    }

    /// 原型 `.msg-subject` 12.5/650（未读）/500；`.msg-time` 10.5 subtle；来源标签在第二行行尾。
    private func messageRowLabel(_ row: InboxMessageRow) -> some View {
        let tag = sourceTagColors(row.sourceType)
        let subject = displaySubject(row.subject)
        let sender = senderDisplay(row.sender, fallback: row.sourceName)
        let time = rowTimeText(row.receivedAt)
        return VStack(alignment: .leading, spacing: 3) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(subject)
                    .font(.system(size: 12.5, weight: row.isUnread ? .semibold : .medium))
                    .foregroundStyle(theme.fg(for: colorScheme))
                    .lineLimit(1)
                    .multilineTextAlignment(.leading)
                Spacer(minLength: 0)
                if !time.isEmpty {
                    Text(time)
                        .font(.system(size: 10.5).monospacedDigit())
                        .foregroundStyle(theme.fgSubtle(for: colorScheme))
                        .lineLimit(1)
                        .fixedSize()
                }
            }
            HStack(spacing: 6) {
                Text(sender)
                    .font(.system(size: 11))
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

    // MARK: - Right column (394pt)

    private var rightPanel: some View {
        VStack(alignment: .leading, spacing: 0) {
            feedbackArea
            if let detail = store.inboxDetail, detail.id == store.inboxSelectedMessageId {
                detailContent(detail)
            } else {
                detailPlaceholder
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    @ViewBuilder
    private var feedbackArea: some View {
        if store.lastError != nil || resolvedInfo != nil {
            VStack(alignment: .leading, spacing: 5) {
                MenuBarErrorBanner(message: store.lastError, onDismiss: { store.clearFeedback() })
                if let info = resolvedInfo {
                    infoText(info)
                }
            }
            .padding(.horizontal, 12)
            .padding(.top, 10)
        }
    }

    private var resolvedInfo: String? {
        if let localFeedback, !localFeedback.isEmpty { return localFeedback }
        if let info = store.lastInfo, !info.isEmpty { return info }
        return nil
    }

    private func infoText(_ info: String) -> some View {
        HStack(alignment: .top, spacing: 5) {
            Image(systemName: "info.circle")
                .font(.system(size: 10, weight: .semibold))
                .foregroundStyle(FachuanColor.statusGreenFg)
                .accessibilityHidden(true)
            Text(info)
                .font(.system(size: 11))
                .foregroundStyle(FachuanColor.statusGreenFg)
                .lineLimit(3)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder
    private var detailPlaceholder: some View {
        if let selectedId = store.inboxSelectedMessageId {
            if store.isLoadingInboxDetail {
                VStack(spacing: 8) {
                    ProgressView()
                        .controlSize(.small)
                        .accessibilityLabel("正在加载消息")
                    Text("正在加载消息…")
                        .font(.system(size: 12))
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                VStack(spacing: 8) {
                    MenuBarEmptyState(
                        symbol: "envelope",
                        title: "无法加载这封消息",
                        detail: "请重试，或刷新列表后重新选择"
                    )
                    Button("重新加载") {
                        Task { @MainActor in
                            await store.selectInboxMessage(selectedId)
                        }
                    }
                    .buttonStyle(MenuBarSecondaryButtonStyle(theme: theme, compact: true))
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .padding(.horizontal, 16)
            }
        } else {
            MenuBarEmptyState(
                symbol: "envelope.open",
                title: "选择一条消息查看详情",
                detail: "一张网与邮箱合并显示，点击左侧列表阅读正文与附件"
            )
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    /// 原型 `.detail-scroll`：padding 18/20/14、gap 14；`.detail-head` 底部 1pt hairline。
    private func detailContent(_ detail: InboxMessageDetail) -> some View {
        let row = store.inboxMessages.first { $0.id == detail.id }
        return VStack(alignment: .leading, spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    detailHeader(detail)
                    bodySection(detail)
                    if !detail.attachments.isEmpty {
                        attachmentsSection(detail)
                    }
                    if detail.sourceType == "imap",
                       let match = store.inboxContractMatch,
                       match.hasCandidates {
                        contractMatchSection(match)
                    }
                    if let filing = store.returnedFiling(forMessageId: detail.id) {
                        returnedFilingSection(filing)
                    }
                }
                .padding(.horizontal, 20)
                .padding(.top, 18)
                .padding(.bottom, 14)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .scrollIndicators(.hidden)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            detailActionBar(detail, row: row)
        }
    }

    /// 原型 `.detail-title` 14.5/650 + `.detail-meta` 11.5 muted（发件人左 / “来源 · 时间”右）。
    private func detailHeader(_ detail: InboxMessageDetail) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(displaySubject(detail.subject))
                .font(.system(size: 14.5, weight: .semibold))
                .foregroundStyle(theme.fg(for: colorScheme))
                .lineLimit(3)
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
            HStack(spacing: 8) {
                Text(senderDisplay(detail.sender, fallback: detail.sourceName))
                    .font(.system(size: 11.5))
                    .foregroundStyle(theme.fgMuted(for: colorScheme))
                    .lineLimit(1)
                Spacer(minLength: 8)
                Text("\(InboxDisplay.sourceLabel(detail.sourceType)) · \(detailTimeText(detail.receivedAt))")
                    .font(.system(size: 11.5).monospacedDigit())
                    .foregroundStyle(theme.fgMuted(for: colorScheme))
                    .lineLimit(1)
            }
        }
        .padding(.bottom, 12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .bottom) {
            Rectangle().fill(theme.hairline(for: colorScheme)).frame(height: 1)
        }
    }

    /// 原型 `.detail-body`：13/行高 1.72、无“正文”小标题。
    private func bodySection(_ detail: InboxMessageDetail) -> some View {
        let body = bodyText(for: detail)
        return Group {
            if body.isEmpty {
                Text("（无正文）")
                    .font(.system(size: 12))
                    .foregroundStyle(theme.fgMuted(for: colorScheme))
            } else {
                Text(body)
                    .font(.system(size: 13))
                    .foregroundStyle(theme.fg(for: colorScheme))
                    .lineSpacing(6)
                    .fixedSize(horizontal: false, vertical: true)
                    .textSelection(.enabled)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func attachmentsSection(_ detail: InboxMessageDetail) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("附件（\(detail.attachments.count)）")
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(theme.fgSubtle(for: colorScheme))
            VStack(spacing: 6) {
                ForEach(detail.attachments) { attachment in
                    attachmentRow(attachment, messageId: detail.id)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    /// 原型 `.att-row`：pane-card-strong 底、border-subtle 描边；左 `.att-ext` 小档案标，右两枚 `.btn-text`。
    private func attachmentRow(_ attachment: InboxAttachment, messageId: Int) -> some View {
        let key = "\(messageId):\(attachment.partIndex)"
        let busy = attachmentDownloads.contains(key)
        let ext = attachment.displayName.split(separator: ".").last.map { String($0).uppercased() } ?? "FILE"
        return HStack(spacing: 10) {
            HStack(spacing: 8) {
                Text(ext)
                    .font(.system(size: 9.5, weight: .bold))
                    .foregroundStyle(theme.fgMuted(for: colorScheme))
                    .padding(.horizontal, 5)
                    .padding(.vertical, 3)
                    .background(theme.surfaceFill(for: colorScheme), in: RoundedRectangle(cornerRadius: 4, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: 4, style: .continuous)
                            .strokeBorder(theme.hairline(for: colorScheme), lineWidth: 1)
                    )
                VStack(alignment: .leading, spacing: 1) {
                    Text(attachment.displayName)
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(theme.fg(for: colorScheme))
                        .lineLimit(1)
                        .truncationMode(.middle)
                    Text(fachuanFileSize(attachment.size))
                        .font(.system(size: 10.5).monospacedDigit())
                        .foregroundStyle(theme.fgSubtle(for: colorScheme))
                }
            }
            Spacer(minLength: 4)
            HStack(spacing: 2) {
                Button("预览") {
                    downloadAttachment(attachment, messageId: messageId, purpose: .preview)
                }
                .buttonStyle(MenuBarQuietButtonStyle(theme: theme, compact: true))
                .disabled(busy)
                .accessibilityLabel("预览 \(attachment.displayName)")
                Button("复制") {
                    downloadAttachment(attachment, messageId: messageId, purpose: .copy)
                }
                .buttonStyle(MenuBarQuietButtonStyle(theme: theme, compact: true))
                .disabled(busy)
                .accessibilityLabel("复制 \(attachment.displayName)")
                if busy {
                    ProgressView()
                        .controlSize(.mini)
                        .accessibilityLabel("正在下载附件")
                }
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 7)
        .background(
            theme.cardFillStrong(for: colorScheme),
            in: RoundedRectangle(cornerRadius: 8, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .strokeBorder(theme.borderSubtle(for: colorScheme), lineWidth: 1)
        )
    }

    private func contractMatchSection(_ match: InboxContractMatch) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            MenuBarSectionHeader("可能关联的在办项目")
            VStack(alignment: .leading, spacing: 6) {
                Text("系统猜测的可能项目，供人工核对：")
                    .font(.system(size: 10))
                    .foregroundStyle(FachuanColor.mutedForeground)
                ForEach(match.candidates) { candidate in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(candidate.contractName.isEmpty ? "项目 #\(candidate.contractId)" : candidate.contractName)
                            .font(.system(size: 11, weight: .semibold))
                            .foregroundStyle(FachuanColor.foreground)
                            .lineLimit(1)
                        if !candidate.reasons.isEmpty {
                            Text(candidate.reasons.joined(separator: " · "))
                                .font(.system(size: 10))
                                .foregroundStyle(FachuanColor.mutedForeground)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
            .padding(8)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                FachuanColor.statusBlueBg.opacity(0.55),
                in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
            )
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                    .strokeBorder(FachuanColor.statusBlue.opacity(0.28), lineWidth: 0.75)
            )
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private func returnedFilingSection(_ filing: ReturnedFiling) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            MenuBarSectionHeader("回传件归位") {
                Text(returnedStatusText(filing))
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(returnedStatusColor(filing.status))
            }
            if filing.status == "filed" {
                filedBanner(filing)
            } else if filing.status == "needs_confirm" {
                needsConfirmBanner(filing)
            } else if filing.status == "failed" {
                failedBanner(filing)
            } else if !filing.statusLabel.isEmpty {
                Text(filing.statusLabel)
                    .font(.system(size: 11))
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func filedBanner(_ filing: ReturnedFiling) -> some View {
        let caseName = filing.caseName.trimmingCharacters(in: .whitespacesAndNewlines)
        let text = caseName.isEmpty ? "已存入卷宗" : "已存入《\(caseName)》卷宗"
        return HStack(alignment: .top, spacing: 5) {
            Image(systemName: "checkmark.circle.fill")
                .font(.system(size: 11))
                .foregroundStyle(FachuanColor.statusGreenFg)
                .accessibilityHidden(true)
            Text(text)
                .font(.system(size: 11))
                .foregroundStyle(FachuanColor.statusGreenFg)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .padding(8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            FachuanColor.statusGreenBg,
            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
        )
        .accessibilityElement(children: .combine)
    }

    private func needsConfirmBanner(_ filing: ReturnedFiling) -> some View {
        let candidates = filing.candidates
        let validCount = candidates.filter(Self.isValidReturnedCandidate).count
        let picked = effectiveReturnedCandidate(filing)
        let busy = store.isInboxBusy("confirmFiling:\(filing.id)")
        let reason = filing.reviewReason.trimmingCharacters(in: .whitespacesAndNewlines)
        let prompt = reason.isEmpty ? "系统未能确认这封回传件对应的案件，请选择后存入卷宗。" : reason
        return VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .top, spacing: 5) {
                Image(systemName: "exclamationmark.triangle.fill")
                    .font(.system(size: 11))
                    .foregroundStyle(FachuanColor.statusYellowFg)
                    .accessibilityHidden(true)
                Text(prompt)
                    .font(.system(size: 11))
                    .foregroundStyle(FachuanColor.statusYellowFg)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
            }
            if !candidates.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(candidates) { candidate in
                        returnedCandidateRow(candidate, filing: filing)
                    }
                }
            }
            if validCount == 0 {
                Text("没有可用的候选案件，请在主窗口中指定。")
                    .font(.system(size: 10))
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            Button {
                confirmReturnedFiling(filing)
            } label: {
                Text(busy ? "正在存入…" : "选案件并存入卷宗")
            }
            .buttonStyle(MenuBarPrimaryButtonStyle(theme: theme, compact: true))
            .disabled(busy || picked == nil)
        }
        .padding(8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            FachuanColor.statusYellowBg,
            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                .strokeBorder(FachuanColor.statusYellow.opacity(0.4), lineWidth: 0.75)
        )
    }

    private func returnedCandidateRow(_ candidate: ReturnedFilingCandidate, filing: ReturnedFiling) -> some View {
        let valid = Self.isValidReturnedCandidate(candidate)
        let selected = effectiveReturnedCandidate(filing)?.id == candidate.id
        return Button {
            pickedReturnedCandidate = candidate.id
        } label: {
            VStack(alignment: .leading, spacing: 1) {
                HStack(spacing: 4) {
                    Text(candidate.name.isEmpty ? "未命名目标" : candidate.name)
                        .font(.system(size: 11, weight: selected ? .semibold : .regular))
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                    if selected {
                        Image(systemName: "checkmark.circle.fill")
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundStyle(FachuanColor.statusBlueFg)
                            .accessibilityHidden(true)
                    }
                }
                if !candidate.reason.isEmpty {
                    Text(candidate.reason)
                        .font(.system(size: 10))
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(2)
                }
            }
            .padding(.horizontal, 7)
            .padding(.vertical, 5)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                selected ? FachuanColor.card : Color.clear,
                in: RoundedRectangle(cornerRadius: FachuanRadius.tag, style: .continuous)
            )
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.tag, style: .continuous)
                    .strokeBorder(
                        selected ? FachuanColor.statusBlue : FachuanColor.border.opacity(0.6),
                        lineWidth: selected ? 1 : 0.75
                    )
            )
        }
        .buttonStyle(.plain)
        .disabled(!valid)
        .opacity(valid ? 1 : 0.55)
        .accessibilityLabel(
            candidate.reason.isEmpty
                ? candidate.name
                : "\(candidate.name)，\(candidate.reason)"
        )
        .accessibilityAddTraits(selected ? [.isSelected] : [])
    }

    private func failedBanner(_ filing: ReturnedFiling) -> some View {
        let detail = filing.error.trimmingCharacters(in: .whitespacesAndNewlines)
        let text = detail.isEmpty ? (filing.statusLabel.isEmpty ? "回传件归位失败" : filing.statusLabel) : detail
        return HStack(alignment: .top, spacing: 5) {
            Image(systemName: "xmark.octagon.fill")
                .font(.system(size: 11))
                .foregroundStyle(FachuanColor.statusRedFg)
                .accessibilityHidden(true)
            Text(text)
                .font(.system(size: 11))
                .foregroundStyle(FachuanColor.statusRedFg)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .padding(8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            FachuanColor.statusRedBg,
            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
        )
        .accessibilityElement(children: .combine)
    }

    private func detailActionBar(_ detail: InboxMessageDetail, row: InboxMessageRow?) -> some View {
        let messageId = detail.id
        let isCourt = detail.sourceType == "court"
        let isImap = detail.sourceType == "imap"
        let convertedId = row?.convertedMessageId ?? detail.convertedMessageId
        let convertEnabled: Bool
        if let row {
            convertEnabled = InboxDisplay.canConvert(row)
        } else {
            convertEnabled = detail.hasAttachments
                && detail.sourceType != "manual_upload"
                && detail.sourceType != "client_upload"
                && detail.convertedMessageId == nil
        }
        let archiveEnabled = row.map(InboxDisplay.canArchive) ?? (isImap && detail.hasAttachments)
        let readBusy = readToggleBusyMessageId == messageId
        return VStack(alignment: .leading, spacing: 0) {
            Rectangle()
                .fill(theme.hairline(for: colorScheme))
                .frame(height: 1)
            HStack(spacing: 8) {
                if isCourt {
                    actionButton(
                        "归档到案件",
                        busy: store.isInboxBusy("fileToCase:\(messageId)"),
                        primary: true
                    ) {
                        Task { @MainActor in
                            await store.fileInboxMessageToCase(messageId: messageId)
                        }
                    }
                    actionButton(
                        "转短信解析",
                        busy: store.isInboxBusy("sms:\(messageId)")
                    ) {
                        Task { @MainActor in
                            await store.submitInboxMessageToSms(messageId: messageId)
                        }
                    }
                } else {
                    if convertedId != nil {
                        actionButton("在主窗口打开", busy: false, primary: true) {
                            actions.openWebPath("/material-prep?message=\(messageId)")
                        }
                    } else {
                        actionButton(
                            "转材料包",
                            busy: store.isInboxBusy("convert:\(messageId)"),
                            primary: true,
                            enabled: convertEnabled
                        ) {
                            Task { @MainActor in
                                if await store.convertInboxMessage(messageId: messageId) != nil {
                                    actions.openWebPath("/material-prep?message=\(messageId)")
                                }
                            }
                        }
                    }
                    if isImap {
                        actionButton(
                            "存到文件夹",
                            busy: store.isInboxBusy("archive:\(messageId)"),
                            enabled: archiveEnabled
                        ) {
                            Task { @MainActor in
                                await store.archiveInboxMessage(messageId: messageId)
                            }
                        }
                    }
                }
                Spacer(minLength: 0)
                actionButton(detail.isRead ? "标为未读" : "标为已读", busy: readBusy, quiet: true) {
                    toggleRead(detail)
                }
            }
            .padding(.horizontal, 20)
            .padding(.top, 10)
            .padding(.bottom, 13)
        }
    }

    /// 原型 `.detail-actions`：主按钮 32/圆角 10，次按钮 32 描边，文字按钮 `.btn-text`。
    @ViewBuilder
    private func actionButton(
        _ title: String,
        busy: Bool,
        primary: Bool = false,
        quiet: Bool = false,
        enabled: Bool = true,
        action: @escaping () -> Void
    ) -> some View {
        if primary {
            Button(action: action) {
                Text(busy ? "处理中…" : title)
                    .frame(minWidth: 68)
            }
            .buttonStyle(MenuBarPrimaryButtonStyle(theme: theme))
            .disabled(!enabled || busy)
        } else if quiet {
            Button(action: action) {
                Text(busy ? "处理中…" : title)
            }
            .buttonStyle(MenuBarQuietButtonStyle(theme: theme))
            .disabled(!enabled || busy)
        } else {
            Button(action: action) {
                Text(busy ? "处理中…" : title)
            }
            .buttonStyle(MenuBarSecondaryButtonStyle(theme: theme))
            .disabled(!enabled || busy)
        }
    }

    // MARK: - Actions

    private func toggleRead(_ detail: InboxMessageDetail) {
        guard readToggleBusyMessageId != detail.id else { return }
        let targetRead = !detail.isRead
        readToggleBusyMessageId = detail.id
        Task { @MainActor in
            defer {
                if readToggleBusyMessageId == detail.id {
                    readToggleBusyMessageId = nil
                }
            }
            await store.toggleInboxRead(messageId: detail.id, read: targetRead)
        }
    }

    private func confirmReturnedFiling(_ filing: ReturnedFiling) {
        guard let candidate = effectiveReturnedCandidate(filing) else { return }
        let caseId: Int?
        let contractId: Int?
        if candidate.targetKind == "contract" {
            caseId = nil
            contractId = candidate.contractId
        } else {
            caseId = candidate.caseId
            contractId = nil
        }
        Task { @MainActor in
            await store.confirmReturnedFiling(
                filingId: filing.id,
                caseId: caseId,
                contractId: contractId
            )
        }
    }

    private enum AttachmentPurpose {
        case preview
        case copy
    }

    private func downloadAttachment(
        _ attachment: InboxAttachment,
        messageId: Int,
        purpose: AttachmentPurpose
    ) {
        let key = "\(messageId):\(attachment.partIndex)"
        guard !attachmentDownloads.contains(key) else { return }
        attachmentDownloads.insert(key)
        Task { @MainActor in
            defer { attachmentDownloads.remove(key) }
            guard let file = await store.fetchInboxAttachment(
                messageId: messageId,
                partIndex: attachment.partIndex
            ) else {
                return
            }
            switch purpose {
            case .preview:
                onPreview(file)
            case .copy:
                let fallbackName = attachment.displayName
                let copyFile: DownloadedFolderFile
                if file.filename.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    copyFile = DownloadedFolderFile(
                        loadID: file.loadID,
                        data: file.data,
                        filename: fallbackName,
                        mimeType: file.mimeType,
                        lastModified: file.lastModified,
                        isDangerousInline: file.isDangerousInline
                    )
                } else {
                    copyFile = file
                }
                if MenuBarClipboard.copyDownloadedFile(copyFile) {
                    showLocalFeedback("已复制 \(copyFile.filename)")
                } else if let fallback = MenuBarClipboard.fallbackFilename(fallbackName) {
                    showLocalFeedback("已复制文件名 \(fallback)")
                } else {
                    showLocalFeedback("复制失败，请重试")
                }
            }
        }
    }

    private func scheduleSearch(_ query: String) {
        searchTask?.cancel()
        searchTask = Task { @MainActor in
            try? await Task.sleep(nanoseconds: 300_000_000)
            guard !Task.isCancelled else { return }
            await store.setInboxSearch(query)
        }
    }

    private func showLocalFeedback(_ message: String) {
        localFeedback = message
        feedbackClearTask?.cancel()
        feedbackClearTask = Task { @MainActor in
            try? await Task.sleep(nanoseconds: 2_500_000_000)
            guard !Task.isCancelled else { return }
            if localFeedback == message {
                localFeedback = nil
            }
        }
    }

    // MARK: - Domain helpers

    private func effectiveReturnedCandidate(_ filing: ReturnedFiling) -> ReturnedFilingCandidate? {
        let valid = filing.candidates.filter(Self.isValidReturnedCandidate)
        if let picked = pickedReturnedCandidate,
           let selected = valid.first(where: { $0.id == picked }) {
            return selected
        }
        return valid.first
    }

    private static func isValidReturnedCandidate(_ candidate: ReturnedFilingCandidate) -> Bool {
        if candidate.targetKind == "contract" {
            return (candidate.contractId ?? 0) > 0
        }
        return candidate.caseId > 0
    }

    private func returnedStatusText(_ filing: ReturnedFiling) -> String {
        let label = filing.statusLabel.trimmingCharacters(in: .whitespacesAndNewlines)
        if !label.isEmpty { return label }
        switch filing.status {
        case "filed": return "已存入卷宗"
        case "needs_confirm": return "待确认案件"
        case "failed": return "归位失败"
        default: return filing.status.isEmpty ? "归位记录" : filing.status
        }
    }

    private func returnedStatusColor(_ status: String) -> Color {
        switch status {
        case "filed": return FachuanColor.statusGreenFg
        case "needs_confirm": return FachuanColor.statusYellowFg
        case "failed": return FachuanColor.statusRedFg
        default: return FachuanColor.mutedForeground
        }
    }

    private func bodyText(for detail: InboxMessageDetail) -> String {
        let text = detail.bodyText.trimmingCharacters(in: .whitespacesAndNewlines)
        if !text.isEmpty { return detail.bodyText }
        return Self.stripHTML(detail.bodyHtml)
    }

    private func displaySubject(_ subject: String) -> String {
        let trimmed = subject.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "（无主题）" : trimmed
    }

    private func senderDisplay(_ sender: String, fallback: String) -> String {
        let who = sender.trimmingCharacters(in: .whitespacesAndNewlines)
        if !who.isEmpty { return who }
        let source = fallback.trimmingCharacters(in: .whitespacesAndNewlines)
        return source.isEmpty ? "未知发件人" : source
    }

    private func sourceTagColors(_ sourceType: String) -> (foreground: Color, background: Color) {
        switch sourceType {
        case "court", "court_sms":
            return (FachuanColor.statusBlueFg, FachuanColor.statusBlueBg)
        default:
            return (FachuanColor.mutedForeground, FachuanColor.muted.opacity(0.75))
        }
    }

    private var emptyTitle: String {
        let query = store.inboxSearch.trimmingCharacters(in: .whitespacesAndNewlines)
        if !query.isEmpty { return "没有匹配「\(query)」的消息" }
        if store.inboxUnreadOnly { return "没有未读消息" }
        if store.inboxSourceFilter != .all { return "这一分类下暂无消息" }
        return "收件箱是空的"
    }

    private var emptyDetail: String? {
        let query = store.inboxSearch.trimmingCharacters(in: .whitespacesAndNewlines)
        if !query.isEmpty || store.inboxUnreadOnly || store.inboxSourceFilter != .all {
            return "调整筛选条件后再试"
        }
        return "点右上角 ↻ 同步一张网与邮箱"
    }

    // MARK: - Time grouping

    private enum InboxTimeGroup: String, CaseIterable, Hashable {
        case today
        case yesterday
        case week
        case earlier

        var title: String {
            switch self {
            case .today: return "今天"
            case .yesterday: return "昨天"
            case .week: return "本周"
            case .earlier: return "更早"
            }
        }
    }

    private struct InboxTimeSection: Identifiable {
        let group: InboxTimeGroup
        let rows: [InboxMessageRow]

        var id: String { group.rawValue }
    }

    private var inboxSections: [InboxTimeSection] {
        groupedSections()
    }

    private func groupedSections(now: Date = Date()) -> [InboxTimeSection] {
        let calendar = Self.shanghaiCalendar()
        let today = calendar.startOfDay(for: now)
        let yesterday = calendar.date(byAdding: .day, value: -1, to: today) ?? today
        let weekStart = calendar.date(byAdding: .day, value: -6, to: today) ?? today
        var buckets: [InboxTimeGroup: [InboxMessageRow]] = [:]
        for row in store.inboxMessages {
            let group: InboxTimeGroup
            if let date = Self.parseReceivedAt(row.receivedAt) {
                let day = calendar.startOfDay(for: date)
                if day >= today {
                    group = .today
                } else if day >= yesterday {
                    group = .yesterday
                } else if day >= weekStart {
                    group = .week
                } else {
                    group = .earlier
                }
            } else {
                group = .earlier
            }
            buckets[group, default: []].append(row)
        }
        return InboxTimeGroup.allCases.compactMap { group in
            guard let rows = buckets[group], !rows.isEmpty else { return nil }
            return InboxTimeSection(group: group, rows: rows)
        }
    }

    private static let shanghaiTimeZone = TimeZone(identifier: "Asia/Shanghai") ?? .current

    private static func shanghaiCalendar() -> Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.locale = Locale(identifier: "zh_CN")
        calendar.timeZone = shanghaiTimeZone
        return calendar
    }

    /// 可靠解析后端 `received_at`（ISO-8601，带或不带时区/微秒）。
    /// 无时区串按 Asia/Shanghai 解释（系统缺少该时区时回退 `.current`）；解析失败返回 nil，由调用方归入「更早」。
    private static func parseReceivedAt(_ raw: String) -> Date? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        let isoFractional = ISO8601DateFormatter()
        isoFractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = isoFractional.date(from: trimmed) { return date }
        let isoPlain = ISO8601DateFormatter()
        isoPlain.formatOptions = [.withInternetDateTime]
        if let date = isoPlain.date(from: trimmed) { return date }
        let naive = DateFormatter()
        naive.locale = Locale(identifier: "en_US_POSIX")
        naive.timeZone = shanghaiTimeZone
        for format in [
            "yyyy-MM-dd'T'HH:mm:ss.SSSSSS",
            "yyyy-MM-dd'T'HH:mm:ss.SSS",
            "yyyy-MM-dd'T'HH:mm:ss",
            "yyyy-MM-dd HH:mm:ss",
            "yyyy-MM-dd'T'HH:mm",
        ] {
            naive.dateFormat = format
            if let date = naive.date(from: trimmed) { return date }
        }
        return nil
    }

    private func rowTimeText(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "" }
        guard let date = Self.parseReceivedAt(trimmed) else {
            return trimmed.count > 16 ? String(trimmed.prefix(16)) : trimmed
        }
        let calendar = Self.shanghaiCalendar()
        let now = Date()
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = calendar
        formatter.timeZone = Self.shanghaiTimeZone
        if calendar.isDate(date, inSameDayAs: now) {
            formatter.dateFormat = "HH:mm"
        } else if calendar.component(.year, from: date) == calendar.component(.year, from: now) {
            formatter.dateFormat = "M月d日"
        } else {
            formatter.dateFormat = "yyyy年M月d日"
        }
        return formatter.string(from: date)
    }

    private func detailTimeText(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "" }
        guard let date = Self.parseReceivedAt(trimmed) else { return trimmed }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = Self.shanghaiCalendar()
        formatter.timeZone = Self.shanghaiTimeZone
        formatter.dateFormat = "yyyy-MM-dd HH:mm"
        return formatter.string(from: date)
    }

    // MARK: - Safe HTML fallback

    /// 仅在 `bodyText` 为空时把 `bodyHtml` 安全降级为纯文本：先整体丢弃脚本/样式/头部与注释，
    /// 再去除标签并解码常见实体；不加载 WKWebView、不执行任何脚本或事件属性。
    private static func stripHTML(_ html: String) -> String {
        guard !html.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return "" }
        var text = html
        let droppedPatterns = [
            "(?is)<script\\b[^>]*>.*?</script\\s*>",
            "(?is)<style\\b[^>]*>.*?</style\\s*>",
            "(?is)<head\\b[^>]*>.*?</head\\s*>",
            "(?is)<!--.*?-->",
            // 未闭合的脚本/样式同样从起点丢弃到末尾，避免把脚本正文当文本展示。
            "(?is)<script\\b[^>]*>.*$",
            "(?is)<style\\b[^>]*>.*$",
        ]
        for pattern in droppedPatterns {
            text = text.replacingOccurrences(of: pattern, with: " ", options: .regularExpression)
        }
        text = text.replacingOccurrences(of: "(?i)<br\\s*/?>", with: "\n", options: .regularExpression)
        text = text.replacingOccurrences(
            of: "(?i)</?(p|div|li|tr|h[1-6]|section|article|blockquote|table|ul|ol)\\b[^>]*>",
            with: "\n",
            options: .regularExpression
        )
        text = text.replacingOccurrences(of: "<[^>]+>", with: "", options: .regularExpression)
        text = decodeHTMLEntities(text)
        text = text.replacingOccurrences(of: "[\t \u{00A0}]+", with: " ", options: .regularExpression)
        text = text.replacingOccurrences(of: " *\n *", with: "\n", options: .regularExpression)
        text = text.replacingOccurrences(of: "\n{3,}", with: "\n\n", options: .regularExpression)
        return text.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private static func decodeHTMLEntities(_ input: String) -> String {
        guard input.contains("&") else { return input }
        var text = input
        let named: [(String, String)] = [
            ("&nbsp;", " "),
            ("&lt;", "<"),
            ("&gt;", ">"),
            ("&quot;", "\""),
            ("&apos;", "'"),
            ("&mdash;", "—"),
            ("&ndash;", "–"),
            ("&hellip;", "…"),
            ("&ldquo;", "“"),
            ("&rdquo;", "”"),
            ("&lsquo;", "‘"),
            ("&rsquo;", "’"),
            ("&middot;", "·"),
        ]
        for (entity, replacement) in named {
            text = text.replacingOccurrences(of: entity, with: replacement)
        }
        text = decodeNumericEntities(in: text)
        return text.replacingOccurrences(of: "&amp;", with: "&")
    }

    private static func decodeNumericEntities(in input: String) -> String {
        guard input.contains("&#") else { return input }
        guard let regex = try? NSRegularExpression(
            pattern: "&#(?:[xX]([0-9A-Fa-f]{1,6})|([0-9]{1,7}));"
        ) else {
            return input
        }
        let original = input as NSString
        let matches = regex.matches(in: input, range: NSRange(location: 0, length: original.length))
        guard !matches.isEmpty else { return input }
        var result = input
        for match in matches.reversed() {
            let hexRange = match.range(at: 1)
            let decimalRange = match.range(at: 2)
            let value: UInt32?
            if hexRange.location != NSNotFound {
                value = UInt32(original.substring(with: hexRange), radix: 16)
            } else if decimalRange.location != NSNotFound {
                value = UInt32(original.substring(with: decimalRange), radix: 10)
            } else {
                value = nil
            }
            guard let value, let scalar = Unicode.Scalar(value) else { continue }
            result = (result as NSString).replacingCharacters(in: match.range, with: String(scalar))
        }
        return result
    }
}

import Foundation
import SwiftUI
import FachuanKit

// 菜单栏收件箱页签 · 右栏详情、附件、候选项目、回传件归位与底部动作条。

extension MenuBarInboxPane {
    var rightPanel: some View {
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

    /// 只留错误条；成功/提示走底部悬浮 toast，不把详情区往下顶。
    @ViewBuilder
    private var feedbackArea: some View {
        if store.lastError != nil {
            MenuBarErrorBanner(
                message: store.lastError,
                onDismiss: { store.clearError() },
                onRetry: { Task { @MainActor in _ = await store.retryLastFailure() } }
            )
            .padding(.horizontal, 12)
            .padding(.top, 10)
        }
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
}

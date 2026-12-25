import Foundation
import SwiftUI
import FachuanKit

// 菜单栏收件箱页签 · 动作回调、领域格式化、时间分组与安全 HTML 纯文本降级。

extension MenuBarInboxPane {
    // MARK: - Actions

    func toggleRead(_ detail: InboxMessageDetail) {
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

    func confirmReturnedFiling(_ filing: ReturnedFiling) {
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

    enum AttachmentPurpose {
        case preview
        case copy
    }

    func downloadAttachment(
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
                    showToast("已复制 \(copyFile.filename)")
                } else if let fallback = MenuBarClipboard.fallbackFilename(fallbackName) {
                    showToast("已复制文件名 \(fallback)")
                } else {
                    showToast("复制失败，请重试", style: .error)
                }
            }
        }
    }

    func scheduleSearch(_ query: String) {
        searchTask?.cancel()
        searchTask = Task { @MainActor in
            try? await Task.sleep(nanoseconds: 300_000_000)
            guard !Task.isCancelled else { return }
            await store.setInboxSearch(query)
        }
    }

    func showToast(_ message: String, style: MenuBarToastMessage.Style = .success) {
        toastTask?.cancel()
        toast = MenuBarToastMessage(text: message, style: style)
        toastTask = Task { @MainActor in
            try? await Task.sleep(for: .seconds(2.2))
            guard !Task.isCancelled else { return }
            if toast?.text == message { toast = nil }
        }
    }

    // MARK: - Domain helpers

    func effectiveReturnedCandidate(_ filing: ReturnedFiling) -> ReturnedFilingCandidate? {
        let valid = filing.candidates.filter(Self.isValidReturnedCandidate)
        if let picked = pickedReturnedCandidate,
           let selected = valid.first(where: { $0.id == picked }) {
            return selected
        }
        return valid.first
    }

    static func isValidReturnedCandidate(_ candidate: ReturnedFilingCandidate) -> Bool {
        if candidate.targetKind == "contract" {
            return (candidate.contractId ?? 0) > 0
        }
        return candidate.caseId > 0
    }

    func returnedStatusText(_ filing: ReturnedFiling) -> String {
        let label = filing.statusLabel.trimmingCharacters(in: .whitespacesAndNewlines)
        if !label.isEmpty { return label }
        switch filing.status {
        case "filed": return "已存入卷宗"
        case "needs_confirm": return "待确认案件"
        case "failed": return "归位失败"
        default: return filing.status.isEmpty ? "归位记录" : filing.status
        }
    }

    func returnedStatusColor(_ status: String) -> Color {
        switch status {
        case "filed": return FachuanColor.statusGreenFg
        case "needs_confirm": return FachuanColor.statusYellowFg
        case "failed": return FachuanColor.statusRedFg
        default: return FachuanColor.mutedForeground
        }
    }

    func bodyText(for detail: InboxMessageDetail) -> String {
        let text = detail.bodyText.trimmingCharacters(in: .whitespacesAndNewlines)
        if !text.isEmpty { return detail.bodyText }
        return Self.stripHTML(detail.bodyHtml)
    }

    func displaySubject(_ subject: String) -> String {
        let trimmed = subject.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "（无主题）" : trimmed
    }

    func senderDisplay(_ sender: String, fallback: String) -> String {
        let who = sender.trimmingCharacters(in: .whitespacesAndNewlines)
        if !who.isEmpty { return who }
        let source = fallback.trimmingCharacters(in: .whitespacesAndNewlines)
        return source.isEmpty ? "未知发件人" : source
    }

    func sourceTagColors(_ sourceType: String) -> (foreground: Color, background: Color) {
        switch sourceType {
        case "court", "court_sms":
            return (FachuanColor.statusBlueFg, FachuanColor.statusBlueBg)
        default:
            return (FachuanColor.mutedForeground, FachuanColor.muted.opacity(0.75))
        }
    }

    var emptyTitle: String {
        let query = store.inboxSearch.trimmingCharacters(in: .whitespacesAndNewlines)
        if !query.isEmpty { return "没有匹配「\(query)」的消息" }
        if store.inboxUnreadOnly { return "没有未读消息" }
        if store.inboxSourceFilter != .all { return "这一分类下暂无消息" }
        return "收件箱是空的"
    }

    var emptyDetail: String? {
        let query = store.inboxSearch.trimmingCharacters(in: .whitespacesAndNewlines)
        if !query.isEmpty || store.inboxUnreadOnly || store.inboxSourceFilter != .all {
            return "调整筛选条件后再试"
        }
        return "点右上角 ↻ 同步一张网与邮箱"
    }

    // MARK: - Time grouping

    enum InboxTimeGroup: String, CaseIterable, Hashable {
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

    struct InboxTimeSection: Identifiable {
        let group: InboxTimeGroup
        let rows: [InboxMessageRow]

        var id: String { group.rawValue }
    }

    var inboxSections: [InboxTimeSection] {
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

    func rowTimeText(_ raw: String) -> String {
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

    func detailTimeText(_ raw: String) -> String {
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

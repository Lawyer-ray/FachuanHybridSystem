import SwiftUI
import FachuanKit

// 菜单栏收款发票页签的共享行控件、项目选择器、已绑定卡片与纯展示格式化器。

// MARK: - 左栏行（原型 `.msg-item`：未处理左主色竖条，选中 surface-active 白底 + hairline）

@MainActor
struct MenuBarFinanceRowButton<Label: View>: View {
    let rowKey: String
    let selected: Bool
    let pending: Bool
    let theme: MenuBarTheme
    let action: () -> Void
    @ViewBuilder let label: () -> Label

    @Environment(\.colorScheme) private var colorScheme
    @State private var hovering = false

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 8, style: .continuous)
        Button(action: action) { label() }
            .buttonStyle(.plain)
            .onHover { hovering = $0 }
            .contentShape(shape)
            .background(
                selected
                    ? theme.surfaceActive(for: colorScheme)
                    : (hovering ? theme.surfaceHover(for: colorScheme) : Color.clear),
                in: shape
            )
            .overlay(alignment: .leading) {
                if pending {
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
            .accessibilityAddTraits(selected ? [.isSelected] : [])
    }
}

// MARK: - 通用可选行（候选 / 可选项目 / 收款选项）

@MainActor
struct MenuBarFinancePickRow: View {
    let title: String
    let subtitle: String?
    let trailing: String?
    let isSelected: Bool
    let theme: MenuBarTheme
    let action: @MainActor () -> Void

    @Environment(\.colorScheme) private var colorScheme

    /// 原型 `.cand-opt`：圆角 9、padding 8/10、pane-card-strong 底；选中态主色描边 + 淡光晕。
    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 9, style: .continuous)
        Button {
            action()
        } label: {
            HStack(alignment: .top, spacing: 10) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(title)
                        .font(.system(size: 12.5, weight: .semibold))
                        .foregroundStyle(theme.fg(for: colorScheme))
                        .lineLimit(2)
                        .multilineTextAlignment(.leading)
                    if let subtitle, !subtitle.isEmpty {
                        Text(subtitle)
                            .font(.system(size: 11))
                            .foregroundStyle(theme.fgMuted(for: colorScheme))
                            .lineLimit(3)
                            .fixedSize(horizontal: false, vertical: true)
                            .multilineTextAlignment(.leading)
                    }
                }
                Spacer(minLength: 0)
                if let trailing, !trailing.isEmpty {
                    Text(trailing)
                        .font(.system(size: 11).monospacedDigit())
                        .foregroundStyle(theme.fgMuted(for: colorScheme))
                        .lineLimit(2)
                        .multilineTextAlignment(.trailing)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 8)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(theme.cardFillStrong(for: colorScheme), in: shape)
            .overlay(
                shape.strokeBorder(
                    isSelected ? theme.accent(for: colorScheme) : theme.borderColor(for: colorScheme),
                    lineWidth: 1
                )
            )
            .shadow(color: isSelected ? theme.accentSoft(for: colorScheme) : .clear, radius: 1.5)
            .contentShape(shape)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(accessibilityText)
        .accessibilityAddTraits(isSelected ? [.isSelected] : [])
    }

    private var accessibilityText: String {
        [title, subtitle, trailing]
            .compactMap { $0 }
            .filter { !$0.isEmpty }
            .joined(separator: "，")
    }
}

// MARK: - 「换个项目」搜索选择器

@MainActor
struct MenuBarFinanceContractPicker: View {
    let theme: MenuBarTheme
    let contracts: [SelectableContract]
    let selectedContractId: Int?
    let onSelect: @MainActor (SelectableContract) -> Void
    let onSearch: @MainActor (String) async -> Void
    @Binding var search: String

    @State private var isLoading = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            MenuBarSearchField("搜索项目名称或建档号", text: $search)
            if isLoading {
                HStack(spacing: 6) {
                    ProgressView()
                        .controlSize(.mini)
                    Text("正在搜索项目…")
                        .font(.system(size: 11))
                        .foregroundStyle(FachuanColor.mutedForeground)
                    Spacer(minLength: 0)
                }
                .padding(.vertical, 4)
            } else if contracts.isEmpty {
                Text(search.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "暂无可选项目" : "没有匹配的项目")
                    .font(.system(size: 11))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(.vertical, 4)
            } else {
                LazyVStack(spacing: 5) {
                    ForEach(contracts) { contract in
                        MenuBarFinancePickRow(
                            title: contract.name.isEmpty ? "项目 #\(contract.id)" : contract.name,
                            subtitle: MenuBarFinanceFormat.contractHint(contract),
                            trailing: MenuBarFinanceFormat.contractOutstandingText(contract),
                            isSelected: selectedContractId == contract.id,
                            theme: theme,
                            action: { onSelect(contract) }
                        )
                    }
                }
            }
        }
        .task(id: search) {
            isLoading = true
            if !search.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                try? await Task.sleep(for: .milliseconds(200))
                if Task.isCancelled { return }
            }
            await onSearch(search)
            if !Task.isCancelled {
                isLoading = false
            }
        }
    }
}

// MARK: - 备注输入

@MainActor
struct MenuBarFinanceNoteField: View {
    let placeholder: String
    @Binding var text: String

    var body: some View {
        TextField(placeholder, text: $text)
            .textFieldStyle(.plain)
            .font(.system(size: 12))
            .foregroundStyle(FachuanColor.foreground)
            .padding(.horizontal, 8)
            .frame(height: 28)
            .background(
                FachuanColor.card.opacity(0.80),
                in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
            )
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                    .strokeBorder(FachuanColor.border.opacity(0.9), lineWidth: 0.75)
            )
    }
}

// MARK: - 已绑定发票卡片

@MainActor
struct MenuBarConfirmedInvoiceCard: View {
    let row: ConfirmedInvoice
    let projectId: Int?
    let theme: MenuBarTheme
    let store: MenuBarWorkbenchStore
    let actions: MenuBarActionHandlers
    let onSelect: (@MainActor () -> Void)?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(MenuBarFinanceFormat.amountText(row.totalAmount, empty: "金额未识别"))
                    .font(.system(size: onSelect == nil ? 21 : 13, weight: .semibold).monospacedDigit())
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Spacer(minLength: 0)
                MenuBarTag(
                    text: "已绑定",
                    foreground: FachuanColor.statusGreenFg,
                    background: FachuanColor.statusGreenBg
                )
            }
            if !row.buyerName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                Text(row.buyerName)
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(2)
            }
            VStack(alignment: .leading, spacing: 3) {
                Text("发票文件")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(FachuanColor.mutedForeground)
                Text(row.displayFilename.isEmpty ? "发票文件已生成" : row.displayFilename)
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(FachuanColor.foreground)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(8)
            .menuBarCard(theme: theme, cornerRadius: FachuanRadius.ctl)

            HStack(spacing: 8) {
                Button("复制") {
                    Task { @MainActor in
                        _ = await store.copyConfirmedInvoice(
                            invoiceId: row.invoiceId,
                            displayFilename: row.displayFilename,
                            intakeId: row.intakeId
                        )
                    }
                }
                .buttonStyle(MenuBarPrimaryButtonStyle(theme: theme, compact: onSelect != nil))
                .disabled(row.invoiceId <= 0)

                if let projectId {
                    Button("打开项目") {
                        actions.openWebPath("/projects/\(projectId)")
                    }
                    .buttonStyle(MenuBarSecondaryButtonStyle(theme: theme, compact: onSelect != nil))
                }

                Spacer(minLength: 0)

                if let onSelect {
                    Button("查看") {
                        onSelect()
                    }
                    .buttonStyle(MenuBarQuietButtonStyle(theme: theme, compact: true))
                }
            }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .menuBarCard(theme: theme, cornerRadius: FachuanRadius.card, strong: true)
    }
}

// MARK: - 纯展示格式化

enum MenuBarFinanceFormat {
    static func trimmed(_ raw: String?) -> String {
        raw?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    }

    static func decimal(_ raw: String?) -> Double? {
        let text = trimmed(raw)
        guard !text.isEmpty else { return nil }
        return Double(text.replacingOccurrences(of: ",", with: ""))
    }

    static func amountText(_ raw: String?, empty: String = "—") -> String {
        let text = trimmed(raw)
        guard !text.isEmpty else { return empty }
        if text.contains("¥") || text.contains("￥") { return text }
        guard let value = decimal(text), value.isFinite else { return "¥\(text)" }
        let formatter = NumberFormatter()
        formatter.locale = Locale(identifier: "zh_CN")
        formatter.numberStyle = .decimal
        formatter.minimumFractionDigits = 2
        formatter.maximumFractionDigits = 2
        let formatted = formatter.string(from: NSNumber(value: value)) ?? text
        return "¥\(formatted)"
    }

    static func shortDate(_ raw: String?) -> String {
        let text = trimmed(raw)
        guard !text.isEmpty else { return "—" }
        guard text.count >= 10 else { return text }
        let prefix = String(text.prefix(10))
        let parts = prefix.split(separator: "-")
        if parts.count == 3, parts.allSatisfy({ $0.allSatisfy(\.isNumber) }) {
            return prefix
        }
        return text
    }

    static func payerText(_ item: PaymentIntakeItem) -> String {
        let display = trimmed(item.displayPayer)
        if !display.isEmpty { return display }
        let payer = trimmed(item.payerName)
        if !payer.isEmpty { return payer }
        return "付款人未识别"
    }

    static func buyerText(_ item: InvoiceIntakeItem) -> String {
        let buyer = trimmed(item.buyerName)
        return buyer.isEmpty ? "购买方未识别" : buyer
    }

    static func reasonsText(_ reasons: [String]) -> String? {
        let parts = reasons.map { trimmed($0) }.filter { !$0.isEmpty }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    static func candidateTitle(_ candidate: IntakeCandidate) -> String {
        let name = trimmed(candidate.contractName)
        return name.isEmpty ? "项目 #\(candidate.contractId)" : name
    }

    static func candidateOutstandingText(_ candidate: IntakeCandidate) -> String? {
        let amount = trimmed(candidate.outstandingAmount)
        guard !amount.isEmpty else { return nil }
        return "未收 \(amountText(amount))"
    }

    static func contractHint(_ contract: SelectableContract) -> String? {
        var parts: [String] = []
        let feeMode = trimmed(contract.feeMode)
        if !feeMode.isEmpty { parts.append(feeMode) }
        let expires = trimmed(contract.expiresNote)
        if !expires.isEmpty { parts.append(expires) }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    static func contractOutstandingText(_ contract: SelectableContract) -> String? {
        let amount = trimmed(contract.outstandingAmount)
        guard !amount.isEmpty else { return nil }
        return "尚欠 \(amountText(amount))"
    }

    static func paymentOptionTitle(_ option: PaymentOption) -> String {
        let amount = amountText(option.amount)
        let date = shortDate(option.receivedAt)
        return date == "—" ? amount : "\(amount) · \(date)"
    }

    static func paymentPickLabel(_ confidence: String?) -> String? {
        let value = trimmed(confidence)
        guard !value.isEmpty else { return nil }
        switch value {
        case "exact": return "已预选收款"
        case "amount_mismatch": return "金额与收款不符"
        case "ambiguous": return "多笔收款，请自选"
        case "no_payment": return "先开票后付款"
        case "red_offset": return "红字发票（冲销原票）"
        case "red_unmatched": return "红字发票，原票不在系统里"
        default: return value
        }
    }

    static func paymentPickSummary(confidence: String?, note: String) -> String? {
        let label = paymentPickLabel(confidence)
        let trimmedNote = trimmed(note)
        switch (label, trimmedNote.isEmpty) {
        case let (label?, false): return "\(label)（\(trimmedNote)）"
        case let (label?, true): return label
        case (nil, false): return trimmedNote
        default: return nil
        }
    }

    static func offsetSummary(_ offset: OffsetInvoice) -> String {
        var parts: [String] = []
        let number = trimmed(offset.invoiceNumber)
        parts.append(number.isEmpty ? "发票 #\(offset.id)" : number)
        if let amount = offset.totalAmount, !trimmed(amount).isEmpty {
            parts.append(amountText(amount))
        }
        let contract = trimmed(offset.contractName)
        if !contract.isEmpty { parts.append(contract) }
        return parts.joined(separator: " · ")
    }

    static func groupItemSummary(_ item: GroupItem) -> String {
        var parts: [String] = []
        let number = trimmed(item.invoiceNumber)
        if !number.isEmpty { parts.append(shortInvoiceNumber(number)) }
        if let amount = item.totalAmount, !trimmed(amount).isEmpty {
            parts.append(amountText(amount))
        }
        return parts.isEmpty ? "发票 #\(item.intakeId ?? item.invoiceId ?? 0)" : parts.joined(separator: " · ")
    }

    static func reissueCandidateLabel(_ candidate: InvoiceIntakeItem) -> String {
        var parts: [String] = []
        parts.append(shortInvoiceNumber(candidate.invoiceNumber))
        if let amount = candidate.totalAmount, !trimmed(amount).isEmpty {
            parts.append(amountText(amount))
        }
        let buyer = trimmed(candidate.buyerName)
        if !buyer.isEmpty { parts.append(buyer) }
        return parts.joined(separator: " · ")
    }

    static func shortInvoiceNumber(_ raw: String) -> String {
        let text = trimmed(raw)
        guard !text.isEmpty else { return "号码未识别" }
        return text.count > 6 ? "…\(text.suffix(6))" : text
    }

    static func canReenact(group: RedGroup) -> Bool {
        guard let original = group.original,
              let redAmount = decimal(group.red.totalAmount), redAmount < 0,
              let reissue = group.reissue,
              let newIntakeId = reissue.intakeId, newIntakeId > 0,
              let newAmount = decimal(reissue.totalAmount), newAmount > 0,
              let originalAmount = decimal(original.totalAmount) else {
            return false
        }
        return abs(newAmount - abs(originalAmount)) <= 0.005
    }
}

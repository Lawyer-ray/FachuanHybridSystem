// TaskCenterView 微信来件自动入卷分区与状态中文化映射。
import Foundation
import SwiftUI
import FachuanKit

/// 微信来件状态的中文化与语义色纯值映射（与后端 `IntakeStatus` 逐项对齐）。
public struct IntakeStatusBadge: Equatable, Sendable {
    public let label: String
    public let tone: TaskCenterStatusTone

    public init(label: String, tone: TaskCenterStatusTone) {
        self.label = label
        self.tone = tone
    }
}

public extension TaskCenterView {
    static func intakeStatusPresentation(_ rawStatus: String) -> IntakeStatusBadge {
        switch rawStatus.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "pending":
            return IntakeStatusBadge(label: "待处理", tone: .pending)
        case "unmatched_client":
            return IntakeStatusBadge(label: "未匹配客户", tone: .pending)
        case "no_contract":
            return IntakeStatusBadge(label: "未匹配项目", tone: .pending)
        case "no_binding":
            return IntakeStatusBadge(label: "未绑定文件夹", tone: .pending)
        case "filed":
            return IntakeStatusBadge(label: "已入卷", tone: .success)
        case "review_created":
            return IntakeStatusBadge(label: "已入卷 · 已建审查", tone: .success)
        case "review_skipped":
            return IntakeStatusBadge(label: "已入卷 · 未建审查", tone: .muted)
        case "failed":
            return IntakeStatusBadge(label: "处理失败", tone: .failure)
        case "skipped":
            return IntakeStatusBadge(label: "已跳过", tone: .muted)
        case "":
            return IntakeStatusBadge(label: "未知状态", tone: .muted)
        default:
            return IntakeStatusBadge(label: rawStatus, tone: .muted)
        }
    }

    static func intakeFileIcon(for record: WeChatIntakeRecord) -> (symbol: String, bg: Color, fg: Color) {
        let ext = record.fileExt.trimmingCharacters(in: CharacterSet(charactersIn: ". ")).lowercased()
        let fallbackExt = (record.fileTitle as NSString).pathExtension.lowercased()
        switch ext.isEmpty ? fallbackExt : ext {
        case "doc", "docx":
            return ("doc.text.fill", FachuanColor.statusBlueBg, FachuanColor.statusBlueFg)
        case "pdf":
            return ("doc.richtext.fill", FachuanColor.statusRedBg, FachuanColor.statusRedFg)
        case "xls", "xlsx", "csv":
            return ("tablecells.fill", FachuanColor.statusGreenBg, FachuanColor.statusGreenFg)
        case "png", "jpg", "jpeg", "webp", "heic":
            return ("photo.fill", FachuanColor.statusPurpleBg, FachuanColor.statusPurpleFg)
        default:
            return ("doc.fill", FachuanColor.muted, FachuanColor.mutedForeground)
        }
    }

    private var intakeVisibleLimit: Int { 12 }

    var wechatIntakeSection: some View {
        let visible = intakeExpanded ? wechatIntakeRecords : Array(wechatIntakeRecords.prefix(intakeVisibleLimit))
        let hidden = wechatIntakeRecords.count - visible.count
        return VStack(alignment: .leading, spacing: 10) {
            Button {
                FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.16)) {
                    showIntake.toggle()
                }
            } label: {
                HStack(spacing: 7) {
                    Image(systemName: showIntake ? "chevron.down" : "chevron.right")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .frame(width: 12)
                        .accessibilityHidden(true)
                    Text("微信来件自动入卷")
                        .fachuanFont(.lead, weight: .semibold)
                        .foregroundStyle(FachuanColor.foreground)
                    Text(TaskCenterModel.wechatIntakeSummaryText(loaded: wechatIntakeRecords.count, total: wechatIntakeTotal))
                        .fachuanFont(.micro, weight: .medium)
                        .monospacedDigit()
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 2)
                        .background(FachuanColor.muted, in: Capsule())
                    Spacer(minLength: 0)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .fachuanInteractivePointer()

            if showIntake {
                VStack(spacing: 0) {
                    ForEach(Array(visible.enumerated()), id: \.element.id) { idx, record in
                        intakeRow(record)
                        if idx < visible.count - 1 {
                            Rectangle()
                                .fill(FachuanColor.borderLight)
                                .frame(height: 0.5)
                                .padding(.leading, 56)
                                .padding(.trailing, 12)
                        }
                    }
                    if hidden > 0 {
                        Rectangle()
                            .fill(FachuanColor.borderLight)
                            .frame(height: 0.5)
                        Button {
                            intakeExpanded = true
                        } label: {
                            HStack(spacing: 5) {
                                Text("展开其余 \(hidden) 条来件")
                                Image(systemName: "chevron.down")
                                    .font(.system(size: 9, weight: .semibold))
                            }
                            .fachuanFont(.micro, weight: .medium)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .frame(maxWidth: .infinity)
                            .frame(height: 32)
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .fachuanInteractivePointer()
                        .accessibilityIdentifier("taskCenter.intake.showMore")
                        .accessibilityLabel("还有 \(hidden) 条微信来件")
                    }
                }
                .background(
                    FachuanColor.card.opacity(colorScheme == .dark ? 0.65 : 0.90),
                    in: RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
                        .strokeBorder(FachuanColor.border.opacity(0.85), lineWidth: 0.75)
                )
            }
        }
    }

    private func intakeRow(_ record: WeChatIntakeRecord) -> some View {
        let icon = Self.intakeFileIcon(for: record)
        let badge = Self.intakeStatusPresentation(record.status)
        let badgeColors = intakeBadgeColors(badge.tone)
        let subtitleParts: [String] = [
            record.contractName.isEmpty ? nil : record.contractName,
            record.clientName.isEmpty || !record.contractName.isEmpty ? nil : record.clientName,
            intakeTimeText(record),
        ].compactMap { $0 }

        return HStack(alignment: .center, spacing: 12) {
            ZStack {
                RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                    .fill(icon.bg)
                Image(systemName: icon.symbol)
                    .font(.system(size: 13.5, weight: .medium))
                    .foregroundStyle(icon.fg)
                    .accessibilityHidden(true)
            }
            .frame(width: 34, height: 34)

            VStack(alignment: .leading, spacing: 3) {
                Text(record.fileTitle.isEmpty ? "未命名来件" : record.fileTitle)
                    .fachuanFont(.small, weight: .medium)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                    .truncationMode(.middle)

                if !subtitleParts.isEmpty {
                    Text(subtitleParts.joined(separator: " · "))
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(1)
                }

                if !record.errorMessage.isEmpty {
                    Text(record.errorMessage)
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.statusRedFg)
                        .lineLimit(1)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)

            HStack(spacing: 8) {
                Text(badge.label)
                    .fachuanFont(.micro, weight: .medium)
                    .foregroundStyle(badgeColors.fg)
                    .padding(.horizontal, 7.5)
                    .padding(.vertical, 2.5)
                    .background(badgeColors.bg, in: Capsule())
                    .fixedSize()

                if record.contractId != nil, let onAskAboutIntake {
                    Button("追问") { onAskAboutIntake(record) }
                        .buttonStyle(.bordered)
                        .controlSize(.mini)
                }
                if record.contractId != nil, let onOpenIntakeInWeb {
                    Button("Web") { onOpenIntakeInWeb(record) }
                        .buttonStyle(.borderless)
                        .controlSize(.mini)
                }
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
    }

    private func intakeBadgeColors(_ tone: TaskCenterStatusTone) -> (bg: Color, fg: Color) {
        switch tone {
        case .pending: return (FachuanColor.statusYellowBg, FachuanColor.statusYellowFg)
        case .running: return (FachuanColor.statusBlueBg, FachuanColor.statusBlueFg)
        case .success: return (FachuanColor.statusGreenBg, FachuanColor.statusGreenFg)
        case .failure: return (FachuanColor.statusRedBg, FachuanColor.statusRedFg)
        case .muted: return (FachuanColor.muted, FachuanColor.mutedForeground)
        }
    }

    private func intakeTimeText(_ record: WeChatIntakeRecord) -> String? {
        if record.messageTimestamp > 0 {
            let date = Date(timeIntervalSince1970: TimeInterval(record.messageTimestamp))
            return date.formatted(.dateTime.month().day().hour().minute())
        }
        let raw = record.createdAt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !raw.isEmpty, let date = FachuanTime.parse(raw) else { return nil }
        return date.formatted(.dateTime.month().day().hour().minute())
    }
}

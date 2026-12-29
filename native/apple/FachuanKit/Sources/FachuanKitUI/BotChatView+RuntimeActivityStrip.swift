// SSE 活动提示（queued / degraded / compaction）与结构化工作进展卡（activity.work）。
import SwiftUI
import FachuanKit

struct RuntimeActivityStatusHostView: View {
    @Environment(\.fachuanActivityStatus) private var status
    @State private var workExpanded = false

    var body: some View {
        VStack(spacing: 0) {
            if let notice = status.notice, !notice.isEmpty {
                let isWarning = notice.contains("降级")
                HStack(spacing: FachuanSpacing.xs) {
                    if notice.contains("正在") {
                        ProgressView().controlSize(.mini)
                    } else {
                        Image(systemName: isWarning ? "exclamationmark.triangle" : "checkmark.circle")
                            .font(FachuanType.micro)
                            .accessibilityHidden(true)
                    }
                    Text(notice)
                        .fachuanFont(.micro)
                        .lineLimit(2)
                    Spacer(minLength: 0)
                }
                .foregroundStyle(isWarning ? FachuanColor.statusYellowFg : FachuanColor.statusBlueFg)
                .padding(.horizontal, FachuanSpacing.lg)
                .padding(.vertical, 4)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(isWarning ? FachuanColor.statusYellowBg : FachuanColor.statusBlueBg)
            }

            if let report = status.workReport {
                workReportBanner(report)
            }
        }
    }

    private func workReportBanner(_ report: WorkReport) -> some View {
        let doneCount = report.steps.filter { $0.state == "received" }.count
        let checkCount = report.steps.filter { $0.state == "check" }.count
        let hasWarning = checkCount > 0 || report.renewal?.blocked == true || !(report.renewal?.conflicts.isEmpty ?? true)
        return VStack(alignment: .leading, spacing: 6) {
            Button {
                workExpanded.toggle()
            } label: {
                HStack(spacing: FachuanSpacing.xs) {
                    Image(systemName: hasWarning ? "checklist.unchecked" : "checklist")
                        .font(FachuanType.micro)
                        .foregroundStyle(hasWarning ? FachuanColor.statusYellowFg : FachuanColor.statusBlueFg)
                        .accessibilityHidden(true)
                    Text(report.topic.isEmpty ? "任务进展" : report.topic)
                        .fachuanFont(.meta, weight: .medium)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                    if !report.steps.isEmpty {
                        Text("\(doneCount)/\(report.steps.count) 步")
                            .fachuanFont(.micro)
                            .monospacedDigit()
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    if !report.artifacts.isEmpty {
                        Text("· \(report.artifacts.count) 份产物")
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.statusGreenFg)
                    }
                    Spacer(minLength: 0)
                    Image(systemName: workExpanded ? "chevron.up" : "chevron.down")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)

            if workExpanded {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(Array(report.steps.enumerated()), id: \.offset) { _, step in
                        HStack(spacing: 6) {
                            Image(systemName: stepIcon(step.state))
                                .font(FachuanType.micro)
                                .foregroundStyle(stepColor(step.state))
                                .accessibilityHidden(true)
                            Text(step.label)
                                .fachuanFont(.micro)
                                .foregroundStyle(FachuanColor.foreground)
                        }
                    }
                    if let renewal = report.renewal, !renewal.conflicts.isEmpty || !renewal.missing.isEmpty {
                        let summary = (renewal.conflicts + renewal.missing).prefix(3).joined(separator: "；")
                        Text("续期/期限核查提醒：\(summary)")
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.statusYellowFg)
                    }
                    if !report.artifacts.isEmpty {
                        HStack(spacing: 6) {
                            ForEach(report.artifacts, id: \.artifactId) { item in
                                Label(item.filename, systemImage: "doc.text")
                                    .fachuanFont(.micro)
                                    .foregroundStyle(FachuanColor.mutedForeground)
                                    .padding(.horizontal, 6)
                                    .padding(.vertical, 2)
                                    .background(FachuanColor.card, in: Capsule())
                            }
                        }
                    }
                    if !report.notice.isEmpty {
                        Text(report.notice)
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                }
                .padding(.top, 2)
            }
        }
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, 6)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.muted.opacity(0.45))
        .overlay(alignment: .bottom) {
            Rectangle().fill(FachuanColor.borderLight).frame(height: 0.5)
        }
    }

    private func stepIcon(_ state: String) -> String {
        switch state {
        case "received": return "checkmark.circle.fill"
        case "check": return "exclamationmark.circle.fill"
        default: return "circle"
        }
    }

    private func stepColor(_ state: String) -> Color {
        switch state {
        case "received": return FachuanColor.statusGreenFg
        case "check": return FachuanColor.statusYellowFg
        default: return FachuanColor.mutedForeground
        }
    }
}

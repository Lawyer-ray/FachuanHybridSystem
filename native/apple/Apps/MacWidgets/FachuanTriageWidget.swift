import SwiftUI
import WidgetKit
import FachuanKit

struct FachuanTriageProvider: TimelineProvider {
    func placeholder(in context: Context) -> MacWidgetEntry {
        MacWidgetEntry(date: Date(), snapshot: MacWidgetSnapshotReader.previewSnapshot())
    }

    func getSnapshot(in context: Context, completion: @escaping (MacWidgetEntry) -> Void) {
        let now = Date()
        let snapshot = context.isPreview
            ? MacWidgetSnapshotReader.previewSnapshot(now: now)
            : MacWidgetSnapshotReader.currentSnapshot(now: now)
        completion(MacWidgetEntry(date: now, snapshot: snapshot))
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<MacWidgetEntry>) -> Void) {
        let now = Date()
        let snapshot = MacWidgetSnapshotReader.currentSnapshot(now: now)
        let entry = MacWidgetEntry(date: now, snapshot: snapshot)
        let refresh = now.addingTimeInterval(WidgetTimelineSchedule.refreshInterval)
        completion(Timeline(entries: [entry], policy: .after(refresh)))
    }
}

/// 《法穿三合一收件待办》：法院短信待配案 / 一张网+邮箱未读 / 待认领收款发票。
struct FachuanTriageWidget: Widget {
    let kind = "FachuanTriageWidget"

    var body: some WidgetConfiguration {
        StaticConfiguration(kind: kind, provider: FachuanTriageProvider()) { entry in
            FachuanTriageWidgetView(entry: entry)
        }
        .configurationDisplayName(Text("法穿三合一收件待办"))
        .description(Text("法院短信待配案、一张网与邮箱未读、待认领收款与发票一屏掌握。"))
        .supportedFamilies([.systemSmall, .systemMedium])
    }
}

struct FachuanTriageWidgetView: View {
    let entry: MacWidgetEntry
    @Environment(\.widgetFamily) private var family

    private var snapshot: WidgetSnapshot { entry.snapshot }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            header
            if !snapshot.isSignedIn {
                signedOutBody
            } else {
                if snapshot.isPrivacyShielded {
                    privacyNote
                }
                triageRows
            }
            Spacer(minLength: 0)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .padding(12)
        .containerBackground(.fill.tertiary, for: .widget)
        .widgetURL(MacWidgetLinks.courtSms)
    }

    private var header: some View {
        HStack(spacing: 6) {
            Image(systemName: "tray.full.fill")
                .font(.caption.weight(.semibold))
                .foregroundStyle(.secondary)
                .accessibilityHidden(true)
            Text("法穿三合一收件待办")
                .font(.caption.weight(.semibold))
                .lineLimit(1)
            Spacer(minLength: 0)
            if snapshot.isPrivacyShielded {
                Image(systemName: "lock.fill")
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(.secondary)
                    .accessibilityHidden(true)
            }
        }
    }

    private var privacyNote: some View {
        Text(WidgetSnapshotStore.privacyShieldMessage)
            .font(.caption2)
            .foregroundStyle(.secondary)
            .lineLimit(2)
    }

    private var signedOutBody: some View {
        VStack(alignment: .leading, spacing: 6) {
            Image(systemName: "lock.open")
                .font(.title3)
                .foregroundStyle(.secondary)
                .accessibilityHidden(true)
            Text("打开法穿登录后同步待办")
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(2)
        }
        .accessibilityElement(children: .combine)
        .accessibilityLabel("打开法穿登录后同步待办")
    }

    private var triageRows: some View {
        VStack(spacing: 5) {
            triageLink(
                title: "法院短信待配案",
                count: snapshot.triage.courtSmsManual,
                symbol: "text.bubble.fill",
                tint: .orange,
                destination: MacWidgetLinks.courtSms
            )
            triageLink(
                title: "一张网 + 邮箱未读",
                count: snapshot.triage.inboxUnread,
                symbol: "envelope.badge.fill",
                tint: .blue,
                destination: MacWidgetLinks.inbox
            )
            triageLink(
                title: "待认领收款发票",
                count: snapshot.triage.financePending,
                symbol: "yensign.circle.fill",
                tint: .green,
                destination: MacWidgetLinks.finance
            )
        }
    }

    private func triageLink(
        title: String,
        count: Int,
        symbol: String,
        tint: Color,
        destination: URL
    ) -> some View {
        Link(destination: destination) {
            HStack(spacing: 6) {
                Image(systemName: symbol)
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(tint)
                    .accessibilityHidden(true)
                Text(title)
                    .font(family == .systemSmall ? .caption2.weight(.medium) : .caption.weight(.medium))
                    .lineLimit(1)
                    .minimumScaleFactor(0.8)
                Spacer(minLength: 4)
                Text("\(count)")
                    .font((family == .systemSmall ? Font.caption : Font.title3).monospacedDigit().weight(.semibold))
                    .foregroundStyle(count > 0 ? Color.primary : Color.secondary)
                    .lineLimit(1)
            }
            .padding(.horizontal, 8)
            .padding(.vertical, family == .systemSmall ? 4 : 6)
            .background(.fill.quaternary, in: RoundedRectangle(cornerRadius: 8))
            .contentShape(Rectangle())
        }
        .accessibilityLabel("\(title)，\(count)")
    }
}

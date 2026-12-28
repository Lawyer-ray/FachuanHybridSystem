import SwiftUI
import WidgetKit
import FachuanKit

struct FachuanDeadlinesProvider: TimelineProvider {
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
        let entries = WidgetTimelineSchedule.entryDates(for: snapshot, now: now).map { date in
            MacWidgetEntry(date: date, snapshot: snapshot.refreshed(at: date))
        }
        let refresh = now.addingTimeInterval(WidgetTimelineSchedule.refreshInterval)
        completion(Timeline(entries: entries, policy: .after(refresh)))
    }
}

/// 《法定审限与开庭雷达》：消费 `WidgetSnapshot.json` 的逾期 / 3 日内 / 7 日内分桶。
struct FachuanDeadlinesWidget: Widget {
    let kind = "FachuanDeadlinesWidget"

    var body: some WidgetConfiguration {
        StaticConfiguration(kind: kind, provider: FachuanDeadlinesProvider()) { entry in
            FachuanDeadlinesWidgetView(entry: entry)
        }
        .configurationDisplayName(Text("法定审限与开庭雷达"))
        .description(Text("查看逾期、3 日内与 7 日内的审限与开庭倒计时。"))
        .supportedFamilies([.systemSmall, .systemMedium, .systemLarge])
    }
}

struct FachuanDeadlinesWidgetView: View {
    let entry: MacWidgetEntry
    @Environment(\.widgetFamily) private var family

    private var snapshot: WidgetSnapshot { entry.snapshot }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            header
            if !snapshot.isSignedIn {
                signedOutBody
            } else {
                bucketSummary
                if snapshot.isPrivacyShielded {
                    privacyBody
                } else if snapshot.deadlines.isEmpty {
                    emptyBody
                } else {
                    deadlineList
                }
            }
            Spacer(minLength: 0)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .padding(12)
        .containerBackground(.fill.tertiary, for: .widget)
        .widgetURL(MacWidgetLinks.cases)
    }

    private var header: some View {
        HStack(spacing: 6) {
            Image(systemName: "calendar.badge.clock")
                .font(.caption.weight(.semibold))
                .foregroundStyle(.secondary)
                .accessibilityHidden(true)
            Text("法定审限与开庭雷达")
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

    private var bucketSummary: some View {
        HStack(spacing: 6) {
            bucketChip(title: "逾期", count: snapshot.deadlineCounts.overdue, tint: .red)
            bucketChip(title: "3 日内", count: snapshot.deadlineCounts.within3, tint: .orange)
            bucketChip(title: "7 日内", count: snapshot.deadlineCounts.within7, tint: .blue)
        }
    }

    private func bucketChip(title: String, count: Int, tint: Color) -> some View {
        HStack(spacing: 3) {
            Text(title)
                .font(.caption2)
                .lineLimit(1)
            Text("\(count)")
                .font(.caption2.monospacedDigit().weight(.semibold))
                .lineLimit(1)
        }
        .foregroundStyle(count > 0 ? tint : Color.secondary)
        .padding(.horizontal, 6)
        .padding(.vertical, 3)
        .background(.fill.quaternary, in: Capsule())
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(title) \(count)")
    }

    private var privacyBody: some View {
        VStack(alignment: .leading, spacing: 6) {
            Image(systemName: "lock.shield")
                .font(.title3)
                .foregroundStyle(.secondary)
                .accessibilityHidden(true)
            Text(WidgetSnapshotStore.privacyShieldMessage)
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(2)
        }
        .accessibilityElement(children: .combine)
        .accessibilityLabel(WidgetSnapshotStore.privacyShieldMessage)
    }

    private var signedOutBody: some View {
        VStack(alignment: .leading, spacing: 6) {
            Image(systemName: "lock.open")
                .font(.title3)
                .foregroundStyle(.secondary)
                .accessibilityHidden(true)
            Text("打开法穿登录后同步审限")
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(2)
        }
        .accessibilityElement(children: .combine)
        .accessibilityLabel("打开法穿登录后同步审限")
    }

    private var emptyBody: some View {
        Text("暂无审限与开庭")
            .font(.caption)
            .foregroundStyle(.secondary)
    }

    private var visibleLimit: Int {
        switch family {
        case .systemSmall: return 1
        case .systemMedium: return 3
        default: return 6
        }
    }

    private var deadlineList: some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach(Array(snapshot.deadlines.prefix(visibleLimit))) { item in
                deadlineRow(item)
            }
            if snapshot.deadlines.count > visibleLimit, family == .systemLarge {
                Text("另有 \(snapshot.deadlines.count - visibleLimit) 条，打开法穿查看")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
        }
    }

    private func deadlineRow(_ item: WidgetDeadlineItem) -> some View {
        let tint = MacWidgetTone.color(for: item.tone)
        return HStack(alignment: .firstTextBaseline, spacing: 6) {
            Circle()
                .fill(tint)
                .frame(width: 6, height: 6)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 1) {
                Text(item.title)
                    .font(.caption.weight(.medium))
                    .lineLimit(1)
                    .truncationMode(.tail)
                Text("\(item.typeLabel) · \(MacWidgetDate.monthDayLabel(item.dueAt))")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            Spacer(minLength: 4)
            Text(item.countdownText)
                .font(.caption2.monospacedDigit().weight(.semibold))
                .foregroundStyle(tint)
                .lineLimit(1)
        }
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(item.typeLabel)，\(item.title)，\(item.countdownText)")
    }
}

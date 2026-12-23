// D3 本案上下文面板：区分有效笔记、已确认事实与已推翻历史，并支持新建 / 确认 / 纠正。
import Foundation
import SwiftUI
import FachuanKit

public struct CaseContextSheet: View {
    public let title: String
    public let notes: [MemoryNoteWire]
    public let snapshotText: String
    public let isLoading: Bool
    public let errorMessage: String?
    public let onRefresh: () -> Void
    public let onNewNote: () -> Void
    public let onConfirmFact: ((MemoryNoteWire) -> Void)?
    public let onSupersede: ((MemoryNoteWire) -> Void)?
    public let confirmingNoteIDs: Set<String>

    @State private var showSuperseded = false
    @State private var showSnapshot = false
    @Environment(\.dismiss) private var dismiss

    public init(
        title: String,
        notes: [MemoryNoteWire],
        snapshotText: String = "",
        isLoading: Bool = false,
        errorMessage: String? = nil,
        onRefresh: @escaping () -> Void = {},
        onNewNote: @escaping () -> Void = {},
        onConfirmFact: ((MemoryNoteWire) -> Void)? = nil,
        onSupersede: ((MemoryNoteWire) -> Void)? = nil,
        confirmingNoteIDs: Set<String> = []
    ) {
        self.title = title
        self.notes = notes
        self.snapshotText = snapshotText
        self.isLoading = isLoading
        self.errorMessage = errorMessage
        self.onRefresh = onRefresh
        self.onNewNote = onNewNote
        self.onConfirmFact = onConfirmFact
        self.onSupersede = onSupersede
        self.confirmingNoteIDs = confirmingNoteIDs
    }

    private var activeNotes: [MemoryNoteWire] { notes.filter { !$0.isSuperseded } }
    private var supersededNotes: [MemoryNoteWire] { notes.filter(\.isSuperseded) }

    public var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            Divider().overlay(FachuanColor.border)
            if let errorMessage, !errorMessage.isEmpty {
                HStack(spacing: FachuanSpacing.xs) {
                    Image(systemName: "exclamationmark.triangle")
                        .accessibilityHidden(true)
                    Text(errorMessage).lineLimit(2)
                    Spacer(minLength: 0)
                }
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.statusRedFg)
                .padding(.horizontal, FachuanSpacing.md)
                .padding(.vertical, FachuanSpacing.xs)
                .background(FachuanColor.statusRedBg)
            }
            ScrollView {
                VStack(alignment: .leading, spacing: FachuanSpacing.md) {
                    if isLoading && notes.isEmpty {
                        ProgressView("正在读取本案上下文…")
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 40)
                    } else if activeNotes.isEmpty && supersededNotes.isEmpty {
                        VStack(spacing: FachuanSpacing.sm) {
                            Image(systemName: "note.text")
                                .font(.system(size: 24))
                                .accessibilityHidden(true)
                                .foregroundStyle(FachuanColor.mutedForeground)
                            Text("当前项目/案件还没有团队笔记")
                                .font(FachuanType.small)
                                .foregroundStyle(FachuanColor.mutedForeground)
                            Text("点击「新增笔记」可沉淀跨会话共享判断；推论与已确认事实分开展示。")
                                .font(FachuanType.micro)
                                .foregroundStyle(FachuanColor.mutedForeground)
                                .multilineTextAlignment(.center)
                        }
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 36)
                    } else {
                        ForEach(activeNotes, id: \.id) { note in
                            noteCard(note, superseded: false)
                        }
                        if !supersededNotes.isEmpty {
                            DisclosureGroup("已推翻的历史结论（\(supersededNotes.count)）", isExpanded: $showSuperseded) {
                                VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                                    ForEach(supersededNotes, id: \.id) { note in
                                        noteCard(note, superseded: true)
                                    }
                                }
                                .padding(.top, FachuanSpacing.xs)
                            }
                            .font(FachuanType.meta)
                            .foregroundStyle(FachuanColor.mutedForeground)
                        }
                    }

                    if !snapshotText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        DisclosureGroup("注入快照原文（供核查）", isExpanded: $showSnapshot) {
                            Text(snapshotText)
                                .font(.system(size: 11, design: .monospaced))
                                .foregroundStyle(FachuanColor.mutedForeground)
                                .textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(FachuanSpacing.sm)
                                .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
                                .padding(.top, FachuanSpacing.xs)
                        }
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                    }
                }
                .padding(FachuanSpacing.md)
            }
        }
        .background(FachuanColor.background)
        .frame(minWidth: 460, minHeight: 420)
    }

    private var header: some View {
        HStack(spacing: FachuanSpacing.sm) {
            VStack(alignment: .leading, spacing: 2) {
                Text("本案上下文 · 团队笔记")
                    .font(FachuanType.lead.weight(.semibold))
                    .foregroundStyle(FachuanColor.foreground)
                Text(title)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
            }
            Spacer(minLength: 0)
            Button("刷新", action: onRefresh)
                .buttonStyle(.bordered)
                .controlSize(.small)
                .disabled(isLoading)
            Button("新增笔记", action: onNewNote)
                .buttonStyle(.borderedProminent)
                .tint(FachuanColor.primary)
                .controlSize(.small)
            Button("关闭") { dismiss() }
                .buttonStyle(.bordered)
                .controlSize(.small)
        }
        .padding(FachuanSpacing.md)
    }

    private func noteCard(_ note: MemoryNoteWire, superseded: Bool) -> some View {
        let isConfirmed = !note.confirmedAt.isEmpty
        return VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            HStack(spacing: FachuanSpacing.xs) {
                Text(isConfirmed ? "已确认事实" : kindLabel(note.kind))
                    .font(FachuanType.micro.weight(.medium))
                    .foregroundStyle(superseded ? FachuanColor.mutedForeground : (isConfirmed ? FachuanColor.statusGreenFg : FachuanColor.statusBlueFg))
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(
                        superseded ? FachuanColor.muted : (isConfirmed ? FachuanColor.statusGreenBg : FachuanColor.statusBlueBg),
                        in: Capsule()
                    )
                if superseded {
                    Text("已被推翻 · 仅作历史线索")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
                Spacer(minLength: 0)
                if !note.createdAt.isEmpty {
                    Text(String(note.createdAt.prefix(10)))
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .monospacedDigit()
                }
            }
            Text(note.content)
                .font(FachuanType.body)
                .foregroundStyle(superseded ? FachuanColor.mutedForeground : FachuanColor.foreground)
                .strikethrough(superseded)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
            if !superseded {
                HStack(spacing: FachuanSpacing.sm) {
                    if !isConfirmed, let onConfirmFact {
                        let isConfirming = confirmingNoteIDs.contains(note.id)
                        Button(isConfirming ? "确认中…" : "确认为项目事实") { onConfirmFact(note) }
                            .buttonStyle(.bordered)
                            .controlSize(.mini)
                            .disabled(isConfirming)
                    }
                    if let onSupersede {
                        Button("纠正 / 推翻") { onSupersede(note) }
                            .buttonStyle(.bordered)
                            .controlSize(.mini)
                    }
                    Spacer(minLength: 0)
                    if isConfirmed && !note.confirmedBy.isEmpty {
                        Text("确认：\(note.confirmedBy)")
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                }
                .padding(.top, 2)
            }
        }
        .padding(FachuanSpacing.sm)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border.opacity(superseded ? 0.45 : 0.9), lineWidth: 1)
        )
    }

    private func kindLabel(_ kind: String) -> String {
        switch kind {
        case "fact": return "待确认判断 / 事实线索"
        case "preference": return "偏好"
        case "procedure": return "惯例"
        case "correction": return "纠正"
        default: return "判断 / 推论"
        }
    }
}

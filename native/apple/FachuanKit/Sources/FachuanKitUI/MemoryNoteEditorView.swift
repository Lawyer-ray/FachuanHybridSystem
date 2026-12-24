// 团队案件记忆编辑器：值驱动草稿（@Binding），显示字数剩余、显式目标、
// 团队可见警示；「确认发布」与「确认为事实」是两个独立按钮，无回调即禁用。
import Foundation
import SwiftUI
import FachuanKit

public struct MemoryNoteEditorView: View {
    @Binding public var draft: MemoryNoteDraft
    public let availableTargets: [MemoryNoteTarget]
    public let teamName: String?
    public let retainReason: MemoryNoteRetainReason?
    public let onPublish: ((MemoryNoteDraft) -> Void)?
    public let onConfirmFact: ((MemoryNoteDraft) -> Void)?
    public let onCancel: (() -> Void)?

    public init(
        draft: Binding<MemoryNoteDraft>,
        availableTargets: [MemoryNoteTarget] = [],
        teamName: String? = nil,
        retainReason: MemoryNoteRetainReason? = nil,
        onPublish: ((MemoryNoteDraft) -> Void)? = nil,
        onConfirmFact: ((MemoryNoteDraft) -> Void)? = nil,
        onCancel: (() -> Void)? = nil
    ) {
        self._draft = draft
        self.availableTargets = availableTargets
        self.teamName = teamName
        self.retainReason = retainReason
        self.onPublish = onPublish
        self.onConfirmFact = onConfirmFact
        self.onCancel = onCancel
    }

    /// 只允许选择可信目标；当前草稿里的不可信目标仍列出来，好让律师看见并改选。
    private var targetOptions: [MemoryNoteTarget] {
        var options = availableTargets.filter(\.isValid)
        if let current = draft.target, !options.contains(current) {
            options.append(current)
        }
        return options
    }

    private var targetBinding: Binding<MemoryNoteTarget?> {
        Binding(
            get: { draft.target },
            set: { draft.target = $0 }
        )
    }

    private var publishDisabled: Bool {
        draft.publishDisabled(hasCallback: onPublish != nil)
    }

    private var confirmFactDisabled: Bool {
        draft.confirmFactDisabled(hasCallback: onConfirmFact != nil)
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.lg) {
            header
            classificationSection
            contentSection
            targetSection
            kindSection
            if let warning = draft.visibilityWarning(teamName: teamName) {
                teamVisibilityWarning(warning)
            }
            if let retainReason {
                retainedBanner(retainReason)
            }
            footer
        }
        .padding(FachuanSpacing.lg)
        .background(FachuanColor.background)
    }

    // MARK: - Sections

    private var header: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            Text("团队案件记忆")
                .font(FachuanType.title)
                .foregroundStyle(FachuanColor.foreground)
            Text("只预填草稿，不会自动保存；发布前请核对目标与可见范围。")
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
        }
    }

    private var classificationSection: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            fieldLabel("用途")
            Picker("用途", selection: $draft.classification) {
                ForEach(MemoryNoteClassification.allCases) { item in
                    Text(item.displayName).tag(item)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .accessibilityIdentifier("memoryNote.classification")
            Text(draft.classification.summary)
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
        }
    }

    private var contentSection: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            fieldLabel("笔记内容")
            ZStack(alignment: .topLeading) {
                TextEditor(text: $draft.content)
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.foreground)
                    .scrollContentBackground(.hidden)
                    .padding(FachuanSpacing.sm)
                    .frame(minHeight: 120)
                    .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
                    .overlay(
                        RoundedRectangle(cornerRadius: FachuanRadius.card)
                            .stroke(FachuanColor.border, lineWidth: 1)
                    )
                    .accessibilityIdentifier("memoryNote.content")
                if draft.content.isEmpty {
                    Text("一句话结论 + 理由，例如：对方已同意六个月内分期，底线 80 万不再让。")
                        .font(FachuanType.body)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(.horizontal, FachuanSpacing.md)
                        .padding(.vertical, FachuanSpacing.md)
                        .allowsHitTesting(false)
                }
            }
            HStack(spacing: FachuanSpacing.sm) {
                Text(draft.countText)
                    .foregroundStyle(FachuanColor.mutedForeground)
                Spacer(minLength: 0)
                Text(draft.remainingText)
                    .foregroundStyle(remainingColor)
            }
            .font(FachuanType.meta)
            .monospacedDigit()
            .accessibilityIdentifier("memoryNote.counter")
        }
    }

    private var remainingColor: Color {
        if draft.isContentTooLong {
            return FachuanColor.statusRedFg
        }
        if draft.remainingCharacters <= 20 {
            return FachuanColor.statusYellowFg
        }
        return FachuanColor.mutedForeground
    }

    private var targetSection: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            fieldLabel("目标（显式选择）")
            Picker("目标", selection: targetBinding) {
                Text("未选择目标").tag(Optional<MemoryNoteTarget>.none)
                ForEach(targetOptions, id: \.self) { target in
                    Text(target.displayText).tag(Optional(target))
                }
            }
            .pickerStyle(.menu)
            .labelsHidden()
            .accessibilityIdentifier("memoryNote.target")
            targetStatus
        }
    }

    @ViewBuilder
    private var targetStatus: some View {
        if let target = draft.target {
            if target.id <= 0 || !target.isTrusted {
                Text("当前目标「\(target.displayText)」未经可信归属确认，发布前请重新选择。")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.statusRedFg)
            } else {
                Text("将写入：\(target.displayText)（显式目标，已确认归属）")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
        } else {
            Text(draft.classification.requiresTrustedTarget
                 ? "尚未选择案件或合同；团队案件笔记必须有明确且可信的目标。"
                 : "未指定案件或合同。")
                .font(FachuanType.meta)
                .foregroundStyle(draft.classification.requiresTrustedTarget
                                 ? FachuanColor.statusYellowFg
                                 : FachuanColor.mutedForeground)
        }
    }

    private var kindSection: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            HStack(spacing: FachuanSpacing.sm) {
                fieldLabel("类型")
                Picker("类型", selection: $draft.kind) {
                    ForEach(MemoryNoteKind.allCases) { kind in
                        Text(kind.displayName).tag(kind)
                    }
                }
                .pickerStyle(.menu)
                .labelsHidden()
                .accessibilityIdentifier("memoryNote.kind")
                Spacer(minLength: 0)
            }
            Text(draft.kind.summary)
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
        }
    }

    private func teamVisibilityWarning(_ text: String) -> some View {
        HStack(alignment: .top, spacing: FachuanSpacing.sm) {
            Image(systemName: "eye")
                .font(FachuanType.small)
                .accessibilityHidden(true)
            Text(text)
                .font(FachuanType.small)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .foregroundStyle(FachuanColor.statusYellowFg)
        .padding(FachuanSpacing.sm)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.statusYellowBg, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
        .accessibilityIdentifier("memoryNote.teamWarning")
    }

    private func retainedBanner(_ reason: MemoryNoteRetainReason) -> some View {
        HStack(alignment: .top, spacing: FachuanSpacing.sm) {
            Image(systemName: "exclamationmark.triangle")
                .font(FachuanType.small)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text("草稿已保留 · \(reason.title)")
                    .font(FachuanType.small.weight(.medium))
                Text(reason.message)
                    .font(FachuanType.meta)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }
        .foregroundStyle(FachuanColor.statusYellowFg)
        .padding(FachuanSpacing.sm)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.statusYellowBg, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
        .accessibilityIdentifier("memoryNote.retainedReason")
    }

    private var footer: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            if let block = draft.publishBlockReason {
                Text(block)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityIdentifier("memoryNote.publishHint")
            } else if draft.isConfirmedFact {
                Text("已确认为案件事实")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.statusGreenFg)
            }
            HStack(spacing: FachuanSpacing.sm) {
                if let onCancel {
                    Button("取消", action: onCancel)
                        .buttonStyle(.bordered)
                        .accessibilityIdentifier("memoryNote.cancel")
                }
                Spacer(minLength: 0)
                // 独立确认动作：只改已发布笔记的「事实」标记，不代替发布。
                Button {
                    onConfirmFact?(draft)
                } label: {
                    Text("确认为事实")
                }
                .buttonStyle(.bordered)
                .disabled(confirmFactDisabled)
                .accessibilityIdentifier("memoryNote.confirmFact")

                Button {
                    onPublish?(draft)
                } label: {
                    Text("确认发布")
                }
                .buttonStyle(.borderedProminent)
                .tint(FachuanColor.primary)
                .foregroundStyle(FachuanColor.primaryForeground)
                .disabled(publishDisabled)
                .accessibilityIdentifier("memoryNote.publish")
            }
        }
    }

    private func fieldLabel(_ text: String) -> some View {
        Text(text)
            .font(FachuanType.meta.weight(.medium))
            .foregroundStyle(FachuanColor.mutedForeground)
    }
}

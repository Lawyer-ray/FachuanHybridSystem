import Foundation
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit

// 菜单栏法院短信页签 · 左栏录入表单（短信 + 后四位 / 客户材料拖拽）与阶段反馈条。

extension MenuBarCourtSmsPane {
    /// 原型 `.sub-seg-btn` 两段标题：本机有插件（api 模式）不再要求后四位，标题不再写“+ 后四位”。
    private var smsModeTitle: String {
        requiresDigits ? "短信 + 后四位" : "法院短信"
    }

    var leftColumn: some View {
        ZStack(alignment: .bottomLeading) {
            VStack(alignment: .leading, spacing: 10) {
                MenuBarSegmentedPicker(
                    options: [
                        (value: CourtSmsEntrySource.sms, title: smsModeTitle, count: 0),
                        (value: CourtSmsEntrySource.material, title: "客户材料", count: 0),
                    ],
                    selection: mode,
                    theme: theme,
                    style: .sub
                ) { selection in
                    mode = selection
                }

                if mode == .sms {
                    smsEntryForm
                } else {
                    materialEntryForm
                }

                if showsStageStrip {
                    MenuBarStageStrip(
                        stages: stageStages,
                        current: stageCurrent,
                        failedAt: stageFailedAt,
                        message: stageStripMessage,
                        theme: theme
                    )
                    .zIndex(8)
                }

                feedbackSection
                    .zIndex(8)
            }
            .padding(.horizontal, 0)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }
        .frame(width: 296, alignment: .topLeading)
        .frame(maxHeight: .infinity, alignment: .top)
        // 林克站位由 `MenuBarRootView.linkLayer` 统一渲染（法院短信页 bottom 46 / width 132）。
    }

    private var smsEntryForm: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let clipboardSms {
                clipboardPill(text: clipboardSms)
            }
            smsEditor
            digitsAndSubmitRow
                .zIndex(8)
            capabilitySection
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    private func clipboardPill(text: String) -> some View {
        HStack(spacing: 8) {
            Text("检测到剪贴板法院短信")
                .font(.system(size: 11.5, weight: .medium))
                .foregroundStyle(theme.accentText(for: colorScheme))
                .lineLimit(1)
            Spacer(minLength: 0)
            Button("填入") {
                smsText = text
                clipboardSms = nil
            }
            .buttonStyle(.plain)
            .font(.system(size: 11.5, weight: .semibold))
            .foregroundStyle(theme.accentText(for: colorScheme))
            .accessibilityLabel("填入剪贴板法院短信")
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .frame(height: 34)
        .background(
            theme.cardFillStrong(for: colorScheme),
            in: RoundedRectangle(cornerRadius: 8, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .strokeBorder(theme.hairline(for: colorScheme), lineWidth: 1)
        )
    }

    /// 原型 `.sms-input`：圆角 11、input-bg 0.70、内边距 11/12，**底部留 92pt** 给林克。
    private var smsEditor: some View {
        let shape = RoundedRectangle(cornerRadius: 11, style: .continuous)
        return MenuBarPlainTextEditor(
            text: $smsText,
            placeholder: "粘贴法院送达短信全文，自动下载文书、匹配案件并归档…",
            fontSize: 12.5,
            lineSpacing: 5.4,
            verticalInset: 11,
            onFocusChange: { smsFocused = $0 }
        )
        .padding(.horizontal, 12)
        .padding(.bottom, 92)
        .frame(maxWidth: .infinity, minHeight: 150, maxHeight: .infinity, alignment: .topLeading)
        .background(theme.inputFill(for: colorScheme), in: shape)
        .overlay(
            shape.strokeBorder(
                smsFocused
                    ? theme.borderStrongColor(for: colorScheme)
                    : (colorScheme == .dark ? theme.borderColor(for: colorScheme) : Color.white.opacity(0.52)),
                lineWidth: 1
            )
        )
    }

    private var digitsAndSubmitRow: some View {
        HStack(spacing: 8) {
            // 本机有插件（capability.mode == api）：直连法院接口不需要后四位，输入框整个不渲染。
            if requiresDigits {
                HStack(spacing: 5) {
                    Text("后四位")
                        .font(.system(size: 11.5))
                        .foregroundStyle(theme.fgMuted(for: colorScheme))
                        .lineLimit(1)
                    TextField("____", text: $digits)
                        .textFieldStyle(.plain)
                        .font(.system(size: 13, weight: .bold).monospacedDigit())
                        .foregroundStyle(theme.fg(for: colorScheme))
                        .multilineTextAlignment(.center)
                        .frame(width: 44)
                        .accessibilityLabel("手机号后四位")
                        .onSubmit { submitSms() }
                        .onChange(of: digits) { _, newValue in
                            let normalized = CourtSmsClipboardDetector.normalizeTailDigits(newValue)
                            if normalized != newValue {
                                digits = normalized
                            }
                            if preferences.lastTailDigits != normalized {
                                preferences.lastTailDigits = normalized
                            }
                        }
                }
                .padding(.horizontal, 11)
                .frame(height: 36)
                .background(theme.cardFillStrong(for: colorScheme), in: Capsule())
                .overlay(
                    Capsule().strokeBorder(
                        digits.count != 4 ? theme.amberFg(for: colorScheme) : theme.goldBorder(for: colorScheme),
                        lineWidth: 1
                    )
                )
                .shadow(color: Color.black.opacity(0.12), radius: 6, x: 0, y: 4)
            }

            Button {
                submitSms()
            } label: {
                HStack(spacing: 5) {
                    if isBusy {
                        ProgressView()
                            .controlSize(.small)
                            .accessibilityHidden(true)
                    } else {
                        Image(systemName: "sparkle")
                            .font(.system(size: 12))
                            .accessibilityHidden(true)
                    }
                    Text(isBusy ? "处理中…" : (requiresDigits ? "收短信" : "收短信"))
                }
                .frame(maxWidth: .infinity)
                .frame(height: 36)
            }
            .buttonStyle(MenuBarPrimaryButtonStyle(theme: theme))
            .disabled(isBusy || smsText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        }
    }

    /// 原型里没有能力提示条；只在无插件机型（必须后四位）时给一行小字提醒。
    @ViewBuilder private var capabilitySection: some View {
        if requiresDigits {
            Text(CourtSmsClipboardDetector.capabilityHint(store.courtSmsCapability))
                .font(.system(size: 11))
                .foregroundStyle(theme.fgMuted(for: colorScheme))
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private var materialEntryForm: some View {
        VStack(alignment: .leading, spacing: 10) {
            materialDropzone
            if !materials.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 4) {
                        ForEach(materials) { file in
                            materialChip(file)
                        }
                    }
                    .padding(.vertical, 1)
                }
                .frame(maxHeight: 26)
            }
            HStack(spacing: 8) {
                TextField("", text: $materialNote, prompt: Text("备注（可选）").foregroundStyle(theme.fgSubtle(for: colorScheme)))
                    .textFieldStyle(.plain)
                    .font(.system(size: 12.5))
                    .foregroundStyle(theme.fg(for: colorScheme))
                    .padding(.horizontal, 12)
                    .frame(height: 36)
                    .background(theme.cardFillStrong(for: colorScheme), in: Capsule())
                    .overlay(Capsule().strokeBorder(theme.goldBorder(for: colorScheme), lineWidth: 1))
                    .onSubmit { submitMaterials() }
                    .zIndex(8)

                Button("归档") {
                    submitMaterials()
                }
                .buttonStyle(MenuBarPrimaryButtonStyle(theme: theme))
                .frame(height: 36)
                .disabled(isBusy || materials.isEmpty)
                .zIndex(8)
            }
        }
    }

    private var materialDropzone: some View {
        Button {
            pickMaterials()
        } label: {
            VStack(spacing: 5) {
                Image(systemName: "tray.and.arrow.down")
                    .font(.system(size: 18, weight: .light))
                    .foregroundStyle(theme.fgMuted(for: colorScheme))
                    .accessibilityHidden(true)
                Text("拖入案件材料，或点击添加")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(theme.fg(for: colorScheme))
                Text("PDF / Word / 图片，自动命名入卷")
                    .font(.system(size: 11))
                    .foregroundStyle(theme.fgSubtle(for: colorScheme))
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .padding(.horizontal, 14)
            .padding(.top, 14)
            .padding(.bottom, 72)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .frame(maxWidth: .infinity, minHeight: 150, maxHeight: .infinity)
        .background(theme.inputFill(for: colorScheme), in: RoundedRectangle(cornerRadius: 11, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 11, style: .continuous)
                .strokeBorder(
                    isDropTargeted ? theme.accent(for: colorScheme) : theme.goldBorder(for: colorScheme),
                    style: StrokeStyle(lineWidth: 1.5, dash: [5, 4])
                )
        )
        .onDrop(of: [.fileURL], isTargeted: $isDropTargeted) { providers in
            handleMaterialDrop(providers)
        }
        .animation(
            FachuanMotion.animation(.easeOut(duration: 0.12), reduceMotion: reduceMotion),
            value: isDropTargeted
        )
    }

    private func materialChip(_ file: OutgoingAttachment) -> some View {
        HStack(spacing: 4) {
            Text(file.filename)
                .font(.system(size: 11))
                .foregroundStyle(theme.fg(for: colorScheme))
                .lineLimit(1)
            Button {
                materials.removeAll { $0.id == file.id }
            } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 10, weight: .bold))
                    .foregroundStyle(theme.fgMuted(for: colorScheme))
                    .accessibilityLabel("移除 \(file.filename)")
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, 7)
        .padding(.vertical, 3)
        .background(
            theme.surfaceFill(for: colorScheme),
            in: RoundedRectangle(cornerRadius: FachuanRadius.tag, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.tag, style: .continuous)
                .strokeBorder(theme.goldBorder(for: colorScheme).opacity(0.5), lineWidth: 0.75)
        )
    }

    @ViewBuilder
    private var feedbackSection: some View {
        if let error = store.courtSmsFlow.submitError, !error.isEmpty {
            MenuBarErrorBanner(message: error)
        }
        if let intake = store.courtSmsFlow.materialIntake {
            if !intake.saved.isEmpty {
                Text("已接收 \(intake.saved.count) 份材料")
                    .font(.system(size: 11))
                    .foregroundStyle(theme.jadeFg(for: colorScheme))
            }
            if !intake.skipped.isEmpty {
                MenuBarErrorBanner(message: skippedMessage(intake.skipped))
            }
        }
        if !materialRejections.isEmpty {
            MenuBarErrorBanner(message: materialRejections.joined(separator: "；"))
        }
        if let extraCollectMessage {
            Text(extraCollectMessage)
                .font(.system(size: 11))
                .foregroundStyle(store.courtSmsCollect.phase == .failed ? theme.redFg(for: colorScheme) : theme.fgMuted(for: colorScheme))
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func skippedMessage(_ skipped: [SkippedFile]) -> String {
        let details = skipped.map { file in
            file.reason.isEmpty ? file.name : "\(file.name)（\(file.reason)）"
        }
        return "部分材料未接收：" + details.joined(separator: "；")
    }
}

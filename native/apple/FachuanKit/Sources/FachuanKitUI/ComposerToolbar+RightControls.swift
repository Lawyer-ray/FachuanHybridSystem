// ComposerToolbar 右侧控件簇：Agent/模型/推理下拉、语音听写与发送/停止/插话按钮。
import SwiftUI
import FachuanKit
#if os(iOS)
import PhotosUI
#endif

extension ComposerToolbar {
    var pickerCluster: some View {
        HStack(spacing: 4) {
            agentMenu
            if onSelectBackend != nil, availableBackends.count > 1, onSelectModel != nil, !modelOptions.isEmpty {
                Rectangle()
                    .fill(FachuanColor.border.opacity(0.8))
                    .frame(width: 1, height: 10)
            }
            modelMenu
            thinkingMenu

            ContextUsageRing(
                contextUsage: contextUsage,
                isCompacting: isCompacting,
                isStreaming: isStreaming,
                onCompact: onCompact
            )
        }
    }

    var trailingActionCluster: some View {
        HStack(spacing: 4) {
            #if os(iOS)
            if supportsPhotoAttachment {
                PhotosPicker(selection: $pickedPhotos, maxSelectionCount: 5, matching: .images) {
                    Image(systemName: "photo.on.rectangle")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .frame(width: 28, height: 28)
                        .accessibilityHidden(true)
                }
                .buttonStyle(.plain)
                .disabled(controlsDisabled)
                .accessibilityLabel("从相册选择图片")
            }
            #endif

            // 语音听写（对齐 Codex / Antigravity：紧邻发送球左侧）
            Button(action: onToggleDictation) {
                Image(systemName: isRecording ? "mic.fill" : "mic")
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(isRecording ? FachuanColor.statusRedFg : FachuanColor.mutedForeground)
                    .frame(width: actionSize, height: actionSize)
                    .accessibilityHidden(true)
            }
            .buttonStyle(ComposerIconButtonStyle(
                activeFill: isRecording ? FachuanColor.statusRedBg : nil,
                activeBorder: isRecording ? FachuanColor.statusRed.opacity(0.28) : nil,
                cornerRadius: FachuanRadius.pill
            ))
            .disabled(!isEnabled || isStreaming)
            .accessibilityLabel(isRecording ? "停止语音听写" : "语音听写")
            .help(isRecording ? "点击停止语音听写" : "语音听写输入")

            actionCluster
                .padding(.leading, 2)
        }
    }

    var rightCluster: some View {
        HStack(spacing: 4) {
            pickerCluster
            trailingActionCluster
        }
    }

    @ViewBuilder
    private var agentMenu: some View {
        if onSelectBackend != nil, availableBackends.count > 1 {
            Menu {
                ForEach(availableBackends) { option in
                    Button {
                        onSelectBackend?(option.kind)
                    } label: {
                        if option.kind == effectiveBackend {
                            Label(option.label, systemImage: "checkmark")
                                .labelStyle(.titleAndIcon)
                        } else {
                            Text(option.label)
                        }
                    }
                }
            } label: {
                ComposerInlineMenuLabel(
                    title: currentBackend?.label ?? effectiveBackend,
                    isDisabled: controlsDisabled,
                    isPrimary: false,
                    maxTextWidth: 88
                )
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .fixedSize()
            .disabled(controlsDisabled)
            .accessibilityIdentifier("bot.composer.agent")
            .accessibilityLabel("Agent")
            .help("选择 Agent")
        }
    }

    @ViewBuilder
    private var modelMenu: some View {
        if onSelectModel != nil, !modelOptions.isEmpty {
            Menu {
                Button {
                    onSelectModel?("")
                } label: {
                    if selectedModel.isEmpty {
                        Label("默认模型", systemImage: "checkmark")
                            .labelStyle(.titleAndIcon)
                    } else {
                        Text("默认模型")
                    }
                }
                ForEach(modelOptions, id: \.self) { model in
                    Button {
                        onSelectModel?(model)
                    } label: {
                        if selectedModel == model {
                            Label(model, systemImage: "checkmark")
                                .labelStyle(.titleAndIcon)
                        } else {
                            Text(model)
                        }
                    }
                }
            } label: {
                ComposerInlineMenuLabel(
                    title: selectedModel.isEmpty ? "默认模型" : selectedModel,
                    isDisabled: controlsDisabled,
                    isPrimary: true,
                    maxTextWidth: 140
                )
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .fixedSize()
            .disabled(controlsDisabled)
            .accessibilityIdentifier("bot.composer.model")
            .accessibilityLabel("模型")
            .help("选择模型")
        }
    }

    @ViewBuilder
    private var thinkingMenu: some View {
        if onSelectThinkingLevel != nil {
            let hasExplicitLevel = !selectedThinkingLevel.isEmpty && selectedThinkingLevel != "off"
            Menu {
                ForEach(thinkingOptions, id: \.self) { level in
                    Button {
                        onSelectThinkingLevel?(level)
                    } label: {
                        if selectedThinkingLevel == level {
                            Label(thinkingLabel(level), systemImage: "checkmark")
                                .labelStyle(.titleAndIcon)
                        } else {
                            Text(thinkingLabel(level))
                        }
                    }
                }
            } label: {
                ComposerInlineMenuLabel(
                    title: hasExplicitLevel ? thinkingShortLabel(selectedThinkingLevel) : "推理",
                    isDisabled: controlsDisabled,
                    isPrimary: hasExplicitLevel,
                    isSubtlePill: hasExplicitLevel,
                    maxTextWidth: 52
                )
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .fixedSize()
            .disabled(controlsDisabled)
            .accessibilityIdentifier("bot.composer.thinking")
            .accessibilityLabel("思考强度：\(thinkingLabel(selectedThinkingLevel))")
            .help("思考强度：\(thinkingLabel(selectedThinkingLevel))")
        }
    }

    private func thinkingLabel(_ level: String) -> String {
        switch level {
        case "": return "默认思考"
        case "off": return "关闭思考"
        case "low": return "轻度思考"
        case "medium": return "中度思考"
        case "high": return "深度思考"
        case "xhigh": return "极深思考"
        case "max": return "最大思考"
        default: return level
        }
    }

    private func thinkingShortLabel(_ level: String) -> String {
        switch level {
        case "low": return "轻度"
        case "medium": return "中度"
        case "high": return "高"
        case "xhigh": return "极深"
        case "max": return "最大"
        default: return level
        }
    }

    // MARK: Send / Stop Orb

    @ViewBuilder
    private var actionCluster: some View {
        if isStreaming {
            HStack(spacing: 4) {
                if canSteer && !trimmedText.isEmpty {
                    Button(action: onSubmitSteer) {
                        Text("插话")
                            .fachuanFont(.meta, weight: .medium)
                            .foregroundStyle(canSteerNow ? FachuanColor.primaryForeground : FachuanColor.mutedForeground)
                            .padding(.horizontal, 9)
                            .frame(height: actionSize)
                            .background(
                                canSteerNow ? FachuanColor.primary : FachuanColor.muted,
                                in: Capsule()
                            )
                    }
                    .buttonStyle(.plain)
                    .disabled(!canSteerNow)
                    .accessibilityLabel("插话")
                    .help("插话：当前工具调用结束后、下次模型调用前生效")

                    Button(action: onSubmitFollowUp) {
                        Text("追问")
                            .fachuanFont(.meta)
                            .foregroundStyle(canSteerNow ? FachuanColor.foreground : FachuanColor.mutedForeground)
                            .padding(.horizontal, 9)
                            .frame(height: actionSize)
                            .background(FachuanColor.secondary, in: Capsule())
                            .overlay(Capsule().strokeBorder(FachuanColor.border, lineWidth: 0.75))
                    }
                    .buttonStyle(.plain)
                    .disabled(!canSteerNow)
                    .accessibilityLabel("追问")
                    .help("追问：本轮结束后作为下一轮发送")
                }

                Button(action: onStop) {
                    ZStack {
                        Circle()
                            .fill(FachuanColor.destructiveSolid)
                            .opacity(isStopping ? 0.65 : 1)
                        if isStopping {
                            ProgressView()
                                .controlSize(.mini)
                                .tint(Color.white)
                        } else {
                            Image(systemName: "stop.fill")
                                .font(.system(size: 10, weight: .bold))
                                .foregroundStyle(Color.white)
                                .accessibilityHidden(true)
                        }
                    }
                    .frame(width: actionSize + 2, height: actionSize + 2)
                    .shadow(
                        color: FachuanColor.destructiveSolid.opacity(colorScheme == .dark ? 0.36 : 0.24),
                        radius: 4,
                        x: 0,
                        y: 2
                    )
                }
                .buttonStyle(.plain)
                .disabled(isStopping)
                .accessibilityLabel(isStopping ? "正在停止…" : "停止生成")
                .help(isStopping ? "正在停止，请稍候…" : "停止生成（已生成部分会保留）")
            }
        } else if bgMode {
            Button(action: onSubmitNormal) {
                HStack(spacing: 4) {
                    Image(systemName: "tray.and.arrow.up")
                        .font(.system(size: 11, weight: .semibold))
                        .accessibilityHidden(true)
                    Text("后台提交")
                        .fachuanFont(.meta, weight: .medium)
                        .lineLimit(1)
                }
                .foregroundStyle(sendLive ? FachuanColor.primaryForeground : FachuanColor.mutedForeground)
                .padding(.horizontal, 10)
                .frame(height: 28)
                .background(
                    sendLive ? FachuanColor.primary : FachuanColor.sidebarActive,
                    in: Capsule()
                )
            }
            .buttonStyle(.plain)
            .disabled(!sendLive)
            .accessibilityLabel("提交后台任务")
            .accessibilityIdentifier("bot.composer.send")
            .help("提交后台任务（↵ 发送，⇧↵ 换行）")
        } else {
            Button(action: onSubmitNormal) {
                ZStack {
                    if sendLive {
                        Circle()
                            .fill(
                                RadialGradient(
                                    colors: colorScheme == .dark
                                        ? [Color(red: 0.96, green: 0.96, blue: 0.99), FachuanColor.primary]
                                        : [Color(red: 0.25, green: 0.24, blue: 0.34), FachuanColor.primary],
                                    center: UnitPoint(x: 0.32, y: 0.24),
                                    startRadius: 1,
                                    endRadius: 20
                                )
                            )
                            .overlay(
                                Circle()
                                    .strokeBorder(
                                        LinearGradient(
                                            colors: [
                                                Color.white.opacity(colorScheme == .dark ? 0.28 : 0.22),
                                                Color.clear,
                                            ],
                                            startPoint: .topLeading,
                                            endPoint: .bottomTrailing
                                        ),
                                        lineWidth: 0.75
                                    )
                            )
                    } else {
                        Circle()
                            .fill(FachuanColor.sidebarActive)
                    }
                    Image(systemName: "arrow.up")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(sendLive ? FachuanColor.primaryForeground : FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                }
                .frame(width: actionSize + 2, height: actionSize + 2)
                .shadow(
                    color: sendLive ? Color.black.opacity(colorScheme == .dark ? 0.34 : 0.16) : Color.clear,
                    radius: 4,
                    x: 0,
                    y: 2
                )
            }
            .buttonStyle(.plain)
            .disabled(!sendLive)
            .accessibilityLabel(isTapGuarded ? "刚停止，稍候再发送" : "发送")
            .accessibilityIdentifier("bot.composer.send")
            .help("发送（↵ 发送，⇧↵ 换行）")
        }
    }
}

extension ComposerToolbar {
    /// 发送球有效态：内容可发且不在刚停止后的误触窗内。
    var sendLive: Bool { canSend && !isTapGuarded }
}

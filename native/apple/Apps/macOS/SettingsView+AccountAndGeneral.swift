#if os(macOS)
import SwiftUI
import FachuanKit
import FachuanKitUI

extension SettingsView {
    // MARK: - 1. 账户

    @ViewBuilder
    var accountContent: some View {
        if let user = model.user {
            SettingsGroup(title: "详细信息") {
                SettingsRow(title: "姓名", description: "当前律师账户的实名信息") {
                    Text(userDisplayName)
                        .fachuanFont(.body, weight: .medium)
                        .foregroundStyle(FachuanColor.foreground)
                }
                SettingsRow(title: "用户名", description: "登录与协作展示标识") {
                    Text("@\(user.username)")
                        .fachuanFont(.body)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
                if let phone = user.phone, !phone.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    SettingsRow(title: "手机号", description: "账户绑定联系方式") {
                        let maskedPhone = SettingsPhoneMask.mask(phone)
                        Text(maskedPhone)
                            .fachuanFont(.body)
                            .monospacedDigit()
                            .foregroundStyle(FachuanColor.foreground)
                            .accessibilityLabel("手机号 \(maskedPhone)")
                    }
                }
                SettingsRow(title: "角色", description: "工作区权限身份") {
                    Text(user.isAdmin == true ? "管理员" : "律师成员")
                        .fachuanFont(.small, weight: .medium)
                        .foregroundStyle(FachuanColor.accentPillFg)
                        .padding(.horizontal, 9)
                        .padding(.vertical, 3)
                        .background(FachuanColor.accentPillBg, in: Capsule())
                }
                SettingsRow(title: "当前服务节点", description: "本轮会话实际连接的后端地址", showsDivider: false) {
                    Text(model.apiURL?.host() ?? settings.apiBaseURL)
                        .fachuanFont(.small)
                        .monospacedDigit()
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(1)
                }
            }

            SettingsGroup(title: "会话安全") {
                SettingsRow(
                    title: "退出登录",
                    description: "清除本机当前账号凭据与 Spotlight 会话标题索引；云端会话不受影响。",
                    showsDivider: false
                ) {
                    SettingsDangerButton(title: "退出登录") {
                        showLogoutConfirm = true
                    }
                    .alert("退出当前账号？", isPresented: $showLogoutConfirm) {
                        Button("取消", role: .cancel) {}
                        Button("退出登录", role: .destructive) {
                            onClose?()
                            Task { await model.logout() }
                        }
                    } message: {
                        Text("退出后需重新登录才能访问办案对话与文书工作区。")
                    }
                }
            }
        } else {
            SettingsGroup(title: "登录状态") {
                SettingsRow(
                    title: "尚未登录",
                    description: "返回主界面登录你的法穿律师账号即可开始使用。",
                    showsDivider: false
                ) {
                    if let onClose {
                        Button("返回登录", action: onClose)
                            .buttonStyle(.bordered)
                    }
                }
            }
        }
    }

    // MARK: - 2. 常规与外观

    @ViewBuilder
    var generalContent: some View {
        SettingsGroup(title: "显示与排版") {
            SettingsRow(title: "外观", description: "在浅色、深色或跟随 macOS 系统外观之间切换") {
                Picker("外观", selection: $settings.appearance) {
                    Text("跟随系统").tag("system")
                    Text("浅色").tag("light")
                    Text("深色").tag("dark")
                }
                .labelsHidden()
                .pickerStyle(.segmented)
                .frame(width: 210, alignment: SettingsLayout.trailingAlignment)
                .onChange(of: settings.appearance) { _, _ in model.applyAppearance() }
            }

            SettingsRow(
                title: "界面字号",
                description: "快捷键 ⌘+ / ⌘− / ⌘0；仅影响原生界面，Web 标签页不受影响。"
            ) {
                HStack(spacing: 8) {
                    Text("\(FachuanTextScale.percent(settings.textScale))%")
                        .fachuanFont(.body, weight: .medium)
                        .monospacedDigit()
                        .foregroundStyle(FachuanColor.foreground)
                        .frame(minWidth: 42, alignment: .trailing)
                    Stepper("", value: $settings.textScale, in: FachuanTextScale.range, step: FachuanTextScale.step)
                        .labelsHidden()
                    Button("恢复默认") {
                        settings.textScale = FachuanTextScale.defaultValue
                    }
                    .controlSize(.small)
                    .disabled(FachuanTextScale.isDefault(settings.textScale))
                }
            }

            SettingsRow(
                title: "同时放大侧栏与工具栏（大字无障碍模式）",
                description: "关闭时仅重点放大聊天正文与输入框，保持侧栏与工具栏精致紧凑。",
                showsDivider: false
            ) {
                Toggle("同时放大侧栏与工具栏（大字无障碍模式）", isOn: $settings.scaleChromeWithText)
                    .labelsHidden()
                    .toggleStyle(.switch)
            }
        }

        SettingsGroup(title: "窗口与启动") {
            SettingsRow(
                title: "退出时窗口恢复",
                description: "跟随系统时沿用 macOS「桌面与程序坞」里的窗口关闭偏好；上次窗口大小与位置始终由系统记住。"
            ) {
                Picker("退出时窗口恢复", selection: $settings.windowRestorationPolicy) {
                    Text("跟随系统").tag("system")
                    Text("退出后保留窗口").tag("always")
                    Text("退出即关闭窗口").tag("never")
                }
                .labelsHidden()
                .frame(width: SettingsLayout.trailingControlWidth, alignment: SettingsLayout.trailingAlignment)
            }

            SettingsRow(
                title: "登录时自动启动法穿",
                description: "默认关闭；仅在手动打开开关时向 macOS 系统登记登录项。",
                showsDivider: false
            ) {
                VStack(alignment: .trailing, spacing: 6) {
                    Toggle("登录时自动启动法穿", isOn: Binding(
                        get: { loginItem.state.isOn },
                        set: { loginItem.setEnabled($0) }
                    ))
                    .labelsHidden()
                    .toggleStyle(.switch)
                    .disabled(loginItem.state == .unavailable)

                    if loginItem.state == .requiresApproval {
                        Button("打开登录项系统设置") { loginItem.openSystemSettings() }
                            .controlSize(.small)
                    }
                }
            }

            if loginItem.state == .requiresApproval {
                Text("已在系统登记，但还需在「系统设置 › 通用 › 登录项」中允许。")
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(.top, 4)
            }
            if let loginItemError = loginItem.lastError {
                Text(loginItemError)
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.destructive)
                    .padding(.top, 4)
            }
        }
    }

    // MARK: - 6. 连接与更新

    @ViewBuilder
    var connectionContent: some View {
        SettingsGroup(title: "服务连接") {
            VStack(alignment: .leading, spacing: 10) {
                SettingsRow(
                    title: "API 地址",
                    description: "修改连接地址后，重新启动应用生效。",
                    showsDivider: false
                ) {
                    TextField("https://...", text: $settings.apiBaseURLDraft)
                        .textFieldStyle(.plain)
                        .fachuanFont(.small)
                        .monospacedDigit()
                        .padding(.horizontal, 10)
                        .frame(width: 280, height: 30)
                        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                                .strokeBorder(
                                    settings.apiBaseURLIssue != nil ? FachuanColor.destructive : FachuanColor.border,
                                    lineWidth: 0.75
                                )
                        )
                }

                if let issue = settings.apiBaseURLIssue {
                    VStack(alignment: .leading, spacing: 6) {
                        HStack(spacing: 6) {
                            Image(systemName: "exclamationmark.triangle.fill")
                                .font(.system(size: 11))
                                .foregroundStyle(FachuanColor.destructive)
                                .accessibilityHidden(true)
                            Text("API 地址无效：\(issue.message)")
                                .fachuanFont(.small, weight: .medium)
                                .foregroundStyle(FachuanColor.destructive)
                        }
                        if let effective = settings.effectiveAPIBaseURLString {
                            HStack(spacing: 10) {
                                Text("当前仍在使用上一次有效地址：\(effective)")
                                    .fachuanFont(.meta)
                                    .foregroundStyle(FachuanColor.mutedForeground)
                                Spacer()
                                Button("改用当前生效地址") { settings.revertAPIBaseURLDraft() }
                                    .controlSize(.small)
                            }
                        } else {
                            HStack(spacing: 10) {
                                Text("当前没有生效地址：应用已停止联网，修正并重启后生效。")
                                    .fachuanFont(.meta)
                                    .foregroundStyle(FachuanColor.mutedForeground)
                                Spacer()
                                Button("恢复默认地址") { settings.useDefaultAPIBaseURLDraft() }
                                    .controlSize(.small)
                            }
                        }
                    }
                    .padding(12)
                    .background(FachuanColor.statusRedBg, in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
                    .padding(.bottom, 10)
                }

                Rectangle()
                    .fill(FachuanColor.borderLight)
                    .frame(height: 0.75)
            }

            SettingsRow(
                title: "Web 地址",
                description: "内嵌「Web」标签页使用的前端地址；只允许 https 或本机回环 http（127.0.0.1 / localhost / ::1）。",
                showsDivider: false
            ) {
                TextField("https://...", text: $settings.webURL)
                    .textFieldStyle(.plain)
                    .fachuanFont(.small)
                    .monospacedDigit()
                    .padding(.horizontal, 10)
                    .frame(width: 280, height: 30)
                    .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                            .strokeBorder(
                                settings.webURLIssue != nil ? FachuanColor.destructive : FachuanColor.border,
                                lineWidth: 0.75
                            )
                    )
            }

            if let issue = settings.webURLIssue {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 6) {
                        Image(systemName: "exclamationmark.triangle.fill")
                            .font(.system(size: 11))
                            .foregroundStyle(FachuanColor.destructive)
                            .accessibilityHidden(true)
                        Text("Web 地址无效：\(issue.message)")
                            .fachuanFont(.small, weight: .medium)
                            .foregroundStyle(FachuanColor.destructive)
                    }
                    if let effective = settings.effectiveWebURLString {
                        HStack(spacing: 10) {
                            Text("当前仍在使用上一次有效地址：\(effective)。修改后需重启应用生效。")
                                .fachuanFont(.meta)
                                .foregroundStyle(FachuanColor.mutedForeground)
                            Spacer()
                            Button("改用当前生效地址") { settings.revertWebURLDraft() }
                                .controlSize(.small)
                        }
                    } else {
                        HStack(spacing: 10) {
                            Text("当前没有生效地址：Web 标签页已停止加载（不向该地址注入登录态）。修正并重启后生效。")
                                .fachuanFont(.meta)
                                .foregroundStyle(FachuanColor.mutedForeground)
                            Spacer()
                            Button("恢复默认地址") { settings.useDefaultWebURLDraft() }
                                .controlSize(.small)
                        }
                    }
                }
                .padding(12)
                .background(FachuanColor.statusRedBg, in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
                .padding(.bottom, 10)
            } else {
                Text("修改后需重启应用生效。")
                    .fachuanFont(.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(.bottom, 10)
            }
        }

        SettingsGroup(title: "版本与更新") {
            SettingsRow(title: "当前版本", description: "法穿SI Copilot macOS 客户端版本号") {
                Text(AppVersionInfo.current.displayText)
                    .fachuanFont(.body)
                    .monospacedDigit()
                    .foregroundStyle(FachuanColor.foreground)
                    .accessibilityIdentifier("settings.update.currentVersion")
            }

            SettingsRow(title: "自动检查更新", description: "在后台定期检查官方签名版本更新") {
                Toggle("自动检查更新", isOn: Binding(
                    get: { updater.automaticallyChecksForUpdates },
                    set: { updater.setAutomaticallyChecksForUpdates($0) }
                ))
                .labelsHidden()
                .toggleStyle(.switch)
            }

            SettingsRow(
                title: "手动检查更新",
                description: updater.canCheckForUpdates ? "立即查询是否有可用新版本" : "本地开发构建未启用自动更新通道"
            ) {
                Button("检查新版本") {
                    updater.checkForUpdates()
                }
                .controlSize(.small)
                .disabled(!updater.canCheckForUpdates)
            }

            SettingsRow(title: "更新通道", description: "稳定版只收正式发布；先锋尝鲜可提前收到 beta 通道版本（需重新检查更新）。") {
                Picker("更新通道", selection: Binding(
                    get: { settings.updateChannel },
                    set: { newValue in
                        settings.updateChannel = newValue
                        updater.applyChannel(newValue)
                    }
                )) {
                    Text("稳定版（推荐）").tag("stable")
                    Text("先锋尝鲜（beta）").tag("beta")
                }
                .labelsHidden()
                .frame(width: SettingsLayout.trailingControlWidth, alignment: SettingsLayout.trailingAlignment)
            }

            OpenSourceLicensesRow()
        }
    }
}

/// 设置页「开源许可」入口：点击弹出只读许可声明 sheet（`FachuanKitUI.OpenSourceLicensesView`）。
private struct OpenSourceLicensesRow: View {
    @State private var showLicenses = false

    var body: some View {
        SettingsRow(
            title: OpenSourceLicenseNotices.title,
            description: "查看 Sparkle、MiaoYan 等第三方组件与开源许可声明",
            showsDivider: false
        ) {
            Button("查看") {
                showLicenses = true
            }
            .controlSize(.small)
            .accessibilityIdentifier("settings.openSourceLicenses")
            .sheet(isPresented: $showLicenses) {
                OpenSourceLicensesView()
            }
        }
    }
}
#endif

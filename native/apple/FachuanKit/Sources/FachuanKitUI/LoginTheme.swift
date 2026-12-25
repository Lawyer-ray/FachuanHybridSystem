import SwiftUI

/// 登录 / 注册页共用令牌：对齐 Web 5090 `frontend/src/features/auth/login-base.css`（素白单栏、暖灰 + 黄铜）。
/// 这两个页面是独立视觉面，只做浅色；即使 App 处于深色外观也按浅色渲染。
enum LoginPalette {
    static let paperHex: UInt32 = 0xFFFFFF
    static let paperSoftHex: UInt32 = 0xFAF9F6
    static let inkHex: UInt32 = 0x17150F
    static let inkSecondaryHex: UInt32 = 0x57523F
    /// Web 原值 #857F6F 在白底上对比度 3.99 < 4.5；收深到 AA（5.17），中文小字不发虚。
    static let inkTertiaryHex: UInt32 = 0x726D5E
    static let lineHex: UInt32 = 0xE5E2DA
    static let lineStrongHex: UInt32 = 0xCDC9BD
    static let accentHex: UInt32 = 0x9A7824
    static let errorHex: UInt32 = 0xB3261E

    static let paper = color(paperHex)
    static let paperSoft = color(paperSoftHex)
    static let ink = color(inkHex)
    static let inkSecondary = color(inkSecondaryHex)
    static let inkTertiary = color(inkTertiaryHex)
    static let line = color(lineHex)
    static let lineStrong = color(lineStrongHex)
    static let accent = color(accentHex)
    static let error = color(errorHex)

    private static func color(_ hex: UInt32) -> Color {
        Color(
            .sRGB,
            red: Double((hex >> 16) & 0xFF) / 255,
            green: Double((hex >> 8) & 0xFF) / 255,
            blue: Double(hex & 0xFF) / 255,
            opacity: 1
        )
    }
}

/// 登录 / 注册页共用品牌铭牌：松鼠（32pt，密码聚焦时捂眼）+ 法穿 + SI COPILOT。
/// 与 Web 5090 的 `LoginMark` 同构；森林大场景 `LoginScene` 暂存，不再铺在登录页。
struct LoginBrandMark: View {
    var coverEyes = false

    var body: some View {
        HStack(alignment: .center, spacing: 8) {
            SquirrelPet(size: 32, coverEyes: coverEyes)
            Text("法穿")
                .fachuanFont(.title, weight: .bold)
                .foregroundStyle(LoginPalette.ink)
            Text(verbatim: "SI COPILOT")
                .tracking(2)
                .fachuanFont(.meta, design: .monospaced)
                .foregroundStyle(LoginPalette.inkTertiary)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(Text(verbatim: "法穿 SI Copilot"))
    }
}

/// 登录 / 注册页的等宽大写眉标（如「登录 / Sign in」）。
struct LoginEyebrow: View {
    let text: LocalizedStringKey

    var body: some View {
        Text(text)
            .textCase(.uppercase)
            .tracking(2.4)
            .fachuanFont(.meta, design: .monospaced)
            .foregroundStyle(LoginPalette.inkTertiary)
    }
}

/// 登录 / 注册页共用的发丝线字段：等宽大写标签 + 8pt 圆角输入行，焦点时墨色描边 + 3pt 淡焦点环。
struct LoginField<Content: View>: View {
    let label: LocalizedStringKey
    let isFocused: Bool
    let hint: LocalizedStringKey?
    let onTap: (() -> Void)?
    let content: () -> Content

    init(
        label: LocalizedStringKey,
        isFocused: Bool,
        hint: LocalizedStringKey? = nil,
        onTap: (() -> Void)? = nil,
        @ViewBuilder content: @escaping () -> Content
    ) {
        self.label = label
        self.isFocused = isFocused
        self.hint = hint
        self.onTap = onTap
        self.content = content
    }

    private var shape: RoundedRectangle {
        RoundedRectangle(cornerRadius: 8, style: .continuous)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(label)
                .textCase(.uppercase)
                .tracking(1.2)
                .fachuanFont(.small, weight: .medium, design: .monospaced)
                .foregroundStyle(LoginPalette.inkSecondary)
            HStack(spacing: 8) { content() }
                .fachuanFont(.lead, weight: .regular)
                .foregroundStyle(LoginPalette.ink)
                .textFieldStyle(.plain)
                .padding(.horizontal, 12)
                .frame(minHeight: 44)
                .background(LoginPalette.paper, in: shape)
                .overlay {
                    shape.strokeBorder(isFocused ? LoginPalette.ink : LoginPalette.lineStrong, lineWidth: 1)
                        .allowsHitTesting(false)
                }
                .overlay {
                    if isFocused {
                        RoundedRectangle(cornerRadius: 11, style: .continuous)
                            .strokeBorder(LoginPalette.ink.opacity(0.06), lineWidth: 3)
                            .padding(-3)
                            .allowsHitTesting(false)
                    }
                }
                .contentShape(Rectangle())
                .onTapGesture { onTap?() }
            if let hint {
                Text(hint)
                    .fachuanFont(.small)
                    .foregroundStyle(LoginPalette.inkTertiary)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 2)
            }
        }
    }
}

/// 密码输入行右侧的「显示 / 隐藏」小按钮。
struct LoginPasswordToggle: View {
    let showPassword: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Text(showPassword ? "隐藏" : "显示")
                .fachuanFont(.small)
                .foregroundStyle(LoginPalette.inkSecondary)
                .frame(minWidth: 32, minHeight: 44)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(showPassword ? Text("隐藏密码") : Text("显示密码"))
    }
}

/// 登录 / 注册 / 注册结果页共用主按钮（近黑实底、白字）。
struct LoginButtonStyle: ButtonStyle {
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .fachuanFont(.lead, weight: .semibold)
            .foregroundStyle(LoginPalette.paper)
            .frame(maxWidth: .infinity, minHeight: 44)
            .background(
                LoginPalette.ink.opacity(enabled ? 1 : 0.55),
                in: RoundedRectangle(cornerRadius: 8, style: .continuous)
            )
            .opacity(configuration.isPressed ? 0.82 : 1)
    }
}

/// 仅在 Cloudflare 访问验证需要时出现的次级按钮（白底发丝线）。
struct LoginOutlineButtonStyle: ButtonStyle {
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .fachuanFont(.lead, weight: .regular)
            .foregroundStyle(LoginPalette.inkSecondary)
            .frame(maxWidth: .infinity, minHeight: 44)
            .background(LoginPalette.paper, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .strokeBorder(LoginPalette.lineStrong, lineWidth: 1)
            }
            .opacity(enabled ? (configuration.isPressed ? 0.75 : 1) : 0.5)
    }
}

/// 登录 / 注册页共用骨架：白底单栏（400pt）、宽屏时铭牌固定左上、窄屏时铭牌进入表单流。
/// 只做浅色：调用方用 `.environment(\.colorScheme, .light)` 锁本地外观，不用 `.preferredColorScheme`（那是 presentation 修饰器，会污染整窗/整个 sheet）。
struct LoginPageScaffold<Content: View>: View {
    let coverEyes: Bool
    let content: () -> Content

    init(coverEyes: Bool, @ViewBuilder content: @escaping () -> Content) {
        self.coverEyes = coverEyes
        self.content = content
    }

    var body: some View {
        GeometryReader { viewport in
            let wide = viewport.size.width >= 760
            ZStack(alignment: .topLeading) {
                LoginPalette.paper.ignoresSafeArea()
                if wide {
                    LoginBrandMark(coverEyes: coverEyes)
                        .padding(.leading, 48)
                        .padding(.top, 40)
                }
                ScrollView {
                    VStack(alignment: .leading, spacing: 0) {
                        if !wide {
                            LoginBrandMark(coverEyes: coverEyes)
                                .padding(.bottom, 24)
                        }
                        content()
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 24)
                    .padding(.vertical, 48)
                    .frame(maxWidth: 400)
                    .frame(maxWidth: .infinity, minHeight: viewport.size.height)
                }
                .scrollBounceBehavior(.basedOnSize)
            }
        }
        .foregroundStyle(LoginPalette.ink)
        .environment(\.colorScheme, .light)
    }
}

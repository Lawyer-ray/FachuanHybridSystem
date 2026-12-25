import SwiftUI

/// 原生登录页：照 Web 5090 的素白单栏（400pt、暖灰 + 黄铜、等宽大写标签、发丝线字段、近黑主按钮）。
/// 只做浅色；左上角固定「松鼠 + 法穿 SI COPILOT」铭牌。森林大场景 `LoginScene` 暂存，不再铺在登录页。
public struct LoginView: View {
    @Binding public var username: String
    @Binding public var password: String
    public let isLoggingIn: Bool
    public let errorMessage: String?
    public let onSubmit: () -> Void
    private let needsVerification: Bool
    private let onWebLogin: (() -> Void)?
    private let onRegister: (() -> Void)?

    @State private var showPassword = false
    @FocusState private var focusedField: Field?
    private enum Field: Hashable { case username, password }

    public init(
        username: Binding<String>,
        password: Binding<String>,
        isLoggingIn: Bool,
        errorMessage: String?,
        needsVerification: Bool = false,
        onWebLogin: (() -> Void)? = nil,
        onRegister: (() -> Void)? = nil,
        onSubmit: @escaping () -> Void
    ) {
        self._username = username
        self._password = password
        self.isLoggingIn = isLoggingIn
        self.errorMessage = errorMessage
        self.needsVerification = needsVerification
        self.onWebLogin = onWebLogin
        self.onRegister = onRegister
        self.onSubmit = onSubmit
    }

    private var canSubmit: Bool {
        !username.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && !password.isEmpty && !isLoggingIn && !needsVerification
    }

    public var body: some View {
        LoginPageScaffold(coverEyes: focusedField == .password || showPassword) {
            LoginEyebrow(text: "登录 / Sign in")
                .padding(.top, 8)
            Text("欢迎回来")
                .fachuanFont(.hero, weight: .bold)
                .tracking(-0.4)
                .foregroundStyle(LoginPalette.ink)
                .accessibilityAddTraits(.isHeader)
                .padding(.top, 10)

            fields
                .padding(.top, 24)

            if let errorMessage, !errorMessage.isEmpty {
                Label(errorMessage, systemImage: needsVerification ? "lock.shield" : "exclamationmark.circle")
                    .fachuanFont(.body)
                    .foregroundStyle(needsVerification ? LoginPalette.inkSecondary : LoginPalette.error)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 14)
            }

            Button(action: onSubmit) {
                HStack(spacing: 8) {
                    if isLoggingIn { ProgressView().controlSize(.small).tint(LoginPalette.paper) }
                    Text(isLoggingIn ? "正在登录…" : "登录")
                }
            }
            .buttonStyle(LoginButtonStyle())
            .disabled(!canSubmit)
            .keyboardShortcut(.defaultAction)
            .padding(.top, 20)

            if needsVerification, let onWebLogin {
                Button("前往 Web 完成访问验证") {
                    focusedField = nil
                    showPassword = false
                    onWebLogin()
                }
                .buttonStyle(LoginOutlineButtonStyle())
                .disabled(isLoggingIn)
                .padding(.top, 12)
            }

            if let onRegister, !needsVerification {
                HStack(spacing: 4) {
                    Text("还没有账号？")
                        .fachuanFont(.body)
                        .foregroundStyle(LoginPalette.inkSecondary)
                    Button("立即注册") {
                        focusedField = nil
                        showPassword = false
                        onRegister()
                    }
                    .buttonStyle(LoginLinkButtonStyle())
                }
                .padding(.top, 22)
            }
        }
        #if os(macOS)
        .onAppear { focusedField = .username }
        #endif
    }

    private var fields: some View {
        VStack(alignment: .leading, spacing: 16) {
            LoginField(
                label: "用户名 / Username",
                isFocused: focusedField == .username
            ) {
                TextField("请输入用户名", text: $username, prompt: prompt("请输入用户名"))
                    .textContentType(.username)
                    .focused($focusedField, equals: .username)
                    .submitLabel(.next)
                    .onSubmit { focusedField = .password }
            }
            LoginField(
                label: "密码 / Password",
                isFocused: focusedField == .password,
                onTap: { focusedField = .password }
            ) {
                Group {
                    if showPassword {
                        TextField("请输入密码", text: $password, prompt: prompt("请输入密码"))
                    } else {
                        SecureField("请输入密码", text: $password, prompt: prompt("请输入密码"))
                    }
                }
                .textContentType(.password)
                .focused($focusedField, equals: .password)
                .submitLabel(.go)
                .onSubmit { if canSubmit { onSubmit() } }
                LoginPasswordToggle(showPassword: showPassword) {
                    showPassword.toggle()
                    focusedField = .password
                }
            }
        }
        .tint(LoginPalette.ink)
        #if os(iOS)
        .textInputAutocapitalization(.never)
        .autocorrectionDisabled()
        #endif
    }

    private func prompt(_ text: LocalizedStringKey) -> Text {
        Text(text).foregroundStyle(LoginPalette.inkTertiary)
    }
}

/// 「立即注册」「返回登录」共用的下划线文字按钮（近黑、4pt 下划线偏移）。
struct LoginLinkButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .fachuanFont(.body, weight: .medium)
            .foregroundStyle(LoginPalette.ink)
            .underline(true, color: LoginPalette.ink)
            .opacity(configuration.isPressed ? 0.6 : 1)
    }
}

#Preview("Login") {
    @Previewable @State var username = ""
    @Previewable @State var password = ""
    LoginView(username: $username, password: $password, isLoggingIn: false, errorMessage: nil, onWebLogin: {}, onRegister: {}, onSubmit: {})
        #if os(macOS)
        .frame(width: 1440, height: 900)
        #endif
}

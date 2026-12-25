import SwiftUI

/// 注册完成后的界面态：`isPendingApproval=true` 表示后续用户已建号但未激活，需要管理员审批；
/// `false` 表示首位用户已激活，但自动登录未成功，需要回登录页手动登录。
public struct RegistrationOutcome: Equatable, Sendable {
    public let isPendingApproval: Bool
    public let message: String

    public init(isPendingApproval: Bool, message: String) {
        self.isPendingApproval = isPendingApproval
        self.message = message
    }
}

/// 原生注册页：与 `LoginView` 共用 5090 素白单栏骨架（400pt、暖灰 + 黄铜、等宽大写标签、发丝线字段）。
/// 字段与后端 `POST /organization/register` 对齐：用户名 / 密码必填，真实姓名 / 手机号选填。
public struct RegisterView: View {
    @Binding public var username: String
    @Binding public var password: String
    @Binding public var realName: String
    @Binding public var phone: String
    public let isRegistering: Bool
    public let errorMessage: String?
    public let outcome: RegistrationOutcome?
    private let onSubmit: () -> Void
    private let onBackToLogin: () -> Void

    @State private var showPassword = false
    @FocusState private var focusedField: Field?
    private enum Field: Hashable { case username, password, realName, phone }

    public init(
        username: Binding<String>,
        password: Binding<String>,
        realName: Binding<String>,
        phone: Binding<String>,
        isRegistering: Bool,
        errorMessage: String?,
        outcome: RegistrationOutcome?,
        onSubmit: @escaping () -> Void,
        onBackToLogin: @escaping () -> Void
    ) {
        self._username = username
        self._password = password
        self._realName = realName
        self._phone = phone
        self.isRegistering = isRegistering
        self.errorMessage = errorMessage
        self.outcome = outcome
        self.onSubmit = onSubmit
        self.onBackToLogin = onBackToLogin
    }

    private var trimmedUsername: String {
        username.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var canSubmit: Bool {
        !trimmedUsername.isEmpty && !password.isEmpty && !isRegistering
    }

    public var body: some View {
        LoginPageScaffold(coverEyes: focusedField == .password || showPassword) {
            if let outcome {
                status(outcome)
            } else {
                form
            }
        }
        #if os(macOS)
        .onAppear { focusedField = .username }
        #endif
    }

    // MARK: - 表单

    private var form: some View {
        VStack(alignment: .leading, spacing: 0) {
            LoginEyebrow(text: "注册 / Sign up")
                .padding(.top, 8)
            Text("创建账号")
                .fachuanFont(.hero, weight: .bold)
                .tracking(-0.4)
                .foregroundStyle(LoginPalette.ink)
                .accessibilityAddTraits(.isHeader)
                .padding(.top, 10)

            fields
                .padding(.top, 24)

            if let errorMessage, !errorMessage.isEmpty {
                Label(errorMessage, systemImage: "exclamationmark.circle")
                    .fachuanFont(.body)
                    .foregroundStyle(LoginPalette.error)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 14)
            }

            Button(action: onSubmit) {
                HStack(spacing: 8) {
                    if isRegistering { ProgressView().controlSize(.small).tint(LoginPalette.paper) }
                    Text(isRegistering ? "注册中…" : "注册")
                }
            }
            .buttonStyle(LoginButtonStyle())
            .disabled(!canSubmit)
            .keyboardShortcut(.defaultAction)
            .padding(.top, 20)

            HStack(spacing: 4) {
                Text("已有账号？")
                    .fachuanFont(.body)
                    .foregroundStyle(LoginPalette.inkSecondary)
                Button("返回登录") {
                    focusedField = nil
                    showPassword = false
                    onBackToLogin()
                }
                .buttonStyle(LoginLinkButtonStyle())
            }
            .padding(.top, 22)
        }
    }

    private var fields: some View {
        VStack(alignment: .leading, spacing: 16) {
            LoginField(
                label: "用户名 / Username",
                isFocused: focusedField == .username
            ) {
                TextField("请输入用户名", text: $username, prompt: prompt("请输入用户名（至少 3 个字符）"))
                    .textContentType(.username)
                    .focused($focusedField, equals: .username)
                    .submitLabel(.next)
                    .onSubmit { focusedField = .password }
            }
            LoginField(
                label: "密码 / Password",
                isFocused: focusedField == .password,
                hint: "至少 8 位，不能是纯数字或常见密码",
                onTap: { focusedField = .password }
            ) {
                Group {
                    if showPassword {
                        TextField("请输入密码", text: $password, prompt: prompt("请输入密码（至少 8 位）"))
                    } else {
                        SecureField("请输入密码", text: $password, prompt: prompt("请输入密码（至少 8 位）"))
                    }
                }
                .textContentType(.newPassword)
                .focused($focusedField, equals: .password)
                .submitLabel(.next)
                .onSubmit { focusedField = .realName }
                LoginPasswordToggle(showPassword: showPassword) {
                    showPassword.toggle()
                    focusedField = .password
                }
            }
            LoginField(
                label: "真实姓名 / Name（选填）",
                isFocused: focusedField == .realName
            ) {
                TextField("请输入真实姓名（选填）", text: $realName, prompt: prompt("用于案件文书与审批显示"))
                    .textContentType(.name)
                    .focused($focusedField, equals: .realName)
                    .submitLabel(.next)
                    .onSubmit { focusedField = .phone }
            }
            LoginField(
                label: "手机号 / Phone（选填）",
                isFocused: focusedField == .phone
            ) {
                TextField("请输入手机号（选填）", text: $phone, prompt: prompt("请输入手机号"))
                    .textContentType(.telephoneNumber)
                    .focused($focusedField, equals: .phone)
                    .submitLabel(.done)
                    .onSubmit { if canSubmit { onSubmit() } }
                    #if os(iOS)
                    .keyboardType(.phonePad)
                    #endif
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

    // MARK: - 注册结果（待审批 / 已激活需手动登录）

    private func status(_ outcome: RegistrationOutcome) -> some View {
        let pending = outcome.isPendingApproval
        return VStack(alignment: .leading, spacing: 0) {
            LoginEyebrow(text: "注册 / Sign up")
                .padding(.top, 8)
            Text(pending ? "等待管理员审批" : "注册成功")
                .fachuanFont(.hero, weight: .bold)
                .tracking(-0.4)
                .foregroundStyle(LoginPalette.ink)
                .accessibilityAddTraits(.isHeader)
                .padding(.top, 10)

            Label(
                pending ? "账号已创建，管理员审批通过后即可登录。" : "账号已激活，请返回登录页使用新账号登录。",
                systemImage: pending ? "clock" : "checkmark.circle"
            )
            .fachuanFont(.body)
            .foregroundStyle(LoginPalette.ink)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.top, 24)

            if !outcome.message.isEmpty {
                Text(outcome.message)
                    .fachuanFont(.body)
                    .foregroundStyle(LoginPalette.inkSecondary)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 12)
            }

            Button("返回登录") {
                onBackToLogin()
            }
            .buttonStyle(LoginButtonStyle())
            .keyboardShortcut(.defaultAction)
            .padding(.top, 20)
        }
    }
}

#Preview("Register") {
    @Previewable @State var username = ""
    @Previewable @State var password = ""
    @Previewable @State var realName = ""
    @Previewable @State var phone = ""
    RegisterView(
        username: $username,
        password: $password,
        realName: $realName,
        phone: $phone,
        isRegistering: false,
        errorMessage: nil,
        outcome: nil,
        onSubmit: {},
        onBackToLogin: {}
    )
    #if os(macOS)
    .frame(width: 1440, height: 900)
    #endif
}

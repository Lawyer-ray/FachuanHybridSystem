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

/// 桌面并排展示品牌与注册表单；窄屏收成单栏。与 `LoginView` 共用同一套登录场景与字段样式，
/// 不播开场动画，也不提供 Web 登录/通行密钥等替代入口（注册必须在本页完成）。
public struct RegisterView: View {
    @Binding public var username: String
    @Binding public var password: String
    @Binding public var realName: String
    @Binding public var phone: String
    public let isRegistering: Bool
    public let errorMessage: String?
    public let outcome: RegistrationOutcome?
    private let server: URL?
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
        server: URL? = nil,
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
        self.server = server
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
        GeometryReader { viewport in
            let wide = viewport.size.width >= 860
            HStack(spacing: 0) {
                if wide {
                    LoginScene(coverEyes: focusedField == .password || showPassword)
                        .frame(width: min(viewport.size.width * 0.52, viewport.size.width - 448))
                        .ignoresSafeArea()
                }
                ScrollView {
                    content(wide: wide)
                        .frame(maxWidth: 424)
                        .padding(.horizontal, wide ? 44 : FachuanSpacing.xl)
                        .padding(.vertical, FachuanSpacing.xl)
                        .frame(maxWidth: .infinity, minHeight: viewport.size.height)
                }
                .scrollBounceBehavior(.basedOnSize)
            }
        }
        .foregroundStyle(FachuanColor.foreground)
        .background(FachuanColor.card.ignoresSafeArea())
        #if os(macOS)
        .onAppear { focusedField = .username }
        #endif
    }

    @ViewBuilder
    private func content(wide: Bool) -> some View {
        if let outcome {
            status(wide: wide, outcome: outcome)
        } else {
            form(wide: wide)
        }
    }

    // MARK: - 表单

    private func form(wide: Bool) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            header(wide: wide, title: "创建账号", subtitle: "注册法穿 SI Copilot")

            fields.padding(.top, FachuanSpacing.xxl)
            if let errorMessage, !errorMessage.isEmpty {
                Label(errorMessage, systemImage: "exclamationmark.circle")
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.statusRedFg)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, FachuanSpacing.md)
            }
            Button(action: onSubmit) {
                HStack(spacing: FachuanSpacing.sm) {
                    if isRegistering { ProgressView().controlSize(.small).tint(.white) }
                    if isRegistering {
                        Text("注册中…")
                    } else {
                        Text("注册")
                    }
                }
            }
            .buttonStyle(LoginButtonStyle())
            .disabled(!canSubmit)
            .keyboardShortcut(.defaultAction)
            .padding(.top, FachuanSpacing.xl)

            HStack(spacing: FachuanSpacing.xs) {
                Text("已有账号？")
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
                Button("返回登录") {
                    focusedField = nil
                    showPassword = false
                    onBackToLogin()
                }
                .buttonStyle(.plain)
                .font(FachuanType.small.weight(.semibold))
                .foregroundStyle(FachuanColor.loginFocus)
                .underline()
            }
            .padding(.top, FachuanSpacing.md)

            if let server, let host = server.host {
                let address = server.port.map { "\(host):\($0)" } ?? host
                Label(address, systemImage: server.scheme == "https" ? "lock" : "network")
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(maxWidth: .infinity)
                    .padding(.top, FachuanSpacing.xxl)
            }
        }
    }

    private func header(wide: Bool, title: String, subtitle: String) -> some View {
        HStack(spacing: FachuanSpacing.md) {
            if !wide {
                LoginScene(coverEyes: focusedField == .password || showPassword, compact: true)
                    .frame(width: 80, height: 80)
            }
            VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
                Text(title)
                    .font(FachuanType.hero)
                    .accessibilityAddTraits(.isHeader)
                Text(subtitle)
                    .font(FachuanType.lead)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
        }
    }

    private var fields: some View {
        VStack(spacing: FachuanSpacing.lg) {
            field(.username, label: String(localized: "用户名", comment: "注册页用户名字段标签"),
                  trailingPadding: FachuanSpacing.lg) {
                TextField("请输入用户名", text: $username)
                    .textContentType(.username)
                    .focused($focusedField, equals: .username)
                    .submitLabel(.next)
                    .onSubmit { focusedField = .password }
            }
            field(.password, label: String(localized: "密码", comment: "注册页密码字段标签"),
                  trailingPadding: 0) {
                Group {
                    if showPassword {
                        TextField("请输入密码", text: $password)
                    } else {
                        SecureField("请输入密码", text: $password)
                    }
                }
                .textContentType(.newPassword)
                .focused($focusedField, equals: .password)
                .submitLabel(.next)
                .onSubmit { focusedField = .realName }
                Button {
                    showPassword.toggle()
                    focusedField = .password
                } label: {
                    Image(systemName: showPassword ? "eye.slash" : "eye")
                        .frame(width: 44, height: 44)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityLabel(showPassword ? Text("隐藏密码") : Text("显示密码"))
            }
            Text("至少 8 位，不能是纯数字或常见密码")
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.mutedForeground)
                .padding(.top, -FachuanSpacing.sm)

            field(.realName, label: String(localized: "真实姓名（选填）", comment: "注册页真实姓名字段标签"),
                  trailingPadding: FachuanSpacing.lg) {
                TextField("请输入真实姓名（选填）", text: $realName)
                    .textContentType(.name)
                    .focused($focusedField, equals: .realName)
                    .submitLabel(.next)
                    .onSubmit { focusedField = .phone }
            }
            field(.phone, label: String(localized: "手机号（选填）", comment: "注册页手机号字段标签"),
                  trailingPadding: FachuanSpacing.lg) {
                TextField("请输入手机号（选填）", text: $phone)
                    .textContentType(.telephoneNumber)
                    .focused($focusedField, equals: .phone)
                    .submitLabel(.done)
                    .onSubmit { if canSubmit { onSubmit() } }
                    #if os(iOS)
                    .keyboardType(.phonePad)
                    #endif
            }
        }
        #if os(iOS)
        .textInputAutocapitalization(.never)
        .autocorrectionDisabled()
        #endif
    }

    private func field<Content: View>(
        _ field: Field,
        label: String,
        trailingPadding: CGFloat,
        @ViewBuilder content: () -> Content
    ) -> some View {
        let shape = RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
        return VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            Text(label).font(FachuanType.body.weight(.semibold))
            HStack(spacing: FachuanSpacing.sm) { content() }
                .font(FachuanType.lead.weight(.regular))
                .textFieldStyle(.plain)
                .padding(.leading, FachuanSpacing.lg)
                .padding(.trailing, trailingPadding)
                .frame(minHeight: 48)
                .background(FachuanColor.card, in: shape)
                .overlay {
                    shape.strokeBorder(focusedField == field ? FachuanColor.loginFocus : FachuanColor.border)
                        .allowsHitTesting(false)
                }
                .contentShape(Rectangle())
                .onTapGesture { focusedField = field }
        }
    }

    // MARK: - 注册结果（待审批 / 已激活需手动登录）

    private func status(wide: Bool, outcome: RegistrationOutcome) -> some View {
        let pending = outcome.isPendingApproval
        return VStack(alignment: .leading, spacing: 0) {
            header(
                wide: wide,
                title: pending ? "等待管理员审批" : "注册成功",
                subtitle: pending ? "账号已提交注册申请" : "请使用新账号登录"
            )
            if pending {
                Label("账号已创建，管理员审批通过后即可登录。", systemImage: "clock")
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.foreground)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, FachuanSpacing.xxl)
            } else {
                Label("账号已激活，请返回登录页使用新账号登录。", systemImage: "checkmark.circle")
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.foreground)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, FachuanSpacing.xxl)
            }
            if !outcome.message.isEmpty {
                Text(outcome.message)
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, FachuanSpacing.md)
            }
            Button("返回登录") {
                onBackToLogin()
            }
            .buttonStyle(LoginButtonStyle())
            .keyboardShortcut(.defaultAction)
            .padding(.top, FachuanSpacing.xl)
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
    .frame(width: 1800, height: 1080)
    #endif
}

import SwiftUI

/// 桌面并排展示品牌与登录表单。窄屏收成单栏，键盘弹出时保留整页滚动。
public struct LoginView: View {
    @Binding public var username: String
    @Binding public var password: String
    public let isLoggingIn: Bool
    public let errorMessage: String?
    public let onSubmit: () -> Void
    private let server: URL?
    private let needsVerification: Bool
    private let onWebLogin: (() -> Void)?

    @State private var showPassword = false
    @FocusState private var focusedField: Field?
    private enum Field: Hashable { case username, password }

    public init(
        username: Binding<String>,
        password: Binding<String>,
        isLoggingIn: Bool,
        errorMessage: String?,
        server: URL? = nil,
        needsVerification: Bool = false,
        onWebLogin: (() -> Void)? = nil,
        onSubmit: @escaping () -> Void
    ) {
        self._username = username
        self._password = password
        self.isLoggingIn = isLoggingIn
        self.errorMessage = errorMessage
        self.server = server
        self.needsVerification = needsVerification
        self.onWebLogin = onWebLogin
        self.onSubmit = onSubmit
    }

    private var canSubmit: Bool {
        !username.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && !password.isEmpty && !isLoggingIn && !needsVerification
    }

    public var body: some View {
        GeometryReader { viewport in
            let wide = viewport.size.width >= 860
            HStack(spacing: 0) {
                if wide {
                    illustration
                        .frame(width: min(viewport.size.width * 0.52, viewport.size.width - 448))
                        .ignoresSafeArea()
                }
                ScrollView {
                    form(wide: wide)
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

    private var illustration: some View {
        GeometryReader { pane in
            let size = pane.size
            Image("PineLake", bundle: .module)
                .resizable()
                .scaledToFill()
                .frame(width: size.width, height: size.height)
                .clipped()
                .accessibilityHidden(true)
            VStack(spacing: FachuanSpacing.lg) {
                FachuanOrb(size: min(132, size.height * 0.15))
                Text("法穿SI Copilot")
                    .font(FachuanType.hero)
                    .foregroundStyle(.white)
            }
            .position(x: size.width / 2, y: size.height * 0.275)
        }
    }

    private func form(wide: Bool) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            if !wide {
                FachuanOrb(size: 72).padding(.bottom, FachuanSpacing.lg)
            }
            Text(wide ? "欢迎回来" : "法穿SI Copilot")
                .font(FachuanType.hero)
                .accessibilityAddTraits(.isHeader)
            Text("使用法穿账号登录")
                .font(FachuanType.lead)
                .foregroundStyle(FachuanColor.mutedForeground)
                .padding(.top, FachuanSpacing.sm)

            fields.padding(.top, FachuanSpacing.xxl)
            if let errorMessage, !errorMessage.isEmpty {
                Label(errorMessage, systemImage: needsVerification ? "lock.shield" : "exclamationmark.circle")
                    .font(FachuanType.body)
                    .foregroundStyle(needsVerification ? FachuanColor.foreground : FachuanColor.statusRedFg)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, FachuanSpacing.md)
            }
            Button(action: onSubmit) {
                HStack(spacing: FachuanSpacing.sm) {
                    if isLoggingIn { ProgressView().controlSize(.small).tint(.white) }
                    Text(isLoggingIn ? "正在登录…" : "登录")
                }
            }
            .buttonStyle(LoginButtonStyle())
            .disabled(!canSubmit)
            .keyboardShortcut(.defaultAction)
            .padding(.top, FachuanSpacing.xl)

            if let onWebLogin {
                HStack(spacing: FachuanSpacing.lg) {
                    rule
                    Text("或").font(FachuanType.small).foregroundStyle(FachuanColor.mutedForeground)
                    rule
                }
                .padding(.vertical, FachuanSpacing.xl)
                Button {
                    focusedField = nil
                    showPassword = false
                    onWebLogin()
                } label: {
                    Label(needsVerification ? "前往 Web 完成访问验证" : "使用 Web 登录", systemImage: "globe")
                        .font(FachuanType.lead)
                        .frame(maxWidth: .infinity, minHeight: 48)
                        .contentShape(Rectangle())
                        .overlay {
                            RoundedRectangle(cornerRadius: FachuanRadius.card).strokeBorder(FachuanColor.border)
                        }
                }
                .buttonStyle(.plain)
                .disabled(isLoggingIn)
                if !needsVerification {
                    Text("支持通行密钥、扫码和社交账号")
                        .font(FachuanType.small)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .frame(maxWidth: .infinity)
                        .padding(.top, FachuanSpacing.md)
                }
            }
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

    private var rule: some View {
        Rectangle().fill(FachuanColor.border).frame(height: 1)
    }

    private var fields: some View {
        VStack(spacing: FachuanSpacing.lg) {
            field(.username, label: "用户名") {
                TextField("请输入用户名", text: $username)
                    .textContentType(.username)
                    .focused($focusedField, equals: .username)
                    .submitLabel(.next)
                    .onSubmit { focusedField = .password }
            }
            field(.password, label: "密码") {
                Group {
                    if showPassword {
                        TextField("请输入密码", text: $password)
                    } else {
                        SecureField("请输入密码", text: $password)
                    }
                }
                .textContentType(.password)
                .focused($focusedField, equals: .password)
                .submitLabel(.go)
                .onSubmit { if canSubmit { onSubmit() } }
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
                .accessibilityLabel(showPassword ? "隐藏密码" : "显示密码")
            }
        }
        #if os(iOS)
        .textInputAutocapitalization(.never)
        .autocorrectionDisabled()
        #endif
    }

    private func field<Content: View>(_ field: Field, label: String, @ViewBuilder content: () -> Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
        return VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            Text(label).font(FachuanType.body.weight(.semibold))
            HStack(spacing: FachuanSpacing.sm) { content() }
                .font(FachuanType.lead.weight(.regular))
                .textFieldStyle(.plain)
                .padding(.leading, FachuanSpacing.lg)
                .padding(.trailing, field == .username ? FachuanSpacing.lg : 0)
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
}

private struct LoginButtonStyle: ButtonStyle {
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(FachuanType.lead.weight(.semibold))
            .foregroundStyle(.white)
            .frame(maxWidth: .infinity, minHeight: 48)
            .background(FachuanColor.loginAction.opacity(enabled ? 1 : 0.66), in: RoundedRectangle(cornerRadius: FachuanRadius.card))
            .opacity(configuration.isPressed ? 0.8 : 1)
    }
}

#Preview("Login") {
    @Previewable @State var username = ""
    @Previewable @State var password = ""
    LoginView(username: $username, password: $password, isLoggingIn: false, errorMessage: nil, onWebLogin: {}, onSubmit: {})
        .frame(width: 1100, height: 720)
}

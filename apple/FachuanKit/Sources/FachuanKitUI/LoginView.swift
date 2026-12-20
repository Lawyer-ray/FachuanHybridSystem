import SwiftUI

/// 登录页按可用窗口居中。小屏或键盘弹出后，表单可以整页滚动。
public struct LoginView: View {
    @Binding public var username: String
    @Binding public var password: String
    public let isLoggingIn: Bool
    public let errorMessage: String?
    public let onSubmit: () -> Void
    private let onWebLogin: (() -> Void)?

    @State private var showPassword = false
    @FocusState private var focusedField: Field?

    private enum Field: Hashable {
        case username
        case password
    }

    public init(
        username: Binding<String>,
        password: Binding<String>,
        isLoggingIn: Bool,
        errorMessage: String?,
        onWebLogin: (() -> Void)? = nil,
        onSubmit: @escaping () -> Void
    ) {
        self._username = username
        self._password = password
        self.isLoggingIn = isLoggingIn
        self.errorMessage = errorMessage
        self.onWebLogin = onWebLogin
        self.onSubmit = onSubmit
    }

    private var canSubmit: Bool {
        !username.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && !password.isEmpty && !isLoggingIn
    }

    public var body: some View {
        GeometryReader { viewport in
            let compact = viewport.size.width < 500
            ScrollView {
                // ScrollView 不给子视图提议高度；用视口做下限，而不是把表单锁死在固定高度。
                form
                    .padding(compact ? 0 : FachuanSpacing.xxl)
                    .frame(maxWidth: compact ? 380 : 440)
                    .background {
                        if !compact {
                            RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
                                .fill(FachuanColor.card)
                                .shadow(color: .black.opacity(0.06), radius: 24, y: 8)
                                .overlay {
                                    RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
                                        .strokeBorder(FachuanColor.border)
                                }
                        }
                    }
                    .padding(FachuanSpacing.xl)
                    .frame(maxWidth: .infinity, minHeight: viewport.size.height)
            }
            .scrollBounceBehavior(.basedOnSize)
            .background(compact ? FachuanColor.card : FachuanColor.muted)
        }
        #if os(macOS)
        .onAppear { focusedField = .username }
        #endif
    }

    private var form: some View {
        VStack(spacing: 0) {
            FachuanOrb(size: 84)
            Text("法穿 SI Copilot")
                .font(FachuanType.hero)
                .foregroundStyle(FachuanColor.foreground)
                .padding(.top, FachuanSpacing.md)
                .accessibilityAddTraits(.isHeader)

            fields
                .padding(.top, FachuanSpacing.xxl)
            if let errorMessage, !errorMessage.isEmpty {
                Label(errorMessage, systemImage: "exclamationmark.circle")
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.statusRedFg)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, FachuanSpacing.md)
            }
            submitButton
                .padding(.top, FachuanSpacing.lg)

            if let onWebLogin {
                Divider().padding(.vertical, FachuanSpacing.xl)
                Button {
                    focusedField = nil
                    showPassword = false
                    onWebLogin()
                } label: {
                    HStack(spacing: FachuanSpacing.md) {
                        Image(systemName: "globe")
                            .font(FachuanType.title)
                        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                            Text("使用 Web 登录").font(FachuanType.lead)
                            Text("通行密钥、扫码或社交账号")
                                .font(FachuanType.small)
                                .foregroundStyle(FachuanColor.mutedForeground)
                        }
                        Spacer()
                        Image(systemName: "chevron.right")
                            .font(FachuanType.body.weight(.semibold))
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    .foregroundStyle(FachuanColor.foreground)
                    .padding(.horizontal, FachuanSpacing.xs)
                    .frame(minHeight: 44)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .disabled(isLoggingIn)
            }
        }
    }

    private var fields: some View {
        VStack(spacing: FachuanSpacing.md) {
            field(.username, icon: "person") {
                TextField("用户名", text: $username)
                    .textContentType(.username)
                    .focused($focusedField, equals: .username)
                    .submitLabel(.next)
                    .onSubmit { focusedField = .password }
            }
            field(.password, icon: "lock") {
                Group {
                    if showPassword {
                        TextField("密码", text: $password)
                    } else {
                        SecureField("密码", text: $password)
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

    private func field<Content: View>(_ field: Field, icon: String, @ViewBuilder content: () -> Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
        return HStack(spacing: FachuanSpacing.sm) {
            Image(systemName: icon)
                .foregroundStyle(FachuanColor.mutedForeground)
                .frame(width: 20)
                .accessibilityHidden(true)
            content()
        }
        .font(FachuanType.lead)
        .foregroundStyle(FachuanColor.foreground)
        .textFieldStyle(.plain)
        .padding(.leading, FachuanSpacing.md)
        .padding(.trailing, field == .username ? FachuanSpacing.md : 0)
        .frame(minHeight: 48)
        .background(FachuanColor.card, in: shape)
        .overlay {
            shape.strokeBorder(focusedField == field ? Color.accentColor : FachuanColor.border)
                .allowsHitTesting(false)
        }
        .contentShape(Rectangle())
        .onTapGesture { focusedField = field }
    }

    private var submitButton: some View {
        Button(action: onSubmit) {
            HStack(spacing: FachuanSpacing.sm) {
                if isLoggingIn {
                    ProgressView().controlSize(.small).tint(FachuanColor.primaryForeground)
                }
                Text(isLoggingIn ? "正在登录…" : "登录")
                    .font(FachuanType.lead.weight(.semibold))
            }
            .foregroundStyle(FachuanColor.primaryForeground)
            .frame(maxWidth: .infinity, minHeight: 48)
            .background(FachuanColor.primary, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        }
        .buttonStyle(.plain)
        .disabled(!canSubmit)
        .keyboardShortcut(.defaultAction)
    }
}

#Preview("Login") {
    @Previewable @State var username = ""
    @Previewable @State var password = ""
    LoginView(username: $username, password: $password, isLoggingIn: false, errorMessage: nil, onWebLogin: {}, onSubmit: {})
        .frame(width: 900, height: 600)
}

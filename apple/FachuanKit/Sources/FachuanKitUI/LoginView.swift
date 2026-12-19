// 原生登录页：白底极简、左对齐单栏、发丝线字段、近黑实底主按钮（对映 Web login-* 设计语言）。
import SwiftUI

public struct LoginView: View {
    @Binding public var username: String
    @Binding public var password: String
    public let isLoggingIn: Bool
    public let errorMessage: String?
    public let onSubmit: () -> Void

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
        onSubmit: @escaping () -> Void
    ) {
        self._username = username
        self._password = password
        self.isLoggingIn = isLoggingIn
        self.errorMessage = errorMessage
        self.onSubmit = onSubmit
    }

    private var canSubmit: Bool {
        !username.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && !password.isEmpty && !isLoggingIn
    }

    public var body: some View {
        ZStack {
            FachuanColor.background.ignoresSafeArea()
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    brandMark
                    Spacer(minLength: 44)
                    Text("登录法穿 SI Copilot")
                        .font(FachuanType.hero)
                        .foregroundStyle(FachuanColor.foreground)
                    Text("一线执业律师主导研发的办案系统")
                        .font(FachuanType.small)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(.top, 6)

                    fields
                        .padding(.top, 32)

                    if let errorMessage, !errorMessage.isEmpty {
                        HStack(spacing: 6) {
                            Image(systemName: "exclamationmark.circle")
                                .font(FachuanType.meta)
                            Text(errorMessage)
                                .font(FachuanType.small)
                        }
                        .foregroundStyle(FachuanColor.statusRedFg)
                        .padding(.top, FachuanSpacing.md)
                    }

                    submitButton
                        .padding(.top, FachuanSpacing.xl)

                    Text("其他登录方式（通行密钥 / 扫码 / 社交登录）请使用「法穿 Web」标签。")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(.top, FachuanSpacing.lg)
                }
                .frame(maxWidth: 380, alignment: .leading)
                .padding(.horizontal, 32)
                .padding(.vertical, 48)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .onAppear { focusedField = .username }
    }

    private var brandMark: some View {
        HStack(spacing: 8) {
            FachuanOrb(size: 22)
            Text("法穿")
                .font(FachuanType.lead.weight(.semibold))
                .foregroundStyle(FachuanColor.foreground)
            Text("SI COPILOT")
                .font(.system(size: 10, weight: .medium))
                .tracking(1.2)
                .foregroundStyle(FachuanColor.mutedForeground)
        }
    }

    private var fields: some View {
        VStack(alignment: .leading, spacing: 16) {
            field(label: "USERNAME") {
                TextField("", text: $username, prompt: Text("用户名").foregroundStyle(FachuanColor.mutedForeground))
                    .textContentType(.username)
                    .focused($focusedField, equals: .username)
                    .submitLabel(.next)
                    .onSubmit { focusedField = .password }
                    #if os(iOS)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    #endif
            }
            field(label: "PASSWORD") {
                HStack(spacing: FachuanSpacing.sm) {
                    Group {
                        if showPassword {
                            TextField("", text: $password, prompt: Text("密码").foregroundStyle(FachuanColor.mutedForeground))
                        } else {
                            SecureField("", text: $password, prompt: Text("密码").foregroundStyle(FachuanColor.mutedForeground))
                        }
                    }
                    .textContentType(.password)
                    .focused($focusedField, equals: .password)
                    .submitLabel(.go)
                    .onSubmit { if canSubmit { onSubmit() } }
                    #if os(iOS)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    #endif
                    Button(showPassword ? "隐藏" : "显示") { showPassword.toggle() }
                        .font(FachuanType.meta)
                        .buttonStyle(.plain)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
            }
        }
    }

    private func field<Content: View>(label: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(label)
                .font(.system(size: 11, weight: .medium, design: .monospaced))
                .tracking(1.1)
                .foregroundStyle(FachuanColor.mutedForeground)
            content()
                .font(FachuanType.body)
                .foregroundStyle(FachuanColor.foreground)
                .textFieldStyle(.plain)
                .padding(.horizontal, 12)
                .frame(height: 44)
                .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
                .overlay(
                    RoundedRectangle(cornerRadius: FachuanRadius.card)
                        .stroke(FachuanColor.border, lineWidth: 1)
                )
        }
    }

    private var submitButton: some View {
        Button(action: onSubmit) {
            Group {
                if isLoggingIn {
                    ProgressView().controlSize(.small).tint(FachuanColor.primaryForeground)
                } else {
                    Text("登录")
                        .font(FachuanType.body.weight(.semibold))
                }
            }
            .foregroundStyle(FachuanColor.primaryForeground)
            .frame(maxWidth: .infinity)
            .frame(height: 44)
            .background(
                canSubmit ? FachuanColor.primary : FachuanColor.primary.opacity(0.35),
                in: RoundedRectangle(cornerRadius: FachuanRadius.card)
            )
        }
        .buttonStyle(.plain)
        .disabled(!canSubmit)
        .keyboardShortcut(.defaultAction)
        #if os(macOS)
        .onHover { hovering in
            if hovering { NSCursor.pointingHand.push() } else { NSCursor.pop() }
        }
        #endif
    }
}

#Preview("Login") {
    @Previewable @State var username = ""
    @Previewable @State var password = ""
    LoginView(username: $username, password: $password, isLoggingIn: false, errorMessage: nil, onSubmit: {})
        .frame(width: 760, height: 560)
}

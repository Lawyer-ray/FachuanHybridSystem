// 添加 / 编辑外部 MCP 服务弹窗：支持 Streamable HTTP / SSE、鉴权加密托管、自动懒加载开关与三档权限审批。
import SwiftUI
import FachuanKit

struct McpServerEditorSheet: View {
    let existing: ExternalMcpServerOut?
    let canManageFirm: Bool
    let onSave: (McpServerEditorSubmission) async throws -> Void
    let onDismiss: (() -> Void)?

    @Environment(\.dismiss) private var dismiss
    @State private var scope: String
    @State private var title: String
    @State private var name: String
    @State private var hasManualSlug: Bool
    @State private var description: String
    @State private var transport: McpTransport
    @State private var url: String
    @State private var authType: McpAuthType
    @State private var authHeaderName: String
    @State private var secret: String = ""
    @State private var clearSecret = false
    @State private var lazyLoad: Bool
    @State private var approvalMode: McpApprovalMode
    @State private var isSaving = false
    @State private var errorMessage: String?

    init(
        existing: ExternalMcpServerOut?,
        canManageFirm: Bool,
        onSave: @escaping (McpServerEditorSubmission) async throws -> Void,
        onDismiss: (() -> Void)? = nil
    ) {
        self.existing = existing
        self.canManageFirm = canManageFirm
        self.onSave = onSave
        self.onDismiss = onDismiss
        _scope = State(initialValue: existing?.scope ?? "lawyer")
        _title = State(initialValue: existing?.title ?? "")
        _name = State(initialValue: existing?.name ?? "")
        _hasManualSlug = State(initialValue: existing != nil)
        _description = State(initialValue: existing?.description ?? "")
        _transport = State(initialValue: existing?.resolvedTransport ?? .streamableHttp)
        _url = State(initialValue: existing?.url ?? "")
        _authType = State(initialValue: existing?.resolvedAuthType ?? .none)
        _authHeaderName = State(initialValue: existing?.authHeaderName ?? "X-API-Key")
        _lazyLoad = State(initialValue: existing?.lazyLoad ?? true)
        _approvalMode = State(initialValue: existing?.resolvedApprovalMode ?? .confirmWrites)
    }

    private var isEditing: Bool { existing != nil }

    private func closeEditor() {
        if let onDismiss {
            onDismiss()
        } else {
            dismiss()
        }
    }

    private var canSubmit: Bool {
        let trimmedTitle = title.trimmingCharacters(in: .whitespacesAndNewlines)
        let trimmedURL = url.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedTitle.isEmpty, !trimmedURL.isEmpty, !isSaving else { return false }
        if !isEditing {
            let slug = McpServerSlug.sanitize(name.isEmpty ? trimmedTitle : name)
            if slug.count < 2 { return false }
        }
        if authType == .header && authHeaderName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return false
        }
        if authType != .none && !isEditing && secret.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return false
        }
        return true
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(isEditing ? "编辑外部 MCP 服务" : "添加外部 MCP 服务")
                    .fachuanFont(.title, weight: .semibold)
                    .foregroundStyle(FachuanColor.foreground)
                Spacer()
                Button {
                    closeEditor()
                } label: {
                    Image(systemName: "xmark")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .frame(width: 26, height: 26)
                        .background(FachuanColor.muted.opacity(0.6), in: Circle())
                        .contentShape(Circle())
                }
                .buttonStyle(.plain)
                .fachuanInteractivePointer()
                .keyboardShortcut(.cancelAction)
                .accessibilityLabel("关闭")
                .help("关闭（Esc）")
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 14)

            Rectangle().fill(FachuanColor.borderLight).frame(height: 0.75)

            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let errorMessage {
                        HStack(spacing: 8) {
                            Image(systemName: "exclamationmark.triangle.fill")
                                .foregroundStyle(FachuanColor.statusRedFg)
                                .accessibilityHidden(true)
                            Text(errorMessage)
                                .fachuanFont(.small)
                                .foregroundStyle(FachuanColor.statusRedFg)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .padding(10)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(FachuanColor.statusRedBg, in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
                    }

                    if !isEditing && canManageFirm {
                        fieldBlock("可见范围") {
                            Picker("", selection: $scope) {
                                Text("仅自己可见（个人）").tag("lawyer")
                                Text("全所共享（律所）").tag("law_firm")
                            }
                            .pickerStyle(.segmented)
                            .labelsHidden()
                        }
                    }

                    HStack(spacing: 12) {
                        fieldBlock("显示名称") {
                            TextField("例如：飞书知识库 MCP", text: $title)
                                .textFieldStyle(.roundedBorder)
                                .onChange(of: title) { _, newVal in
                                    guard !isEditing, !hasManualSlug else { return }
                                    let derived = McpServerSlug.sanitize(newVal)
                                    if !derived.isEmpty { name = derived }
                                }
                        }

                        fieldBlock("服务标识（英文 slug）") {
                            TextField("例如：feishu-docs", text: $name)
                                .textFieldStyle(.roundedBorder)
                                .disabled(isEditing)
                                .onChange(of: name) { _, _ in
                                    if !isEditing { hasManualSlug = true }
                                }
                        }
                    }

                    HStack(spacing: 12) {
                        fieldBlock("传输协议") {
                            Picker("", selection: $transport) {
                                ForEach(McpTransport.allCases, id: \.self) { item in
                                    Text(item.displayLabel).tag(item)
                                }
                            }
                            .pickerStyle(.segmented)
                            .labelsHidden()
                            .frame(width: 220)
                        }
                        Spacer(minLength: 0)
                    }

                    fieldBlock("服务地址（HTTPS URL）") {
                        TextField("https://mcp.example.com/mcp", text: $url)
                            .textFieldStyle(.roundedBorder)
                        Text("由法穿后端发起安全出站连接，自动拦截内网/回环地址（SSRF 防护）。")
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }

                    fieldBlock("鉴权方式") {
                        Picker("", selection: $authType) {
                            ForEach(McpAuthType.allCases, id: \.self) { item in
                                Text(item.displayLabel).tag(item)
                            }
                        }
                        .pickerStyle(.segmented)
                        .labelsHidden()

                        if authType == .header {
                            TextField("请求头名称（如 X-API-Key）", text: $authHeaderName)
                                .textFieldStyle(.roundedBorder)
                                .padding(.top, 6)
                        }

                        if authType != .none {
                            SecureField(
                                isEditing && (existing?.hasSecret ?? false)
                                    ? "留空保持原密钥（\(existing?.secretHint ?? "已保存")）"
                                    : "输入 Token 或密钥（Fernet 加密托管，不回传明文）",
                                text: $secret
                            )
                            .textFieldStyle(.roundedBorder)
                            .padding(.top, 6)
                            .disabled(clearSecret)

                            if isEditing && (existing?.hasSecret ?? false) {
                                Toggle("清除已保存密钥", isOn: $clearSecret)
                                    .fachuanFont(.micro)
                                    .padding(.top, 2)
                            }
                        }
                    }

                    // 懒加载开关
                    HStack(alignment: .center, spacing: 12) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("自动懒加载工具（推荐）")
                                .fachuanFont(.small, weight: .medium)
                                .foregroundStyle(FachuanColor.foreground)
                            Text("默认开启：仅在模型按关键词检索到该服务工具时才加载 schema，避免撑爆上下文。")
                                .fachuanFont(.micro)
                                .foregroundStyle(FachuanColor.mutedForeground)
                        }
                        Spacer(minLength: 8)
                        Toggle("", isOn: $lazyLoad)
                            .labelsHidden()
                            .toggleStyle(.switch)
                            .controlSize(.small)
                    }
                    .padding(12)
                    .background(FachuanColor.muted.opacity(0.45), in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))

                    // 权限与审批三档
                    fieldBlock("权限与审批策略") {
                        VStack(spacing: 8) {
                            ForEach(McpApprovalMode.allCases, id: \.self) { option in
                                approvalOptionRow(option)
                            }
                        }
                    }

                    fieldBlock("能力说明（可选）") {
                        TextField("一句话描述该 MCP 提供什么工具，便于模型按需发现", text: $description)
                            .textFieldStyle(.roundedBorder)
                    }
                }
                .padding(20)
            }

            Rectangle().fill(FachuanColor.borderLight).frame(height: 0.75)

            HStack {
                if !isEditing {
                    Text("保存后建议点击「测试连接」验证连通并预加载工具列表")
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
                Spacer()
                Button("取消") { closeEditor() }
                    .buttonStyle(.bordered)
                    .controlSize(.regular)
                Button(isSaving ? "保存中…" : (isEditing ? "保存更改" : "添加服务")) {
                    submit()
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.regular)
                .disabled(!canSubmit)
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 12)
        }
        #if os(macOS)
        .frame(width: 560, height: 610)
        #endif
        .background(FachuanColor.background)
    }

    private func fieldBlock<Content: View>(_ label: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(label)
                .fachuanFont(.small, weight: .medium)
                .foregroundStyle(FachuanColor.foreground)
            content()
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func approvalOptionRow(_ option: McpApprovalMode) -> some View {
        let selected = approvalMode == option
        let isAllowAll = option == .allowAll
        return Button {
            approvalMode = option
        } label: {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: selected ? "largecircle.fill.circle" : "circle")
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(
                        selected
                            ? (isAllowAll ? FachuanColor.statusYellowFg : FachuanColor.primary)
                            : FachuanColor.mutedForeground
                    )
                    .padding(.top, 1)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 6) {
                        Image(systemName: option.iconName)
                            .font(.system(size: 11, weight: .medium))
                            .foregroundStyle(isAllowAll ? FachuanColor.statusYellowFg : FachuanColor.foreground)
                            .accessibilityHidden(true)
                        Text(option.displayLabel)
                            .fachuanFont(.small, weight: .medium)
                            .foregroundStyle(FachuanColor.foreground)
                    }
                    Text(option.detailText)
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 0)
            }
            .padding(10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                selected
                    ? (isAllowAll ? FachuanColor.statusYellowBg.opacity(0.75) : FachuanColor.secondary)
                    : FachuanColor.card,
                in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
            )
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                    .strokeBorder(
                        selected
                            ? (isAllowAll ? FachuanColor.statusYellowFg.opacity(0.55) : FachuanColor.borderStrong.opacity(0.6))
                            : FachuanColor.border.opacity(0.75),
                        lineWidth: selected ? 1.0 : 0.75
                    )
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .fachuanInteractivePointer()
    }

    private func submit() {
        errorMessage = nil
        isSaving = true
        let submission = McpServerEditorSubmission(
            scope: scope,
            name: McpServerSlug.sanitize(name.isEmpty ? title : name),
            title: title.trimmingCharacters(in: .whitespacesAndNewlines),
            description: description.trimmingCharacters(in: .whitespacesAndNewlines),
            transport: transport.rawValue,
            url: url.trimmingCharacters(in: .whitespacesAndNewlines),
            authType: authType.rawValue,
            authHeaderName: authType == .header ? authHeaderName.trimmingCharacters(in: .whitespacesAndNewlines) : "",
            secret: secret.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : secret.trimmingCharacters(in: .whitespacesAndNewlines),
            clearSecret: clearSecret,
            lazyLoad: lazyLoad,
            approvalMode: approvalMode.rawValue
        )
        Task {
            do {
                try await onSave(submission)
                await MainActor.run {
                    isSaving = false
                    closeEditor()
                }
            } catch {
                await MainActor.run {
                    isSaving = false
                    errorMessage = error.localizedDescription
                }
            }
        }
    }
}

struct McpServerEditorSubmission: Sendable {
    let scope: String
    let name: String
    let title: String
    let description: String
    let transport: String
    let url: String
    let authType: String
    let authHeaderName: String
    let secret: String?
    let clearSecret: Bool
    let lazyLoad: Bool
    let approvalMode: String
}

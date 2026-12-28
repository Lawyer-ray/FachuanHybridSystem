// 统一「技能与 MCP」页面的 MCP 服务子页：
// - 内置本地法穿 MCP（自动懒加载状态只读卡片，零额外配置）；
// - 外部自定义 MCP（个人 / 所内两级，支持增删改、一键测活、工具预览、启停与「默认审批 ↔ 放开全部权限」一键切换）。
import SwiftUI
import FachuanKit

struct McpServersSectionView: View {
    let overview: McpServerListOut
    let globalApprovalMode: GlobalApprovalMode
    let isUpdatingGlobalApproval: Bool
    let canSetGlobalApproval: Bool
    let canCreate: Bool
    let canUpdate: Bool
    let canToggle: Bool
    let canProbe: Bool
    let canDelete: Bool
    let onSetGlobalApprovalMode: (GlobalApprovalMode) -> Void
    let onAddNew: () -> Void
    let onEdit: (ExternalMcpServerOut) -> Void
    let onToggle: (ExternalMcpServerOut, Bool) -> Void
    let onChangeApprovalMode: (ExternalMcpServerOut, McpApprovalMode) -> Void
    let onProbe: (ExternalMcpServerOut) -> Void
    let onDelete: (ExternalMcpServerOut) -> Void
    let probingIDs: Set<String>
    let updatingApprovalIDs: Set<String>

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var searchText = ""
    @State private var selectedScope = "all"
    @State private var expandedToolsIDs: Set<String> = []
    @State private var hoveredID: String?

    private var availableScopes: [String] {
        let scopes = Set(overview.externalServers.map(\.scope))
        return ["lawyer", "law_firm"].filter { scopes.contains($0) }
    }

    private var filteredExternalServers: [ExternalMcpServerOut] {
        let q = searchText.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return overview.externalServers.filter { server in
            if selectedScope != "all", server.scope != selectedScope {
                return false
            }
            guard !q.isEmpty else { return true }
            return server.title.lowercased().contains(q)
                || server.name.lowercased().contains(q)
                || server.url.lowercased().contains(q)
                || server.description.lowercased().contains(q)
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 24) {
            globalApprovalCard
            builtinSection
            externalSection
        }
    }

    // MARK: - 全局审批模式（默认需审批 ↔ 一键放开全部权限）

    private var globalApprovalCard: some View {
        let isAllowAll = globalApprovalMode == .allowAll
        return VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .center, spacing: 12) {
                ZStack {
                    RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                        .fill(isAllowAll ? FachuanColor.statusYellowBg : FachuanColor.statusGreenBg)
                    Image(systemName: isAllowAll ? "lock.open.fill" : "checkmark.shield.fill")
                        .font(.system(size: 14, weight: .medium))
                        .foregroundStyle(isAllowAll ? FachuanColor.statusYellowFg : FachuanColor.statusGreenFg)
                        .accessibilityHidden(true)
                }
                .frame(width: 36, height: 36)

                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 7) {
                        Text("全局审批模式")
                            .fachuanFont(.lead, weight: .semibold)
                            .foregroundStyle(FachuanColor.foreground)
                        tagPill(
                            isAllowAll ? "已放开全部权限" : "默认需审批",
                            bg: isAllowAll ? FachuanColor.statusYellowBg : FachuanColor.statusGreenBg,
                            fg: isAllowAll ? FachuanColor.statusYellowFg : FachuanColor.statusGreenFg
                        )
                    }
                    Text(globalApprovalMode.detailText)
                        .fachuanFont(.small)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .fixedSize(horizontal: false, vertical: true)
                }

                Spacer(minLength: 10)

                if canSetGlobalApproval {
                    Button {
                        onSetGlobalApprovalMode(isAllowAll ? .ask : .allowAll)
                    } label: {
                        HStack(spacing: 5) {
                            if isUpdatingGlobalApproval {
                                ProgressView().controlSize(.mini)
                            } else {
                                Image(systemName: isAllowAll ? "checkmark.shield" : "lock.open")
                                    .font(.system(size: 11, weight: .medium))
                                    .accessibilityHidden(true)
                            }
                            Text(isAllowAll ? "恢复默认审批" : "放开全部审批")
                                .fachuanFont(.small, weight: .medium)
                        }
                        .foregroundStyle(isAllowAll ? FachuanColor.foreground : FachuanColor.primaryForeground)
                        .padding(.horizontal, 13)
                        .frame(height: 30)
                        .background(
                            isAllowAll ? FachuanColor.card : FachuanColor.primary,
                            in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                                .strokeBorder(isAllowAll ? FachuanColor.border : Color.clear, lineWidth: 0.75)
                        )
                    }
                    .buttonStyle(.plain)
                    .disabled(isUpdatingGlobalApproval)
                    .fachuanInteractivePointer()
                }
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            (isAllowAll ? FachuanColor.statusYellowBg.opacity(colorScheme == .dark ? 0.25 : 0.42) : FachuanColor.card.opacity(colorScheme == .dark ? 0.65 : 0.90)),
            in: RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
                .strokeBorder(
                    isAllowAll ? FachuanColor.statusYellowFg.opacity(0.45) : FachuanColor.border.opacity(0.85),
                    lineWidth: 0.75
                )
        )
    }

    // MARK: - 内置本地 MCP（自动懒加载）

    private var builtinSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Text("内置 MCP")
                    .fachuanFont(.lead, weight: .semibold)
                    .foregroundStyle(FachuanColor.foreground)
                Text("自动懒加载")
                    .fachuanFont(.micro, weight: .medium)
                    .foregroundStyle(FachuanColor.statusBlueFg)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 2)
                    .background(FachuanColor.statusBlueBg, in: Capsule())
                Spacer(minLength: 0)
            }

            let items = overview.builtinServers.isEmpty ? [Self.fallbackBuiltinServer] : overview.builtinServers
            VStack(spacing: 10) {
                ForEach(items) { item in
                    builtinCard(item)
                }
            }
        }
    }

    private static var fallbackBuiltinServer: BuiltinMcpServerOut {
        BuiltinMcpServerOut(
            id: "builtin:fachuan",
            name: "fachuan",
            title: "法穿本地业务 MCP",
            description: "内置法律业务工具面（案件、合同、文书、期限、证据、法规等），高频直连 + 长尾自动按需懒加载。",
            transport: "streamable_http",
            enabled: true,
            lazyLoad: true,
            directToolCount: 30,
            approvalSummary: "四级智能审批（高危/写文件自动拦截确认）"
        )
    }

    private func builtinCard(_ item: BuiltinMcpServerOut) -> some View {
        HStack(alignment: .top, spacing: 14) {
            ZStack {
                RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                    .fill(FachuanColor.statusBlueBg)
                Image(systemName: "cpu")
                    .font(.system(size: 14, weight: .medium))
                    .foregroundStyle(FachuanColor.statusBlueFg)
                    .accessibilityHidden(true)
            }
            .frame(width: 36, height: 36)

            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 7) {
                    Text(item.title)
                        .fachuanFont(.lead, weight: .medium)
                        .foregroundStyle(FachuanColor.foreground)

                    HStack(spacing: 4) {
                        Circle()
                            .fill(item.enabled ? FachuanColor.statusGreen : FachuanColor.mutedForeground)
                            .frame(width: 6, height: 6)
                        Text(item.enabled ? "运行中" : "已停用")
                            .fachuanFont(.micro, weight: .medium)
                            .foregroundStyle(item.enabled ? FachuanColor.statusGreenFg : FachuanColor.mutedForeground)
                    }
                    .padding(.horizontal, 7)
                    .padding(.vertical, 2)
                    .background(
                        item.enabled ? FachuanColor.statusGreenBg : FachuanColor.muted,
                        in: Capsule()
                    )

                    if item.lazyLoad {
                        tagPill("自动懒加载", bg: FachuanColor.muted, fg: FachuanColor.mutedForeground)
                    }
                    Spacer(minLength: 0)
                }

                if !item.description.isEmpty {
                    Text(item.description)
                        .fachuanFont(.small)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .fixedSize(horizontal: false, vertical: true)
                }

                if !item.approvalSummary.isEmpty {
                    HStack(spacing: 5) {
                        Image(systemName: "checkmark.shield")
                            .font(.system(size: 10.5, weight: .medium))
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .accessibilityHidden(true)
                        Text(item.approvalSummary)
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    .padding(.top, 1)
                }
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            FachuanColor.card.opacity(colorScheme == .dark ? 0.65 : 0.90),
            in: RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
                .strokeBorder(FachuanColor.border.opacity(0.85), lineWidth: 0.75)
        )
    }

    // MARK: - 外部自定义 MCP（个人 / 所内）

    private var externalSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 8) {
                Text("外部 MCP 服务")
                    .fachuanFont(.lead, weight: .semibold)
                    .foregroundStyle(FachuanColor.foreground)
                if !overview.externalServers.isEmpty {
                    let enabledCount = overview.externalServers.filter(\.enabled).count
                    Text("已启用 \(enabledCount) / \(overview.externalServers.count)")
                        .fachuanFont(.micro, weight: .medium)
                        .monospacedDigit()
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 2)
                        .background(FachuanColor.muted, in: Capsule())
                }
                Spacer(minLength: 0)
            }

            if overview.externalServers.count >= 3 || availableScopes.count > 1 {
                externalFilterBar
            }

            if overview.externalServers.isEmpty {
                emptyExternalCard
            } else if filteredExternalServers.isEmpty {
                VStack(spacing: 8) {
                    Text("未找到与「\(searchText)」匹配的外部 MCP 服务")
                        .fachuanFont(.small, weight: .medium)
                        .foregroundStyle(FachuanColor.foreground)
                    Button("清除筛选") {
                        searchText = ""
                        selectedScope = "all"
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 28)
            } else {
                VStack(spacing: 10) {
                    ForEach(filteredExternalServers) { server in
                        externalCard(server)
                    }
                }
            }
        }
    }

    private var externalFilterBar: some View {
        HStack(spacing: 10) {
            if availableScopes.count > 1 {
                HStack(spacing: 4) {
                    filterChip(id: "all", label: "全部")
                    ForEach(availableScopes, id: \.self) { scope in
                        filterChip(id: scope, label: SkillDrawerSheet.scopeLabel(scope))
                    }
                }
            }
            Spacer(minLength: 0)
            HStack(spacing: 6) {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 11.5))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
                TextField("搜索外部 MCP", text: $searchText)
                    .textFieldStyle(.plain)
                    .fachuanFont(.small)
                if !searchText.isEmpty {
                    Button { searchText = "" } label: {
                        Image(systemName: "xmark.circle.fill")
                            .font(.system(size: 12))
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .accessibilityHidden(true)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("清除 MCP 搜索词")
                }
            }
            .padding(.horizontal, 10)
            .frame(width: 210, height: 30)
            .background(FachuanColor.card.opacity(colorScheme == .dark ? 0.65 : 0.92), in: Capsule())
            .overlay(Capsule().strokeBorder(FachuanColor.border.opacity(0.85), lineWidth: 0.75))
        }
    }

    private func filterChip(id: String, label: String) -> some View {
        let active = selectedScope == id
        return Button {
            selectedScope = id
        } label: {
            Text(label)
                .fachuanFont(.small, weight: active ? .medium : .regular)
                .foregroundStyle(active ? FachuanColor.foreground : FachuanColor.mutedForeground)
                .padding(.horizontal, 10)
                .padding(.vertical, 5)
                .background(active ? FachuanColor.muted : Color.clear, in: Capsule())
                .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .fachuanInteractivePointer()
    }

    private var emptyExternalCard: some View {
        VStack(spacing: 12) {
            ZStack {
                Circle()
                    .fill(FachuanColor.muted)
                    .frame(width: 44, height: 44)
                Image(systemName: "network")
                    .font(.system(size: 17, weight: .regular))
                    .foregroundStyle(FachuanColor.foreground)
                    .accessibilityHidden(true)
            }

            Text("还没有配置外部 MCP 服务")
                .fachuanFont(.lead, weight: .medium)
                .foregroundStyle(FachuanColor.foreground)

            Text("支持接入远程 Streamable HTTP / SSE MCP 服务（如飞书、Notion、外部法律检索库）。外部工具默认懒加载、写操作需审批，也可按单个服务一键放开全部权限。")
                .fachuanFont(.small)
                .foregroundStyle(FachuanColor.mutedForeground)
                .multilineTextAlignment(.center)
                .frame(maxWidth: 460)
                .fixedSize(horizontal: false, vertical: true)

            if canCreate {
                Button(action: onAddNew) {
                    HStack(spacing: 5) {
                        Image(systemName: "plus")
                            .font(.system(size: 11, weight: .semibold))
                            .accessibilityHidden(true)
                        Text("添加外部 MCP")
                            .fachuanFont(.small, weight: .medium)
                    }
                    .foregroundStyle(FachuanColor.primaryForeground)
                    .padding(.horizontal, 15)
                    .frame(height: 32)
                    .background(FachuanColor.primary, in: Capsule())
                }
                .buttonStyle(.plain)
                .fachuanInteractivePointer()
                .padding(.top, 4)
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 34)
        .padding(.horizontal, 24)
        .background(
            FachuanColor.card.opacity(colorScheme == .dark ? 0.55 : 0.75),
            in: RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
                .strokeBorder(FachuanColor.borderLight, lineWidth: 0.75)
        )
    }

    private func externalCard(_ server: ExternalMcpServerOut) -> some View {
        let isHovered = hoveredID == server.id
        let isProbing = probingIDs.contains(server.id)
        let isUpdatingApproval = updatingApprovalIDs.contains(server.id)
        let mode = server.resolvedApprovalMode
        let toolsExpanded = expandedToolsIDs.contains(server.id)

        return VStack(alignment: .leading, spacing: 11) {
            HStack(alignment: .top, spacing: 12) {
                ZStack {
                    RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                        .fill(server.enabled ? FachuanColor.muted : FachuanColor.background)
                        .overlay(
                            RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                                .strokeBorder(FachuanColor.border.opacity(server.enabled ? 0.85 : 0.55), lineWidth: 0.65)
                        )
                    Image(systemName: "network")
                        .font(.system(size: 14, weight: .medium))
                        .foregroundStyle(server.enabled ? FachuanColor.foreground : FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                }
                .frame(width: 36, height: 36)

                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 6) {
                        Text(server.title)
                            .fachuanFont(.lead, weight: .medium)
                            .foregroundStyle(server.enabled ? FachuanColor.foreground : FachuanColor.mutedForeground)
                            .lineLimit(1)

                        tagPill(SkillDrawerSheet.scopeLabel(server.scope), bg: FachuanColor.muted, fg: FachuanColor.mutedForeground)
                        tagPill(server.resolvedTransport.shortBadge, bg: FachuanColor.muted, fg: FachuanColor.mutedForeground)
                        tagPill(
                            server.lazyLoad ? "懒加载" : "全量直连",
                            bg: server.lazyLoad ? FachuanColor.statusBlueBg : FachuanColor.muted,
                            fg: server.lazyLoad ? FachuanColor.statusBlueFg : FachuanColor.mutedForeground
                        )
                        probeStatusPill(server)
                    }

                    HStack(spacing: 8) {
                        Text(server.url)
                            .font(.system(size: 11, design: .monospaced))
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .lineLimit(1)
                            .truncationMode(.middle)
                        if server.hasSecret {
                            Text(server.resolvedAuthType == .header && !server.authHeaderName.isEmpty
                                 ? "\(server.authHeaderName) \(server.secretHint)"
                                 : "Bearer \(server.secretHint)")
                                .font(.system(size: 10.5, design: .monospaced))
                                .foregroundStyle(FachuanColor.mutedForeground.opacity(0.85))
                                .lineLimit(1)
                        }
                    }

                    if !server.description.isEmpty {
                        Text(server.description)
                            .fachuanFont(.small)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .lineLimit(2)
                    }

                    if server.lastProbeStatus == "error", !server.lastProbeError.isEmpty {
                        Text("测活错误：\(server.lastProbeError)")
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.statusRedFg)
                            .lineLimit(2)
                    }
                }

                Spacer(minLength: 8)

                HStack(spacing: 6) {
                    if canProbe {
                        Button {
                            onProbe(server)
                        } label: {
                            HStack(spacing: 4) {
                                if isProbing {
                                    ProgressView().controlSize(.mini)
                                } else {
                                    Image(systemName: "bolt.horizontal")
                                        .font(.system(size: 10.5, weight: .medium))
                                        .accessibilityHidden(true)
                                }
                                Text(isProbing ? "测活中" : "测试连接")
                                    .fachuanFont(.micro, weight: .medium)
                            }
                            .foregroundStyle(FachuanColor.foreground)
                            .padding(.horizontal, 9)
                            .frame(height: 26)
                            .background(FachuanColor.muted.opacity(0.75), in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
                        }
                        .buttonStyle(.plain)
                        .disabled(isProbing)
                        .fachuanInteractivePointer()
                        .help("测试连通性并拉取该外部 MCP 的工具清单预览")
                    }

                    if server.canEdit && canUpdate {
                        Button {
                            onEdit(server)
                        } label: {
                            Image(systemName: "pencil")
                                .font(.system(size: 11.5))
                                .foregroundStyle(FachuanColor.mutedForeground)
                                .frame(width: 26, height: 26)
                                .accessibilityHidden(true)
                        }
                        .buttonStyle(.plain)
                        .fachuanInteractivePointer()
                        .help("编辑外部 MCP 配置")
                        .accessibilityLabel("编辑 \(server.title)")
                    }

                    if server.canDelete && canDelete {
                        Button {
                            onDelete(server)
                        } label: {
                            Image(systemName: "trash")
                                .font(.system(size: 11.5))
                                .foregroundStyle(FachuanColor.mutedForeground)
                                .frame(width: 26, height: 26)
                                .accessibilityHidden(true)
                        }
                        .buttonStyle(.plain)
                        .fachuanInteractivePointer()
                        .opacity(isHovered ? 1 : 0.4)
                        .help("删除外部 MCP")
                        .accessibilityLabel("删除 \(server.title)")
                    }

                    if canToggle {
                        Toggle("", isOn: Binding(
                            get: { server.enabled },
                            set: { onToggle(server, $0) }
                        ))
                        .labelsHidden()
                        .toggleStyle(.switch)
                        .controlSize(.small)
                        .accessibilityLabel(server.enabled ? "停用 \(server.title)" : "启用 \(server.title)")
                    }
                }
            }

            // 权限与审批策略条（默认审批，支持一键放开全部权限）
            HStack(spacing: 8) {
                HStack(spacing: 5) {
                    Image(systemName: mode.iconName)
                        .font(.system(size: 11, weight: .medium))
                        .accessibilityHidden(true)
                    Text(mode.displayLabel)
                        .fachuanFont(.micro, weight: .medium)
                }
                .foregroundStyle(mode == .allowAll ? FachuanColor.statusYellowFg : FachuanColor.mutedForeground)
                .padding(.horizontal, 8)
                .padding(.vertical, 3)
                .background(
                    mode == .allowAll ? FachuanColor.statusYellowBg : FachuanColor.muted.opacity(0.7),
                    in: Capsule()
                )

                if server.canEdit && canUpdate {
                    Menu {
                        ForEach(McpApprovalMode.allCases, id: \.self) { option in
                            Button {
                                guard option != mode else { return }
                                onChangeApprovalMode(server, option)
                            } label: {
                                if option == mode {
                                    Label(option.displayLabel, systemImage: "checkmark")
                                } else {
                                    Text(option.displayLabel)
                                }
                            }
                        }
                    } label: {
                        HStack(spacing: 3) {
                            Text("调整权限")
                                .fachuanFont(.micro, weight: .medium)
                            Image(systemName: "chevron.down")
                                .font(.system(size: 8.5, weight: .semibold))
                        }
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 3)
                        .background(FachuanColor.muted.opacity(0.45), in: Capsule())
                    }
                    .menuStyle(.borderlessButton)
                    .fixedSize()
                    .disabled(isUpdatingApproval)

                    Button {
                        let next: McpApprovalMode = (mode == .allowAll) ? .confirmWrites : .allowAll
                        onChangeApprovalMode(server, next)
                    } label: {
                        Text(mode == .allowAll ? "恢复默认审批" : "放开全部权限")
                            .fachuanFont(.micro, weight: .medium)
                            .foregroundStyle(mode == .allowAll ? FachuanColor.statusBlueFg : FachuanColor.statusYellowFg)
                    }
                    .buttonStyle(.plain)
                    .disabled(isUpdatingApproval)
                    .fachuanInteractivePointer()
                }

                Spacer(minLength: 0)

                if !server.cachedTools.isEmpty {
                    Button {
                        FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.14)) {
                            if toolsExpanded {
                                expandedToolsIDs.remove(server.id)
                            } else {
                                expandedToolsIDs.insert(server.id)
                            }
                        }
                    } label: {
                        HStack(spacing: 4) {
                            Image(systemName: toolsExpanded ? "chevron.down" : "chevron.right")
                                .font(.system(size: 9, weight: .semibold))
                                .accessibilityHidden(true)
                            Text("已发现 \(server.cachedTools.count) 个工具")
                                .fachuanFont(.micro, weight: .medium)
                                .monospacedDigit()
                        }
                        .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    .buttonStyle(.plain)
                    .fachuanInteractivePointer()
                }
            }
            .padding(.top, 2)

            if toolsExpanded && !server.cachedTools.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    Rectangle().fill(FachuanColor.borderLight).frame(height: 0.5)
                    ForEach(server.cachedTools.prefix(30)) { tool in
                        HStack(alignment: .firstTextBaseline, spacing: 8) {
                            Text(tool.name)
                                .font(.system(size: 11, weight: .medium, design: .monospaced))
                                .foregroundStyle(FachuanColor.foreground)
                                .lineLimit(1)
                            if let ro = tool.readOnly {
                                tagPill(
                                    ro ? "只读" : "写操作",
                                    bg: ro ? FachuanColor.statusGreenBg : FachuanColor.statusYellowBg,
                                    fg: ro ? FachuanColor.statusGreenFg : FachuanColor.statusYellowFg
                                )
                            }
                            if !tool.description.isEmpty {
                                Text(tool.description)
                                    .fachuanFont(.micro)
                                    .foregroundStyle(FachuanColor.mutedForeground)
                                    .lineLimit(1)
                            }
                            Spacer(minLength: 0)
                        }
                    }
                    if server.cachedTools.count > 30 {
                        Text("还有 \(server.cachedTools.count - 30) 个工具，均已按需纳入模型检索范围")
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                }
                .padding(.top, 2)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            FachuanColor.card.opacity(isHovered ? 1.0 : (colorScheme == .dark ? 0.65 : 0.88)),
            in: RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
                .strokeBorder(
                    isHovered ? FachuanColor.borderStrong.opacity(0.45) : FachuanColor.border.opacity(0.85),
                    lineWidth: 0.75
                )
        )
        #if os(macOS)
        .onHover { hovering in
            hoveredID = hovering ? server.id : (hoveredID == server.id ? nil : hoveredID)
        }
        #endif
    }

    private func probeStatusPill(_ server: ExternalMcpServerOut) -> some View {
        switch server.lastProbeStatus {
        case "ok":
            return tagPill(
                server.toolCount > 0 ? "已连通 · \(server.toolCount)" : "已连通",
                bg: FachuanColor.statusGreenBg,
                fg: FachuanColor.statusGreenFg
            )
        case "error":
            return tagPill("连接异常", bg: FachuanColor.statusRedBg, fg: FachuanColor.statusRedFg)
        default:
            return tagPill("未测活", bg: FachuanColor.muted, fg: FachuanColor.mutedForeground)
        }
    }

    private func tagPill(_ text: String, bg: Color, fg: Color) -> some View {
        Text(text)
            .fachuanFont(.micro, weight: .medium)
            .foregroundStyle(fg)
            .padding(.horizontal, 6.5)
            .padding(.vertical, 1.5)
            .background(bg, in: Capsule())
    }
}

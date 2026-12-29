// MAC-31：端侧假名化「保护中」交互式状态徽标 + 映射词条与自定义敏感词弹层（隐私锁同源门禁）。
import SwiftUI
import FachuanKit

/// 「端侧假名化保护中」状态徽标：只在用户显式开启端侧假名化且未被隐私锁遮蔽时展示。
/// 点击弹出本机词表管理弹层，可查看本次会话已替换占位符数、增删自定义敏感词或清空映射。
@MainActor
public struct PseudonymStatusBadge: View {
    private let isActive: Bool
    @State private var showPopover = false
    @State private var newTerm = ""
    @State private var manualTerms: [String] = PseudonymFeatureFlag.manualTerms()
    @Environment(\.fachuanPrivacyShielded) private var environmentPrivacyShielded

    public init(isActive: Bool) {
        self.isActive = isActive
    }

    private var isBlocked: Bool {
        environmentPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
    }

    public var body: some View {
        if isActive && !isBlocked {
            let count = PseudonymSessionCoordinator.shared.activeTotalMappingCount
            Button {
                manualTerms = PseudonymFeatureFlag.manualTerms()
                showPopover.toggle()
            } label: {
                HStack(spacing: FachuanSpacing.xs) {
                    Image(systemName: "lock.shield")
                        .font(FachuanType.micro)
                        .accessibilityHidden(true)
                    Text(count > 0 ? "端侧假名化保护中 · \(count) 处已替换" : "端侧假名化已开启")
                        .fachuanFont(.micro, weight: .medium)
                }
                .foregroundStyle(FachuanColor.statusGreenFg)
                .padding(.horizontal, FachuanSpacing.sm)
                .padding(.vertical, 2)
                .background(FachuanColor.statusGreenBg, in: Capsule())
                .overlay(Capsule().strokeBorder(FachuanColor.border, lineWidth: 0.75))
            }
            .buttonStyle(.plain)
            .popover(isPresented: $showPopover) {
                pseudonymPopover
            }
            .accessibilityLabel("端侧假名化保护中")
            .accessibilityIdentifier("bot.pseudonym.badge")
            .help("出站正文已在本机替换敏感实体，点击查看占位映射或增删自定义敏感词")
            .padding(.horizontal, FachuanSpacing.lg)
            .padding(.top, FachuanSpacing.xs)
            .frame(maxWidth: .infinity, alignment: .leading)
            .onChange(of: isBlocked) { _, blocked in
                if blocked { showPopover = false }
            }
        }
    }

    private var pseudonymPopover: some View {
        let summaries = PseudonymSessionCoordinator.shared.activePlaceholderSummaries
        return VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            HStack {
                Text("端侧假名化保护")
                    .fachuanFont(.small, weight: .semibold)
                Spacer(minLength: 8)
                if !summaries.isEmpty {
                    Button("清空映射") {
                        PseudonymSessionCoordinator.shared.clearAllSensitiveState()
                        showPopover = false
                    }
                    .buttonStyle(.borderless)
                    .controlSize(.small)
                    .fachuanFont(.micro)
                }
            }
            if summaries.isEmpty {
                Text("本会话尚未触发实体替换；发送含姓名、证件号、手机号或下方自定义词时将自动替换上云。")
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: 4) {
                        ForEach(summaries, id: \.placeholder) { entry in
                            HStack {
                                Text(entry.placeholder)
                                    .font(.system(size: 11, design: .monospaced))
                                    .foregroundStyle(FachuanColor.statusGreenFg)
                                Spacer()
                                Text(entry.maskedOriginal)
                                    .fachuanFont(.micro)
                                    .foregroundStyle(FachuanColor.mutedForeground)
                            }
                        }
                    }
                }
                .frame(maxHeight: 120)
            }
            Divider()
            Text("自定义必脱敏词（本机保存）")
                .fachuanFont(.micro, weight: .medium)
                .foregroundStyle(FachuanColor.mutedForeground)
            HStack(spacing: 6) {
                TextField("输入公司简称、项目代号…", text: $newTerm)
                    .textFieldStyle(.roundedBorder)
                    .controlSize(.small)
                    .onSubmit { appendManualTerm() }
                Button("添加") { appendManualTerm() }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .disabled(newTerm.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
            if !manualTerms.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(manualTerms, id: \.self) { term in
                        HStack {
                            Text(term).fachuanFont(.micro)
                            Spacer()
                            Button {
                                manualTerms.removeAll { $0 == term }
                                PseudonymFeatureFlag.setManualTerms(manualTerms)
                            } label: {
                                Image(systemName: "xmark.circle.fill")
                                    .font(.system(size: 11))
                                    .foregroundStyle(FachuanColor.mutedForeground)
                            }
                            .buttonStyle(.plain)
                            .accessibilityLabel("移除敏感词 \(term)")
                        }
                    }
                }
            }
        }
        .padding(FachuanSpacing.md)
        .frame(width: 300)
    }

    private func appendManualTerm() {
        let trimmed = newTerm.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        if !manualTerms.contains(trimmed) {
            manualTerms.append(trimmed)
            manualTerms.sort()
            PseudonymFeatureFlag.setManualTerms(manualTerms)
        }
        newTerm = ""
    }
}

/// 绑定 `PseudonymFeatureFlag` UserDefaults 开关的徽标宿主：`BotChatView+Banners` 只需挂 1 行。
@MainActor
public struct PseudonymStatusBadgeHost: View {
    @AppStorage(PseudonymFeatureFlag.userDefaultsKey) private var pseudonymEnabled = false

    public init() {}

    public var body: some View {
        PseudonymStatusBadge(isActive: pseudonymEnabled)
    }
}

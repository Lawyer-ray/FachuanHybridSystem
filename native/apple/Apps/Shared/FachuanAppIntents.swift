import AppIntents
import Foundation
#if os(macOS)
import AppKit
#endif

/// App Intents（Siri 与系统快捷指令入口）：支持从 Spotlight / 快捷指令直接向法穿提问或打开任务中心。
struct AskFachuanIntent: AppIntent {
    static let title: LocalizedStringResource = LocalizedStringResource("向法穿SI Copilot 提问")
    static let description = IntentDescription(LocalizedStringResource("带入法律问题或待审条款并打开法穿SI Copilot。"))
    static let openAppWhenRun: Bool = true

    @Parameter(title: LocalizedStringResource("提问内容"))
    var prompt: String

    func perform() async throws -> some IntentResult {
        let trimmed = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        await MainActor.run {
            NotificationCenter.default.post(
                name: .fachuanQuickPromptFromEcosystem,
                object: nil,
                userInfo: ["text": trimmed, "autoSend": false]
            )
        }
        return .result()
    }
}

struct OpenTaskCenterIntent: AppIntent {
    static let title: LocalizedStringResource = LocalizedStringResource("打开法穿任务中心")
    static let description = IntentDescription(LocalizedStringResource("查看待审批、进行中的检索与微信来件入卷任务。"))
    static let openAppWhenRun: Bool = true

    func perform() async throws -> some IntentResult {
        await MainActor.run {
            NotificationCenter.default.post(name: .fachuanOpenTaskCenterFromEcosystem, object: nil)
        }
        return .result()
    }
}

/// 法院短信转发（MAC-14）：快捷指令收到含「人民法院 / 12368 / zxfw」的短信时转发进法穿代收流水线。
/// 隐私锁 / 未登录时由 `FachuanIntentActions` 抛 `needsUnlock`，绝不读取或提交。
struct SubmitCourtSmsIntent: AppIntent {
    static let title: LocalizedStringResource = LocalizedStringResource("转发法院短信")
    static let description = IntentDescription(LocalizedStringResource("把法院送达短信转发进法穿法院短信代收流水线。"))
    static let openAppWhenRun: Bool = false

    @Parameter(title: LocalizedStringResource("短信正文"))
    var smsText: String

    @Parameter(title: LocalizedStringResource("手机号后四位"))
    var tailDigits: String?

    init() {}

    init(smsText: String, tailDigits: String? = nil) {
        self.smsText = smsText
        self.tailDigits = tailDigits
    }

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let message = try await FachuanIntentActions.submitCourtSMS(smsText: smsText, tailDigits: tailDigits)
        return .result(dialog: IntentDialog(stringLiteral: message))
    }
}

/// 待确认办案线索（MAC-14）：语音 / 快捷指令随时给指定案件记一条未确认线索（`kind == fact`）。
struct CreateCaseMemoryNoteIntent: AppIntent {
    static let title: LocalizedStringResource = LocalizedStringResource("记录办案线索")
    static let description = IntentDescription(LocalizedStringResource("记一条待确认的办案线索到指定案件。"))
    static let openAppWhenRun: Bool = false

    @Parameter(title: LocalizedStringResource("目标案件"))
    var targetCase: CaseAppEntity

    @Parameter(title: LocalizedStringResource("线索内容"))
    var content: String

    init() {}

    init(targetCase: CaseAppEntity, content: String) {
        self.targetCase = targetCase
        self.content = content
    }

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let message = try await FachuanIntentActions.createCaseMemoryNote(targetCase: targetCase, content: content)
        return .result(dialog: IntentDialog(stringLiteral: message))
    }
}

/// 待办计数（MAC-14）：不打开窗口直接返回待审批、未读一张网与待认领款票计数。
struct QueryPendingTriageCountsIntent: AppIntent {
    static let title: LocalizedStringResource = LocalizedStringResource("查询法穿待办计数")
    static let description = IntentDescription(LocalizedStringResource("不打开窗口直接返回待审批、未读一张网与待认领款票计数。"))
    static let openAppWhenRun: Bool = false

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let counts = try await FachuanIntentActions.pendingTriageCounts()
        return .result(dialog: IntentDialog(stringLiteral: counts.summary))
    }
}

struct FachuanShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(
            intent: AskFachuanIntent(),
            phrases: [
                "用 \(.applicationName) 审查条款",
                "向 \(.applicationName) 提问"
            ],
            shortTitle: LocalizedStringResource("向法穿提问"),
            systemImageName: "bubble.left.and.text.bubble.right"
        )
        AppShortcut(
            intent: OpenTaskCenterIntent(),
            phrases: [
                "打开 \(.applicationName) 任务中心",
                "查看 \(.applicationName) 待审批"
            ],
            shortTitle: "任务中心",
            systemImageName: "checklist"
        )
    }
}

extension Notification.Name {
    static let fachuanQuickPromptFromEcosystem = Notification.Name("fachuanQuickPromptFromEcosystem")
    static let fachuanOpenTaskCenterFromEcosystem = Notification.Name("fachuanOpenTaskCenterFromEcosystem")
    static let fachuanSharedAttachmentsFromEcosystem = Notification.Name("fachuanSharedAttachmentsFromEcosystem")
}

#if os(macOS)
// MARK: - macOS AppleScript 履约入口（Apps/macOS/Fachuan.sdef）

/// AppleScript 命令与 `.sdef` 的逐字契约（类名 / 命令码 / Info.plist `OSAScriptingDefinition`）。
enum FachuanScriptingBridge {
    static let scriptingDefinitionName = "Fachuan.sdef"
    static let askCommandClass = "FachuanAskScriptCommand"
    static let openCaseCommandClass = "FachuanOpenCaseScriptCommand"
    static let pendingCountsCommandClass = "FachuanPendingCountsScriptCommand"
    static let recentCasesCommandClass = "FachuanRecentCasesScriptCommand"

    /// 隐私锁同源门禁：与主窗 / 菜单栏 / NSServices / AppIntents 共用 `AppModel.user` +
    /// `isPrivacyShielded` 判据；未登记 AppModel、未登录、未完成装配或遮罩生效时一律拒绝。
    @MainActor
    static func unlockedModel() -> AppModel? {
        guard let model = OpenEventBridge.shared.currentModel,
              model.user != nil,
              model.monitorAccountID != nil,
              !model.isPrivacyShielded else { return nil }
        return model
    }
}

enum FachuanScriptOutcome: Equatable, Sendable {
    case success(String)
    case failure(String)
}

/// 脚本动词实现：同源门禁 + 现有导航出口（`ask` 只带入草稿不自动发送；`open case` 走站内路由）。
@MainActor
enum FachuanScriptingRunner {
    static func ask(_ raw: Any?) -> FachuanScriptOutcome {
        guard FachuanScriptingBridge.unlockedModel() != nil else { return .failure(needsUnlockError) }
        let text = (raw as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return .failure("提问内容不能为空。") }
        NotificationCenter.default.post(
            name: .fachuanQuickPromptFromEcosystem,
            object: nil,
            userInfo: ["text": text, "autoSend": false]
        )
        OpenEventBridge.shared.showMainWindow()
        return .success("已把内容带入法穿草稿（未自动发送）。")
    }

    static func openCase(_ raw: Any?) -> FachuanScriptOutcome {
        guard let model = FachuanScriptingBridge.unlockedModel() else { return .failure(needsUnlockError) }
        guard let caseId = parsePositiveInt(raw) else { return .failure("需要正整数案件 ID。") }
        model.openInWeb(path: "/cases/\(caseId)")
        OpenEventBridge.shared.showMainWindow()
        return .success("已打开案件 #\(caseId)。")
    }

    static func pendingCounts() -> FachuanScriptOutcome {
        guard let model = FachuanScriptingBridge.unlockedModel() else { return .failure(needsUnlockError) }
        let snapshot = FachuanEcosystemSnapshot.make(from: model)
        return .success(snapshot.visibleTriage.summary)
    }

    static func recentCases() -> FachuanScriptOutcome {
        guard let model = FachuanScriptingBridge.unlockedModel() else { return .failure(needsUnlockError) }
        let snapshot = FachuanEcosystemSnapshot.make(from: model)
        let lines = snapshot.visibleCases.prefix(10).map { "#\($0.caseId) \($0.title)" }
        return .success(lines.isEmpty ? "暂无可查询的案件。" : lines.joined(separator: "\n"))
    }

    static func parsePositiveInt(_ raw: Any?) -> Int? {
        if let value = raw as? Int { return value > 0 ? value : nil }
        if let value = raw as? NSNumber {
            let number = value.intValue
            return number > 0 ? number : nil
        }
        if let text = raw as? String {
            let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
            if let value = Int(trimmed), value > 0 { return value }
        }
        return nil
    }

    private static var needsUnlockError: String {
        FachuanEcosystemError.needsUnlock.errorDescription ?? "法穿已锁定，请先在 App 内解锁后再试。"
    }
}

/// `ask <text>`：带入法穿草稿（不自动发送）。
@objc(FachuanAskScriptCommand)
final class FachuanAskScriptCommand: NSScriptCommand {
    override func performDefaultImplementation() -> Any? {
        // NSScriptCommand 与 directParameter 均非 Sendable；此处是同步 MainActor.assumeIsolated
        // 桥接（AppKit 在本地 AppleScript 求值线程调用），显式 nonisolated(unsafe) 承接。
        nonisolated(unsafe) let raw: Any? = directParameter
        let outcome = MainActor.assumeIsolated { FachuanScriptingRunner.ask(raw) }
        return fachuanDeliver(outcome)
    }
}

/// `open case <caseId>`：在 Web 标签打开案件详情，受隐私锁同源门禁拦截。
@objc(FachuanOpenCaseScriptCommand)
final class FachuanOpenCaseScriptCommand: NSScriptCommand {
    override func performDefaultImplementation() -> Any? {
        nonisolated(unsafe) let raw: Any? = directParameter
        let outcome = MainActor.assumeIsolated { FachuanScriptingRunner.openCase(raw) }
        return fachuanDeliver(outcome)
    }
}

/// `pending counts`：只读返回待审批 / 未读一张网 / 待认领款票计数。
@objc(FachuanPendingCountsScriptCommand)
final class FachuanPendingCountsScriptCommand: NSScriptCommand {
    override func performDefaultImplementation() -> Any? {
        let outcome = MainActor.assumeIsolated { FachuanScriptingRunner.pendingCounts() }
        return fachuanDeliver(outcome)
    }
}

/// `recent cases`：只读列出解锁态下最近可访问的案件（最多 10 条）。
@objc(FachuanRecentCasesScriptCommand)
final class FachuanRecentCasesScriptCommand: NSScriptCommand {
    override func performDefaultImplementation() -> Any? {
        let outcome = MainActor.assumeIsolated { FachuanScriptingRunner.recentCases() }
        return fachuanDeliver(outcome)
    }
}

private extension NSScriptCommand {
    /// 成功返回文本结果；失败写入 `scriptErrorString` 并返回 nil（AppleScript 侧得到明确错误）。
    func fachuanDeliver(_ outcome: FachuanScriptOutcome) -> Any? {
        switch outcome {
        case .success(let message): return message
        case .failure(let message):
            scriptErrorString = message
            return nil
        }
    }
}
#endif

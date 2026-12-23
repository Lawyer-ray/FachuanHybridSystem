import AppIntents
import Foundation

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

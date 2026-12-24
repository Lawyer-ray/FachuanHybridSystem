import Foundation
import FachuanKit

/// 菜单栏工作台（`FachuanKitUI`）与 App 壳之间的唯一动作契约。
/// UI 不直接依赖 `AppModel` / `CopilotStore` / `SettingsStore`；壳层把跳转与偏好写入包成闭包注入。
@MainActor
public struct MenuBarActionHandlers {
    public var openMainWindow: () -> Void
    public var openSettings: () -> Void
    public var openWebPath: (String) -> Void
    /// 偏好变更（休憩视频书签等）写回 `SettingsStore`。
    public var updatePreferences: (MenuBarPreferences) -> Void

    public init(
        openMainWindow: @escaping () -> Void,
        openSettings: @escaping () -> Void,
        openWebPath: @escaping (String) -> Void,
        updatePreferences: @escaping (MenuBarPreferences) -> Void
    ) {
        self.openMainWindow = openMainWindow
        self.openSettings = openSettings
        self.openWebPath = openWebPath
        self.updatePreferences = updatePreferences
    }

    public static let noop = MenuBarActionHandlers(
        openMainWindow: {},
        openSettings: {},
        openWebPath: { _ in },
        updatePreferences: { _ in }
    )
}

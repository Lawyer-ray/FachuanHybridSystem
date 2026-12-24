import Foundation

/// 应用版本与构建号的单一来源（设置页展示 + 诊断导出共用）。
///
/// 约定：`Bundle` 缺值时用 `—`，不再回退魔法数 `"1.0"`（那会把「没取到」伪装成真实版本）。
public struct AppVersionInfo: Equatable, Sendable {
    public let shortVersion: String
    public let build: String

    public init(shortVersion: String, build: String) {
        self.shortVersion = shortVersion
        self.build = build
    }

    public init(bundle: Bundle = .main) {
        self.shortVersion = bundle.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "—"
        self.build = bundle.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "—"
    }

    /// 当前运行 App 的版本信息（SPM 测试宿主下 `Bundle.main` 指向测试 runner，测试请用显式 init）。
    public static var current: AppVersionInfo { AppVersionInfo() }

    /// 设置页展示串：`v1.0 (1)`；缺 build 显示 `v1.0`，缺 shortVersion 显示 `—`。
    public var displayText: String {
        let version = normalized(shortVersion)
        guard version != Self.placeholder else { return Self.placeholder }
        let buildText = normalized(build)
        return buildText == Self.placeholder ? "v\(version)" : "v\(version) (\(buildText))"
    }

    /// 诊断包 `appVersion` 字段沿用裸短版本号（保持既有 JSON 形态：`"1.0"`，不掺 `v` 与 build）。
    public var diagnosticVersion: String { normalized(shortVersion) }

    private static let placeholder = "—"

    private func normalized(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? Self.placeholder : trimmed
    }
}

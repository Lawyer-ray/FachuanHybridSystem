import SwiftUI

// 07-TYPOGRAPHY-SCALE-POLISH：三域分层缩放（阅读内容 / 界面铬件 / 微弱元数据）。
// 不动 Theme.swift 既有 4 套字号纯函数契约；本文件只提供新的阻尼纯函数、Environment 键与 View 修饰器。

/// 界面铬件域（侧栏 / 顶栏 / 输入卡片底栏 / 操作栏）：默认 0.25 阻尼，封顶 1.15、下限 0.95。
public enum FachuanChromeScale {
    public static let damping: CGFloat = 0.25
    public static let maximum: CGFloat = 1.15
    public static let minimum: CGFloat = 0.95

    public static func resolved(_ textScale: CGFloat, fullUI: Bool = false) -> CGFloat {
        let applied = FachuanTextScale.clamped(textScale)
        if fullUI { return applied }
        guard abs(applied - 1.0) >= 0.0001 else { return 1.0 }
        let damped = 1.0 + (applied - 1.0) * damping
        return min(max(damped, minimum), maximum)
    }
}

/// 微弱元数据域（时间戳 / 模型名 / 底部 tok/s 统计）：默认 0.15 阻尼，封顶 1.08、下限 0.97。
public enum FachuanMetadataScale {
    public static let damping: CGFloat = 0.15
    public static let maximum: CGFloat = 1.08
    public static let minimum: CGFloat = 0.97

    public static func resolved(_ textScale: CGFloat, fullUI: Bool = false) -> CGFloat {
        let applied = FachuanTextScale.clamped(textScale)
        if fullUI { return applied }
        guard abs(applied - 1.0) >= 0.0001 else { return 1.0 }
        let damped = 1.0 + (applied - 1.0) * damping
        return min(max(damped, minimum), maximum)
    }
}

/// 大字号中文排版动态行距 / 段距 / 阅读列宽纯函数（1.0 时严格保底原值）。
public enum FachuanReadingTypography {
    /// 13pt → 4pt 兼容基线；18pt → 8pt；21pt → 9pt，维持 ~1.5x 中文呼吸感。
    public static func lineSpacing(bodySize: CGFloat) -> CGFloat {
        guard bodySize.isFinite, bodySize > 13.5 else { return 4 }
        return max(4, (bodySize * 0.42).rounded())
    }

    public static func paragraphSpacing(bodySize: CGFloat) -> CGFloat {
        guard bodySize.isFinite, bodySize > 13.5 else { return 6 }
        return max(6, (bodySize * 0.55).rounded())
    }

    /// 正文列最大阅读宽温和舒展（1.0 保持基准；1.4 约 +18%，封顶 960pt）。
    public static func readingColumnWidth(base: CGFloat, textScale: CGFloat) -> CGFloat {
        guard base.isFinite else { return base }
        let applied = FachuanTextScale.clamped(textScale)
        guard applied > 1.0 else { return base }
        return min(960, (base * (1.0 + (applied - 1.0) * 0.45)).rounded())
    }
}

// MARK: - Environment 键

private struct FachuanRawTextScaleKey: EnvironmentKey {
    static let defaultValue: CGFloat? = nil
}

private struct FachuanScaleChromeWithTextKey: EnvironmentKey {
    static let defaultValue: Bool = false
}

public extension EnvironmentValues {
    /// 根部未经阻尼的原始 `textScale`（嵌套在 Chrome 区里的展开正文据此恢复完整倍率）。
    var fachuanRawTextScale: CGFloat? {
        get { self[FachuanRawTextScaleKey.self] }
        set { self[FachuanRawTextScaleKey.self] = newValue }
    }

    /// 大字无障碍开关：true 时 chrome / metadata 透传完整 `textScale` 不阻尼。
    var fachuanScaleChromeWithText: Bool {
        get { self[FachuanScaleChromeWithTextKey.self] }
        set { self[FachuanScaleChromeWithTextKey.self] = newValue }
    }
}

// MARK: - View 修饰器

public extension View {
    /// 根部注入：同时记录原始倍率与大字无障碍开关（`FachuanApp` 根层使用）。
    func fachuanRootTextScale(_ scale: CGFloat, scaleChromeWithText: Bool) -> some View {
        let clamped = FachuanTextScale.clamped(scale)
        return self
            .environment(\.fachuanTextScale, clamped)
            .environment(\.fachuanRawTextScale, clamped)
            .environment(\.fachuanScaleChromeWithText, scaleChromeWithText)
    }

    /// 把子树 `\.fachuanTextScale` 折算为 `FachuanChromeScale`（`raw ?? textScale` 防回退）。
    func fachuanChromeScale() -> some View {
        modifier(FachuanScaleSurfaceModifier(kind: .chrome))
    }

    /// 把子树 `\.fachuanTextScale` 折算为 `FachuanMetadataScale`。
    func fachuanMetadataScale() -> some View {
        modifier(FachuanScaleSurfaceModifier(kind: .metadata))
    }

    /// 从 `\.fachuanRawTextScale` 恢复完整阅读倍率（用于嵌套在 Chrome 区里的正文）。
    func fachuanContentScale() -> some View {
        modifier(FachuanScaleSurfaceModifier(kind: .content))
    }
}

private struct FachuanScaleSurfaceModifier: ViewModifier {
    enum Kind { case chrome, metadata, content }

    let kind: Kind
    @Environment(\.fachuanTextScale) private var textScale
    @Environment(\.fachuanRawTextScale) private var rawTextScale
    @Environment(\.fachuanScaleChromeWithText) private var scaleChromeWithText

    func body(content: Content) -> some View {
        let raw = rawTextScale ?? textScale
        switch kind {
        case .chrome:
            content.environment(
                \.fachuanTextScale,
                FachuanChromeScale.resolved(raw, fullUI: scaleChromeWithText)
            )
        case .metadata:
            content.environment(
                \.fachuanTextScale,
                FachuanMetadataScale.resolved(raw, fullUI: scaleChromeWithText)
            )
        case .content:
            content.environment(\.fachuanTextScale, FachuanTextScale.clamped(raw))
        }
    }
}

import SwiftUI

/// FIX-5：会话内查找关键词沿视图环境下发到 TextKit 2 容器（不改各层消息行的签名）。
private struct FachuanSearchQueryKey: EnvironmentKey {
    static let defaultValue: String? = nil
}

public extension EnvironmentValues {
    /// 当前会话内查找（⌘F）的关键词；nil / 空白表示无高亮。
    var fachuanSearchQuery: String? {
        get { self[FachuanSearchQueryKey.self] }
        set { self[FachuanSearchQueryKey.self] = newValue }
    }
}

public extension View {
    func fachuanSearchQuery(_ query: String?) -> some View {
        environment(\.fachuanSearchQuery, query)
    }
}

#if os(macOS)
import Foundation

/// FileProvider 回调闭包非 Sendable；NSFileProviderReplicatedExtension 的回调约定是由系统在任意队列
/// 调用前的单次交接（调用一次），用 @unchecked Sendable 盒显式承接跨 Task 传递。
struct SendableCompletion<Args>: @unchecked Sendable {
    let call: (Args) -> Void
    init(_ call: @escaping (Args) -> Void) { self.call = call }
    func callAsFunction(_ args: Args) { call(args) }
}

/// FileProvider 的 `NSFileProviderItem` / `NSFileProviderItemVersion` / `NSFileProviderDomain` 均非 Sendable，
/// 只在一次回调内交给后台 Task 消费；Swift 6.0 下 `nonisolated(unsafe)` 只解除隔离、不满足 Task 闭包的
/// sending 检查，改用 `@unchecked Sendable` 盒显式承担这条一次性交接。
struct UncheckedSendableBox<Value>: @unchecked Sendable {
    let value: Value
    init(_ value: Value) { self.value = value }
}
#endif

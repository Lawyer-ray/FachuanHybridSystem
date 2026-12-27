import Foundation
import Security

/// C-16（安全审计）：钥匙串条目的可访问性策略集中声明，避免各处字面量漂移。
///
/// 两类条目的保护等级不同，是**有意为之**而不是遗漏：
///
/// - **本地静态加密密钥**（草稿档案 `drafts.v1` / 离线缓存 `cache.v1`，`LocalKeychainKeyStore`）：
///   仅在 App 前台读写 → `kSecAttrAccessibleWhenUnlockedThisDeviceOnly`（设备解锁后可读、仅本机、
///   不随备份迁移）。设备锁定时读不到只会降级为缓存未命中 / 草稿仅内存，不影响登录态。
/// - **登录 token**（`KeychainStore`，account `tokens` / 离线身份缓存 `identity:*`）：
///   必须保持 `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`。后台读取链：
///   `PushNotificationManager.handleRemoteNotification`（APNs 静默推送 `content-available=1`）
///   与 `BGAppRefreshTask` → `onSilentRefreshRequested` → `TaskMonitor.requestRefresh()` →
///   `APIClient` → `AuthManager.accessToken()` → `KeychainStore.load()`。
///   设备重启后**首次解锁前**上述后台唤醒仍可能执行：若 token 改成 `WhenUnlocked`，
///   `SecItemCopyMatching` 返回 `errSecInteractionNotAllowed`，`KeychainStore.load()` 视为无凭证，
///   `AuthManager.restoreSessionOutcome` 会落进 `.unauthenticated` 且清掉离线身份缓存（误登出）。
///   取舍：锁屏期间后台任务仍可读 token（风险由 `ThisDeviceOnly` 不随备份/跨设备迁移、
///   后台仅走 HTTPS API 且不打印/不落盘 token 参与缓解）；`WhenUnlocked` 只适用于纯前台密钥。
public enum KeychainAccessibilityPolicy {
    /// 纯前台使用的本地静态加密密钥（草稿 / 离线缓存）。
    /// 用 `String`（Sendable）声明：Swift 6 严格并发下 `CFString` 全局常量不是 Sendable；
    /// 放进钥匙串查询字典时自动桥接回 CFString。
    public static let localEncryptionKey: String = kSecAttrAccessibleWhenUnlockedThisDeviceOnly as String
    /// 登录 token 与离线身份缓存（后台静默推送 / BGAppRefresh 需在锁屏时读取）。
    public static let token: String = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly as String
}

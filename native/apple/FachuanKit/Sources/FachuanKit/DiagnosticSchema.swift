import Foundation

/// 诊断值规则：只允许枚举 / 布尔 / 整数 / HTTP method，**没有任何自由文本键**。
///
/// 这是 PR-8 诊断脱敏的第一道闸（比正则黑名单更强）：新增自由文本键必须先由评审
/// 明确批准，并配套 `DiagnosticShapeScanner` 的形态兜底。
public enum DiagnosticValueRule: Equatable, Sendable {
    case enumeration(Set<String>)
    case boolean
    case integer(min: Int?, max: Int?)
    case httpMethod

    public static let httpMethods: Set<String> = [
        "GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"
    ]

    public func isValid(_ raw: String) -> Bool {
        switch self {
        case .enumeration(let allowed):
            return allowed.contains(raw)
        case .boolean:
            return raw == "true" || raw == "false"
        case .integer(let min, let max):
            guard raw.utf8.count <= 8, let value = Int(raw) else { return false }
            if let min, value < min { return false }
            if let max, value > max { return false }
            return true
        case .httpMethod:
            return Self.httpMethods.contains(raw)
        }
    }
}

/// 单个事件的注册信息：所属日志类别 + 允许的 metadata 键及其值规则。
public struct DiagnosticEventSpec: Equatable, Sendable {
    public let category: FachuanLogCategory
    public let keys: [String: DiagnosticValueRule]

    public init(category: FachuanLogCategory, keys: [String: DiagnosticValueRule] = [:]) {
        self.category = category
        self.keys = keys
    }
}

/// 封闭诊断事件枚举：rawValue 即事件码，也是诊断导出 JSON 中 `event` 字段的编码形状。
///
/// 共 49 个事件：既有生产事件清单（W05-06 实测）+ 后续 PR-8 / W25-01 / W40-06 / 文件拖出诊断新增。
/// 任何新增事件都必须同步更新 `DiagnosticRedactionTests` 的 `allCases.count`。
public enum DiagnosticEvent: String, CaseIterable, Codable, Sendable {
    // 网络 / 鉴权
    case api_401_refresh_retry
    case api_401_after_refresh
    case api_http_error
    case api_decode_failed
    // 缓存
    case sessions_hydrated_from_cache
    case history_hydrated_from_cache
    case offline_cache_cleared
    case cache_decrypt_or_decode_failed
    case cache_write_failed
    // 钥匙串
    case keychain_dp_fallback_missing_entitlement
    case keychain_legacy_migration_failed
    // 输入 / 扫描
    case speech_dictation_started
    case speech_dictation_failed
    case speech_dictation_stopped
    case document_scanner_failed
    case document_scanner_completed
    case file_promise_missing_snapshot
    case file_promise_write_failed
    // 生态
    case global_hotkey_registered
    case global_hotkey_handler_failed
    case global_hotkey_register_failed
    case global_hotkey_conflict
    case global_hotkey_blocked_by_system
    case biometric_relock_account_changed
    case biometric_lock_engaged
    case biometric_unlock_succeeded
    case biometric_unlock_failed
    case biometric_unavailable
    case apns_token_registered
    case apns_register_skipped
    case apns_token_revoked
    case apns_device_token_received
    case apns_register_failed
    case apns_silent_wakeup
    case bg_app_refresh_executed
    case live_activity_started
    case live_activity_start_failed
    case metrickit_installed
    case metrickit_metric_payload
    case metrickit_diagnostic_payload
    case spotlight_index_failed
    case spotlight_indexed
    case spotlight_cleared
    case spotlight_clear_failed
    case spotlight_locked_masked
    case spotlight_locked_mask_failed
    case spotlight_legacy_index_cleared
    case spotlight_legacy_clear_failed
    case spotlight_state_reset

    public var spec: DiagnosticEventSpec {
        switch self {
        case .api_401_refresh_retry:
            return .init(category: .auth, keys: ["method": .httpMethod])
        case .api_401_after_refresh:
            return .init(category: .auth)
        case .api_http_error:
            return .init(category: .net, keys: [
                "method": .httpMethod,
                "status": .integer(min: 0, max: 599),
                "ms": .integer(min: 0, max: 86_400_000),
            ])
        case .api_decode_failed:
            return .init(category: .net, keys: [
                "method": .httpMethod,
                "status": .integer(min: 0, max: 599),
                "bytes": .integer(min: 0, max: 1_000_000_000),
            ])
        case .sessions_hydrated_from_cache:
            return .init(category: .cache, keys: ["count": .integer(min: 0, max: 1_000_000)])
        case .history_hydrated_from_cache:
            return .init(category: .cache, keys: ["rows": .integer(min: 0, max: 1_000_000)])
        case .offline_cache_cleared, .cache_decrypt_or_decode_failed, .cache_write_failed:
            return .init(category: .cache)
        case .keychain_dp_fallback_missing_entitlement, .keychain_legacy_migration_failed:
            return .init(category: .auth)
        case .speech_dictation_started:
            return .init(category: .ui, keys: ["on_device": .boolean])
        case .speech_dictation_failed, .speech_dictation_stopped, .document_scanner_failed,
             .file_promise_missing_snapshot:
            return .init(category: .ui)
        case .file_promise_write_failed:
            return .init(category: .ui, keys: [
                "error_code": .integer(min: -100_000, max: 100_000),
            ])
        case .document_scanner_completed:
            return .init(category: .ui, keys: [
                "pages": .integer(min: 0, max: 100_000),
                "bytes": .integer(min: 0, max: 1_000_000_000),
            ])
        case .global_hotkey_registered:
            return .init(category: .ecosystem, keys: [
                "shortcut": .enumeration(["option+space"]),
                "symbolic_conflict": .boolean,
                "symbolic_probe_available": .boolean,
            ])
        case .global_hotkey_conflict:
            return .init(category: .ecosystem, keys: [
                "shortcut": .enumeration(["option+space"]),
                "status": .integer(min: -100_000, max: 100_000),
                "symbolic_conflict": .boolean,
            ])
        case .global_hotkey_blocked_by_system:
            return .init(category: .ecosystem, keys: ["shortcut": .enumeration(["option+space"])])
        case .global_hotkey_handler_failed:
            return .init(category: .ecosystem, keys: ["status": .integer(min: -100_000, max: 100_000)])
        case .global_hotkey_register_failed:
            return .init(category: .ecosystem, keys: [
                "shortcut": .enumeration(["option+space"]),
                "status": .integer(min: -100_000, max: 100_000),
            ])
        case .biometric_relock_account_changed, .biometric_unlock_succeeded, .biometric_unavailable:
            return .init(category: .security)
        case .biometric_lock_engaged:
            return .init(category: .security, keys: ["timeout_min": .integer(min: 0, max: 1440)])
        case .biometric_unlock_failed:
            return .init(category: .security, keys: ["result": .enumeration(["cancelled", "failed"])])
        case .apns_token_registered, .apns_register_skipped, .apns_token_revoked,
             .apns_register_failed, .apns_silent_wakeup, .bg_app_refresh_executed:
            return .init(category: .push)
        case .apns_device_token_received:
            return .init(category: .push, keys: ["bytes": .integer(min: 0, max: 1_000_000_000)])
        case .live_activity_started, .live_activity_start_failed, .metrickit_installed:
            return .init(category: .ecosystem)
        case .metrickit_metric_payload:
            return .init(category: .ecosystem, keys: [
                "includes_multi_builds": .boolean,
                "peak_memory_mb": .integer(min: 0, max: 1_000_000),
                "fg_abnormal_exits": .integer(min: 0, max: 1_000_000),
                "bg_oom_exits": .integer(min: 0, max: 1_000_000),
            ])
        case .metrickit_diagnostic_payload:
            return .init(category: .ecosystem, keys: [
                "crashes": .integer(min: 0, max: 1_000_000),
                "hangs": .integer(min: 0, max: 1_000_000),
                "disk_write_exceptions": .integer(min: 0, max: 1_000_000),
                "cpu_exceptions": .integer(min: 0, max: 1_000_000),
            ])
        case .spotlight_index_failed, .spotlight_indexed:
            return .init(category: .ecosystem, keys: ["count": .integer(min: 0, max: 1_000_000)])
        case .spotlight_cleared, .spotlight_clear_failed, .spotlight_locked_masked,
             .spotlight_locked_mask_failed, .spotlight_legacy_index_cleared,
             .spotlight_legacy_clear_failed, .spotlight_state_reset:
            return .init(category: .ecosystem)
        }
    }
}

public enum DiagnosticSchema {
    /// 已知敏感键：命中时保留**经 ASCII 校验的键名**、值统一写 `[REDACTED]`。
    ///
    /// 保留键名只为兼容现有测试并暴露调用点 bug；键名必须是
    /// `^[a-z][a-z0-9_]{0,31}$` 纯 ASCII 标识符，绝不可能是业务数据。
    public static let knownSensitiveKeys: Set<String> = [
        "token", "access", "refresh", "authorization", "auth_header", "password", "secret",
        "cookie", "cookie_header", "body", "content", "message", "text", "path", "filepath",
        "filename", "name", "case_name", "title", "phone", "id_card",
        "jwt", "credentials", "session",
    ]

    /// 键名必须是小写 ASCII 标识符（键名本身也可能是数据面，因此不合规整条丢弃）。
    public static func isValidKeyName(_ key: String) -> Bool {
        guard let first = key.unicodeScalars.first,
              first.value >= 97, first.value <= 122,
              key.unicodeScalars.count <= 32 else { return false }
        for scalar in key.unicodeScalars {
            let v = scalar.value
            let isLower = v >= 97 && v <= 122
            let isDigit = v >= 48 && v <= 57
            let isUnderscore = v == 95
            if !(isLower || isDigit || isUnderscore) { return false }
        }
        return true
    }
}

/// 敏感形态兜底扫描（闸 1 的值兜底 + 闸 3 的编码后终扫共用同一套硬形态）。
///
/// 只认「稳定机器形态」（Bearer/JWT/邮箱/大陆手机号/18 位身份证/本地路径/PEM/长随机串/
/// 法院案号/内网 IPv4/带人名设备名/任意 URL），中文姓名与案情没有稳定形态，
/// **不能因为终扫通过就放松白名单**。
public enum DiagnosticShapeScanner {
    private struct Rule {
        let name: String
        let regex: NSRegularExpression
    }

    private static let rules: [Rule] = {
        func make(_ name: String, _ pattern: String) -> Rule? {
            guard let regex = try? NSRegularExpression(pattern: pattern) else { return nil }
            return Rule(name: name, regex: regex)
        }
        return [
            // 长随机串必须同时含字母与数字，避免把 40 字符的纯小写事件码（如
            // keychain_dp_fallback_missing_entitlement）误判为凭据。
            make("long_random", "(?=[A-Za-z0-9+/=_-]{40,})(?=[A-Za-z0-9+/=_-]*[0-9])[A-Za-z0-9+/=_-]{40,}"),
            make("bearer", "(?i)\\bBearer\\s+[A-Za-z0-9._~+/=-]{6,}"),
            make("jwt", "eyJ[A-Za-z0-9_-]{6,}\\.[A-Za-z0-9_-]{6,}\\.[A-Za-z0-9_-]{2,}"),
            make("email", "[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}"),
            make("phone", "(?<![0-9])1[3-9][0-9]{9}(?![0-9])"),
            make("id_card", "(?<![0-9])[1-9][0-9]{5}(19|20)[0-9]{2}(0[1-9]|1[0-2])(0[1-9]|[12][0-9]|3[01])[0-9]{3}[0-9Xx](?![0-9])"),
            make("local_path", "/Users/|/home/|/var/folders/|file://"),
            make("pem", "-----BEGIN [A-Z0-9 ]+-----"),
            // W20-04 补口 ②：四个真实漏网值形态。
            // ① 中国法院案号：括号年份 + 法院代字 + 类型 + 序号 + 号，如「（2024）沪0101民初0001号」。 // privacy-allow 虚构案号
            make("case_number", "[（(]\\s*(?:19|20)[0-9]{2}\\s*[）)]\\s*[^\\s，。；;、\\n]{1,24}?号"),
            // ② 内网/局域网 IPv4（10/8、172.16/12、192.168/16），如 apiBase 里的 192.168.100.50。
            make("private_ip", "(?<![0-9.])(?:10\\.[0-9]{1,3}\\.[0-9]{1,3}\\.[0-9]{1,3}|192\\.168\\.[0-9]{1,3}\\.[0-9]{1,3}|172\\.(?:1[6-9]|2[0-9]|3[01])\\.[0-9]{1,3}\\.[0-9]{1,3})(?![0-9.])"),
            // ③ 带人名的设备名：2–8 字中文名（不含「的」与常见代词/泛指前缀）+ 的/空格 + 品牌机型，
            // 如「张三的 MacBook Pro」「李四 iPhone」。不再匹配裸「电脑」，避免误伤「我的电脑」
            // 「当事人的电脑」「新买的电脑」（W24-12 审查）；也不认「我的 MacBook」「这台 MacBook」等泛指短语。
            make("device_name", "(?:(?!(?:的|这台|那台|一台|我的|你的|他的|她的|它的|我们|你们|他们|咱们|本人|自己|当事|新买|公司|单位))[\\p{Han}]){2,8}(?:\\s*的\\s*|\\s+)(?:MacBook|iMac|Mac\\s*mini|Mac\\s*Studio|Mac\\s*Pro|iPhone|iPad|Windows)"),
            // ④ 任意 URL（apiBase 会携带部署 host/path/query，不进诊断包）；scheme 大小写不敏感。
            make("url", "(?i)https?://[^\\s\\\"'<>]+"),
        ].compactMap { $0 }
    }()

    /// 返回命中的**规则名**（不是命中的原文，避免把敏感值写进错误信息）。
    public static func matchedPatternNames(in text: String) -> [String] {
        let ns = text as NSString
        let range = NSRange(location: 0, length: ns.length)
        var hits: [String] = []
        for rule in rules {
            if rule.regex.firstMatch(in: text, options: [], range: range) != nil {
                hits.append(rule.name)
            }
        }
        return hits
    }

    public static func containsSensitiveShape(_ text: String) -> Bool {
        !matchedPatternNames(in: text).isEmpty
    }
}

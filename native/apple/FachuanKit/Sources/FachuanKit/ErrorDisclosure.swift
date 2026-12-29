import Foundation

/// 错误呈现渐进披露（对标 yetone/alma `ErrorDisclosure`，MIT；按机制重写）。
///
/// 把原始错误文本收敛为一条冷静主标题；详情只在比主标题多信息时出现。
/// 隐私口径：`.http(status, body)` 与 JSON 服务端载荷绝不回显 body 原文，
/// 详情只承载状态码、结构化错误码等本地可安全展示的诊断。
public enum ErrorDisclosure {
    public static let headlineCap = 120
    public static let detailCap = 200

    public struct Split: Equatable, Sendable {
        public let headline: String
        public let detail: String?

        public init(headline: String, detail: String?) {
            self.headline = headline
            self.detail = detail
        }
    }

    /// 错误横幅展示模型：主标题 + 可选详情 + 复制文本（headline 与 detail）。
    public struct Banner: Equatable, Sendable {
        public let headline: String
        public let detail: String?
        public let copyText: String

        public init(headline: String, detail: String?, copyText: String) {
            self.headline = headline
            self.detail = detail
            self.copyText = copyText
        }
    }

    // MARK: - Raw text split

    public static func split(_ raw: String) -> Split {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return Split(headline: "", detail: nil) }

        if let object = extractJSONObject(from: trimmed) {
            return splitJSON(object)
        }

        if let status = httpStatus(in: trimmed.lowercased()) {
            // headline 已含状态码与建议；不回显状态行后面的服务端文本，detail 收敛为 nil。
            return Split(headline: httpHeadline(status), detail: nil)
        }

        if let mapped = knownHeadline(trimmed) {
            let headline = truncateHeadline(mapped)
            let detail = truncateDetail(trimmed)
            return Split(headline: headline, detail: detail == headline ? nil : detail)
        }

        if let newline = trimmed.firstIndex(where: { $0 == "\n" || $0 == "\r" }) {
            let firstLine = String(trimmed[..<newline]).trimmingCharacters(in: .whitespaces)
            let chosen = firstLine.isEmpty ? firstNonEmptyLine(trimmed) : firstLine
            let headline = truncateHeadline(chosen)
            let detail = truncateDetail(trimmed)
            return Split(headline: headline, detail: detail == headline ? nil : detail)
        }

        let headline = truncateHeadline(trimmed)
        if trimmed.count > headlineCap {
            return Split(headline: headline, detail: truncateDetail(trimmed))
        }
        return Split(headline: headline, detail: nil)
    }

    // MARK: - Typed error mapping

    public static func headline(for error: Error) -> Split {
        if error is CancellationError {
            return Split(headline: "已取消", detail: nil)
        }
        if let apiError = error as? FachuanAPIError {
            switch apiError {
            case .unauthorized:
                return Split(headline: "登录已过期，请重新登录", detail: nil)
            case .accessVerificationRequired:
                return Split(headline: "请先在 Web 中完成 Cloudflare 访问验证，再返回登录。", detail: nil)
            case .http(let status, _):
                // 服务端 body 可能含业务参数：只给状态码分类，不回显 body。
                return Split(headline: httpHeadline(status), detail: nil)
            case .invalidResponse:
                return Split(headline: "服务器返回了无法识别的响应", detail: nil)
            case .decoding(let message):
                let detail = cleanDetail(message)
                return Split(headline: "解析响应失败，请稍后重试", detail: detail)
            case .network(let message, let code):
                let headline = networkHeadline(message: message, code: code)
                // 规格：.network 的 detail = 原 msg 截断 200（空串与同 headline 收敛为 nil）。
                let detail = cleanDetail(message)
                return Split(headline: headline, detail: detail == headline ? nil : detail)
            case .cancelled:
                return Split(headline: "已取消", detail: nil)
            }
        }
        if let urlError = error as? URLError {
            let headline = urlErrorHeadline(urlError.code)
            let detail = cleanDetail(urlError.localizedDescription)
            return Split(headline: headline, detail: detail == headline ? nil : detail)
        }
        return split(error.localizedDescription)
    }

    // MARK: - Banner assembly

    /// 主标题走 `split(message)`；详情合并 message 自身的 detail 与既有 `lastErrorDetail`，
    /// 两者都经安全抽取（JSON 载荷不回显 body）。
    public static func banner(message: String, lastErrorDetail: String? = nil) -> Banner {
        let messageSplit = split(message)
        let headline = messageSplit.headline.isEmpty ? "请求失败" : messageSplit.headline
        var parts: [String] = []
        if let detail = messageSplit.detail, !detail.isEmpty, detail != headline { parts.append(detail) }
        if let extra = safeDetail(from: lastErrorDetail), !extra.isEmpty, extra != headline, !parts.contains(extra) {
            parts.append(extra)
        }
        let detail = parts.isEmpty ? nil : truncateDetail(parts.joined(separator: "\n"))
        let copyText = [headline, detail].compactMap { $0 }.joined(separator: "\n")
        return Banner(headline: headline, detail: detail, copyText: copyText)
    }

    /// 详情文本安全抽取：JSON 载荷只取结构化分类（无 detail 时收敛为 nil），
    /// 纯文本走 `split(...).detail ?? 原文`（截断 200）。
    public static func safeDetail(from raw: String?) -> String? {
        guard let raw else { return nil }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        if extractJSONObject(from: trimmed) != nil {
            // JSON 载荷只给结构化分类（状态码/错误码），无安全可展示字段时收敛为 nil，绝不回显 body。
            return split(trimmed).detail
        }
        return split(trimmed).detail ?? truncateDetail(trimmed)
    }

    // MARK: - JSON payload classification (never echoes body text)

    private static func splitJSON(_ top: [String: Any]) -> Split {
        var status = intStatus(top["status"]) ?? intStatus(top["status_code"]) ?? intStatus(top["statusCode"])
        var code = safeCode(top["code"]) ?? safeCode(top["error_code"]) ?? safeCode(top["errorCode"])
            ?? safeCode(top["type"])
        var hints: [String] = []
        if let hint = stringValue(top["message"]) ?? stringValue(top["detail"]) ?? stringValue(top["error"]) {
            hints.append(hint)
        }
        if let nested = top["error"] as? [String: Any] {
            if status == nil {
                status = intStatus(nested["status"]) ?? intStatus(nested["status_code"]) ?? intStatus(nested["statusCode"])
            }
            if code == nil {
                code = safeCode(nested["code"]) ?? safeCode(nested["error_code"]) ?? safeCode(nested["errorCode"])
                    ?? safeCode(nested["type"])
            }
            if let hint = stringValue(nested["message"]) ?? stringValue(nested["detail"]) ?? stringValue(nested["type"]) {
                hints.append(hint)
            }
        }
        if let code { hints.append(code) }

        let headline: String
        if let status {
            headline = httpHeadline(status)
        } else if let mapped = knownHeadline(hints.joined(separator: " ")) {
            headline = mapped
        } else {
            headline = "服务器返回了错误，请稍后重试"
        }

        var detailParts: [String] = []
        if let status, !headline.contains("HTTP \(status)") {
            detailParts.append("HTTP \(status)")
        }
        if let code, !headline.contains(code) {
            detailParts.append(code)
        }
        let detail = detailParts.isEmpty ? nil : truncateDetail(detailParts.joined(separator: " · "))
        return Split(headline: truncateHeadline(headline), detail: detail)
    }

    private static func extractJSONObject(from text: String) -> [String: Any]? {
        guard let start = text.firstIndex(of: "{") else { return nil }
        var depth = 0
        var inString = false
        var escaped = false
        var end: String.Index?
        var index = start
        while index < text.endIndex {
            let ch = text[index]
            if inString {
                if escaped {
                    escaped = false
                } else if ch == "\\" {
                    escaped = true
                } else if ch == "\"" {
                    inString = false
                }
            } else if ch == "\"" {
                inString = true
            } else if ch == "{" {
                depth += 1
            } else if ch == "}" {
                depth -= 1
                if depth == 0 {
                    end = index
                    break
                }
            }
            index = text.index(after: index)
        }
        guard let end else { return nil }
        let chunk = String(text[start...end])
        guard let data = chunk.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data),
              let dict = object as? [String: Any] else { return nil }
        return dict
    }

    private static func intStatus(_ value: Any?) -> Int? {
        if let number = value as? Int {
            return (100...599).contains(number) ? number : nil
        }
        if let text = value as? String,
           let number = Int(text.trimmingCharacters(in: .whitespaces)),
           (100...599).contains(number) {
            return number
        }
        return nil
    }

    private static func safeCode(_ value: Any?) -> String? {
        guard let raw = value as? String else { return nil }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed.count <= 64 else { return nil }
        let allowed = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-.")
        guard trimmed.unicodeScalars.allSatisfy({ allowed.contains($0) }) else { return nil }
        return trimmed
    }

    private static func stringValue(_ value: Any?) -> String? {
        guard let raw = value as? String else { return nil }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }

    // MARK: - Known headline mapping

    private static func knownHeadline(_ text: String) -> String? {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        let lower = trimmed.lowercased()
        if lower.contains("rate_limit") || lower.contains("rate limit") || lower.contains("rate_limited")
            || lower.contains("ratelimit") || lower.contains("too many requests") {
            return "请求过于频繁，请稍后重试"
        }
        if lower.contains("overloaded") || lower.contains("529") {
            return "模型服务暂时繁忙，请稍后重试"
        }
        if lower.contains("invalid_api_key") || lower.contains("invalid x-api-key")
            || lower.contains("unauthorized") || lower.contains("not authenticated")
            || lower.contains("token expired") {
            return "登录已过期，请重新登录"
        }
        if lower.contains("forbidden") || lower.contains("permission denied")
            || lower.contains("access denied") {
            return "没有权限执行此操作"
        }
        if lower.contains("not found") || lower.contains("not_found") {
            return "请求的资源不存在"
        }
        if lower.contains("context_length_exceeded") || lower.contains("maximum context length")
            || lower.contains("prompt is too long") || lower.contains("上下文") {
            return "对话超出模型上下文上限，请压缩或开启新会话"
        }
        if lower.contains("timed out") || lower.contains("timeout") || lower.contains("time out")
            || lower.contains("请求超时") || lower.contains("超时") {
            return "请求超时，请稍后重试"
        }
        if lower.contains("not connected to internet") || lower.contains("internet connection appears to be offline")
            || lower.contains("offline") || lower.contains("network is unreachable")
            || lower.contains("网络不可用") || lower.contains("当前离线") || lower.contains("没有网络") {
            return "当前网络不可用，请检查网络连接"
        }
        if lower.contains("connection refused") || lower.contains("econnrefused")
            || lower.contains("could not connect") || lower.contains("cannot connect") {
            return "无法连接到服务器，请稍后重试"
        }
        if lower.contains("cannot find host") || lower.contains("could not find host")
            || lower.contains("host not found") || lower.contains("dns") || lower.contains("无法找到服务器") {
            return "无法找到服务器，请检查网络或稍后重试"
        }
        if lower.contains("network connection was lost") || lower.contains("networkconnectionlost")
            || lower.contains("connection lost") {
            return "网络连接中断，请检查网络后重试"
        }
        if lower.contains("backend_unavailable") || lower.contains("service unavailable")
            || lower.contains("bad gateway") || lower.contains("gateway")
            || lower.contains("服务暂时不可用") {
            return "服务暂时不可用，请稍后重试"
        }
        if lower.contains("cancelled") || lower.contains("canceled") || lower.contains("已取消") {
            return "已取消"
        }
        return nil
    }

    private static func httpStatus(in lower: String) -> Int? {
        let trimmed = lower.trimmingCharacters(in: .whitespacesAndNewlines)
        let leading = trimmed.prefix(while: { $0.isNumber })
        if leading.count == 3, let value = Int(leading), (100...599).contains(value) {
            return value
        }
        let markers = ["http ", "http:", "http=", "status ", "status:", "status=", "status_code: ", "status_code="]
        for marker in markers {
            guard let range = trimmed.range(of: marker) else { continue }
            let rest = trimmed[range.upperBound...]
            var digits = ""
            for ch in rest {
                if ch.isNumber {
                    digits.append(ch)
                    if digits.count == 3 { break }
                } else if digits.isEmpty && (ch == " " || ch == ":") {
                    continue
                } else {
                    break
                }
            }
            if digits.count == 3, let value = Int(digits), (100...599).contains(value) {
                return value
            }
        }
        return nil
    }

    private static func httpHeadline(_ status: Int) -> String {
        "请求失败（HTTP \(status)）· \(httpSuggestion(status))"
    }

    private static func httpSuggestion(_ status: Int) -> String {
        switch status {
        case 400: return "请求参数有误，请检查后重试"
        case 401: return "登录已过期，请重新登录"
        case 403: return "没有权限执行此操作"
        case 404: return "请求的资源不存在"
        case 408: return "请求超时，请稍后重试"
        case 409: return "状态已变化，请刷新后重试"
        case 413: return "内容过大，请精简后重试"
        case 429: return "请求过于频繁，请稍后重试"
        case 529: return "模型服务暂时繁忙，请稍后重试"
        case 500...599: return "服务暂时不可用，请稍后重试"
        default: return "请稍后重试"
        }
    }

    private static func networkHeadline(message: String, code: URLError.Code?) -> String {
        if let code { return urlErrorHeadline(code) }
        if let mapped = knownHeadline(message) { return mapped }
        return "网络错误，请稍后重试"
    }

    private static func urlErrorHeadline(_ code: URLError.Code) -> String {
        switch code {
        case .notConnectedToInternet, .dataNotAllowed, .callIsActive, .internationalRoamingOff:
            return "当前网络不可用，请检查网络连接"
        case .timedOut:
            return "请求超时，请稍后重试"
        case .cannotFindHost, .dnsLookupFailed:
            return "无法找到服务器，请检查网络或稍后重试"
        case .cannotConnectToHost:
            return "无法连接到服务器，请稍后重试"
        case .networkConnectionLost:
            return "网络连接中断，请检查网络后重试"
        case .cancelled:
            return "已取消"
        case .secureConnectionFailed, .serverCertificateUntrusted, .serverCertificateHasBadDate,
             .serverCertificateNotYetValid, .serverCertificateHasUnknownRoot:
            return "服务器证书校验失败，请检查网络环境"
        case .badURL, .unsupportedURL:
            return "请求地址无效"
        default:
            return "网络错误，请稍后重试"
        }
    }

    // MARK: - Normalization

    private static func cleanDetail(_ raw: String) -> String? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        return truncateDetail(trimmed)
    }

    private static func firstNonEmptyLine(_ text: String) -> String {
        for line in text.split(whereSeparator: \.isNewline) {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if !trimmed.isEmpty { return trimmed }
        }
        return text
    }

    private static func truncateHeadline(_ text: String) -> String {
        var clean = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if let newline = clean.firstIndex(where: { $0 == "\n" || $0 == "\r" }) {
            clean = String(clean[..<newline]).trimmingCharacters(in: .whitespaces)
        }
        guard clean.count > headlineCap else { return clean }
        return String(clean.prefix(headlineCap - 1)).trimmingCharacters(in: .whitespaces) + "…"
    }

    private static func truncateDetail(_ text: String) -> String {
        let clean = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard clean.count > detailCap else { return clean }
        return String(clean.prefix(detailCap - 1)).trimmingCharacters(in: .whitespaces) + "…"
    }
}

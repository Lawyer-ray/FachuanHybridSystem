// 设置页账户手机号脱敏（R2-004 / MAC-R1-011）：界面、无障碍标签都不显示完整号码。
import Foundation

/// 设置→账户页手机号展示纯函数（不依赖 SwiftUI，可单测）。
///
/// 规则（保守、只保留最小可辨识片段）：
/// - 先去掉首尾空白，只提取 ASCII 数字（空格、`-`、`+`、括号等格式符不参与保留，也不回显）；
/// - 数字恰好 11 位（大陆手机号）：保留前 3 后 4，中间固定 `****`（如 `138****0000`）；
/// - 数字 ≤ 4 位：全部 `*`；数字 > 4 位但非 11 位（含 `+86` 区号 13 位等）：保留前 2 后 2，中间全 `*`；
/// - 没有任何数字：按去空白后的字符数全部 `*`；空串返回空串。
public enum SettingsPhoneMask {
    public static func mask(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "" }
        let digits = trimmed.filter { $0.isASCII && $0.isNumber }
        guard !digits.isEmpty else {
            return String(repeating: "*", count: trimmed.count)
        }
        let chars = Array(digits)
        if chars.count == 11 {
            return String(chars.prefix(3)) + "****" + String(chars.suffix(4))
        }
        if chars.count <= 4 {
            return String(repeating: "*", count: chars.count)
        }
        return String(chars.prefix(2))
            + String(repeating: "*", count: chars.count - 4)
            + String(chars.suffix(2))
    }
}

import Foundation

/// 代码块布局纯值：分片、折叠阈值、换行判定与高亮门控。
/// 把超长代码切给多个 `Text` 防单块超过 GPU 纹理上限（16384px）整段空白；
/// 流式未闭合围栏暂不高亮，避免每帧追加都重新 tokenize。
public enum MarkdownCodeLayout {
    /// 单行超过该显示列数即自动换行（CJK 等东亚字符按 2 列计）。
    public static let maxColumns = 240
    /// 高亮器单块上限（与 `MarkdownSyntaxHighlighter.maxHighlightCharacters` 同口径）。
    public static let highlightCharacterLimit = 20_000

    /// 代码行数：按换行符分隔，末尾换行不额外算一行空行；空串记 0。
    public static func lineCount(_ code: String) -> Int {
        guard !code.isEmpty else { return 0 }
        var newlines = 0
        for byte in code.utf8 where byte == 0x0A { newlines += 1 }
        return code.hasSuffix("\n") ? newlines : newlines + 1
    }

    /// 把代码切成若干片，每片不超过 `maxLines` 行且不超过 `maxChars` 个字符。
    /// 优先在换行处切，尽量不拆行；单行超过 `maxChars` 时按 Character（字素簇）边界切开，
    /// 不会把代理对或组合字符截断。相邻片之间省略的原换行由渲染层 `VStack` 负责。
    public static func pieces(_ code: String, maxLines: Int = 80, maxChars: Int = 3000) -> [String] {
        guard !code.isEmpty else { return [] }
        let lineCap = max(1, maxLines)
        let charCap = max(1, maxChars)
        let lines = code.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
        var result: [String] = []
        var buffer: [String] = []
        var bufferChars = 0

        func flush() {
            guard !buffer.isEmpty else { return }
            result.append(buffer.joined(separator: "\n"))
            buffer.removeAll(keepingCapacity: true)
            bufferChars = 0
        }

        for line in lines {
            if line.count > charCap {
                flush()
                var chunk = ""
                var chunkChars = 0
                for character in line {
                    chunk.append(character)
                    chunkChars += 1
                    if chunkChars == charCap {
                        result.append(chunk)
                        chunk.removeAll(keepingCapacity: true)
                        chunkChars = 0
                    }
                }
                if chunkChars > 0 {
                    result.append(chunk)
                }
                continue
            }
            let projected = bufferChars + (buffer.isEmpty ? 0 : 1) + line.count
            if !buffer.isEmpty && (buffer.count >= lineCap || projected > charCap) {
                flush()
            }
            if buffer.isEmpty {
                buffer.append(line)
                bufferChars = line.count
            } else {
                buffer.append(line)
                bufferChars += 1 + line.count
            }
        }
        flush()
        return result
    }

    /// 长代码默认折叠：超过 40 行或超过 3000 字符。
    public static func shouldCollapse(_ code: String, lines: Int = 40, chars: Int = 3000) -> Bool {
        if lineCount(code) > lines { return true }
        return code.count > chars
    }

    /// 是否需要自动换行：text/markdown 类必换行；任一行超过 240 列也换行；
    /// 其余保持横向滚动不换行。
    public static func wraps(code: String, language: String) -> Bool {
        let normalized = language.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        switch normalized {
        case "text", "txt", "plain", "plaintext", "markdown", "md", "mdx":
            return true
        default:
            break
        }
        var columns = 0
        for scalar in code.unicodeScalars {
            if scalar.value == 0x0A {
                columns = 0
                continue
            }
            // 东亚宽字符按双列估算；与原高亮/排版口径保持一致。
            columns += scalar.value >= 0x1100 ? 2 : 1
            if columns > maxColumns { return true }
        }
        return false
    }

    /// 是否允许语法高亮：流式期间或超过 20_000 字符时返回 false（纯等宽文本）。
    public static func shouldHighlight(code: String, language: String, streaming: Bool) -> Bool {
        guard !streaming else { return false }
        return code.count <= highlightCharacterLimit
    }
}

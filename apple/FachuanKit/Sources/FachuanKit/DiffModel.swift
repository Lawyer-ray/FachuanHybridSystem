import Foundation

/// `rewrite_folder_file` 的原文/改写全文，以及行级 diff（纯函数）。
///
/// 对齐 `frontend/src/features/copilot/domain/tool-rewrite.ts`、`reference.ts` 与 `diff.ts`。
public struct RewriteArgs: Equatable, Sendable {
    public var original: String
    public var replacement: String
    public var filename: String?
    /// 工具参数里的完整绑定文件夹相对路径（如 `1-合同/采购合同.docx`）。
    /// `filename` 只是末段显示名，不能当 subpath 去拉原件或写回。
    public var subpath: String?

    public init(original: String, replacement: String, filename: String? = nil, subpath: String? = nil) {
        self.original = original
        self.replacement = replacement
        self.filename = filename
        self.subpath = subpath
    }
}

/// 行级差异的三种行类型。
public enum DiffLineKind: Equatable, Sendable {
    case equal
    case insert
    case delete
}

public struct DiffLine: Equatable, Sendable {
    public var kind: DiffLineKind
    public var text: String

    public init(kind: DiffLineKind, text: String) {
        self.kind = kind
        self.text = text
    }
}

public enum DiffModel {
    /// LCS 表格格数上限：超过就退化成「全删 + 全增」，不猜。
    private static let maxCells = 4_000_000

    /// 这次工具调用是不是 `rewrite_folder_file`；后端工具名可能带命名空间前缀。
    public static func isRewriteTool(_ name: String?) -> Bool {
        guard let name else { return false }
        return name.hasSuffix("rewrite_folder_file")
    }

    /// 从工具调用参数里取原文与改写全文；`original`/`replacement` 必须是非空字符串。
    public static func rewriteArgs(from args: JSONValue?) -> RewriteArgs? {
        guard case let .object(fields)? = args,
              case let .string(original)? = fields["original"],
              case let .string(replacement)? = fields["replacement"],
              !original.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              !replacement.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return nil
        }
        var filename: String?
        var trustedSubpath: String?
        if case let .string(subpath)? = fields["subpath"] {
            let trimmed = subpath.trimmingCharacters(in: .whitespacesAndNewlines)
            let base = trimmed.split(separator: "/", omittingEmptySubsequences: false)
                .last
                .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) } ?? ""
            if !base.isEmpty { filename = base }
            // 与 Workspace 的路径安全口径一致：不信任 `..`、绝对路径、反斜杠或控制字符。
            if let trusted = DocumentKey.trustedSubpath(trimmed), trusted == trimmed {
                trustedSubpath = trusted
            }
        }
        return RewriteArgs(original: original, replacement: replacement, filename: filename, subpath: trustedSubpath)
    }

    /// 行级 LCS diff：每行带 `equal` / `insert` / `delete`。
    public static func lines(original: String, replacement: String) -> [DiffLine] {
        let a = splitLines(original)
        let b = splitLines(replacement)
        if a.isEmpty && b.isEmpty { return [] }
        if a == b { return a.map { DiffLine(kind: .equal, text: $0) } }

        // 剪掉公共前后缀：既省表格，也保持「只改一句」的首尾对齐
        var head = 0
        while head < a.count && head < b.count && a[head] == b[head] { head += 1 }
        var tail = 0
        while tail < a.count - head && tail < b.count - head
            && a[a.count - 1 - tail] == b[b.count - 1 - tail] {
            tail += 1
        }
        let midA = Array(a[head..<(a.count - tail)])
        let midB = Array(b[head..<(b.count - tail)])

        if Int64(midA.count) * Int64(midB.count) > Int64(maxCells) {
            return a.map { DiffLine(kind: .delete, text: $0) } + b.map { DiffLine(kind: .insert, text: $0) }
        }

        var result: [DiffLine] = a[0..<head].map { DiffLine(kind: .equal, text: $0) }
        result.append(contentsOf: lcsOps(midA, midB))
        result.append(contentsOf: a[(a.count - tail)...].map { DiffLine(kind: .equal, text: $0) })
        return result
    }

    /// 按 `\n` 切行；末尾换行不产生空行（否则每个文件都多出一行假改动）。
    private static func splitLines(_ text: String) -> [String] {
        if text.isEmpty { return [] }
        var lines = text.components(separatedBy: "\n")
        if lines.last == "" { lines.removeLast() }
        return lines
    }

    /// LCS 回溯产出编辑串（`a`/`b` 已剪掉公共前后缀）。
    private static func lcsOps(_ a: [String], _ b: [String]) -> [DiffLine] {
        let n = a.count
        let m = b.count
        if n == 0 { return b.map { DiffLine(kind: .insert, text: $0) } }
        if m == 0 { return a.map { DiffLine(kind: .delete, text: $0) } }
        let width = m + 1
        var dp = [UInt32](repeating: 0, count: (n + 1) * width)
        func cell(_ i: Int, _ j: Int) -> UInt32 { dp[i * width + j] }
        for i in stride(from: n - 1, through: 0, by: -1) {
            for j in stride(from: m - 1, through: 0, by: -1) {
                if a[i] == b[j] {
                    dp[i * width + j] = cell(i + 1, j + 1) + 1
                } else {
                    dp[i * width + j] = max(cell(i + 1, j), cell(i, j + 1))
                }
            }
        }
        var ops: [DiffLine] = []
        var i = 0
        var j = 0
        while i < n && j < m {
            if a[i] == b[j] {
                ops.append(DiffLine(kind: .equal, text: a[i]))
                i += 1
                j += 1
            } else if cell(i + 1, j) >= cell(i, j + 1) {
                ops.append(DiffLine(kind: .delete, text: a[i]))
                i += 1
            } else {
                ops.append(DiffLine(kind: .insert, text: b[j]))
                j += 1
            }
        }
        while i < n {
            ops.append(DiffLine(kind: .delete, text: a[i]))
            i += 1
        }
        while j < m {
            ops.append(DiffLine(kind: .insert, text: b[j]))
            j += 1
        }
        return ops
    }
}

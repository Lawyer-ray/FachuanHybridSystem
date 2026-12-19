import Foundation

/// 工具行展示口径（纯函数，对齐 Web `domain/tool-view.ts`）。
public enum ToolKind: String, Sendable {
    case read, search, write, execute, fetch, other
}

public enum ToolStateTone: String, Sendable {
    case muted, ok, warn, error
}

public enum ToolView {
    private static let kindWords: [(ToolKind, [String])] = [
        (.search, ["search", "find", "grep", "glob", "query"]),
        (.read, ["read", "get_", "list_", "show_"]),
        (.write, ["write", "edit", "create", "update", "delete", "rewrite", "move"]),
        (.execute, ["bash", "shell", "exec", "run", "python", "node"]),
        (.fetch, ["fetch", "http", "web", "url", "download"]),
    ]

    public static func kind(of name: String?) -> ToolKind {
        let short = shortName(name).lowercased()
        for (kind, words) in kindWords where words.contains(where: { short.contains($0) }) {
            return kind
        }
        return .other
    }

    /// `mcp__fachuan__read_contract` → `read_contract`
    public static func shortName(_ name: String?) -> String {
        let raw = (name ?? "").trimmingCharacters(in: .whitespaces)
        guard !raw.isEmpty else { return "工具" }
        if let range = raw.range(of: "__", options: .backwards) {
            return String(raw[range.upperBound...])
        }
        return raw
    }

    /// 旧数据（无 toolState）按结果有无回落：有内容=成功，空=还在跑。
    public static func state(of message: CopilotMessage) -> ToolState {
        if let state = message.toolState { return state }
        return message.content.isEmpty ? .running : .ok
    }

    public static func label(for state: ToolState) -> (text: String, tone: ToolStateTone) {
        switch state {
        case .preparing: return ("准备中", .muted)
        case .running: return ("运行中", .warn)
        case .paused: return ("等待中", .warn)
        case .ok: return ("完成", .ok)
        case .error: return ("失败", .error)
        case .stopped: return ("已中止", .muted)
        }
    }

    /// 耗时描述（`1.2s`）；缺开始或结束时间返回 nil（不编造 0）。
    public static func durationText(_ message: CopilotMessage) -> String? {
        guard let started = message.toolStartedAt else { return nil }
        guard let ended = message.toolEndedAt else { return nil }
        let seconds = max(0, ended.timeIntervalSince(started))
        if seconds < 1 { return "\(Int(seconds * 1000))ms" }
        return String(format: "%.1fs", seconds)
    }

    /// 入参 → 一行短标题（截断到 40 字）。
    public static func argsSummary(_ args: JSONValue?) -> String? {
        guard let args else { return nil }
        let text: String?
        func scalar(_ value: JSONValue?) -> String? {
            switch value {
            case .string(let v)?: return v
            case .int(let v)?: return String(v)
            case .double(let v)?: return String(v)
            case .bool(let v)?: return v ? "true" : "false"
            default: return nil
            }
        }
        switch args {
        case .object(let dict):
            let preferred = ["path", "subpath", "name", "query", "file", "filename", "url", "prompt"]
            if let key = preferred.first(where: { scalar(dict[$0]) != nil }) {
                text = scalar(dict[key])
            } else {
                let parts = dict.keys.sorted().prefix(2).compactMap { key in
                    scalar(dict[key]).map { dict.count == 1 ? $0 : "\(key)=\($0)" }
                }
                text = parts.joined(separator: " ")
            }
        case .string(let value): text = value
        case .int(let value): text = String(value)
        case .double(let value): text = String(value)
        case .bool(let value): text = value ? "true" : "false"
        default: text = nil
        }
        guard let text, !text.isEmpty else { return nil }
        let single = text.replacingOccurrences(of: "\n", with: " ")
        return single.count > 40 ? String(single.prefix(40)) + "…" : single
    }
}

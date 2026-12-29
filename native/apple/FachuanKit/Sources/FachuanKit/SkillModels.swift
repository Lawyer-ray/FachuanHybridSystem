import Foundation

// MARK: - 技能契约与 SKILL.md 解析

public struct SkillOut: Codable, Equatable, Sendable {
    public var key: String
    public var name: String
    public var title: String
    public var description: String
    public var scope: String
    public var scopeWeight: Int
    public var source: String
    public var enabled: Bool
    public var editable: Bool
    public var version: Int
    public var status: String
    public var reviewStatus: String
    public var reviewNote: String
    public var publishedVersion: Int
    public var hasUnpublishedChanges: Bool
    public var effective: Bool
    public var canEdit: Bool
    public var canSubmit: Bool
    public var canReview: Bool
    public var canArchive: Bool
    public var canRestore: Bool
    public var canPromote: Bool

    public init(
        key: String,
        name: String,
        title: String = "",
        description: String = "",
        scope: String = "",
        scopeWeight: Int = 0,
        source: String = "",
        enabled: Bool = true,
        editable: Bool = false,
        version: Int = 0,
        status: String = "active",
        reviewStatus: String = "none",
        reviewNote: String = "",
        publishedVersion: Int = 0,
        hasUnpublishedChanges: Bool = false,
        effective: Bool = true,
        canEdit: Bool = false,
        canSubmit: Bool = false,
        canReview: Bool = false,
        canArchive: Bool = false,
        canRestore: Bool = false,
        canPromote: Bool = false
    ) {
        self.key = key
        self.name = name
        self.title = title
        self.description = description
        self.scope = scope
        self.scopeWeight = scopeWeight
        self.source = source
        self.enabled = enabled
        self.editable = editable
        self.version = version
        self.status = status
        self.reviewStatus = reviewStatus
        self.reviewNote = reviewNote
        self.publishedVersion = publishedVersion
        self.hasUnpublishedChanges = hasUnpublishedChanges
        self.effective = effective
        self.canEdit = canEdit
        self.canSubmit = canSubmit
        self.canReview = canReview
        self.canArchive = canArchive
        self.canRestore = canRestore
        self.canPromote = canPromote
    }
}

public struct SkillListOut: Codable, Equatable, Sendable {
    public var skills: [SkillOut]

    public init(skills: [SkillOut] = []) {
        self.skills = skills
    }
}

public struct SkillToggleReceipt: Codable, Equatable, Sendable {
    public var key: String
    public var enabled: Bool

    public init(key: String, enabled: Bool) {
        self.key = key
        self.enabled = enabled
    }
}

public struct SkillCreateRequest: Codable, Equatable, Sendable {
    public var name: String?
    public var title: String
    public var description: String
    public var body: String
    public var scope: String

    public init(
        name: String? = nil,
        title: String,
        description: String,
        body: String,
        scope: String = "lawyer"
    ) {
        self.name = name
        self.title = title
        self.description = description
        self.body = body
        self.scope = scope
    }
}

public struct SkillDetailOut: Codable, Equatable, Sendable {
    public var key: String
    public var name: String
    public var title: String
    public var description: String
    public var scope: String
    public var version: Int
    public var body: String
    public var editable: Bool
    public var canEdit: Bool

    public init(
        key: String,
        name: String,
        title: String = "",
        description: String = "",
        scope: String = "lawyer",
        version: Int = 1,
        body: String = "",
        editable: Bool = true,
        canEdit: Bool = true
    ) {
        self.key = key
        self.name = name
        self.title = title
        self.description = description
        self.scope = scope
        self.version = version
        self.body = body
        self.editable = editable
        self.canEdit = canEdit
    }
}

public struct SkillUpdateRequest: Codable, Equatable, Sendable {
    public var title: String
    public var description: String
    public var body: String
    public var version: Int

    public init(title: String, description: String, body: String, version: Int) {
        self.title = title
        self.description = description
        self.body = body
        self.version = version
    }
}

/// 从本地 `SKILL.md` / `.md` 文件解析出的待安装技能草稿。
public struct ParsedSkillDraft: Equatable, Sendable {
    public var name: String
    public var title: String
    public var description: String
    public var body: String
    public var sourceFilename: String?

    public init(
        name: String,
        title: String,
        description: String,
        body: String,
        sourceFilename: String? = nil
    ) {
        self.name = name
        self.title = title
        self.description = description
        self.body = body
        self.sourceFilename = sourceFilename
    }
}

public enum SkillImportError: LocalizedError, Equatable, Sendable {
    case skillFileNotFoundInFolder
    case unreadableFile
    case emptyContent

    public var errorDescription: String? {
        switch self {
        case .skillFileNotFoundInFolder:
            return "所选文件夹内未找到 SKILL.md 文件"
        case .unreadableFile:
            return "无法读取所选技能文件（请确认是 UTF-8 编码的 Markdown 文件）"
        case .emptyContent:
            return "所选技能文件内容为空"
        }
    }
}

/// 解析标准 `SKILL.md`（YAML frontmatter + Markdown 正文）并规范化为后端 `/api/v1/agent/skills` 可直接接收的草稿。
public enum SkillMarkdownParser {
    public static func loadFromLocalURL(_ url: URL) throws -> ParsedSkillDraft {
        let accessed = url.startAccessingSecurityScopedResource()
        defer { if accessed { url.stopAccessingSecurityScopedResource() } }

        var isDirectory: ObjCBool = false
        let exists = FileManager.default.fileExists(atPath: url.path, isDirectory: &isDirectory)
        guard exists else { throw SkillImportError.unreadableFile }

        let targetFile: URL
        let suggestedName: String
        if isDirectory.boolValue {
            let candidates = ["SKILL.md", "skill.md", "Skill.md"]
            guard let found = candidates
                .map({ url.appendingPathComponent($0) })
                .first(where: { FileManager.default.fileExists(atPath: $0.path) }) else {
                throw SkillImportError.skillFileNotFoundInFolder
            }
            targetFile = found
            suggestedName = url.lastPathComponent
        } else {
            targetFile = url
            let fileName = url.lastPathComponent
            if fileName.lowercased() == "skill.md" {
                suggestedName = url.deletingLastPathComponent().lastPathComponent
            } else {
                suggestedName = url.deletingPathExtension().lastPathComponent
            }
        }

        guard let data = try? Data(contentsOf: targetFile),
              let raw = String(data: data, encoding: .utf8) else {
            throw SkillImportError.unreadableFile
        }
        let cleaned = raw.replacingOccurrences(of: "\u{FEFF}", with: "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleaned.isEmpty else { throw SkillImportError.emptyContent }

        var draft = parse(markdown: cleaned, suggestedName: suggestedName)
        draft.sourceFilename = targetFile.lastPathComponent
        return draft
    }

    public static func parse(markdown raw: String, suggestedName: String? = nil) -> ParsedSkillDraft {
        let normalized = raw
            .replacingOccurrences(of: "\u{FEFF}", with: "")
            .replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\r", with: "\n")
            .trimmingCharacters(in: .whitespacesAndNewlines)

        let (frontmatter, bodyText) = extractFrontmatter(from: normalized)
        let body = bodyText.trimmingCharacters(in: .whitespacesAndNewlines)

        let rawName = frontmatter["name"] ?? suggestedName ?? ""
        let slug = sanitizeSlug(rawName)
        let headingTitle = firstMarkdownHeading(in: body)
        let title = firstNonEmpty([frontmatter["title"], headingTitle, rawName, slug])
            .trimmingCharacters(in: .whitespacesAndNewlines)

        let rawDesc = frontmatter["description"] ?? firstParagraph(in: body)
        let singleLineDesc = collapseSingleLine(rawDesc, maxLength: 180)

        return ParsedSkillDraft(
            name: slug,
            title: String(title.prefix(64)),
            description: singleLineDesc,
            body: body.isEmpty ? normalized : body
        )
    }

    public static func sanitizeSlug(_ raw: String) -> String {
        let lower = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        var out = ""
        var lastWasDash = false
        for scalar in lower.unicodeScalars {
            let isAlnum = (scalar.value >= 97 && scalar.value <= 122) || (scalar.value >= 48 && scalar.value <= 57)
            if isAlnum {
                out.unicodeScalars.append(scalar)
                lastWasDash = false
            } else if !out.isEmpty && !lastWasDash {
                out.append("-")
                lastWasDash = true
            }
        }
        while out.hasSuffix("-") { out.removeLast() }
        if out.count > 64 { out = String(out.prefix(64)) }
        while out.hasSuffix("-") { out.removeLast() }
        return out
    }

    private static func extractFrontmatter(from text: String) -> ([String: String], String) {
        let lines = text.components(separatedBy: "\n")
        guard lines.first?.trimmingCharacters(in: .whitespaces) == "---" else {
            return ([:], text)
        }
        guard let closingIdx = lines.dropFirst().firstIndex(where: {
            let t = $0.trimmingCharacters(in: .whitespaces)
            return t == "---" || t == "..."
        }) else {
            return ([:], text)
        }

        let fmLines = Array(lines[1..<closingIdx])
        let rest = lines[(closingIdx + 1)...].joined(separator: "\n")
        var fields: [String: String] = [:]

        var index = 0
        while index < fmLines.count {
            let line = fmLines[index]
            guard let colon = line.firstIndex(of: ":"), !line.hasPrefix(" "), !line.hasPrefix("\t") else {
                index += 1
                continue
            }
            let key = String(line[..<colon]).trimmingCharacters(in: .whitespaces).lowercased()
            let after = String(line[line.index(after: colon)...]).trimmingCharacters(in: .whitespaces)
            if after == "|" || after == ">" || after == "|-" || after == ">-" || after.isEmpty {
                var block: [String] = []
                index += 1
                while index < fmLines.count {
                    let sub = fmLines[index]
                    if sub.hasPrefix(" ") || sub.hasPrefix("\t") {
                        block.append(sub.trimmingCharacters(in: .whitespaces))
                        index += 1
                    } else if sub.trimmingCharacters(in: .whitespaces).isEmpty {
                        index += 1
                    } else {
                        break
                    }
                }
                if !block.isEmpty {
                    fields[key] = block.joined(separator: " ")
                }
            } else {
                fields[key] = stripQuotes(after)
                index += 1
            }
        }
        return (fields, rest)
    }

    private static func stripQuotes(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespaces)
        if trimmed.count >= 2,
           ((trimmed.hasPrefix("\"") && trimmed.hasSuffix("\""))
            || (trimmed.hasPrefix("'") && trimmed.hasSuffix("'"))) {
            return String(trimmed.dropFirst().dropLast())
        }
        return trimmed
    }

    private static func firstMarkdownHeading(in body: String) -> String? {
        for line in body.components(separatedBy: "\n") {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix("#") {
                let heading = trimmed.drop(while: { $0 == "#" }).trimmingCharacters(in: .whitespaces)
                if !heading.isEmpty { return heading }
            }
        }
        return nil
    }

    private static func firstParagraph(in body: String) -> String {
        var buffer: [String] = []
        for line in body.components(separatedBy: "\n") {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.isEmpty {
                if !buffer.isEmpty { break }
                continue
            }
            if trimmed.hasPrefix("#") || trimmed.hasPrefix("```") {
                if !buffer.isEmpty { break }
                continue
            }
            buffer.append(trimmed)
        }
        return buffer.joined(separator: " ")
    }

    private static func collapseSingleLine(_ raw: String, maxLength: Int) -> String {
        let collapsed = raw
            .replacingOccurrences(of: "\n", with: " ")
            .replacingOccurrences(of: "\r", with: " ")
            .split(whereSeparator: { $0.isWhitespace })
            .joined(separator: " ")
        if collapsed.count <= maxLength { return collapsed }
        return String(collapsed.prefix(maxLength))
    }

    private static func firstNonEmpty(_ candidates: [String?]) -> String {
        for candidate in candidates {
            if let value = candidate?.trimmingCharacters(in: .whitespacesAndNewlines), !value.isEmpty {
                return value
            }
        }
        return ""
    }
}

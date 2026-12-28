import Foundation
import PDFKit

/// 端侧受控 Local MCP 白名单工具（MAC-15）。
///
/// **绝对红线**：客户端绝不开放任意 `bash/zsh` 命令执行或全盘任意路径静默读取。
/// 只有下面三个强类型工具，未知 `tool_name` 一律拒绝（fail-closed，`init(rawValue:)` 返回 nil）。
/// 本文件不包含任何 Shell / Process API。
public enum LocalDeviceTool: String, CaseIterable, Codable, Sendable {
    case localFolderListAndGrep = "local_folder_list_and_grep"
    case localVisionOCRExtract = "local_vision_ocr_extract"
    case localDocxExportWithTemplate = "local_docx_export_with_template"

    /// 界面展示名（审批条 / 运行日志用）。
    public var displayName: String {
        switch self {
        case .localFolderListAndGrep: return "本地目录检索"
        case .localVisionOCRExtract: return "本机 OCR 文字提取"
        case .localDocxExportWithTemplate: return "本机模板导出 Word"
        }
    }
}

/// 一次本机白名单工具请求：只承载编译期枚举内的工具与参数对象。
public struct LocalDeviceToolRequest: Equatable, Sendable {
    public let callId: String
    public let tool: LocalDeviceTool
    public let args: [String: JSONValue]
    public let requiresApproval: Bool

    /// 构造并校验：`callId` 非空、`toolName` 必须命中 `LocalDeviceTool` 白名单，否则返回 nil。
    public init?(callId: String, toolName: String, args: [String: JSONValue], requiresApproval: Bool = true) {
        guard !callId.isEmpty, let tool = LocalDeviceTool(rawValue: toolName) else { return nil }
        self.callId = callId; self.tool = tool; self.args = args; self.requiresApproval = requiresApproval
    }

    /// 从 SSE `device_tool_call` 帧解析：未知工具 / 缺 `call_id` / 缺 `tool_name` → nil（fail-closed）。
    /// `requires_approval` 始终按 true 处理（客户端强制弹确认条，不因服务端字段跳过）。
    public init?(event: AgentStreamEvent) {
        guard let callId = event.callId, !callId.isEmpty, let toolName = event.toolName,
              let tool = LocalDeviceTool(rawValue: toolName) else { return nil }
        self.callId = callId; self.tool = tool; self.args = event.toolArgs ?? [:]; self.requiresApproval = true
    }

    /// 给审批条的一句话操作摘要（不展示绝对路径）。
    public var operationSummary: String {
        switch tool {
        case .localFolderListAndGrep:
            let subpath = args["subpath"]?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            let target = subpath.isEmpty ? "本机参考目录" : "「\(subpath)」"
            let keyword = args["keyword"]?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            return keyword.isEmpty ? "列出\(target)内的文件" : "在\(target)内检索关键词「\(keyword)」"
        case .localVisionOCRExtract:
            let path = args["path"]?.stringValue ?? ""
            return "识别「\(path)」第 \(args["page"]?.intValue ?? 1) 页文字"
        case .localDocxExportWithTemplate:
            let template = args["template_path"]?.stringValue ?? ""
            let output = args["output_path"]?.stringValue ?? ""
            return "套用模板「\(template)」导出到「\(output)」"
        }
    }
}

/// 本机工具结果；`FachuanJSON.encoder()` 编码后的 JSON 可直接 POST 到
/// `{base}/agent/device-tool-results/{callId}`（字段 snake_case）。
public struct LocalDeviceToolResult: Equatable, Codable, Sendable {
    public enum Status: String, Codable, Sendable { case ok, error, denied }

    public let callId: String
    public let toolName: String
    public let status: Status
    public let output: String
    public let durationMs: Int

    /// `output` 在构造时统一过 `ToolRedaction` + 截断（保证任何回执都不超上限）。
    public init(callId: String, toolName: String, status: Status, output: String, durationMs: Int) {
        self.callId = callId; self.toolName = toolName; self.status = status
        self.output = LocalDeviceToolExecutor.boundedOutput(output); self.durationMs = max(0, durationMs)
    }

    public func encodedJSON() throws -> Data { try FachuanJSON.encoder().encode(self) }
}

public enum LocalDeviceToolExecutionError: Error, Equatable, Sendable, LocalizedError {
    case invalidArguments(String)
    case pathOutsideRoot
    case symbolicLinkRejected
    case readFailed(String)
    case writeFailed(String)

    public var errorDescription: String? {
        switch self {
        case .invalidArguments(let message): return message
        case .pathOutsideRoot: return "路径越出已授权的本机参考目录（已拒绝）"
        case .symbolicLinkRejected: return "不跟随符号链接（已拒绝）"
        case .readFailed(let message): return message
        case .writeFailed(let message): return message
        }
    }
}

/// 用户显式授权的本机参考目录作用域：工具只能访问该目录内的普通文件（不跟符号链接、拒绝穿越）。
public struct LocalDeviceToolScope: Equatable, Sendable {
    public let rootURL: URL
    public let displayName: String

    public init(rootURL: URL, displayName: String? = nil) {
        self.rootURL = rootURL.standardizedFileURL
        let trimmed = displayName?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        self.displayName = trimmed.isEmpty ? rootURL.lastPathComponent : trimmed
    }

    #if os(macOS)
    /// 从 App 层持久化的 Security-Scoped Bookmark 还原参考目录（种子接口）。
    /// 调用方在调用 `LocalDeviceToolExecutor.execute` 期间需 `startAccessingSecurityScopedResource()`
    /// 并在结束后 `stopAccessingSecurityScopedResource()`。
    public init(bookmarkData: Data, displayName: String? = nil) throws {
        var isStale = false
        let url = try URL(
            resolvingBookmarkData: bookmarkData, options: [.withSecurityScope],
            relativeTo: nil, bookmarkDataIsStale: &isStale
        )
        _ = isStale
        self.init(rootURL: url, displayName: displayName)
    }
    #endif
}

/// 三个白名单工具的执行器（全部限定在 `LocalDeviceToolScope.rootURL` 内）。
public enum LocalDeviceToolExecutor {
    /// 单次输出字符上限，与后端 `device_tool_api.MAX_OUTPUT_CHARS` 同值。
    public static let maxOutputCharacters = 4000
    public static let truncationMarker = "…[已截断]"
    private static let maxGrepFileBytes = 2 * 1024 * 1024
    private static let maxVisitedEntries = 20_000
    private static let textExtensions: Set<String> = [
        "txt", "md", "markdown", "csv", "tsv", "json", "xml", "html", "htm", "rtf", "log", "yaml", "yml",
    ]

    // MARK: - 输出脱敏与截断

    /// 脱敏（凭据/号码）并截断到 `limit`（含截断标记）。
    public static func boundedOutput(_ raw: String, limit: Int = maxOutputCharacters) -> String {
        let redacted = ToolRedaction.redactText(raw)
        let cap = max(limit, truncationMarker.count)
        guard redacted.count > cap else { return redacted }
        return String(redacted.prefix(cap - truncationMarker.count)) + truncationMarker
    }

    /// 律师拒绝 / 隐私锁拦截时的 `denied` 结果。
    public static func deniedResult(
        for request: LocalDeviceToolRequest,
        reason: String = "律师已拒绝本次本地工具执行"
    ) -> LocalDeviceToolResult {
        LocalDeviceToolResult(
            callId: request.callId, toolName: request.tool.rawValue, status: .denied, output: reason, durationMs: 0
        )
    }

    // MARK: - 路径边界（拒绝穿越 / 拒绝符号链接）

    /// 把模型给的相对路径解析到已授权目录内；任何越界、绝对路径、`..`、符号链接一律抛错。
    public static func containedURL(
        relativePath: String, in scope: LocalDeviceToolScope, allowRoot: Bool
    ) throws -> URL {
        let trimmed = relativePath.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty {
            guard allowRoot else { throw LocalDeviceToolExecutionError.invalidArguments("路径不能为空") }
            return scope.rootURL
        }
        guard !trimmed.hasPrefix("/"), !trimmed.hasPrefix("~"), !trimmed.contains("\\") else {
            throw LocalDeviceToolExecutionError.pathOutsideRoot
        }
        guard !trimmed.unicodeScalars.contains(where: { $0.value < 0x20 || $0.value == 0x7F }) else {
            throw LocalDeviceToolExecutionError.invalidArguments("路径包含非法控制字符")
        }
        let components = trimmed.split(separator: "/", omittingEmptySubsequences: true).map(String.init)
        guard !components.isEmpty, components.allSatisfy({ $0 != "." && $0 != ".." }) else {
            throw LocalDeviceToolExecutionError.pathOutsideRoot
        }
        var candidate = scope.rootURL
        for component in components {
            candidate.appendPathComponent(component)
            // destinationOfSymbolicLink 走 readlink：悬空符号链接也能命中（fileExists 会跟随链接漏判）。
            if (try? FileManager.default.destinationOfSymbolicLink(atPath: candidate.path)) != nil {
                throw LocalDeviceToolExecutionError.symbolicLinkRejected
            }
        }
        let rootPath = scope.rootURL.standardizedFileURL.path
        let candidatePath = candidate.standardizedFileURL.path
        guard candidatePath == rootPath || candidatePath.hasPrefix(rootPath + "/") else {
            throw LocalDeviceToolExecutionError.pathOutsideRoot
        }
        let resolvedRoot = scope.rootURL.resolvingSymlinksInPath().path
        let resolvedCandidate = candidate.resolvingSymlinksInPath().path
        guard resolvedCandidate == resolvedRoot || resolvedCandidate.hasPrefix(resolvedRoot + "/") else {
            throw LocalDeviceToolExecutionError.pathOutsideRoot
        }
        return candidate
    }

    // MARK: - 执行入口

    /// 在已授权目录内执行一次白名单工具。失败用 `status = .error` 返回，不抛异常。
    public static func execute(
        _ request: LocalDeviceToolRequest, in scope: LocalDeviceToolScope
    ) async -> LocalDeviceToolResult {
        let started = Date()
        do {
            let output: String
            switch request.tool {
            case .localFolderListAndGrep: output = try folderListAndGrep(args: request.args, scope: scope)
            case .localVisionOCRExtract: output = try await visionOCRExtract(args: request.args, scope: scope)
            case .localDocxExportWithTemplate: output = try docxExportWithTemplate(args: request.args, scope: scope)
            }
            return result(request, status: .ok, output: output, started: started)
        } catch let error as LocalDeviceToolExecutionError {
            return result(request, status: .error, output: error.errorDescription ?? "本地工具执行失败", started: started)
        } catch is CancellationError {
            return result(request, status: .error, output: "执行已取消", started: started)
        } catch {
            return result(request, status: .error, output: "本地工具执行失败：\(error.localizedDescription)", started: started)
        }
    }

    private static func result(
        _ request: LocalDeviceToolRequest, status: LocalDeviceToolResult.Status, output: String, started: Date
    ) -> LocalDeviceToolResult {
        let elapsed = max(0, Int((Date().timeIntervalSince(started) * 1000).rounded()))
        return LocalDeviceToolResult(
            callId: request.callId, toolName: request.tool.rawValue, status: status, output: output, durationMs: elapsed
        )
    }

    // MARK: - local_folder_list_and_grep

    private static func folderListAndGrep(args: [String: JSONValue], scope: LocalDeviceToolScope) throws -> String {
        let subpath = args["subpath"]?.stringValue ?? ""
        let keyword = (args["keyword"]?.stringValue ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let maxResults = min(max(args["max_results"]?.intValue ?? 50, 1), 200)
        let target = try containedURL(relativePath: subpath, in: scope, allowRoot: true)
        var isDirectory: ObjCBool = false
        guard FileManager.default.fileExists(atPath: target.path, isDirectory: &isDirectory), isDirectory.boolValue else {
            throw LocalDeviceToolExecutionError.invalidArguments("目标不是已授权目录内的有效文件夹")
        }
        let keys: [URLResourceKey] = [.isSymbolicLinkKey, .isDirectoryKey, .isRegularFileKey, .fileSizeKey]
        guard let enumerator = FileManager.default.enumerator(
            at: target, includingPropertiesForKeys: keys, options: [.skipsHiddenFiles, .skipsPackageDescendants]
        ) else {
            throw LocalDeviceToolExecutionError.readFailed("无法列出目录")
        }
        let rootPrefix = scope.rootURL.resolvingSymlinksInPath().path + "/"
        var lines: [String] = []
        var visited = 0
        var truncated = false
        while let item = enumerator.nextObject() {
            guard let url = item as? URL else { continue }
            visited += 1
            if visited > maxVisitedEntries { truncated = true; break }
            let values = try? url.resourceValues(forKeys: Set(keys))
            if values?.isSymbolicLink == true {
                enumerator.skipDescendants()
                continue
            }
            guard values?.isRegularFile == true else { continue }
            let standardized = url.resolvingSymlinksInPath().standardizedFileURL
            guard standardized.path.hasPrefix(rootPrefix) else { continue }
            let relative = String(standardized.path.dropFirst(rootPrefix.count))
            if keyword.isEmpty {
                lines.append("\(relative)\t\(values?.fileSize ?? 0) 字节")
            } else if textExtensions.contains(url.pathExtension.lowercased()) {
                lines.append(contentsOf: grepLines(url: url, keyword: keyword, relativePath: relative))
            }
            if lines.count >= maxResults { truncated = true; break }
        }
        if lines.isEmpty { return keyword.isEmpty ? "（目录为空）" : "未找到匹配：\(keyword)" }
        let body = lines.prefix(maxResults).joined(separator: "\n")
        return truncated ? body + "\n…[结果已截断]" : body
    }

    private static func grepLines(url: URL, keyword: String, relativePath: String) -> [String] {
        guard let handle = try? FileHandle(forReadingFrom: url) else { return [] }
        defer { try? handle.close() }
        let data = (try? handle.read(upToCount: maxGrepFileBytes)) ?? Data()
        guard !data.isEmpty, let text = String(data: data, encoding: .utf8) else { return [] }
        var hits: [String] = []
        for (index, line) in text.components(separatedBy: .newlines).enumerated() where line.localizedCaseInsensitiveContains(keyword) {
            let snippet = String(line.trimmingCharacters(in: .whitespaces).prefix(160))
            hits.append("\(relativePath):\(index + 1): \(snippet)")
            if hits.count >= 10 { break }
        }
        return hits
    }

    // MARK: - local_vision_ocr_extract

    private static func visionOCRExtract(args: [String: JSONValue], scope: LocalDeviceToolScope) async throws -> String {
        guard let rawPath = args["path"]?.stringValue,
              !rawPath.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw LocalDeviceToolExecutionError.invalidArguments("缺少 path（PDF 相对路径）")
        }
        let page = args["page"]?.intValue ?? 1
        guard page >= 1, page <= 10_000 else { throw LocalDeviceToolExecutionError.invalidArguments("page 必须是不小于 1 的页码") }
        let url = try containedURL(relativePath: rawPath, in: scope, allowRoot: false)
        guard url.pathExtension.lowercased() == "pdf" else { throw LocalDeviceToolExecutionError.invalidArguments("仅支持 .pdf 文件") }
        guard let values = try? url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey]),
              values.isRegularFile == true, values.isSymbolicLink != true else {
            throw LocalDeviceToolExecutionError.readFailed("PDF 文件不存在或不是普通文件")
        }
        guard let data = try? Data(contentsOf: url, options: [.mappedIfSafe]) else { throw LocalDeviceToolExecutionError.readFailed("无法读取 PDF 文件") }
        guard let document = PDFDocument(data: data) else { throw LocalDeviceToolExecutionError.readFailed("不是有效的 PDF 文件") }
        guard !document.isLocked else { throw LocalDeviceToolExecutionError.readFailed("PDF 已加密，无法在本机提取文字") }
        guard page <= document.pageCount else {
            throw LocalDeviceToolExecutionError.invalidArguments("页码超出范围（共 \(document.pageCount) 页）")
        }
        let text = try await DocumentTextExtractor.recognizePage(pdfData: data, pageIndex: page - 1)
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "第 \(page) 页未识别到文字" : "--- 第 \(page) 页 ---\n\(trimmed)"
    }

    // MARK: - local_docx_export_with_template

    private static func docxExportWithTemplate(args: [String: JSONValue], scope: LocalDeviceToolScope) throws -> String {
        guard let templatePath = args["template_path"]?.stringValue,
              let outputPath = args["output_path"]?.stringValue else {
            throw LocalDeviceToolExecutionError.invalidArguments("缺少 template_path 或 output_path")
        }
        guard let paragraphs = stringArray(args["paragraphs"]), !paragraphs.isEmpty else {
            throw LocalDeviceToolExecutionError.invalidArguments("paragraphs 必须是非空字符串数组")
        }
        let title = args["title"]?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let date = args["date"]?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let templateURL = try containedURL(relativePath: templatePath, in: scope, allowRoot: false)
        guard templateURL.pathExtension.lowercased() == "docx" else { throw LocalDeviceToolExecutionError.invalidArguments("模板必须是 .docx 文件") }
        let outputURL = try containedURL(relativePath: outputPath, in: scope, allowRoot: false)
        guard outputURL.pathExtension.lowercased() == "docx" else { throw LocalDeviceToolExecutionError.invalidArguments("导出路径必须以 .docx 结尾") }
        guard templateURL.standardizedFileURL != outputURL.standardizedFileURL else {
            throw LocalDeviceToolExecutionError.invalidArguments("导出路径不能覆盖模板自身")
        }
        guard let templateData = try? Data(contentsOf: templateURL) else { throw LocalDeviceToolExecutionError.readFailed("无法读取模板文件") }
        let entries: [String: Data]
        do { entries = try DocxTrackChangesExporter.archiveEntries(templateData) } catch {
            throw LocalDeviceToolExecutionError.readFailed("模板不是有效的 .docx 文件")
        }
        guard let documentData = entries["word/document.xml"],
              let documentXML = String(data: documentData, encoding: .utf8) else {
            throw LocalDeviceToolExecutionError.readFailed("模板缺少 word/document.xml")
        }
        let generated = generatedParagraphsXML(title: title, paragraphs: paragraphs, date: date)
        guard let updatedXML = insertContent(into: documentXML, generated: generated) else {
            throw LocalDeviceToolExecutionError.readFailed("模板正文结构无法写入")
        }
        var updatedEntries = entries
        updatedEntries["word/document.xml"] = Data(updatedXML.utf8)
        let zipData = try storedZip(updatedEntries)
        do {
            try FileManager.default.createDirectory(at: outputURL.deletingLastPathComponent(), withIntermediateDirectories: true)
            try zipData.write(to: outputURL, options: .atomic)
        } catch {
            throw LocalDeviceToolExecutionError.writeFailed("无法写入导出文件")
        }
        return "已导出：\(outputURL.lastPathComponent)（\(zipData.count) 字节）"
    }

    private static func stringArray(_ value: JSONValue?) -> [String]? {
        guard let raw = value?.arrayValue else { return nil }
        let items = raw.compactMap(\.stringValue)
        return items.count == raw.count ? items : nil
    }

    private static func generatedParagraphsXML(title: String, paragraphs: [String], date: String) -> String {
        var xml = ""
        if !title.isEmpty {
            xml += "<w:p><w:pPr><w:jc w:val=\"center\"/></w:pPr><w:r><w:rPr><w:b/></w:rPr>"
                + "<w:t xml:space=\"preserve\">\(escapeXML(title))</w:t></w:r></w:p>"
        }
        for paragraph in paragraphs {
            for line in paragraph.components(separatedBy: "\n") {
                xml += "<w:p><w:r><w:t xml:space=\"preserve\">\(escapeXML(line))</w:t></w:r></w:p>"
            }
        }
        if !date.isEmpty {
            xml += "<w:p><w:pPr><w:jc w:val=\"right\"/></w:pPr>"
                + "<w:r><w:t xml:space=\"preserve\">\(escapeXML(date))</w:t></w:r></w:p>"
        }
        return xml
    }

    /// 模板含 `{{FACHUAN_CONTENT}}` 占位段落 → 整段替换；否则插入到 `<w:sectPr` / `</w:body>` 之前。
    private static func insertContent(into documentXML: String, generated: String) -> String? {
        let ns = documentXML as NSString
        if let range = placeholderParagraphRange(in: ns) {
            return ns.replacingCharacters(in: range, with: generated)
        }
        if let range = documentXML.range(of: "<w:sectPr", options: .backwards) {
            return String(documentXML[..<range.lowerBound]) + generated + String(documentXML[range.lowerBound...])
        }
        if let range = documentXML.range(of: "</w:body>", options: .backwards) {
            return String(documentXML[..<range.lowerBound]) + generated + String(documentXML[range.lowerBound...])
        }
        return nil
    }

    private static func placeholderParagraphRange(in xml: NSString) -> NSRange? {
        let token = "{{FACHUAN_CONTENT}}"
        guard xml.range(of: token).location != NSNotFound else { return nil }
        var cursor = 0
        while cursor < xml.length {
            let open = xml.range(of: "<w:p", range: NSRange(location: cursor, length: xml.length - cursor))
            if open.location == NSNotFound { return nil }
            let after = open.location + open.length
            guard after < xml.length else { return nil }
            let next = xml.character(at: after)
            let isParagraphTag = next == 0x3E || next == 0x20 || next == 0x09 || next == 0x0A || next == 0x0D
            if !isParagraphTag { cursor = after; continue }
            let close = xml.range(of: "</w:p>", range: NSRange(location: after, length: xml.length - after))
            if close.location == NSNotFound { return nil }
            let block = NSRange(location: open.location, length: close.location + close.length - open.location)
            if xml.range(of: token, options: [], range: block).location != NSNotFound { return block }
            cursor = block.location + block.length
        }
        return nil
    }

    private static func escapeXML(_ text: String) -> String {
        var output = ""
        for scalar in text.unicodeScalars {
            let value = scalar.value
            let legal = value == 0x09 || value == 0x0A || value == 0x0D || (value >= 0x20 && value <= 0xD7FF)
                || (value >= 0xE000 && value <= 0xFFFD) || value >= 0x10000
            guard legal else { continue }
            switch value {
            case 38: output += "&amp;"
            case 60: output += "&lt;"
            case 62: output += "&gt;"
            case 34: output += "&quot;"
            case 39: output += "&apos;"
            default: output.unicodeScalars.append(scalar)
            }
        }
        return output
    }

    // MARK: - 最小 ZIP 写出（STORE；模板读取走 DocxTrackChangesExporter.archiveEntries）

    private static let crcTable: [UInt32] = (0..<256).map { index in
        var value = UInt32(index)
        for _ in 0..<8 { value = (value & 1) == 1 ? (0xEDB8_8320 ^ (value >> 1)) : (value >> 1) }
        return value
    }

    private static func crc32(_ data: Data) -> UInt32 {
        var crc: UInt32 = 0xFFFF_FFFF
        for byte in data { crc = crcTable[Int((crc ^ UInt32(byte)) & 0xFF)] ^ (crc >> 8) }
        return crc ^ 0xFFFF_FFFF
    }

    private static func appendLE16(_ values: [UInt16], to data: inout Data) {
        for value in values { var little = value.littleEndian; withUnsafeBytes(of: &little) { data.append(contentsOf: $0) } }
    }

    private static func appendLE32(_ values: [UInt32], to data: inout Data) {
        for value in values { var little = value.littleEndian; withUnsafeBytes(of: &little) { data.append(contentsOf: $0) } }
    }

    private static func storedZip(_ entries: [String: Data]) throws -> Data {
        let ordered = entries.filter { !$0.key.hasSuffix("/") }
            .sorted { lhs, rhs in
                if lhs.key == "[Content_Types].xml" { return rhs.key != "[Content_Types].xml" }
                if rhs.key == "[Content_Types].xml" { return false }
                return lhs.key < rhs.key
            }
        guard ordered.count <= Int(UInt16.max) else {
            throw LocalDeviceToolExecutionError.writeFailed("模板部件数量过多")
        }
        var output = Data(), central = Data()
        for (name, data) in ordered {
            let nameBytes = Array(name.utf8)
            guard nameBytes.count <= Int(UInt16.max), data.count <= Int(UInt32.max) else {
                throw LocalDeviceToolExecutionError.writeFailed("模板部件过大")
            }
            let checksum = crc32(data), size = UInt32(data.count), offset = UInt32(output.count)
            appendLE32([0x0403_4B50], to: &output); appendLE16([20, 0x0800, 0, 0, 0], to: &output)
            appendLE32([checksum, size, size], to: &output); appendLE16([UInt16(nameBytes.count), 0], to: &output)
            output.append(contentsOf: nameBytes); output.append(contentsOf: data)
            appendLE32([0x0201_4B50], to: &central); appendLE16([20, 20, 0x0800, 0, 0, 0], to: &central)
            appendLE32([checksum, size, size], to: &central); appendLE16([UInt16(nameBytes.count), 0, 0, 0, 0], to: &central)
            appendLE32([0, offset], to: &central); central.append(contentsOf: nameBytes)
        }
        let centralOffset = UInt32(output.count)
        output.append(central)
        appendLE32([0x0605_4B50], to: &output); appendLE16([0, 0, UInt16(ordered.count), UInt16(ordered.count)], to: &output)
        appendLE32([UInt32(central.count), centralOffset], to: &output); appendLE16([0], to: &output)
        return output
    }
}

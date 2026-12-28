import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// MAC-15 端侧受控 Local MCP 执行桥测试：白名单枚举、请求解析、路径越界/符号链接拒绝、
/// 三个工具的真实执行、结果 JSON 编码与截断脱敏、隐私锁策略。
final class LocalDeviceToolBridgeTests: XCTestCase {
    private var tempRoot: URL!

    override func setUpWithError() throws {
        tempRoot = FileManager.default.temporaryDirectory
            .appendingPathComponent("fachuan-device-tool-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: tempRoot, withIntermediateDirectories: true)
    }

    override func tearDownWithError() throws {
        if let tempRoot, FileManager.default.fileExists(atPath: tempRoot.path) {
            try? FileManager.default.removeItem(at: tempRoot)
        }
    }

    private func write(_ text: String, to relativePath: String) throws -> URL {
        let url = tempRoot.appendingPathComponent(relativePath)
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data(text.utf8).write(to: url, options: .atomic)
        return url
    }

    private func makeScope() -> LocalDeviceToolScope {
        LocalDeviceToolScope(rootURL: tempRoot, displayName: "本机参考目录")
    }

    private func assertThrows(
        _ expression: @autoclosure () throws -> URL,
        expected: LocalDeviceToolExecutionError,
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        XCTAssertThrowsError(try expression(), file: file, line: line) { error in
            guard let typed = error as? LocalDeviceToolExecutionError else {
                XCTFail("unexpected error: \(error)", file: file, line: line)
                return
            }
            XCTAssertEqual(typed, expected, file: file, line: line)
        }
    }

    // MARK: - 白名单枚举与请求解析

    func testWhitelistEnumIsCompleteAndUnknownToolsFailClosed() {
        let rawValues = Set(LocalDeviceTool.allCases.map(\.rawValue))
        XCTAssertEqual(rawValues, [
            "local_folder_list_and_grep",
            "local_vision_ocr_extract",
            "local_docx_export_with_template",
        ])
        XCTAssertNil(LocalDeviceTool(rawValue: "bash"))
        XCTAssertNil(LocalDeviceTool(rawValue: "local_shell_exec"))
        XCTAssertNil(LocalDeviceToolRequest(callId: "c-1", toolName: "bash", args: ["command": .string("rm -rf")]))
        XCTAssertNil(LocalDeviceToolRequest(callId: "", toolName: "local_folder_list_and_grep", args: [:]))
        let parsed = LocalDeviceToolRequest(callId: "c-ok", toolName: "local_vision_ocr_extract", args: [:])
        XCTAssertEqual(parsed?.callId, "c-ok")
        XCTAssertEqual(parsed?.requiresApproval, true)
    }

    func testRequestParsesFromSSEEventAndRejectsUnknownTool() throws {
        let json = #"""
        {"type":"device_tool_call","call_id":"call-1","tool_name":"local_folder_list_and_grep","tool_args":{"subpath":"尽调材料","keyword":"股权"},"requires_approval":true,"run_id":"s-1:pi:1","agent":"pi"}
        """#
        let event = try FachuanJSON.decoder().decode(AgentStreamEvent.self, from: Data(json.utf8))
        let request = try XCTUnwrap(LocalDeviceToolRequest(event: event))
        XCTAssertEqual(request.callId, "call-1")
        XCTAssertEqual(request.tool, .localFolderListAndGrep)
        XCTAssertEqual(request.args["subpath"]?.stringValue, "尽调材料")
        XCTAssertEqual(request.args["keyword"]?.stringValue, "股权")
        XCTAssertTrue(request.requiresApproval)
        XCTAssertTrue(request.operationSummary.contains("股权"))

        let unknown = #"""
        {"type":"device_tool_call","call_id":"call-2","tool_name":"run_terminal","tool_args":{"cmd":"ls"},"requires_approval":true}
        """#
        let unknownEvent = try FachuanJSON.decoder().decode(AgentStreamEvent.self, from: Data(unknown.utf8))
        XCTAssertNil(LocalDeviceToolRequest(event: unknownEvent), "未知 tool_name 必须 fail-closed 拒绝")
    }

    // MARK: - 路径边界

    func testContainedURLRejectsTraversalAbsoluteAndSymlink() throws {
        let scope = makeScope()
        let outside = tempRoot.deletingLastPathComponent()
            .appendingPathComponent("fachuan-device-tool-outside-\(UUID().uuidString).txt")
        try Data("外部内容".utf8).write(to: outside, options: .atomic)
        defer { try? FileManager.default.removeItem(at: outside) }

        assertThrows(
            try LocalDeviceToolExecutor.containedURL(relativePath: "../outside.txt", in: scope, allowRoot: false),
            expected: .pathOutsideRoot
        )
        assertThrows(
            try LocalDeviceToolExecutor.containedURL(relativePath: "/etc/hosts", in: scope, allowRoot: false),
            expected: .pathOutsideRoot
        )
        assertThrows(
            try LocalDeviceToolExecutor.containedURL(relativePath: "", in: scope, allowRoot: false),
            expected: .invalidArguments("路径不能为空")
        )

        let link = tempRoot.appendingPathComponent("link.txt")
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: outside)
        assertThrows(
            try LocalDeviceToolExecutor.containedURL(relativePath: "link.txt", in: scope, allowRoot: false),
            expected: .symbolicLinkRejected
        )
        let resolved = try LocalDeviceToolExecutor.containedURL(relativePath: "尽调材料/示例合同.txt", in: scope, allowRoot: false)
        XCTAssertTrue(resolved.standardizedFileURL.path.hasPrefix(scope.rootURL.path + "/"))
    }

    // MARK: - 工具 1：目录列取与关键词检索

    func testFolderListAndGrepReturnsContainedMatchesAndSkipsSymlinks() async throws {
        _ = try write("示例甲公司股权转让协议\n第二行", to: "尽调材料/示例合同.txt")
        let outside = tempRoot.deletingLastPathComponent()
            .appendingPathComponent("fachuan-device-tool-secret-\(UUID().uuidString).txt")
        try Data("外部秘密 股权".utf8).write(to: outside, options: .atomic)
        defer { try? FileManager.default.removeItem(at: outside) }
        try FileManager.default.createSymbolicLink(
            at: tempRoot.appendingPathComponent("尽调材料/外链.txt"), withDestinationURL: outside
        )

        let request = try XCTUnwrap(LocalDeviceToolRequest(
            callId: "call-grep",
            toolName: "local_folder_list_and_grep",
            args: ["subpath": .string("尽调材料"), "keyword": .string("股权"), "max_results": .int(20)]
        ))
        let result = await LocalDeviceToolExecutor.execute(request, in: makeScope())

        XCTAssertEqual(result.status, .ok)
        XCTAssertEqual(result.callId, "call-grep")
        XCTAssertTrue(result.output.contains("尽调材料/示例合同.txt:1:"))
        XCTAssertTrue(result.output.contains("示例甲公司股权转让协议"))
        XCTAssertFalse(result.output.contains("外部秘密"), "符号链接指向根目录外的文件不得被读取")
        XCTAssertFalse(result.output.contains(tempRoot.path), "结果不得泄漏本机绝对路径")
    }

    // MARK: - 工具 2：本机 OCR（参数校验 / PDF 限制）

    func testVisionOCRRejectsNonPDFMissingFileAndInvalidPage() async throws {
        _ = try write("纯文本", to: "note.txt")
        let scope = makeScope()

        let nonPDF = try XCTUnwrap(LocalDeviceToolRequest(
            callId: "call-ocr-1",
            toolName: "local_vision_ocr_extract",
            args: ["path": .string("note.txt")]
        ))
        let nonPDFResult = await LocalDeviceToolExecutor.execute(nonPDF, in: scope)
        XCTAssertEqual(nonPDFResult.status, .error)
        XCTAssertTrue(nonPDFResult.output.contains(".pdf"))

        let badPage = try XCTUnwrap(LocalDeviceToolRequest(
            callId: "call-ocr-2",
            toolName: "local_vision_ocr_extract",
            args: ["path": .string("note.txt"), "page": .int(0)]
        ))
        let badPageResult = await LocalDeviceToolExecutor.execute(badPage, in: scope)
        XCTAssertEqual(badPageResult.status, .error)
        XCTAssertTrue(badPageResult.output.contains("page"))

        let missing = try XCTUnwrap(LocalDeviceToolRequest(
            callId: "call-ocr-3",
            toolName: "local_vision_ocr_extract",
            args: [:]
        ))
        let missingResult = await LocalDeviceToolExecutor.execute(missing, in: scope)
        XCTAssertEqual(missingResult.status, .error)
        XCTAssertTrue(missingResult.output.contains("path"))
    }

    // MARK: - 工具 3：套用本机模板导出 Word

    func testDocxExportWithTemplateWritesReadablePackage() async throws {
        let templateURL = tempRoot.appendingPathComponent("模板/律所红头模板.docx")
        try FileManager.default.createDirectory(at: templateURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        let templateData = try DocxTrackChangesExporter.export(originalDocx: nil, proposals: [])
        try templateData.write(to: templateURL, options: .atomic)

        let request = try XCTUnwrap(LocalDeviceToolRequest(
            callId: "call-docx",
            toolName: "local_docx_export_with_template",
            args: [
                "template_path": .string("模板/律所红头模板.docx"),
                "output_path": .string("导出/示例文书.docx"),
                "title": .string("民事起诉状"),
                "paragraphs": .array([.string("原告：示例甲公司"), .string("事实与理由：示例乙公司拖欠货款")]),
                "date": .string("2026年12月27日"),
            ]
        ))
        let result = await LocalDeviceToolExecutor.execute(request, in: makeScope())

        XCTAssertEqual(result.status, .ok, "导出失败：\(result.output)")
        XCTAssertTrue(result.output.contains("示例文书.docx"))

        let outputURL = tempRoot.appendingPathComponent("导出/示例文书.docx")
        let outputData = try Data(contentsOf: outputURL)
        let entries = try DocxTrackChangesExporter.archiveEntries(outputData)
        let documentData = try XCTUnwrap(entries["word/document.xml"])
        let documentXML = String(decoding: documentData, as: UTF8.self)
        XCTAssertTrue(documentXML.contains("民事起诉状"))
        XCTAssertTrue(documentXML.contains("示例甲公司"))
        XCTAssertTrue(documentXML.contains("2026年12月27日"))
        let templateRaw = try Data(contentsOf: templateURL)
        XCTAssertFalse(String(decoding: templateRaw, as: UTF8.self).contains("民事起诉状"))
    }

    // MARK: - 截断脱敏、结果编码与隐私锁策略

    func testOutputTruncationRedactsCredentialsAndCapsLength() {
        let long = String(repeating: "法", count: LocalDeviceToolExecutor.maxOutputCharacters + 500)
        let bounded = LocalDeviceToolExecutor.boundedOutput(long)
        XCTAssertEqual(bounded.count, LocalDeviceToolExecutor.maxOutputCharacters)
        XCTAssertTrue(bounded.hasSuffix(LocalDeviceToolExecutor.truncationMarker))

        let redacted = LocalDeviceToolExecutor.boundedOutput("密钥 sk-abcdefgh")
        XCTAssertTrue(redacted.contains(ToolRedaction.placeholder))
        XCTAssertFalse(redacted.contains("sk-abcdefgh"))

        let result = LocalDeviceToolResult(
            callId: "call-1", toolName: LocalDeviceTool.localFolderListAndGrep.rawValue,
            status: .ok, output: long, durationMs: 3
        )
        XCTAssertEqual(result.output.count, LocalDeviceToolExecutor.maxOutputCharacters)
    }

    func testResultStatusAndJSONEncodingUseSnakeCase() throws {
        let result = LocalDeviceToolResult(
            callId: "call-9",
            toolName: LocalDeviceTool.localDocxExportWithTemplate.rawValue,
            status: .denied,
            output: "律师已拒绝本次本地工具执行",
            durationMs: 12
        )
        let data = try result.encodedJSON()
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertEqual(object["call_id"] as? String, "call-9")
        XCTAssertEqual(object["tool_name"] as? String, "local_docx_export_with_template")
        XCTAssertEqual(object["status"] as? String, "denied")
        XCTAssertEqual(object["output"] as? String, "律师已拒绝本次本地工具执行")
        XCTAssertEqual(object["duration_ms"] as? Int, 12)
        XCTAssertNil(object["callId"])
        XCTAssertNil(LocalDeviceToolResult.Status(rawValue: "running"))

        let request = try XCTUnwrap(LocalDeviceToolRequest(
            callId: "call-9", toolName: "local_docx_export_with_template",
            args: ["template_path": .string("模板/红头.docx"), "output_path": .string("导出/文书.docx")]
        ))
        let denied = LocalDeviceToolExecutor.deniedResult(for: request)
        XCTAssertEqual(denied.status, .denied)
        XCTAssertEqual(denied.callId, "call-9")
    }

    func testApprovalPresentationAndPrivacyLockPolicy() throws {
        let folderRequest = try XCTUnwrap(LocalDeviceToolRequest(
            callId: "call-folder", toolName: "local_folder_list_and_grep",
            args: ["subpath": .string("尽调材料/财务"), "keyword": .string("股权")]
        ))
        let presentation = DeviceToolApprovalPresentation(
            request: folderRequest, scopeName: "本机参考目录", isPrivacyLocked: false
        )
        XCTAssertEqual(presentation.toolDisplayName, "本地目录检索")
        XCTAssertEqual(presentation.folderName, "本机参考目录 / 财务")
        XCTAssertTrue(presentation.summary.contains("股权"))
        XCTAssertTrue(presentation.isVisible)
        XCTAssertTrue(presentation.canAllow)

        let locked = DeviceToolApprovalPresentation(
            request: folderRequest, scopeName: "本机参考目录", isPrivacyLocked: true
        )
        XCTAssertFalse(locked.isVisible)
        XCTAssertFalse(locked.canAllow)
        XCTAssertFalse(DeviceToolApprovalPolicy.shouldShow(isPrivacyLocked: true))
        XCTAssertEqual(DeviceToolApprovalPolicy.resolvedDecision(.allowOnce, isPrivacyLocked: true), .deny)
        XCTAssertEqual(DeviceToolApprovalPolicy.resolvedDecision(.allowOnce, isPrivacyLocked: false), .allowOnce)

        let docxRequest = try XCTUnwrap(LocalDeviceToolRequest(
            callId: "call-docx", toolName: "local_docx_export_with_template",
            args: ["template_path": .string("模板/红头模板.docx"), "output_path": .string("导出/文书.docx")]
        ))
        let docxPresentation = DeviceToolApprovalPresentation(request: docxRequest, scopeName: "本机参考目录")
        XCTAssertEqual(docxPresentation.folderName, "本机参考目录 / 模板")
        XCTAssertTrue(docxPresentation.summary.contains("红头模板.docx"))
    }
}

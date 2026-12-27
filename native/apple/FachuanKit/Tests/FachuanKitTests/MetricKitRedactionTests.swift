import XCTest
@testable import FachuanKit

/// MAC-36：MetricKit 零隐私遥测依赖的 FachuanKit 脱敏原语回归。
///
/// `MetricKitRedactor` / `MetricKitObserver` 位于 `Apps/Shared`（FachuanBotTests 目标），
/// 这里钉住其复用的 `DiagnosticSchema` / `DiagnosticShapeScanner` / `DiagnosticRedaction` 契约：
/// 纯技术指标不误伤，路径 / 姓名 / 案号 / 异常 message 绝不泄露。
final class MetricKitRedactionTests: XCTestCase {
    func testTechnicalMetricValuesPassShapeScannerAndKeySchema() {
        let benignValues = [
            "27.75.1",
            "202612270200",
            "15.5",
            "arm64",
            "6A7B2A80-3F1C-4B2E-9A6D-0C1D2E3F4A5B",
            "4294967296",
            "420",
        ]
        for value in benignValues {
            let hits = DiagnosticShapeScanner.matchedPatternNames(in: value)
            XCTAssertTrue(hits.isEmpty, "纯技术指标不应误伤：\(value) → \(hits)")
        }
        // 遥测载荷的 camelCase 键名绝不可作为 DiagnosticSchema 键写入诊断日志（必须走独立结构化 Codable 载荷）。
        for rawKey in ["appVersion", "buildNumber", "osVersion", "hangDurationMs", "imageUUID"] {
            XCTAssertFalse(DiagnosticSchema.isValidKeyName(rawKey), "非小写标识符键名不得进入诊断白名单：\(rawKey)")
        }
        XCTAssertTrue(DiagnosticSchema.isValidKeyName("app_version"))
        XCTAssertTrue(DiagnosticSchema.isValidKeyName("hang_duration_ms"))
    }

    func testShapeScannerRejectsPathNameCaseAndExceptionLeaks() {
        let leaks: [(value: String, rule: String)] = [
            ("/Users/demo/Library/Caches/case.docx", "local_path"),
            ("（2024）沪0101民初0001号", "case_number"), // privacy-allow 虚构案号
            ("张三的 MacBook Pro", "device_name"),
            ("13800000000", "phone"), // privacy-allow 虚构手机号
            ("contact@example.test", "email"),
            (
                "Terminating app due to uncaught exception 'NSRangeException' at /Users/demo/app.swift",
                "local_path"
            ),
        ]
        for leak in leaks {
            let names = DiagnosticShapeScanner.matchedPatternNames(in: leak.value)
            XCTAssertTrue(names.contains(leak.rule), "\(leak.rule) 未命中：\(names)")
            XCTAssertFalse(names.joined().contains(leak.value), "规则名不得回显敏感原文")
        }
    }

    func testMetricKitDiagnosticEventOnlyAcceptsCountKeys() {
        let sanitized = DiagnosticRedaction.sanitize([
            "crashes": "1",
            "hangs": "2",
            "disk_write_exceptions": "0",
            "cpu_exceptions": "0",
            "frame_offsets": "123",
            "case_name": "虚构委托人",
            "path": "/Users/demo/case.docx",
            "message": "Terminating app due to uncaught exception: 虚构委托人 /Users/demo/case.docx",
        ], for: .metrickit_diagnostic_payload)
        XCTAssertEqual(sanitized.metadata["crashes"], "1")
        XCTAssertEqual(sanitized.metadata["hangs"], "2")
        XCTAssertEqual(sanitized.metadata["disk_write_exceptions"], "0")
        XCTAssertEqual(sanitized.metadata["cpu_exceptions"], "0")
        XCTAssertNil(sanitized.metadata["frame_offsets"])
        XCTAssertEqual(sanitized.metadata["case_name"], "[REDACTED]")
        XCTAssertEqual(sanitized.metadata["path"], "[REDACTED]")
        XCTAssertEqual(sanitized.metadata["message"], "[REDACTED]")
        XCTAssertEqual(sanitized.droppedKeys, 1)
        XCTAssertEqual(sanitized.redactedValues, 3)
        let serialized = sanitized.metadata.values.joined(separator: " ")
        XCTAssertFalse(serialized.contains("/Users/"))
        XCTAssertFalse(serialized.contains("虚构委托人"))
        XCTAssertFalse(serialized.contains("沪0101"))
    }

    func testStructuredMetricKitPreviewJSONIsShapeClean() throws {
        let payload: [String: Any] = [
            "kind": "hang",
            "appVersion": "27.75.1",
            "buildNumber": "202612270200",
            "osVersion": "15.5",
            "arch": "arm64",
            "hangDurationMs": 420,
            "frames": [
                ["imageUUID": "6A7B2A80-3F1C-4B2E-9A6D-0C1D2E3F4A5B", "offset": 123456]
            ],
        ]
        let data = try JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys])
        let json = String(decoding: data, as: UTF8.self)
        XCTAssertTrue(DiagnosticShapeScanner.matchedPatternNames(in: json).isEmpty)
        XCTAssertEqual(try DiagnosticRedaction.verifyNoResidualSensitiveContent(json), 0)

        // 若上游误把异常原因 / 文件路径拼进报文，导出终扫必须 fail-closed 阻断。
        let leaked = json.replacingOccurrences(of: "\"arm64\"", with: "\"arm64 /Users/demo/case.docx\"")
        XCTAssertThrowsError(try DiagnosticRedaction.verifyNoResidualSensitiveContent(leaked)) { error in
            guard case DiagnosticExportError.unsafeContent(let hits) = error else {
                return XCTFail("期望 .unsafeContent，实际：\(error)")
            }
            XCTAssertTrue(hits.contains("local_path"))
            XCTAssertFalse(hits.joined().contains("/Users/"))
        }
    }
}

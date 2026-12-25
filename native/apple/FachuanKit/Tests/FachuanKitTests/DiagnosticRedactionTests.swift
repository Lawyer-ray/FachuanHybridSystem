import XCTest
@testable import FachuanKit

final class DiagnosticRedactionTests: XCTestCase {
    func testRegistryIsClosedAndAllKeysAreValidIdentifiers() {
        XCTAssertEqual(DiagnosticEvent.allCases.count, 49)
        for event in DiagnosticEvent.allCases {
            for key in event.spec.keys.keys {
                XCTAssertTrue(DiagnosticSchema.isValidKeyName(key), "\(event.rawValue) 的键 \(key) 不合规")
            }
        }
        XCTAssertEqual(DiagnosticEvent(rawValue: "keychain_legacy_migration_failed"), .keychain_legacy_migration_failed)
        XCTAssertNil(DiagnosticEvent(rawValue: "login_attempt"))
    }

    func testUnknownKeysAreDroppedWithNameAndValue() {
        let result = DiagnosticRedaction.sanitize([
            "status": "200",
            "client_name": "虚构委托人",
            "case_no": "（2099）京0000民初00000号", // privacy-allow 虚构案号
            "subject": "租赁合同纠纷",
            "email": "nobody@example.test",
            "中文键": "不应出现",
        ], for: .api_http_error)
        XCTAssertEqual(result.metadata["status"], "200")
        XCTAssertNil(result.metadata["client_name"])
        XCTAssertNil(result.metadata["case_no"])
        XCTAssertNil(result.metadata["subject"])
        XCTAssertNil(result.metadata["email"])
        XCTAssertTrue(result.metadata.keys.allSatisfy { DiagnosticSchema.isValidKeyName($0) })
        XCTAssertEqual(result.droppedKeys, 5)
    }

    func testSensitiveKeysKeepRedactedPlaceholderAndInvalidValuesRedacted() {
        let result = DiagnosticRedaction.sanitize([
            "token": "eyJhbGciOiJIUzI1NiJ9.demoPayload.signature",
            "password": "demo-pass-fixture", // pragma: allowlist secret
            "message": "敏感案情正文",
            "auth_header": "Bearer abc123456",
            "status": "13800000000", // 非整数 → [REDACTED]
            "ms": "-5",              // 超出 0... 范围 → [REDACTED]
            "method": "PROPFIND",    // 不在允许方法表 → [REDACTED]
        ], for: .api_http_error)
        XCTAssertEqual(result.metadata["token"], "[REDACTED]")
        XCTAssertEqual(result.metadata["password"], "[REDACTED]")
        XCTAssertEqual(result.metadata["message"], "[REDACTED]")
        XCTAssertEqual(result.metadata["auth_header"], "[REDACTED]")
        XCTAssertEqual(result.metadata["status"], "[REDACTED]")
        XCTAssertEqual(result.metadata["ms"], "[REDACTED]")
        XCTAssertEqual(result.metadata["method"], "[REDACTED]")
    }

    func testValidValuesAreNotOverRedacted() {
        let result = DiagnosticRedaction.sanitize([
            "method": "POST", "status": "200", "ms": "123",
        ], for: .api_http_error)
        XCTAssertEqual(result.metadata, ["method": "POST", "status": "200", "ms": "123"])
        XCTAssertEqual(result.droppedKeys, 0)
        XCTAssertEqual(result.redactedValues, 0)
        XCTAssertEqual(result.shapeHits, 0)

        XCTAssertEqual(
            DiagnosticRedaction.sanitize(["on_device": "true"], for: .speech_dictation_started).metadata["on_device"],
            "true"
        )
        XCTAssertEqual(
            DiagnosticRedaction.sanitize(["shortcut": "option+space"], for: .global_hotkey_registered).metadata["shortcut"],
            "option+space"
        )
        XCTAssertEqual(
            DiagnosticRedaction.sanitize(["result": "cancelled"], for: .biometric_unlock_failed).metadata["result"],
            "cancelled"
        )
        XCTAssertEqual(
            DiagnosticRedaction.sanitize(["error_code": "-43"], for: .file_promise_write_failed).metadata,
            ["error_code": "-43"]
        )
        XCTAssertTrue(DiagnosticEvent.file_promise_missing_snapshot.spec.keys.isEmpty)
    }

    /// W25-01：Spotlight 隐私事件必须在封闭注册表里，且 index 事件只保留白名单键 `count`。
    func testSpotlightPrivacyEventsAreRegistered() {
        let events: [DiagnosticEvent] = [
            .spotlight_cleared, .spotlight_clear_failed, .spotlight_locked_masked,
            .spotlight_locked_mask_failed, .spotlight_legacy_index_cleared,
            .spotlight_legacy_clear_failed, .spotlight_state_reset,
        ]
        for event in events {
            XCTAssertEqual(event.spec.category, .ecosystem)
            XCTAssertTrue(event.spec.keys.isEmpty, "\(event.rawValue) 不应带元数据键")
        }
        XCTAssertEqual(
            DiagnosticRedaction.sanitize(["count": "3"], for: .spotlight_indexed).metadata,
            ["count": "3"]
        )
        XCTAssertEqual(
            DiagnosticRedaction.sanitize(["count": "2"], for: .spotlight_index_failed).metadata,
            ["count": "2"]
        )
        let unregistered = DiagnosticRedaction.sanitize(
            ["failed": "1", "delete_failed": "0", "total": "3"],
            for: .spotlight_index_failed
        )
        XCTAssertTrue(unregistered.metadata.isEmpty, "未注册键必须整条丢弃")
        XCTAssertEqual(unregistered.droppedKeys, 3)
    }

    /// W40-06：热键冲突 / 系统限制事件进入封闭注册表，且注册事件新增的布尔键被接受。
    func testHotKeyV2EventsAreRegistered() {
        let registered = DiagnosticRedaction.sanitize([
            "shortcut": "option+space",
            "symbolic_conflict": "true",
            "symbolic_probe_available": "false",
        ], for: .global_hotkey_registered)
        XCTAssertEqual(registered.metadata, [
            "shortcut": "option+space",
            "symbolic_conflict": "true",
            "symbolic_probe_available": "false",
        ])
        XCTAssertEqual(registered.droppedKeys, 0)

        let conflict = DiagnosticRedaction.sanitize([
            "shortcut": "option+space", "status": "-9878", "symbolic_conflict": "false",
        ], for: .global_hotkey_conflict)
        XCTAssertEqual(conflict.metadata, [
            "shortcut": "option+space", "status": "-9878", "symbolic_conflict": "false",
        ])

        let blocked = DiagnosticRedaction.sanitize(
            ["shortcut": "option+space", "os": "Version 15.0"],
            for: .global_hotkey_blocked_by_system
        )
        XCTAssertEqual(blocked.metadata, ["shortcut": "option+space"])
        XCTAssertEqual(blocked.droppedKeys, 1)
    }

    func testEntriesWithNoMetadataDropEverything() {
        let result = DiagnosticRedaction.sanitize(["status": "200", "count": "3"], for: .api_401_after_refresh)
        XCTAssertTrue(result.metadata.isEmpty)
        XCTAssertEqual(result.droppedKeys, 2)
    }

    func testFinalScanThrowsWithRuleNamesOnly() {
        let dirty = #"{"path":"/Users/demo/Desktop/虚构.docx","note":"联系 13800000000","auth":"Bearer demo-not-a-real-token"}"#
        XCTAssertThrowsError(try DiagnosticRedaction.verifyNoResidualSensitiveContent(dirty)) { error in
            guard case DiagnosticExportError.unsafeContent(let hits) = error else {
                return XCTFail("期望 .unsafeContent，实际：\(error)")
            }
            XCTAssertTrue(hits.contains("local_path"))
            XCTAssertTrue(hits.contains("phone"))
            XCTAssertTrue(hits.contains("bearer"))
            XCTAssertFalse(hits.joined().contains("13800000000")) // privacy-allow 虚构手机号
            XCTAssertFalse(hits.joined().contains("/Users/"))
        }
        XCTAssertEqual(try DiagnosticRedaction.verifyNoResidualSensitiveContent(#"{"ok":true}"#), 0)
    }

    func testExportJSONAddsHeaderAndReSanitizesBypassPath() throws {
        let store = DiagnosticLogStore(capacity: 20)
        FachuanLog.record(.keychain_dp_fallback_missing_entitlement, level: .warning, store: store)
        FachuanLog.record(.api_http_error, level: .warning, metadata: [
            "method": "GET", "status": "500", "ms": "12",
            "case_no": "（2099）京0000民初00000号", // privacy-allow 虚构案号
        ], store: store)
        // 绕过 record 直接 append：append 闸仍按事件注册表重建消毒。
        let forged = DiagnosticLogEntry(
            id: UUID(),
            timestamp: Date(),
            level: .info,
            event: .api_http_error,
            sanitizedMetadata: ["status": "200", "client_name": "虚构委托人", "token": "leak-me"]
        )
        store.append(forged)

        let data = try store.exportJSON(appVersion: "1.2.0", platform: "macOS")
        let text = String(decoding: data, as: UTF8.self)
        XCTAssertFalse(text.contains("（2099）京0000民初00000号")) // privacy-allow 虚构案号
        XCTAssertFalse(text.contains("虚构委托人"))
        XCTAssertFalse(text.contains("leak-me"))
        XCTAssertFalse(text.contains("client_name"))
        // 40 字符的纯小写事件码不能被 long_random 终扫误伤。
        XCTAssertTrue(text.contains("keychain_dp_fallback_missing_entitlement"))

        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertEqual(object["schemaVersion"] as? Int, 2)
        XCTAssertEqual(object["redactionPolicyVersion"] as? Int, 2)
        XCTAssertEqual(object["entryCount"] as? Int, 3)
        XCTAssertEqual(object["finalScanHits"] as? Int, 0)
        XCTAssertEqual(object["droppedUnknownKeyCount"] as? Int, 2)
        XCTAssertGreaterThanOrEqual(object["redactionHitCount"] as? Int ?? 0, 1)
        XCTAssertNotNil(object["entries"])
    }

    /// W20-04 补口 ②：DiagnosticLogEntry.sanitize 的四个漏网值（caseNumber/mobile/apiBase/deviceName）
    /// 必须在「闸 1 键白名单」与「值形态扫描 + 闸 3 终扫」两层都被堵住。
    func testValueShapeScannerCoversW2004LeakMatrix() throws {
        let samples: [(key: String, value: String, rule: String)] = [
            ("caseNumber", "（2024）沪0101民初0001号", "case_number"), // privacy-allow 虚构案号
            ("mobile", "13800000000", "phone"), // privacy-allow 虚构手机号
            ("apiBase", "http://192.168.100.50:8000", "private_ip"),
            ("deviceName", "张三的 MacBook Pro", "device_name"),
        ]

        // 闸 1：未注册键（含值）整条丢弃，不因为键名不在黑名单而放行。
        let raw = Dictionary(uniqueKeysWithValues: samples.map { ($0.key, $0.value) })
        let result = DiagnosticRedaction.sanitize(raw, for: .api_http_error)
        XCTAssertTrue(result.metadata.isEmpty, "四个未注册键必须全部丢弃：\(result.metadata)")
        XCTAssertEqual(result.droppedKeys, samples.count)
        for sample in samples {
            XCTAssertFalse(result.metadata.values.contains(sample.value))
            XCTAssertFalse(result.metadata.keys.contains(sample.key))
        }

        // 值形态扫描本身必须命中（即使将来某个事件白名单放行同值也会被 [REDACTED]/终扫拦住）。
        for sample in samples {
            let hits = DiagnosticShapeScanner.matchedPatternNames(in: sample.value)
            XCTAssertTrue(hits.contains(sample.rule), "\(sample.key)=\(sample.value) 应命中 \(sample.rule)，实际 \(hits)")
            XCTAssertFalse(hits.joined().contains(sample.value), "规则名不得回显命中原文")
        }
        // 案号：全角/半角括号都命中，且不叠加其它规则。
        XCTAssertEqual(DiagnosticShapeScanner.matchedPatternNames(in: "（2024）沪0101民初0001号"), ["case_number"]) // privacy-allow 虚构案号
        XCTAssertEqual(DiagnosticShapeScanner.matchedPatternNames(in: "(2024)沪0101民初0001号"), ["case_number"]) // privacy-allow 虚构案号
        XCTAssertEqual(DiagnosticShapeScanner.matchedPatternNames(in: "13800000000"), ["phone"]) // privacy-allow 虚构手机号
        // 内网 IP：10/8、172.16/12、192.168/16 三个私网段全命中；公网/相邻网段不误伤。
        for ip in ["10.0.0.8", "172.16.5.9", "172.31.250.1", "192.168.100.50"] {
            XCTAssertEqual(DiagnosticShapeScanner.matchedPatternNames(in: ip), ["private_ip"], "私网 IP \(ip) 应命中 private_ip")
        }
        for ip in ["172.32.0.1", "192.169.0.1", "8.8.8.8"] {
            XCTAssertTrue(DiagnosticShapeScanner.matchedPatternNames(in: ip).isEmpty, "公网 IP 不应误伤：\(ip)")
        }
        // 设备名：中文名（≥2 字、非泛指短语）+ 的/空格 + 品牌机型命中；
        // W24-12 审查：裸「电脑」去掉后「我的电脑」「当事人的电脑」「新买的电脑」不误伤，纯型号/泛指短语也不命中。
        for device in ["张三的 MacBook Pro", "李四 iPhone", "欧阳娜娜的 MacBook Air", "张三的 Windows 电脑"] {
            XCTAssertEqual(DiagnosticShapeScanner.matchedPatternNames(in: device), ["device_name"], "设备名应命中：\(device)")
        }
        for benignDevice in [
            "MacBook Pro", "我的电脑", "当事人的电脑", "新买的电脑", "我的 MacBook Pro", "这台 MacBook", "笔记本电脑", "张三的电脑",
        ] {
            XCTAssertTrue(DiagnosticShapeScanner.matchedPatternNames(in: benignDevice).isEmpty, "设备名误伤：\(benignDevice) → \(DiagnosticShapeScanner.matchedPatternNames(in: benignDevice))")
        }
        // URL：大小写 scheme 都命中；apiBase 同时命中 private_ip + url 也算堵住。
        XCTAssertTrue(DiagnosticShapeScanner.matchedPatternNames(in: "http://192.168.100.50:8000").contains("private_ip"))
        XCTAssertTrue(DiagnosticShapeScanner.matchedPatternNames(in: "http://192.168.100.50:8000").contains("url"))
        XCTAssertEqual(DiagnosticShapeScanner.matchedPatternNames(in: "https://app.xlaw.top/api/v1"), ["url"])
        XCTAssertEqual(DiagnosticShapeScanner.matchedPatternNames(in: "HTTPS://case.example.test/doc"), ["url"])

        // 闸 3：即使绕过白名单把值写进最终 JSON，编码后终扫也必须 fail-closed。
        for sample in samples {
            let json = "{\"note\":\"\(sample.value)\"}"
            XCTAssertThrowsError(try DiagnosticRedaction.verifyNoResidualSensitiveContent(json)) { error in
                guard case DiagnosticExportError.unsafeContent(let hits) = error else {
                    return XCTFail("期望 .unsafeContent，实际：\(error)")
                }
                XCTAssertTrue(hits.contains(sample.rule), "\(sample.rule) 未命中：\(hits)")
                XCTAssertFalse(hits.joined().contains(sample.value))
            }
        }

        // 不误伤：事件码 / 枚举值 / 版本号 / 耗时不能触发新规则。
        for benign in [
            "keychain_dp_fallback_missing_entitlement", "option+space", "cancelled", "POST", "1.2.0", "123", "192.168.1", "10.0.0",
        ] {
            XCTAssertTrue(DiagnosticShapeScanner.matchedPatternNames(in: benign).isEmpty, "误伤：\(benign) → \(DiagnosticShapeScanner.matchedPatternNames(in: benign))")
        }
    }

    func testRecordUsesRegistryCategoryAndDropsUnknownStringEvent() {
        let store = DiagnosticLogStore(capacity: 20)
        // 旧 String 重载：未注册事件整条丢弃（不进内存环）。
        FachuanLog.record(.auth, level: .info, event: "login_attempt", metadata: ["status": "200"], store: store)
        XCTAssertTrue(store.snapshot().isEmpty)

        FachuanLog.record(.api_http_error, level: .warning, metadata: ["status": "503"], store: store)
        let entry = store.snapshot().first
        XCTAssertEqual(entry?.category, .net)
        XCTAssertEqual(entry?.event, .api_http_error)
        XCTAssertEqual(entry?.metadata, ["status": "503"])
    }
}

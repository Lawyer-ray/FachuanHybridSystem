import Foundation
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// 统一「技能与 MCP」页面模型解码、slug 规范化、三档权限文案与源码接线测试。
final class McpServerModelsTests: XCTestCase {
    func testDecodesMcpServerListOutFromBackendSnakeCaseJSON() throws {
        let json = """
        {
          "builtin_servers": [
            {
              "id": "builtin:fachuan",
              "name": "fachuan",
              "title": "法穿本地业务 MCP",
              "description": "自动按需懒加载",
              "transport": "streamable_http",
              "enabled": true,
              "lazy_load": true,
              "direct_tool_count": 32,
              "approval_summary": "四级智能审批"
            }
          ],
          "external_servers": [
            {
              "id": "11111111-1111-1111-1111-111111111111",
              "scope": "lawyer",
              "name": "feishu-docs",
              "runtime_key": "ext_feishu-docs",
              "title": "飞书文档",
              "description": "检索外部知识库",
              "transport": "streamable_http",
              "url": "https://mcp.example.com/mcp",
              "auth_type": "bearer",
              "auth_header_name": "",
              "has_secret": true,
              "secret_hint": "••••9988",
              "extra_header_names": ["X-Tenant"],
              "enabled": true,
              "server_enabled": true,
              "lazy_load": true,
              "approval_mode": "allow_all",
              "last_probe_status": "ok",
              "last_probe_error": "",
              "last_probed_at": "2026-12-28T07:00:00Z",
              "tool_count": 1,
              "cached_tools": [
                {"name": "search_docs", "description": "搜索文档", "read_only": true}
              ],
              "can_edit": true,
              "can_delete": true
            }
          ],
          "can_manage_firm": true
        }
        """
        let decoded = try FachuanJSON.decoder().decode(McpServerListOut.self, from: Data(json.utf8))
        XCTAssertTrue(decoded.canManageFirm)
        XCTAssertEqual(decoded.builtinServers.count, 1)
        XCTAssertTrue(decoded.builtinServers[0].lazyLoad)
        XCTAssertEqual(decoded.builtinServers[0].directToolCount, 32)
        XCTAssertEqual(decoded.externalServers.count, 1)
        let ext = decoded.externalServers[0]
        XCTAssertEqual(ext.runtimeKey, "ext_feishu-docs")
        XCTAssertEqual(ext.resolvedApprovalMode, .allowAll)
        XCTAssertEqual(ext.resolvedTransport, .streamableHttp)
        XCTAssertEqual(ext.resolvedAuthType, .bearer)
        XCTAssertEqual(ext.secretHint, "••••9988")
        XCTAssertEqual(ext.cachedTools.first?.readOnly, true)
    }

    func testMcpSlugSanitizerNormalizesInput() {
        XCTAssertEqual(McpServerSlug.sanitize("Feishu Docs!!"), "feishu-docs")
        XCTAssertEqual(McpServerSlug.sanitize("  notion_kb_2  "), "notion_kb_2")
        XCTAssertEqual(McpServerSlug.sanitize("---abc---"), "abc")
    }

    func testApprovalModeCoversDefaultConfirmAndAllowAll() {
        XCTAssertEqual(McpApprovalMode.confirmWrites.rawValue, "confirm_writes")
        XCTAssertEqual(McpApprovalMode.confirmAll.rawValue, "confirm_all")
        XCTAssertEqual(McpApprovalMode.allowAll.rawValue, "allow_all")
        XCTAssertTrue(McpApprovalMode.allowAll.displayLabel.contains("免审批"))
        XCTAssertTrue(McpApprovalMode.confirmWrites.displayLabel.contains("审批"))
    }

    func testSkillAndMcpShareUnifiedPageAndSidebarLabel() throws {
        let appleRoot = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let drawer = try String(
            contentsOf: appleRoot.appendingPathComponent("FachuanKit/Sources/FachuanKitUI/SkillDrawerSheet.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(drawer.contains("enum CapabilitiesTab"))
        XCTAssertTrue(drawer.contains("McpServersSectionView("))
        XCTAssertTrue(drawer.contains("McpServerEditorSheet("))
        XCTAssertTrue(drawer.contains("Text(\"技能与 MCP\")"))

        let nav = try String(
            contentsOf: appleRoot.appendingPathComponent("FachuanKit/Sources/FachuanKitUI/SessionSidebarNav.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(nav.contains("Text(\"技能与 MCP\")"))
    }
}

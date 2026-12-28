// 补齐最后 5 项接线闭环的集成单测：
// 1. LegalTableView 单元格级右键菜单挂载与隐私遮罩阻断；
// 2. LPRServiceBridge 在线计算与离线缓存利率回退；
// 3. CopilotStore+Runs / Events 端侧假名化出站/入站流式还原 + device_tool_call 队列闭环。
import Foundation
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

@MainActor
final class FinalWiringIntegrationTests: XCTestCase {
    private func resetSharedState() {
        PseudonymFeatureFlag.setEnabled(false)
        PseudonymSessionCoordinator.shared.clearAllSensitiveState()
        DeviceToolApprovalCenter.shared.denyAllPending()
        DeviceToolApprovalCenter.shared.isPrivacyLocked = { false }
        DeviceToolApprovalCenter.shared.resultSubmitter = nil
        LPRRatesMemoryCache.shared.clear()
    }

    // MARK: - 1. LegalTableView 单元格级右键菜单接线

    func testLegalTableViewWiresCellLevelContextMenuAcrossAllLayouts() throws {
        let root = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let sourceURL = root.appendingPathComponent("Sources/FachuanKitUI/LegalTableView.swift")
        let source = try String(contentsOf: sourceURL, encoding: .utf8)

        XCTAssertTrue(source.contains("fachuanTableContextMenu("), "LegalTableView 必须挂载单元格级 fachuanTableContextMenu")
        XCTAssertTrue(source.contains("cellContextMenuModifier("), "compact / wide / frozen 单元格应统一复用右键菜单修饰器")
        XCTAssertTrue(source.contains("fachuanPrivacyShielded"), "单元格右键菜单必须读取环境隐私遮罩")
        XCTAssertTrue(source.contains("case \"table.copyCell\""), "必须支持复制单个单元格")
        XCTAssertTrue(source.contains("case \"table.copyRow\""), "必须支持复制整行")
        XCTAssertTrue(source.contains("case \"table.copyTSV\""), "必须支持复制整表 TSV")
        XCTAssertTrue(source.contains("case \"table.exportXLSX\""), "必须支持右键导出 .xlsx")
    }

    // MARK: - 2. LPRCalculatorCardView 在线服务桥 + 离线缓存回退

    func testLPRServiceBridgeOnlineAndOfflineFallbackViaMemoryCache() async {
        resetSharedState()
        defer { resetSharedState() }
        let sampleRates = [
            LPRRatePoint(effectiveDate: "2024-07-22", rate1y: Decimal(string: "3.35")!, rate5y: Decimal(string: "3.85")!)
        ]
        let service = FachuanLPRService(
            calculate: { req in
                LPRCalculateResponse(
                    success: true,
                    totalInterest: Decimal(string: "1234.56"),
                    totalPrincipal: Decimal(string: "100000"),
                    totalDays: 30,
                    startDate: req.startDate,
                    endDate: req.endDate,
                    periods: [
                        LPRCalculationPeriod(
                            startDate: "2024-08-01",
                            endDate: "2024-08-30",
                            principal: Decimal(100_000),
                            rate: Decimal(string: "3.35")!,
                            days: 30,
                            yearDays: 360,
                            interest: Decimal(string: "1234.56")!
                        )
                    ]
                )
            },
            fetchRates: { sampleRates }
        )

        LPRRatesMemoryCache.shared.clear()
        await LPRRatesMemoryCache.shared.warmIfNeeded(using: service)
        XCTAssertEqual(LPRRatesMemoryCache.shared.rates, sampleRates)

        let seed = LPRCalculatorSeed(principal: "100000", startDate: "2024-08-01", endDate: "2024-08-30")
        let onlineModel = LPRCalculatorModel(
            seed: seed,
            ratesProvider: { LPRRatesMemoryCache.shared.rates },
            calculate: { req in try await service.calculate(req) }
        )
        await onlineModel.calculate()
        XCTAssertEqual(onlineModel.source, .server)
        XCTAssertEqual(onlineModel.result?.totalInterest, Decimal(string: "1234.56"))

        let offlineModel = LPRCalculatorModel(
            seed: seed,
            ratesProvider: { LPRRatesMemoryCache.shared.rates },
            calculate: { _ in throw URLError(.notConnectedToInternet) }
        )
        await offlineModel.calculate()
        XCTAssertEqual(offlineModel.source, .localEstimate)
        XCTAssertTrue(offlineModel.result?.success == true)
        XCTAssertNotNil(offlineModel.result?.totalInterest)
    }

    // MARK: - 3. CopilotStore 假名化流式接线 + device_tool_call 入队闭环

    func testCopilotStoreWiresPseudonymizationOnSendAndSplitStreamInbound() async {
        resetSharedState()
        defer { resetSharedState() }
        let session = AgentSession(
            sessionId: "sess-pseudo-1",
            title: "示例测试会话",
            status: "active",
            agentKind: "pydantic-ai",
            origin: "chat"
        )
        let mock = MockCopilotAPI(
            sessions: [session],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )

        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.selectSession(session.sessionId)

        PseudonymFeatureFlag.setEnabled(true)
        let originalPhone = "138" + "0013" + "8000"
        let prompt = "请核查联系号码 \(originalPhone) 的通知记录"

        store.send(text: prompt)
        await waitUntil { await !mock.sentCalls.isEmpty }

        let sent = await mock.sentCalls.first?.message
        XCTAssertNotNil(sent)
        XCTAssertFalse(sent?.contains(originalPhone) == true, "开启端侧假名化时，发往后端的文本不得包含原始手机号")

        let placeholder = Self.firstPlaceholder(in: sent ?? "") ?? "[PHONE_1]"
        let splitIndex = placeholder.index(placeholder.startIndex, offsetBy: max(1, placeholder.count / 2))
        let head = String(placeholder[..<splitIndex])
        let tail = String(placeholder[splitIndex...])

        var delta1 = AgentStreamEvent(type: "delta")
        delta1.sessionId = session.sessionId
        delta1.content = "已核查号码 \(head)"
        var delta2 = AgentStreamEvent(type: "delta")
        delta2.sessionId = session.sessionId
        delta2.content = "\(tail) 有效。"
        var done = AgentStreamEvent(type: "done")
        done.sessionId = session.sessionId
        done.messageId = 901
        done.finishReason = "ok"

        await mock.yield(delta1, id: 1, session: session.sessionId)
        await mock.yield(delta2, id: 2, session: session.sessionId)
        await mock.yield(done, id: 3, session: session.sessionId)
        await mock.finishStream(session: session.sessionId)
        await waitUntil { !store.isStreaming }

        let userBubble = store.messages.first(where: { $0.role == .user })
        XCTAssertEqual(userBubble?.content, prompt, "本机用户气泡仍应展示未脱敏原文")

        let assistantBubble = store.messages.last(where: { $0.role == .assistant })
        XCTAssertTrue(assistantBubble?.content.contains(originalPhone) == true, "跨分片被劈开的占位符应在本地实时还原为原文")
    }

    func testCopilotStoreDeviceToolCallEnqueuesApprovalAndSubmitsReceiptOnDeny() async {
        resetSharedState()
        defer { resetSharedState() }
        let session = AgentSession(
            sessionId: "sess-device-1",
            title: "端侧工具测试",
            status: "active",
            agentKind: "pydantic-ai",
            origin: "chat"
        )
        let mock = MockCopilotAPI(
            sessions: [session],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )

        let submitter = RecordingDeviceToolSubmitter()
        DeviceToolApprovalCenter.shared.resultSubmitter = submitter
        DeviceToolApprovalCenter.shared.isPrivacyLocked = { false }

        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.selectSession(session.sessionId)

        store.send(text: "列出参考目录")
        await waitUntil { await !mock.sentCalls.isEmpty }

        var toolCall = AgentStreamEvent(type: "device_tool_call")
        toolCall.sessionId = session.sessionId
        toolCall.callId = "call_wiring_01"
        toolCall.toolName = LocalDeviceTool.localFolderListAndGrep.rawValue
        toolCall.toolArgs = ["subpath": .string(".")]
        var done = AgentStreamEvent(type: "done")
        done.sessionId = session.sessionId
        done.messageId = 902
        done.finishReason = "ok"

        await mock.yield(toolCall, id: 1, session: session.sessionId)
        await mock.yield(done, id: 2, session: session.sessionId)
        await mock.finishStream(session: session.sessionId)
        await waitUntil { !store.isStreaming }

        XCTAssertEqual(DeviceToolApprovalCenter.shared.pending.map(\.callId), ["call_wiring_01"])
        DeviceToolApprovalCenter.shared.decide(callId: "call_wiring_01", resolution: .deny)
        await waitUntil { await !submitter.submitted.isEmpty }

        let submitted = await submitter.submitted
        XCTAssertEqual(submitted.count, 1)
        XCTAssertEqual(submitted.first?.callId, "call_wiring_01")
        XCTAssertEqual(submitted.first?.status, .denied)
    }

    private func waitUntil(
        timeout: Duration = .seconds(3),
        condition: @escaping @MainActor () async -> Bool
    ) async {
        let deadline = ContinuousClock.now + timeout
        while ContinuousClock.now < deadline {
            if await condition() { return }
            try? await Task.sleep(for: .milliseconds(15))
        }
    }

    private static func firstPlaceholder(in text: String) -> String? {
        guard let regex = try? NSRegularExpression(pattern: #"\[[^\]]+\]"#),
              let match = regex.firstMatch(in: text, range: NSRange(text.startIndex..., in: text)),
              let range = Range(match.range, in: text) else {
            return nil
        }
        return String(text[range])
    }
}

private actor RecordingDeviceToolSubmitter: DeviceToolResultSubmitting {
    private(set) var submitted: [LocalDeviceToolResult] = []

    func submitDeviceToolResult(_ result: LocalDeviceToolResult) async throws -> DeviceToolResultReceipt {
        submitted.append(result)
        return DeviceToolResultReceipt(accepted: true, success: true)
    }
}

import XCTest
@testable import FachuanKit

/// PR-7 回归：SSE 取消底层 URLSessionDataTask、非 2xx 错误体 2048 上限取消、
/// 401 重放顺序、`idleTimeout` 透传与默认值（后端 keepalive 上线前保持 3600）。
final class NetSSECancellationTests: XCTestCase {
    override func tearDown() {
        NetMockURLProtocol.reset()
        super.tearDown()
    }

    private func makeRequest() -> URLRequest {
        URLRequest(url: URL(string: "https://example.test/api/v1/agent/sessions/s-1/messages")!)
    }

    private func makeSSEClient() -> SSEClient {
        SSEClient(session: NetMockURLProtocol.makeSession())
    }

    private func waitUntil(
        timeout: TimeInterval,
        _ condition: @escaping @Sendable () -> Bool
    ) async -> Bool {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if condition() { return true }
            try? await Task.sleep(nanoseconds: 10_000_000)
        }
        return condition()
    }

    /// 在独立作用域消费首帧后 break，确保 `AsyncThrowingStream` 迭代器释放并触发 `onTermination`。
    private func consumeFirstFrameAndBreak() async throws {
        for try await frame in makeSSEClient().stream(request: makeRequest()) {
            XCTAssertEqual(frame.event.type, "delta")
            XCTAssertEqual(frame.event.content, "first")
            break
        }
    }

    // MARK: - 取消

    func testBreakingAfterFirstFrameCancelsUnderlyingTask() async throws {
        NetMockURLProtocol.install { _ in
            .sse(
                [Data("data: {\"type\":\"delta\",\"content\":\"first\"}\n\n".utf8)],
                finishAfterChunks: false
            )
        }

        try await consumeFirstFrameAndBreak()

        let stopped = await waitUntil(timeout: 0.3) { NetMockURLProtocol.stopCount() >= 1 }
        XCTAssertTrue(stopped, "消费方 break 后 300ms 内必须取消底层 URLSessionDataTask")
        XCTAssertEqual(NetMockURLProtocol.stopCount(), 1)
    }

    func testCancellingConsumerBeforeFirstFrameStopsTask() async throws {
        NetMockURLProtocol.install { _ in
            .sse(
                [Data("data: {\"type\":\"delta\",\"content\":\"late\"}\n\n".utf8)],
                chunkDelay: 0.2,
                finishAfterChunks: false
            )
        }
        let client = makeSSEClient()
        let request = makeRequest()
        let consumer = Task {
            var count = 0
            for try await _ in client.stream(request: request) { count += 1 }
            return count
        }
        try await Task.sleep(nanoseconds: 30_000_000)
        consumer.cancel()
        _ = try? await consumer.value

        let stopped = await waitUntil(timeout: 0.3) { NetMockURLProtocol.stopCount() >= 1 }
        XCTAssertTrue(stopped, "consumer 取消后必须取消底层 task（含取消早于 attach 的竞态）")
    }

    // MARK: - 非 2xx 错误体 2048 上限

    func testNon2xxOversizedBodyStopsAt2048BytesAndCancelsTask() async throws {
        let chunks = Array(repeating: Data(repeating: 0x41, count: 1024), count: 4)
        NetMockURLProtocol.install { _ in
            .sse(chunks, status: 503, finishAfterChunks: false)
        }

        do {
            for try await _ in makeSSEClient().stream(request: makeRequest()) {}
            XCTFail("expected http error")
        } catch let error as FachuanAPIError {
            XCTAssertEqual(error, .http(status: 503, body: String(repeating: "A", count: 2048)))
        }

        let stopped = await waitUntil(timeout: 0.3) { NetMockURLProtocol.stopCount() >= 1 }
        XCTAssertTrue(stopped, "读满 2048 字节后必须 cancel 底层 task，而不是只 break 等连接自然结束")
    }

    // MARK: - 401 重放顺序

    func testSSE401OversizedBodyStopsFirstTaskBeforeReplayStarts() async throws {
        let store = NetMockTokenStore(
            access: "expired",
            refreshResult: .success(TokenPair(access: "fresh", refresh: "fresh-refresh"))
        )
        let recorder = NetRequestRecorder()
        let rejectedChunks = Array(repeating: Data(repeating: 0x7B, count: 512), count: 4)
        NetMockURLProtocol.install { request in
            recorder.record(request)
            if request.value(forHTTPHeaderField: "Authorization") == "Bearer fresh" {
                return .sse([Data("data: {\"type\":\"done\",\"session_id\":\"s-1\"}\n\n".utf8)])
            }
            return .sse(rejectedChunks, status: 401, finishAfterChunks: false)
        }

        let api = LiveCopilotAPI(
            baseURL: URL(string: "https://example.test/api/v1")!,
            tokenStore: store,
            session: NetMockURLProtocol.makeSession(),
            idleTimeout: 12
        )
        let stream = try await api.sendMessage(
            sessionId: "s-1",
            message: "hi",
            agents: [],
            idempotencyKey: "idem-401"
        )
        var frames: [SSEFrame] = []
        for try await frame in stream { frames.append(frame) }
        XCTAssertEqual(frames.count, 1)
        XCTAssertEqual(frames[0].event.type, "done")
        XCTAssertEqual(recorder.requests.count, 2)
        XCTAssertEqual(recorder.requests[0].headers["Authorization"], "Bearer expired")
        XCTAssertEqual(recorder.requests[1].headers["Authorization"], "Bearer fresh")
        XCTAssertEqual(try XCTUnwrap(recorder.requests[0].timeout), 12, accuracy: 0.0001)
        XCTAssertEqual(try XCTUnwrap(recorder.requests[1].timeout), 12, accuracy: 0.0001)

        let events = NetMockURLProtocol.events()
        let firstStop = try XCTUnwrap(
            events.firstIndex { $0.kind == .stop && $0.requestIndex == 1 },
            "第一次 401 请求未记录 stop 事件: \(events)"
        )
        let secondStart = try XCTUnwrap(
            events.firstIndex { $0.kind == .start && $0.requestIndex == 2 },
            "401 重放请求未记录 start 事件: \(events)"
        )
        XCTAssertLessThan(firstStop, secondStart, "第一次请求必须在重放开始前停止底层 task: \(events)")
    }

    // MARK: - idleTimeout 透传与默认值

    func testDefaultSSEIdleTimeoutStays3600UntilBackendKeepaliveShips() {
        // 前置：后端 chat_api.py 的 20s `: keepalive` 尚未上线（`rg -n keepalive backend/apps/agent` 0 命中）。
        // 审批等待 300s / 紧急 900s 期间无字节，默认值降到 75 会误断；keepalive 上线并验证前保持 3600。
        XCTAssertEqual(LiveCopilotAPI.defaultSSEIdleTimeout, 3600)
    }

    func testInjectedIdleTimeoutReachesSendMessageAndRegenerateRequests() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .sse([Data("data: {\"type\":\"done\",\"session_id\":\"s-1\"}\n\n".utf8)])
        }
        let api = LiveCopilotAPI(
            baseURL: URL(string: "https://example.test/api/v1")!,
            tokenStore: NetMockTokenStore(access: "token-1"),
            session: NetMockURLProtocol.makeSession(),
            idleTimeout: 12
        )

        for try await _ in try await api.sendMessage(
            sessionId: "s-1",
            message: "hi",
            agents: [],
            idempotencyKey: "idem-timeout"
        ) {}
        XCTAssertEqual(try XCTUnwrap(recorder.requests.last?.timeout), 12, accuracy: 0.0001)

        for try await _ in try await api.regenerate(
            sessionId: "s-1",
            fromMessageId: 3,
            mode: .regenerate,
            agent: nil
        ) {}
        XCTAssertEqual(try XCTUnwrap(recorder.requests.last?.timeout), 12, accuracy: 0.0001)
        XCTAssertEqual(recorder.requests.count, 2)

        let defaultAPI = LiveCopilotAPI(
            baseURL: URL(string: "https://example.test/api/v1")!,
            tokenStore: NetMockTokenStore(access: "token-1"),
            session: NetMockURLProtocol.makeSession()
        )
        for try await _ in try await defaultAPI.sendMessage(
            sessionId: "s-1",
            message: "hi",
            agents: [],
            idempotencyKey: "idem-default"
        ) {}
        XCTAssertEqual(try XCTUnwrap(recorder.requests.last?.timeout), 3600, accuracy: 0.0001)
    }
}

import XCTest
@testable import FachuanKit

/// PR-7 回归：SSE 取消底层 URLSessionDataTask、非 2xx 错误体 2048 上限取消、
/// 401 重放顺序、`idleTimeout` 透传与默认值（后端 20s keepalive 上线后默认 75s）。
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

    func testDefaultSSEIdleTimeoutIs75AfterBackendKeepalive() {
        // 后端 chat_api.py 已每 20s 发 `: keepalive` 注释帧（PR #869，`with_keepalive`），
        // 审批等待（300s / 900s）与长工具调用期间靠它保活；75s = 3.75×20s，留足网络抖动余量。
        XCTAssertEqual(LiveCopilotAPI.defaultSSEIdleTimeout, 75)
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
        XCTAssertEqual(try XCTUnwrap(recorder.requests.last?.timeout), 75, accuracy: 0.0001)
    }

    // MARK: - 默认 75s 只作用于 SSE，不误伤普通 REST 请求

    func testDefaultIdleTimeoutReachesSSERequestsWithoutChangingRESTTimeout() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            let path = request.url?.path ?? ""
            if path.hasSuffix("/messages") || path.hasSuffix("/regenerate") {
                return .sse([Data("data: {\"type\":\"done\",\"session_id\":\"s-1\"}\n\n".utf8)])
            }
            return .json(
                #"{"session_id":"s-1","title":"","status":"idle","llm_model":"kimi-2.6","agent_kind":"pi","origin":"chat","created_at":"2026-01-01T00:00:00Z","updated_at":"2026-01-01T00:00:00Z"}"#
            )
        }
        let api = LiveCopilotAPI(
            baseURL: URL(string: "https://example.test/api/v1")!,
            tokenStore: NetMockTokenStore(access: "token-1"),
            session: NetMockURLProtocol.makeSession()
        )

        for try await _ in try await api.sendMessage(
            sessionId: "s-1",
            message: "hi",
            agents: [],
            idempotencyKey: "idem-default-sse"
        ) {}
        XCTAssertEqual(
            try XCTUnwrap(recorder.requests.last?.timeout), 75, accuracy: 0.0001,
            "默认 sendMessage SSE 请求必须携带 75s 空闲超时"
        )

        for try await _ in try await api.regenerate(
            sessionId: "s-1",
            fromMessageId: 3,
            mode: .regenerate,
            agent: nil
        ) {}
        XCTAssertEqual(
            try XCTUnwrap(recorder.requests.last?.timeout), 75, accuracy: 0.0001,
            "默认 regenerate SSE 请求必须携带 75s 空闲超时"
        )

        _ = try await api.createSession(title: "普通请求", agentKind: nil, scope: .chat)
        let restTimeout = try XCTUnwrap(recorder.requests.last?.timeout)
        XCTAssertNotEqual(restTimeout, 75, "普通 REST 请求不被 SSE idleTimeout 影响")
        XCTAssertEqual(restTimeout, 60, accuracy: 0.0001, "普通 REST 请求保持 URLRequest 默认 60s 超时")
    }

    func testKeepaliveCommentFrameIsIgnoredAndDoesNotBreakFollowingDelta() async throws {
        let payload = ": keepalive\n\ndata: {\"type\":\"delta\",\"content\":\"ok\"}\n\n: keepalive\n\n"
        NetMockURLProtocol.install { _ in
            .sse([Data(payload.utf8)])
        }

        var frames: [SSEFrame] = []
        for try await frame in makeSSEClient().stream(request: makeRequest()) {
            frames.append(frame)
        }
        XCTAssertEqual(frames.count, 1)
        XCTAssertEqual(frames[0].event.type, "delta")
        XCTAssertEqual(frames[0].event.content, "ok")
    }
}

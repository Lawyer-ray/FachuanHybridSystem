import XCTest
@testable import FachuanKit

final class NetSSEClientTests: XCTestCase {
    override func tearDown() {
        NetMockURLProtocol.reset()
        super.tearDown()
    }

    private func makeClient() -> SSEClient {
        SSEClient(session: NetMockURLProtocol.makeSession())
    }

    private func makeRequest() -> URLRequest {
        URLRequest(url: URL(string: "https://example.test/api/v1/agent/sessions/s-1/messages")!)
    }

    private func collect(_ stream: AsyncThrowingStream<SSEFrame, Error>) async throws -> [SSEFrame] {
        var frames: [SSEFrame] = []
        for try await frame in stream {
            frames.append(frame)
        }
        return frames
    }

    func testMultipleFramesInSingleChunkWithIdLine() async throws {
        let payload = """
        id: 42
        data: {"type":"delta","content":"你好","agent":"pi","run_id":"r-1"}

        data: {"type":"done","session_id":"s-1","message_id":7,"finish_reason":"ok"}

        """
        NetMockURLProtocol.install { _ in
            .sse([Data(payload.utf8)])
        }

        let frames = try await collect(makeClient().stream(request: makeRequest()))
        XCTAssertEqual(frames.count, 2)

        XCTAssertEqual(frames[0].id, 42)
        XCTAssertEqual(frames[0].event.type, "delta")
        XCTAssertEqual(frames[0].event.content, "你好")
        XCTAssertEqual(frames[0].event.agent, "pi")
        XCTAssertEqual(frames[0].event.runId, "r-1")

        XCTAssertNil(frames[1].id)
        XCTAssertEqual(frames[1].event.type, "done")
        XCTAssertEqual(frames[1].event.sessionId, "s-1")
        XCTAssertEqual(frames[1].event.messageId, 7)
        XCTAssertEqual(frames[1].event.finishReason, "ok")
    }

    func testUTF8ChineseSplitAcrossChunks() async throws {
        let full = Data("data: {\"type\":\"delta\",\"content\":\"中文跨块测试\"}\n\n".utf8)
        let chinese = Data("中".utf8)
        let range = try XCTUnwrap(full.range(of: chinese))
        let splitIndex = range.lowerBound + 1
        let chunks = [
            full.subdata(in: 0..<splitIndex),
            full.subdata(in: splitIndex..<full.count),
        ]
        NetMockURLProtocol.install { _ in
            .sse(chunks)
        }

        let frames = try await collect(makeClient().stream(request: makeRequest()))
        XCTAssertEqual(frames.count, 1)
        XCTAssertEqual(frames[0].event.content, "中文跨块测试")
    }

    func testEOFResidualFrameIsParsed() async throws {
        let payload = "data: {\"type\":\"delta\",\"content\":\"tail\"}"
        NetMockURLProtocol.install { _ in
            .sse([Data(payload.utf8)])
        }

        let frames = try await collect(makeClient().stream(request: makeRequest()))
        XCTAssertEqual(frames.count, 1)
        XCTAssertEqual(frames[0].event.type, "delta")
        XCTAssertEqual(frames[0].event.content, "tail")
    }

    func testUnknownTypeIsPreserved() async throws {
        let payload = "data: {\"type\":\"brand_new_event\",\"content\":\"x\"}\n\n"
        NetMockURLProtocol.install { _ in
            .sse([Data(payload.utf8)])
        }

        let frames = try await collect(makeClient().stream(request: makeRequest()))
        XCTAssertEqual(frames.count, 1)
        XCTAssertEqual(frames[0].event.type, "brand_new_event")
        XCTAssertEqual(frames[0].event.content, "x")
    }

    func testNon2xxThrowsFachuanAPIErrorHTTP() async throws {
        NetMockURLProtocol.install { _ in
            .sse([Data("upstream down".utf8)], status: 503)
        }

        do {
            _ = try await collect(makeClient().stream(request: makeRequest()))
            XCTFail("expected http error")
        } catch let error as FachuanAPIError {
            XCTAssertEqual(error, .http(status: 503, body: "upstream down"))
        }
    }
}

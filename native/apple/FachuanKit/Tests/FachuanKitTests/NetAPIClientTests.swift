import XCTest
@testable import FachuanKit

final class NetAPIClientTests: XCTestCase {
    private struct Ping: Decodable, Equatable {
        let ok: Bool
    }

    override func tearDown() {
        NetMockURLProtocol.reset()
        super.tearDown()
    }

    private func makeClient(store: NetMockTokenStore) -> APIClient {
        APIClient(
            baseURL: URL(string: "https://example.test/api/v1")!,
            tokenStore: store,
            session: NetMockURLProtocol.makeSession()
        )
    }

    func testGetAttachesBearerTokenAndEncodesQuery() async throws {
        let store = NetMockTokenStore(access: "token-a")
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"{"ok":true}"#)
        }

        let ping: Ping = try await makeClient(store: store).get("agent/sessions", query: ["limit": "50"])
        XCTAssertEqual(ping, Ping(ok: true))

        let request = try XCTUnwrap(recorder.requests.first)
        XCTAssertEqual(request.method, "GET")
        XCTAssertEqual(request.url?.path, "/api/v1/agent/sessions")
        XCTAssertEqual(request.url?.query, "limit=50")
        XCTAssertEqual(request.headers["Authorization"], "Bearer token-a")
    }

    func test401RefreshesThenReplaysOnce() async throws {
        let store = NetMockTokenStore(
            access: "expired",
            refreshResult: .success(TokenPair(access: "fresh", refresh: "fresh-refresh"))
        )
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            if request.value(forHTTPHeaderField: "Authorization") == "Bearer fresh" {
                return .json(#"{"ok":true}"#)
            }
            return .json(#"{"detail":"expired"}"#, status: 401)
        }

        let ping: Ping = try await makeClient(store: store).get("ping")
        XCTAssertTrue(ping.ok)

        let refreshCount = await store.refreshCount
        XCTAssertEqual(refreshCount, 1)
        let requests = recorder.requests
        XCTAssertEqual(requests.count, 2)
        XCTAssertEqual(requests.first?.headers["Authorization"], "Bearer expired")
        XCTAssertEqual(requests.last?.headers["Authorization"], "Bearer fresh")
    }

    func testSecond401ThrowsUnauthorizedAfterSingleRefresh() async throws {
        let store = NetMockTokenStore(
            access: "expired",
            refreshResult: .success(TokenPair(access: "still-bad", refresh: "fresh-refresh"))
        )
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"{"detail":"denied"}"#, status: 401)
        }

        do {
            let _: Ping = try await makeClient(store: store).get("ping")
            XCTFail("expected unauthorized")
        } catch let error as FachuanAPIError {
            XCTAssertEqual(error, .unauthorized)
        }

        let refreshCount = await store.refreshCount
        XCTAssertEqual(refreshCount, 1)
        XCTAssertEqual(recorder.requests.count, 2)
    }

    func testHTTPErrorCarriesStatusAndBody() async throws {
        let store = NetMockTokenStore(access: "ok")
        NetMockURLProtocol.install { _ in
            .json("server broke", status: 500)
        }

        do {
            let _: Ping = try await makeClient(store: store).get("ping")
            XCTFail("expected http error")
        } catch let error as FachuanAPIError {
            XCTAssertEqual(error, .http(status: 500, body: "server broke"))
        }
    }

    func testPostWithStatusReturnsStatusCodeAndKeepsErrorContract() async throws {
        let store = NetMockTokenStore(access: "ok")
        NetMockURLProtocol.install { _ in
            .json(#"{"ok":true}"#, status: 201)
        }
        let result: (value: Ping, httpStatus: Int) = try await makeClient(store: store)
            .postWithStatus("doc-workspace/apply", body: ["selection": "a"])
        XCTAssertEqual(result.value, Ping(ok: true))
        XCTAssertEqual(result.httpStatus, 201)

        NetMockURLProtocol.install { _ in
            .json("conflict", status: 409)
        }
        do {
            let _: (value: Ping, httpStatus: Int) = try await makeClient(store: store)
                .postWithStatus("doc-workspace/apply", body: ["selection": "a"])
            XCTFail("expected http error")
        } catch let error as FachuanAPIError {
            XCTAssertEqual(error, .http(status: 409, body: "conflict"))
        }
    }

    func testUploadBuildsMultipartBody() async throws {
        let store = NetMockTokenStore(access: "tok")
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"{"attachment_id":"att-1","filename":"note.txt","size":5,"mime":"text/plain"}"#)
        }

        let receipt: AttachmentReceipt = try await makeClient(store: store).upload(
            "agent/sessions/s-1/attachments",
            filename: "note.txt",
            mime: "text/plain",
            data: Data("hello".utf8)
        )
        XCTAssertEqual(receipt.attachmentId, "att-1")
        XCTAssertEqual(receipt.filename, "note.txt")

        let request = try XCTUnwrap(recorder.requests.first)
        let contentType = try XCTUnwrap(request.headers["Content-Type"])
        let prefix = "multipart/form-data; boundary="
        XCTAssertTrue(contentType.hasPrefix(prefix))
        let boundary = String(contentType.dropFirst(prefix.count))
        let body = try XCTUnwrap(request.body)
        let text = String(decoding: body, as: UTF8.self)
        XCTAssertTrue(text.hasPrefix("--\(boundary)\r\n"))
        XCTAssertTrue(text.contains("Content-Disposition: form-data; name=\"file\"; filename=\"note.txt\"\r\n"))
        XCTAssertTrue(text.contains("Content-Type: text/plain\r\n\r\nhello\r\n"))
        XCTAssertTrue(text.hasSuffix("--\(boundary)--\r\n"))
    }
}

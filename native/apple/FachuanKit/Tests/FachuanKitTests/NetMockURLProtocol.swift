import Foundation
@testable import FachuanKit

/// `URLProtocol` stub：拦截 URLSession 请求并按 chunk 返回响应（供 Net* 测试共用）。
final class NetMockURLProtocol: URLProtocol, @unchecked Sendable {
    struct Stub {
        var statusCode: Int = 200
        var headers: [String: String] = ["Content-Type": "application/json"]
        var chunks: [Data] = []
        var error: Error?

        static func json(_ string: String, status: Int = 200) -> Stub {
            Stub(
                statusCode: status,
                headers: ["Content-Type": "application/json"],
                chunks: [Data(string.utf8)]
            )
        }

        static func sse(_ chunks: [Data], status: Int = 200) -> Stub {
            Stub(
                statusCode: status,
                headers: ["Content-Type": "text/event-stream"],
                chunks: chunks
            )
        }
    }

    typealias Handler = (URLRequest) -> Stub

    nonisolated(unsafe) private static var handler: Handler?
    private var isStopped = false

    static func install(_ handler: @escaping Handler) {
        self.handler = handler
    }

    static func reset() {
        handler = nil
    }

    static func makeSession() -> URLSession {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [NetMockURLProtocol.self]
        return URLSession(configuration: configuration)
    }

    static func bodyData(of request: URLRequest) -> Data? {
        if let body = request.httpBody { return body }
        guard let stream = request.httpBodyStream else { return nil }
        stream.open()
        defer { stream.close() }
        var data = Data()
        let bufferSize = 4096
        let buffer = UnsafeMutablePointer<UInt8>.allocate(capacity: bufferSize)
        defer { buffer.deallocate() }
        while stream.hasBytesAvailable {
            let read = stream.read(buffer, maxLength: bufferSize)
            if read <= 0 { break }
            data.append(buffer, count: read)
        }
        return data
    }

    override class func canInit(with request: URLRequest) -> Bool { true }

    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        guard let handler = Self.handler else {
            client?.urlProtocol(self, didFailWithError: URLError(.badServerResponse))
            return
        }
        let stub = handler(request)
        if let error = stub.error {
            client?.urlProtocol(self, didFailWithError: error)
            return
        }
        guard let url = request.url,
              let response = HTTPURLResponse(
                  url: url,
                  statusCode: stub.statusCode,
                  httpVersion: "HTTP/1.1",
                  headerFields: stub.headers
              ) else {
            client?.urlProtocol(self, didFailWithError: URLError(.badServerResponse))
            return
        }
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        for chunk in stub.chunks {
            if isStopped { return }
            client?.urlProtocol(self, didLoad: chunk)
        }
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {
        isStopped = true
    }
}

struct NetRecordedRequest: Sendable {
    let method: String
    let url: URL?
    let headers: [String: String]
    let body: Data?
}

final class NetRequestRecorder: @unchecked Sendable {
    private let lock = NSLock()
    private var items: [NetRecordedRequest] = []

    func record(_ request: URLRequest) {
        let item = NetRecordedRequest(
            method: request.httpMethod ?? "",
            url: request.url,
            headers: request.allHTTPHeaderFields ?? [:],
            body: NetMockURLProtocol.bodyData(of: request)
        )
        lock.lock()
        items.append(item)
        lock.unlock()
    }

    var requests: [NetRecordedRequest] {
        lock.lock()
        defer { lock.unlock() }
        return items
    }
}

actor NetMockTokenStore: TokenStore {
    private var access: String?
    private var refresh: String?
    private var refreshResult: Result<TokenPair, Error>
    private(set) var refreshCount = 0
    private(set) var savedTokens: [TokenPair] = []

    init(
        access: String?,
        refresh: String? = nil,
        refreshResult: Result<TokenPair, Error>? = nil
    ) {
        self.access = access
        self.refresh = refresh
        self.refreshResult = refreshResult
            ?? .success(TokenPair(access: "fresh-access", refresh: "fresh-refresh"))
    }

    func accessToken() async -> String? { access }

    func refreshToken() async -> String? { refresh }

    func save(tokens: TokenPair) async {
        access = tokens.access
        refresh = tokens.refresh
        savedTokens.append(tokens)
    }

    func clear() async {
        access = nil
        refresh = nil
    }

    func refreshTokens() async throws -> TokenPair {
        refreshCount += 1
        let pair = try refreshResult.get()
        access = pair.access
        refresh = pair.refresh
        return pair
    }
}

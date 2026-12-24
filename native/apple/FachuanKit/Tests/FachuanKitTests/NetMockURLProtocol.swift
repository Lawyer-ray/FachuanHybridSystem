import Foundation
@testable import FachuanKit

/// `URLProtocol` stub：拦截 URLSession 请求并按 chunk 返回响应（供 Net* 测试共用）。
/// 支持延迟分块、连接不关闭（`finishAfterChunks = false`）以及 start/stop 事件记录，
/// 用于钉住 SSE 取消底层 task、2048 错误体取消与 401 重放顺序。
final class NetMockURLProtocol: URLProtocol, @unchecked Sendable {
    struct Stub {
        var statusCode: Int = 200
        var headers: [String: String] = ["Content-Type": "application/json"]
        var chunks: [Data] = []
        var error: Error?
        /// 相邻 chunk 的投递间隔；0 时保持原有同步投递路径。
        var chunkDelay: TimeInterval = 0
        /// false 时投递完 chunks 不调用 `urlProtocolDidFinishLoading`，模拟服务端保持连接不关。
        var finishAfterChunks: Bool = true

        static func json(_ string: String, status: Int = 200) -> Stub {
            Stub(
                statusCode: status,
                headers: ["Content-Type": "application/json"],
                chunks: [Data(string.utf8)]
            )
        }

        static func sse(
            _ chunks: [Data],
            status: Int = 200,
            chunkDelay: TimeInterval = 0,
            finishAfterChunks: Bool = true
        ) -> Stub {
            Stub(
                statusCode: status,
                headers: ["Content-Type": "text/event-stream"],
                chunks: chunks,
                chunkDelay: chunkDelay,
                finishAfterChunks: finishAfterChunks
            )
        }
    }

    typealias Handler = (URLRequest) -> Stub

    nonisolated(unsafe) private static var handler: Handler?
    private static let stateLock = NSLock()
    nonisolated(unsafe) private static var nextRequestIndex = 0
    nonisolated(unsafe) private static var eventLog: [NetMockEvent] = []

    private let lock = NSLock()
    private var isStopped = false
    private var requestIndex = 0

    static func install(_ handler: @escaping Handler) {
        stateLock.lock()
        self.handler = handler
        stateLock.unlock()
    }

    static func reset() {
        stateLock.lock()
        handler = nil
        nextRequestIndex = 0
        eventLog = []
        stateLock.unlock()
    }

    /// `startLoading` / `stopLoading` 的全局时序（requestIndex 从 1 递增）。
    static func events() -> [NetMockEvent] {
        stateLock.lock()
        defer { stateLock.unlock() }
        return eventLog
    }

    static func stopCount() -> Int {
        events().filter { $0.kind == .stop }.count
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
        Self.stateLock.lock()
        let handler = Self.handler
        Self.nextRequestIndex += 1
        let index = Self.nextRequestIndex
        Self.eventLog.append(NetMockEvent(kind: .start, requestIndex: index))
        Self.stateLock.unlock()
        lock.lock()
        requestIndex = index
        lock.unlock()

        guard let handler else {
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
        if stub.chunkDelay > 0 {
            deliverDelayed(stub)
        } else {
            deliver(chunks: stub.chunks, finishAfterChunks: stub.finishAfterChunks)
        }
    }

    private var stopped: Bool {
        lock.lock()
        defer { lock.unlock() }
        return isStopped
    }

    private func deliver(chunks: [Data], finishAfterChunks: Bool) {
        for chunk in chunks {
            if stopped { return }
            client?.urlProtocol(self, didLoad: chunk)
        }
        if finishAfterChunks {
            client?.urlProtocolDidFinishLoading(self)
        }
    }

    private func deliverDelayed(_ stub: Stub) {
        let chunks = stub.chunks
        let delay = stub.chunkDelay
        let finishAfterChunks = stub.finishAfterChunks
        guard !chunks.isEmpty else {
            if finishAfterChunks {
                DispatchQueue.global().asyncAfter(deadline: .now() + delay) { [weak self] in
                    guard let self, !self.stopped else { return }
                    self.client?.urlProtocolDidFinishLoading(self)
                }
            }
            return
        }
        for (offset, chunk) in chunks.enumerated() {
            let isLast = offset == chunks.count - 1
            DispatchQueue.global().asyncAfter(deadline: .now() + delay * Double(offset + 1)) { [weak self] in
                guard let self, !self.stopped else { return }
                self.client?.urlProtocol(self, didLoad: chunk)
                if isLast && finishAfterChunks {
                    self.client?.urlProtocolDidFinishLoading(self)
                }
            }
        }
    }

    override func stopLoading() {
        lock.lock()
        let shouldRecord = !isStopped
        isStopped = true
        let index = requestIndex
        lock.unlock()
        guard shouldRecord else { return }
        Self.stateLock.lock()
        Self.eventLog.append(NetMockEvent(kind: .stop, requestIndex: index))
        Self.stateLock.unlock()
    }
}

/// 测试桩事件：第 `requestIndex` 个请求的 start / stop 时序。
struct NetMockEvent: Sendable, Equatable {
    enum Kind: String, Sendable {
        case start
        case stop
    }

    let kind: Kind
    let requestIndex: Int
}

struct NetRecordedRequest: Sendable {
    let method: String
    let url: URL?
    let headers: [String: String]
    let body: Data?
    let timeout: TimeInterval
}

final class NetRequestRecorder: @unchecked Sendable {
    private let lock = NSLock()
    private var items: [NetRecordedRequest] = []

    func record(_ request: URLRequest) {
        let item = NetRecordedRequest(
            method: request.httpMethod ?? "",
            url: request.url,
            headers: request.allHTTPHeaderFields ?? [:],
            body: NetMockURLProtocol.bodyData(of: request),
            timeout: request.timeoutInterval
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

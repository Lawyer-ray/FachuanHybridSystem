import Foundation
import Network

/// `NWListener` 的 Sendable 持有盒（回调闭包可能被标记为 @Sendable）。
final class MacUIStubListenerBox: @unchecked Sendable {
    let listener: NWListener
    init(_ listener: NWListener) { self.listener = listener }
}

/// `NWConnection` 的 Sendable 持有盒（send 完成回调在后台队列执行）。
final class MacUIStubConnectionBox: @unchecked Sendable {
    let connection: NWConnection
    init(_ connection: NWConnection) { self.connection = connection }

    func sendAndClose(_ data: Data) {
        let box = self
        connection.send(content: data, completion: .contentProcessed { _ in box.cancel() })
    }

    func cancel() { connection.cancel() }
}

/// 进程内随机端口假后端：只用 `Network` 标准库，不依赖 URLProtocol / 外部数据库 / 真网。
///
/// 生命周期由测试用 `start()` / `stop()` 管理；所有路由在 `@MainActor` 上串行处理，
/// socket 回调经 `nonisolated static func` 再 `Task { @MainActor in ... }` 回主线程。
@MainActor
final class MacUIStubBackend {
    private var listener: NWListener?
    private let queue = DispatchQueue(label: "top.xlaw.fachuan.macui.stub")
    private var readyContinuation: CheckedContinuation<UInt16, Error>?
    private(set) var port: UInt16 = 0

    // MARK: 可观测状态（测试断言）

    var sessions: [MacUIStubSession] = MacUIStubFixtures.initialSessions
    var histories: [String: [[String: Any]]] = MacUIStubFixtures.initialHistories()
    var nextMessageID: [String: Int] = ["s-stub-1": 1001, "s-stub-2": 2001]
    var createdSessionCount = 0
    var sentMessages: [MacUIStubSentMessage] = []
    var tokenRefreshCount = 0
    var webTokenReports: [MacUIStubWebTokenReport] = []
    var refreshReports: [MacUIStubRefreshReport] = []
    var lastLoginUsername: String?

    // MARK: Lifecycle

    /// 启动随机端口监听并等待 `ready`，返回实际端口。
    func start() async throws -> UInt16 {
        let parameters = NWParameters.tcp
        parameters.allowLocalEndpointReuse = true
        let listener = try NWListener(using: parameters, on: .any)
        self.listener = listener
        let listenerBox = MacUIStubListenerBox(listener)
        listener.stateUpdateHandler = { [weak self] state in
            MacUIStubBackend.listenerStateChanged(
                state,
                listenerBox: listenerBox,
                onReady: { [weak self] port in self?.resolveReady(port) },
                onFailure: { [weak self] error in self?.resolveFailure(error) }
            )
        }
        let queue = self.queue
        listener.newConnectionHandler = { [weak self] connection in
            MacUIStubBackend.accept(connection: connection, queue: queue) { [weak self] request, box in
                self?.route(request, connection: box)
            }
        }
        listener.start(queue: queue)
        return try await withCheckedThrowingContinuation { continuation in
            self.readyContinuation = continuation
        }
    }

    func stop() {
        readyContinuation?.resume(throwing: MacUIStubError.listenerFailed("stopped"))
        readyContinuation = nil
        listener?.stateUpdateHandler = nil
        listener?.newConnectionHandler = nil
        listener?.cancel()
        listener = nil
    }

    private func resolveReady(_ port: UInt16) {
        guard let continuation = readyContinuation else { return }
        readyContinuation = nil
        self.port = port
        continuation.resume(returning: port)
    }

    private func resolveFailure(_ error: Error) {
        guard let continuation = readyContinuation else { return }
        readyContinuation = nil
        continuation.resume(throwing: error)
    }

    // MARK: NWListener / NWConnection 回调桥（nonisolated → MainActor）

    nonisolated static func listenerStateChanged(
        _ state: NWListener.State,
        listenerBox: MacUIStubListenerBox,
        onReady: @escaping @MainActor @Sendable (UInt16) -> Void,
        onFailure: @escaping @MainActor @Sendable (Error) -> Void
    ) {
        switch state {
        case .ready:
            if let raw = listenerBox.listener.port?.rawValue {
                Task { @MainActor in onReady(raw) }
            }
        case .failed(let error):
            let message = String(describing: error)
            Task { @MainActor in onFailure(MacUIStubError.listenerFailed(message)) }
        default:
            break
        }
    }

    nonisolated static func accept(
        connection: NWConnection,
        queue: DispatchQueue,
        onRequest: @escaping @MainActor @Sendable (MacUIStubRequest, MacUIStubConnectionBox) -> Void
    ) {
        let box = MacUIStubConnectionBox(connection)
        connection.start(queue: queue)
        readRequest(from: box, buffer: Data(), onRequest: onRequest)
    }

    private nonisolated static func readRequest(
        from box: MacUIStubConnectionBox,
        buffer: Data,
        onRequest: @escaping @MainActor @Sendable (MacUIStubRequest, MacUIStubConnectionBox) -> Void
    ) {
        box.connection.receive(minimumIncompleteLength: 1, maximumLength: 64 * 1024) { content, _, isComplete, error in
            var data = buffer
            if let content { data.append(content) }
            if let request = MacUIStubHTTPParser.parseIfComplete(data) {
                Task { @MainActor in onRequest(request, box) }
                return
            }
            if error != nil || isComplete {
                box.cancel()
                return
            }
            readRequest(from: box, buffer: data, onRequest: onRequest)
        }
    }

    // MARK: HTTP 响应

    func respondJSON(_ connection: MacUIStubConnectionBox, _ object: Any, status: Int = 200) {
        let text = Self.jsonString(object)
        send(connection, status: status, contentType: "application/json; charset=utf-8", body: Data(text.utf8))
    }

    func send(_ connection: MacUIStubConnectionBox, status: Int, contentType: String, body: Data) {
        var head = "HTTP/1.1 \(status) \(Self.statusText(status))\r\n"
        head += "Content-Type: \(contentType)\r\n"
        head += "Content-Length: \(body.count)\r\n"
        head += "Cache-Control: no-store\r\n"
        head += "Connection: close\r\n\r\n"
        var wire = Data(head.utf8)
        wire.append(body)
        connection.sendAndClose(wire)
    }

    /// 最小合法 chunked `text/event-stream`：整段写完即关闭（SSEClient 逐帧解析）。
    func sendSSE(_ connection: MacUIStubConnectionBox, frames: [String]) {
        var head = "HTTP/1.1 200 OK\r\n"
        head += "Content-Type: text/event-stream; charset=utf-8\r\n"
        head += "Cache-Control: no-cache\r\n"
        head += "Transfer-Encoding: chunked\r\n"
        head += "Connection: close\r\n\r\n"
        var wire = Data(head.utf8)
        for frame in frames {
            let payload = Data(frame.utf8)
            wire.append(Data("\(String(payload.count, radix: 16))\r\n".utf8))
            wire.append(payload)
            wire.append(Data("\r\n".utf8))
        }
        wire.append(Data("0\r\n\r\n".utf8))
        connection.sendAndClose(wire)
    }

    func sendNoContent(_ connection: MacUIStubConnectionBox) {
        let head = "HTTP/1.1 204 No Content\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
        connection.sendAndClose(Data(head.utf8))
    }

    nonisolated static func jsonString(_ object: Any) -> String {
        guard JSONSerialization.isValidJSONObject(object),
              let data = try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys]) else {
            return "{}"
        }
        return String(decoding: data, as: UTF8.self)
    }

    nonisolated static func jsonObject(_ data: Data) -> [String: Any] {
        (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
    }

    private static func statusText(_ status: Int) -> String {
        switch status {
        case 200: return "OK"
        case 202: return "Accepted"
        case 204: return "No Content"
        case 401: return "Unauthorized"
        case 404: return "Not Found"
        case 500: return "Internal Server Error"
        default: return "OK"
        }
    }
}

/// 最小 HTTP/1.1 请求解析：等 `\r\n\r\n` + `Content-Length` 齐了再返回。
private enum MacUIStubHTTPParser {
    private static let headerTerminator = Data("\r\n\r\n".utf8)

    static func parseIfComplete(_ data: Data) -> MacUIStubRequest? {
        guard let headerRange = data.range(of: headerTerminator) else { return nil }
        let headerData = data.subdata(in: 0..<headerRange.lowerBound)
        guard let headerText = String(data: headerData, encoding: .utf8) else { return nil }
        let lines = headerText.components(separatedBy: "\r\n")
        guard let requestLine = lines.first else { return nil }
        let parts = requestLine.split(separator: " ", maxSplits: 2, omittingEmptySubsequences: true).map(String.init)
        guard parts.count >= 2 else { return nil }
        let method = parts[0].uppercased()
        let target = parts[1]

        var headers: [String: String] = [:]
        for line in lines.dropFirst() {
            guard let colon = line.firstIndex(of: ":") else { continue }
            let name = line[..<colon].trimmingCharacters(in: .whitespaces).lowercased()
            let value = line[line.index(after: colon)...].trimmingCharacters(in: .whitespaces)
            headers[name] = value
        }
        let contentLength = Int(headers["content-length"] ?? "0") ?? 0
        let bodyStart = headerRange.upperBound
        guard data.count - bodyStart >= contentLength else { return nil }
        let body: Data = contentLength > 0 ? data.subdata(in: bodyStart..<(bodyStart + contentLength)) : Data()

        let split = target.split(separator: "?", maxSplits: 1, omittingEmptySubsequences: false)
        let rawPath = split.first.map(String.init) ?? "/"
        let path = rawPath.removingPercentEncoding ?? rawPath
        var query: [String: String] = [:]
        if split.count > 1 {
            for pair in split[1].split(separator: "&") {
                let kv = pair.split(separator: "=", maxSplits: 1, omittingEmptySubsequences: false)
                let key = (kv.first.map(String.init) ?? "").removingPercentEncoding ?? ""
                let value = (kv.count > 1 ? String(kv[1]) : "").removingPercentEncoding ?? ""
                if !key.isEmpty { query[key] = value }
            }
        }
        return MacUIStubRequest(method: method, path: path, query: query, headers: headers, body: body)
    }
}

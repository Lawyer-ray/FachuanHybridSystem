import Foundation

/// 逐行读 `text/event-stream`，按空行切帧并解码 `AgentStreamEvent`。
public struct SSEClient: Sendable {
    public let session: URLSession

    public init(session: URLSession = .shared) {
        self.session = session
    }

    /// 读一条 SSE 流。`onUnauthorized` 非 nil 时，收到 401 会调它拿到新请求并重放一次
    /// （与 APIClient 的 401 刷新语义一致：POST SSE 也同样需要刷新后重放）。
    public func stream(
        request: URLRequest,
        onUnauthorized: (@Sendable () async throws -> URLRequest)? = nil
    ) -> AsyncThrowingStream<SSEFrame, Error> {
        let session = self.session
        return AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    var currentRequest = request
                    var retried = false
                    var bytes: URLSession.AsyncBytes
                    var response: URLResponse

                    while true {
                        (bytes, response) = try await session.bytes(for: currentRequest)
                        guard let http = response as? HTTPURLResponse else {
                            throw FachuanAPIError.invalidResponse
                        }
                        if (200..<300).contains(http.statusCode) { break }
                        var body = Data()
                        for try await byte in bytes {
                            body.append(byte)
                            if body.count >= 2048 { break }
                        }
                        if http.statusCode == 401, !retried, let onUnauthorized {
                            retried = true
                            currentRequest = try await onUnauthorized()
                            continue
                        }
                        throw FachuanAPIError.http(
                            status: http.statusCode,
                            body: String(decoding: body, as: UTF8.self)
                        )
                    }

                    // `bytes.lines` 会丢弃空行（SSE 的帧分隔符），所以按字节读到 `\n` 再整行解码：
                    // 既保留空行，也保证跨 chunk 的多字节 UTF-8 字符在拼成整行后才解码。
                    var parser = SSEFrameParser()
                    var lineBytes: [UInt8] = []
                    for try await byte in bytes {
                        try Task.checkCancellation()
                        if byte == 0x0A {
                            let line = Self.decodeLine(lineBytes)
                            if let frame = parser.consume(line: line) {
                                continuation.yield(frame)
                            }
                            lineBytes.removeAll(keepingCapacity: true)
                        } else {
                            lineBytes.append(byte)
                        }
                    }
                    try Task.checkCancellation()
                    if !lineBytes.isEmpty {
                        let line = Self.decodeLine(lineBytes)
                        if let frame = parser.consume(line: line) {
                            continuation.yield(frame)
                        }
                    }
                    if let tail = parser.finish() {
                        continuation.yield(tail)
                    }
                    continuation.finish()
                } catch is CancellationError {
                    continuation.finish(throwing: CancellationError())
                } catch let error as URLError where error.code == .cancelled {
                    continuation.finish(throwing: CancellationError())
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { @Sendable _ in
                task.cancel()
            }
        }
    }

    private static func decodeLine(_ bytes: [UInt8]) -> String {
        var slice = bytes
        if slice.last == 0x0D { slice.removeLast() }
        var line = String(decoding: slice, as: UTF8.self)
        if line.hasPrefix("\u{FEFF}") { line.removeFirst() }
        return line
    }
}

private struct SSEFrameParser {
    private var frameId: Int?
    private var dataLines: [String] = []

    mutating func consume(line: String) -> SSEFrame? {
        if line.isEmpty {
            return dispatch()
        }
        if line.hasPrefix(":") {
            return nil
        }

        let field: String
        let value: String
        if let colon = line.firstIndex(of: ":") {
            field = String(line[..<colon])
            let rest = line[line.index(after: colon)...]
            value = rest.hasPrefix(" ") ? String(rest.dropFirst()) : String(rest)
        } else {
            field = line
            value = ""
        }

        switch field {
        case "id":
            if let parsed = Int(value.trimmingCharacters(in: .whitespaces)) {
                frameId = parsed
            }
        case "data":
            dataLines.append(value)
        case "event":
            // 后端只发默认 message 事件；帧类型以 JSON 的 type 字段为准。
            break
        default:
            break
        }
        return nil
    }

    mutating func finish() -> SSEFrame? {
        dispatch()
    }

    /// 坏帧 / EOF 半帧跳过（返回 nil），不终止整条流——与前端 parseSseEvent 容错一致。
    private mutating func dispatch() -> SSEFrame? {
        guard !dataLines.isEmpty else {
            frameId = nil
            return nil
        }
        let payload = dataLines.joined(separator: "\n")
        let id = frameId
        frameId = nil
        dataLines.removeAll(keepingCapacity: true)

        guard let data = payload.data(using: .utf8) else { return nil }
        guard let event = try? FachuanJSON.decoder().decode(AgentStreamEvent.self, from: data) else {
            return nil
        }
        return SSEFrame(id: id, event: event)
    }
}

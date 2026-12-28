import CoreGraphics
import CryptoKit
import Foundation
import SQLite3

private let visionSQLiteTransient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

// MARK: - 扫描件透明文本层模型

/// 一段端侧 Vision 识别出来的文字及其在正向渲染页上的归一化位置。
public struct RecognizedTextSpan: Codable, Equatable, Sendable {
    public let text: String
    /// `VNRecognizedTextObservation.boundingBox` 原值：原点在 `PDFPage.thumbnail(of:for: .cropBox)`
    /// 渲染出的**正向图**左下角，X 向右、Y 向上，x/y ∈ 0...1。
    public let normalizedRect: CGRect
    public let confidence: Float

    public init(text: String, normalizedRect: CGRect, confidence: Float) {
        self.text = text
        self.normalizedRect = normalizedRect
        self.confidence = confidence
    }
}

/// 单页端侧识别结果（只读透明层，不写回 PDF 文件）。
public struct RecognizedPageIndex: Codable, Equatable, Sendable {
    public let docSHA256: String
    public let pageIndex: Int
    public let fullText: String
    public let spans: [RecognizedTextSpan]

    public init(docSHA256: String, pageIndex: Int, fullText: String, spans: [RecognizedTextSpan]) {
        self.docSHA256 = docSHA256
        self.pageIndex = pageIndex
        self.fullText = fullText
        self.spans = spans
    }

    public var isEmpty: Bool { spans.isEmpty && fullText.isEmpty }
}

// MARK: - Vision → PDF 坐标变换（纯函数）

/// 把 Vision 归一化框还原成 **未旋转的 PDF 页面坐标**（`PDFAnnotation.bounds` /
/// `PDFView.convert(_:from:)` 使用的空间：左下原点、X 向右、Y 向上）。
///
/// 坐标系与推导（AppKit/UIKit 两端一致）：
/// - **输入** `normalizedRect`：`thumbnail(of:for: .cropBox)` 输出的是**按 `rotation` 摆正的正向图**，
///   Vision 的 `boundingBox` 以该图左下角为原点、Y 向上、x/y ∈ 0...1；与 PDF 页面同为 Y 向上，
///   因此无需在此处翻 Y（翻 Y 只发生在 `screenRect(...)` 画 SwiftUI 叠加层的最后一步）。
/// - **页面几何**：`PDFPage.rotation` 为顺时针 0/90/180/270（`/Rotate`）。未旋转 cropBox 尺寸
///   记为 `(W, H)`；正向显示尺寸 `(Wd, Hd)` 在 90/270 时宽高互换，即 `(H, W)`。
///   用 `CGPDFPageGetBoxRect(pageRef, .cropBox)` 读取未旋转 cropBox 最稳（`bounds(for:)` 的
///   旋转语义在各系统版本上并不一致）。
/// - **正向显示点** `(u, v)` → 局部显示坐标 `(xd, yd) = (u·Wd, v·Hd)`；
///   再乘 `rotation` 的**逆矩阵**还原到未旋转 cropBox 局部坐标（左下原点）：
///   - 0°:   `(x, y) = (xd, yd)`
///   - 90°:  `(x, y) = (W - yd, xd)`   （顺时针 90° 时原左边缘转到显示顶部）
///   - 180°: `(x, y) = (W - xd, H - yd)`
///   - 270°: `(x, y) = (yd, H - xd)`
///   最后叠加未旋转 `cropBox.origin` 得到 PDF 页面坐标。
public enum VisionCoordinateTransform {
    /// 一页的几何快照（单位 pt）。
    public struct PageGeometry: Equatable, Sendable {
        /// 正向显示尺寸（90/270 宽高互换），与 `thumbnail(of:for: .cropBox)` 输出图同宽高比。
        public let displaySize: CGSize
        /// 未旋转 cropBox 原点（PDF 页面坐标）。
        public let cropBoxOrigin: CGPoint
        /// `PDFPage.rotation`：顺时针 0/90/180/270。
        public let rotation: Int

        public init(displaySize: CGSize, cropBoxOrigin: CGPoint = .zero, rotation: Int = 0) {
            self.displaySize = displaySize
            self.cropBoxOrigin = cropBoxOrigin
            self.rotation = rotation
        }

        /// 直接由未旋转 cropBox + rotation 构造（推导显示尺寸，不依赖 `bounds(for:)` 的旋转语义）。
        public init(cropBox: CGRect, rotation: Int) {
            let normalized = VisionCoordinateTransform.normalizedRotation(rotation)
            let swapsAxes = normalized == 90 || normalized == 270
            self.displaySize = swapsAxes
                ? CGSize(width: cropBox.height, height: cropBox.width)
                : cropBox.size
            self.cropBoxOrigin = cropBox.origin
            self.rotation = normalized
        }
    }

    /// 把任意整数角度取模到 0...359，只接受 0/90/180/270；其余脏值按 0 处理。
    public static func normalizedRotation(_ rotation: Int) -> Int {
        let remainder = ((rotation % 360) + 360) % 360
        switch remainder {
        case 90, 180, 270: return remainder
        default: return 0
        }
    }

    /// 未旋转 cropBox + rotation 版本：`cropBox` 是 PDF 页面坐标里的原始 cropBox（含非零原点）。
    public static func pdfRect(
        forNormalizedRect normalizedRect: CGRect,
        cropBox: CGRect,
        rotation: Int
    ) -> CGRect {
        pdfRect(forNormalizedRect: normalizedRect, geometry: PageGeometry(cropBox: cropBox, rotation: rotation))
    }

    /// `pageBounds` 是正向显示尺寸（即 `PageGeometry.displaySize`）；`cropBoxOrigin` 是未旋转原点。
    public static func pdfRect(
        forNormalizedRect normalizedRect: CGRect,
        pageBounds: CGRect,
        rotation: Int,
        cropBoxOrigin: CGPoint = .zero
    ) -> CGRect {
        pdfRect(
            forNormalizedRect: normalizedRect,
            geometry: PageGeometry(displaySize: pageBounds.size, cropBoxOrigin: cropBoxOrigin, rotation: rotation)
        )
    }

    public static func pdfRect(
        forNormalizedRect normalizedRect: CGRect,
        geometry: PageGeometry
    ) -> CGRect {
        let clamped = clampedUnitRect(normalizedRect)
        guard let clamped, geometry.displaySize.width > 0, geometry.displaySize.height > 0 else {
            return .zero
        }
        let rotation = normalizedRotation(geometry.rotation)
        let displayWidth = geometry.displaySize.width
        let displayHeight = geometry.displaySize.height
        // 90/270 时显示尺寸已互换；还原未旋转 cropBox 尺寸 (unrotatedWidth, unrotatedHeight)。
        let swapsAxes = rotation == 90 || rotation == 270
        let unrotatedWidth = swapsAxes ? displayHeight : displayWidth
        let unrotatedHeight = swapsAxes ? displayWidth : displayHeight

        let first = localPoint(
            u: clamped.minX, v: clamped.minY,
            displayWidth: displayWidth, displayHeight: displayHeight,
            unrotatedWidth: unrotatedWidth, unrotatedHeight: unrotatedHeight,
            rotation: rotation
        )
        let second = localPoint(
            u: clamped.maxX, v: clamped.maxY,
            displayWidth: displayWidth, displayHeight: displayHeight,
            unrotatedWidth: unrotatedWidth, unrotatedHeight: unrotatedHeight,
            rotation: rotation
        )
        return CGRect(
            x: geometry.cropBoxOrigin.x + min(first.x, second.x),
            y: geometry.cropBoxOrigin.y + min(first.y, second.y),
            width: abs(second.x - first.x),
            height: abs(second.y - first.y)
        )
    }

    /// 正向显示图归一化框 → SwiftUI 叠加层坐标（左上原点、Y 向下）：这里做 **Y 翻转**，
    /// 仅用于在 Canvas 上画高亮框；`pageFrame` 是当前显示页在叠加层坐标系中的矩形。
    public static func screenRect(
        forNormalizedRect normalizedRect: CGRect,
        inDisplayedPageFrame pageFrame: CGRect
    ) -> CGRect {
        let clamped = clampedUnitRect(normalizedRect)
        guard let clamped, pageFrame.width > 0, pageFrame.height > 0 else { return .zero }
        return CGRect(
            x: pageFrame.minX + clamped.minX * pageFrame.width,
            y: pageFrame.minY + (1 - clamped.maxY) * pageFrame.height,
            width: clamped.width * pageFrame.width,
            height: clamped.height * pageFrame.height
        )
    }

    // MARK: Private

    /// 把归一化框夹到单位正方形内；空框/完全越界返回 nil。
    private static func clampedUnitRect(_ rect: CGRect) -> CGRect? {
        let standardized = rect.standardized
        let clamped = standardized.intersection(CGRect(x: 0, y: 0, width: 1, height: 1))
        guard !clamped.isNull, clamped.width > 0, clamped.height > 0 else { return nil }
        return clamped
    }

    private static func localPoint(
        u: CGFloat,
        v: CGFloat,
        displayWidth: CGFloat,
        displayHeight: CGFloat,
        unrotatedWidth: CGFloat,
        unrotatedHeight: CGFloat,
        rotation: Int
    ) -> CGPoint {
        let xd = u * displayWidth
        let yd = v * displayHeight
        switch rotation {
        case 90: return CGPoint(x: unrotatedWidth - yd, y: xd)
        case 180: return CGPoint(x: unrotatedWidth - xd, y: unrotatedHeight - yd)
        case 270: return CGPoint(x: yd, y: unrotatedHeight - xd)
        default: return CGPoint(x: xd, y: yd)
        }
    }
}

// MARK: - 账号隔离加密 OCR 页缓存

/// 扫描件透明文本层的账号级加密页缓存（系统 SQLite3 + CryptoKit AES-256-GCM）。
///
/// - 与 `EncryptedSQLiteCacheStore` 共用同一账号库文件（`Cache-v1/<account>.sqlite`）和同一
///   Keychain 缓存密钥（`LocalKeychainKeyStore.cacheService`），新增 `ocr_pages` 表；
///   退登调用 `destroyKey(for:)`（或 `EncryptedSQLiteCacheStore.destroyKey`）即连密文文件与
///   账号密钥一起物理销毁。`clear(for:)` 只清 `ocr_pages` 行，不误伤会话缓存。
/// - 每条密文 AAD 绑定 `ocr:<account.identifier>:<docSHA256>:<pageIndex>`，不可跨账号/跨页重放。
/// - `maxPages`（默认 2000）按 `updated_at` 做 LRU 淘汰；load 命中也会刷新时间戳。
public actor VisionOCRPageCache {
    public typealias KeyProvider = @Sendable (AccountNamespace, Bool) throws -> SymmetricKey

    public static let defaultMaxPages = 2000
    public static let tableName = "ocr_pages"

    private let directory: URL
    private let keyProvider: KeyProvider
    private let usesKeychainKeys: Bool
    private let maxPages: Int
    private var keyCache: [AccountNamespace: SecureKeyBox] = [:]
    private var logicalClock: Double = 0

    public init(
        directory: URL? = nil,
        maxPages: Int = VisionOCRPageCache.defaultMaxPages,
        keyProvider: KeyProvider? = nil
    ) {
        self.directory = directory ?? URL.applicationSupportDirectory
            .appending(path: Bundle.main.bundleIdentifier ?? "Fachuan")
            .appending(path: "Cache-v1", directoryHint: .isDirectory)
        self.maxPages = max(1, maxPages)
        self.usesKeychainKeys = keyProvider == nil
        self.keyProvider = keyProvider ?? Self.keychainKey
    }

    public static func cacheKey(docSHA256: String, pageIndex: Int) -> String {
        "\(docSHA256):\(pageIndex)"
    }

    /// 文档内容 SHA-256（64 位小写 hex），用于缓存键与账号内文档隔离。
    public static func documentDigest(of data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    /// 缓存的 AAD 绑定（账号 + 记录键）；单测用它钉住跨账号不可解密。
    static func aad(for account: AccountNamespace, cacheKey: String) -> Data {
        Data("ocr:\(account.identifier):\(cacheKey)".utf8)
    }

    // MARK: Load / Save

    public func load(docSHA256: String, pageIndex: Int, for account: AccountNamespace) -> RecognizedPageIndex? {
        let cacheKey = Self.cacheKey(docSHA256: docSHA256, pageIndex: pageIndex)
        guard let dbURL = databaseURL(for: account),
              FileManager.default.fileExists(atPath: dbURL.path),
              let key = try? symmetricKey(for: account, create: false) else { return nil }

        var sealedData: Data?
        withDatabase(at: dbURL, createIfNeeded: false) { db in
            var stmt: OpaquePointer?
            defer { sqlite3_finalize(stmt) }
            let sql = "SELECT sealed_payload FROM ocr_pages WHERE cache_key = ? LIMIT 1;"
            guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else { return }
            sqlite3_bind_text(stmt, 1, cacheKey, -1, visionSQLiteTransient)
            if sqlite3_step(stmt) == SQLITE_ROW, let bytes = sqlite3_column_blob(stmt, 0) {
                let count = Int(sqlite3_column_bytes(stmt, 0))
                sealedData = Data(bytes: bytes, count: count)
            }
        }
        guard let sealed = sealedData else { return nil }
        do {
            let box = try AES.GCM.SealedBox(combined: sealed)
            let plaintext = try AES.GCM.open(
                box,
                using: key,
                authenticating: Self.aad(for: account, cacheKey: cacheKey)
            )
            let page = try JSONDecoder().decode(RecognizedPageIndex.self, from: plaintext)
            guard page.docSHA256 == docSHA256, page.pageIndex == pageIndex else { return nil }
            touch(cacheKey: cacheKey, at: dbURL)
            return page
        } catch {
            FachuanLog.record(.cache_decrypt_or_decode_failed, level: .warning)
            return nil
        }
    }

    public func save(_ page: RecognizedPageIndex, for account: AccountNamespace) {
        guard let dbURL = databaseURL(for: account) else { return }
        let cacheKey = Self.cacheKey(docSHA256: page.docSHA256, pageIndex: page.pageIndex)
        do {
            let key = try symmetricKey(for: account, create: true)
            let plaintext = try JSONEncoder().encode(page)
            let sealed = try AES.GCM.seal(
                plaintext,
                using: key,
                authenticating: Self.aad(for: account, cacheKey: cacheKey)
            )
            guard let combined = sealed.combined else { return }
            try ensureDirectory()
            let timestamp = nextTimestamp()
            withDatabase(at: dbURL, createIfNeeded: true) { db in
                var stmt: OpaquePointer?
                defer { sqlite3_finalize(stmt) }
                let sql = """
                INSERT INTO ocr_pages (cache_key, updated_at, sealed_payload)
                VALUES (?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    sealed_payload = excluded.sealed_payload;
                """
                guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else { return }
                sqlite3_bind_text(stmt, 1, cacheKey, -1, visionSQLiteTransient)
                sqlite3_bind_double(stmt, 2, timestamp)
                combined.withUnsafeBytes { raw in
                    _ = sqlite3_bind_blob(stmt, 3, raw.baseAddress, Int32(combined.count), visionSQLiteTransient)
                }
                sqlite3_step(stmt)
            }
            protectFile(at: dbURL)
            evictLeastRecentlyUsed(at: dbURL)
        } catch {
            FachuanLog.record(.cache_write_failed, level: .warning)
        }
    }

    /// 只清空该账号的 OCR 页（保留同库的会话缓存）。
    public func clear(for account: AccountNamespace) {
        guard let dbURL = databaseURL(for: account),
              FileManager.default.fileExists(atPath: dbURL.path) else { return }
        withDatabase(at: dbURL, createIfNeeded: false) { db in
            sqlite3_exec(db, "DELETE FROM ocr_pages;", nil, nil, nil)
        }
        FachuanLog.record(.offline_cache_cleared, level: .info)
    }

    /// 屏锁/退后台：只擦内存中的对称密钥，不动磁盘密文与 Keychain 项。
    public func evictKey(for account: AccountNamespace) {
        keyCache.removeValue(forKey: account)?.wipe()
    }

    /// 退登物理销毁：删密文库文件 → 删账号缓存密钥 → 擦内存密钥（幂等）。
    public func destroyKey(for account: AccountNamespace) {
        destroyLocked(for: account)
    }

    // MARK: Encrypted SQLite I/O

    private func touch(cacheKey: String, at dbURL: URL) {
        let timestamp = nextTimestamp()
        withDatabase(at: dbURL, createIfNeeded: false) { db in
            var stmt: OpaquePointer?
            defer { sqlite3_finalize(stmt) }
            let sql = "UPDATE ocr_pages SET updated_at = ? WHERE cache_key = ?;"
            guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else { return }
            sqlite3_bind_double(stmt, 1, timestamp)
            sqlite3_bind_text(stmt, 2, cacheKey, -1, visionSQLiteTransient)
            sqlite3_step(stmt)
        }
    }

    private func evictLeastRecentlyUsed(at dbURL: URL) {
        withDatabase(at: dbURL, createIfNeeded: false) { db in
            var stmt: OpaquePointer?
            defer { sqlite3_finalize(stmt) }
            let sql = """
            DELETE FROM ocr_pages
            WHERE cache_key NOT IN (
                SELECT cache_key FROM ocr_pages
                ORDER BY updated_at DESC
                LIMIT ?
            );
            """
            guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else { return }
            sqlite3_bind_int(stmt, 1, Int32(maxPages))
            sqlite3_step(stmt)
        }
    }

    private func destroyLocked(for account: AccountNamespace) {
        if let dbURL = databaseURL(for: account) {
            let fm = FileManager.default
            for suffix in ["", "-wal", "-shm"] {
                try? fm.removeItem(at: URL(fileURLWithPath: dbURL.path + suffix))
            }
        }
        if usesKeychainKeys {
            LocalKeychainKeyStore.delete(service: LocalKeychainKeyStore.cacheService, account: account.identifier)
        }
        keyCache.removeValue(forKey: account)?.wipe()
    }

    /// 同一 actor 内严格单调递增，避免同毫秒写入导致 LRU 次序不稳定。
    private func nextTimestamp() -> Double {
        let now = Date().timeIntervalSince1970
        logicalClock = max(now, logicalClock + 0.000_001)
        return logicalClock
    }

    private func databaseURL(for account: AccountNamespace) -> URL? {
        guard account.isPersistent,
              account.identifier.count == 64,
              account.identifier.allSatisfy(\.isHexDigit) else {
            return nil
        }
        return directory.appending(path: "\(account.identifier).sqlite")
    }

    private func ensureDirectory() throws {
        try FileManager.default.createDirectory(
            at: directory,
            withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700]
        )
        try? FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: directory.path)
        var folder = directory
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try folder.setResourceValues(values)
    }

    private func protectFile(at url: URL) {
        var mutable = url
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? mutable.setResourceValues(values)
        #if os(iOS)
        try? FileManager.default.setAttributes(
            [.protectionKey: FileProtectionType.complete],
            ofItemAtPath: url.path
        )
        #endif
    }

    private func withDatabase(at url: URL, createIfNeeded: Bool, body: (OpaquePointer) -> Void) {
        var db: OpaquePointer?
        let flags = createIfNeeded
            ? (SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE | SQLITE_OPEN_FULLMUTEX)
            : (SQLITE_OPEN_READWRITE | SQLITE_OPEN_FULLMUTEX)
        guard sqlite3_open_v2(url.path, &db, flags, nil) == SQLITE_OK, let db else {
            if let db { sqlite3_close(db) }
            return
        }
        defer { sqlite3_close(db) }
        sqlite3_busy_timeout(db, 1500)
        if createIfNeeded {
            sqlite3_exec(db, "PRAGMA journal_mode=WAL;", nil, nil, nil)
            sqlite3_exec(
                db,
                "CREATE TABLE IF NOT EXISTS ocr_pages (cache_key TEXT PRIMARY KEY, updated_at REAL NOT NULL, sealed_payload BLOB NOT NULL);",
                nil, nil, nil
            )
            sqlite3_exec(
                db,
                "CREATE INDEX IF NOT EXISTS idx_ocr_pages_updated_at ON ocr_pages(updated_at);",
                nil, nil, nil
            )
        }
        body(db)
    }

    private func symmetricKey(for account: AccountNamespace, create: Bool) throws -> SymmetricKey {
        if let cached = keyCache[account] { return cached.symmetricKey }
        let key = try keyProvider(account, create)
        keyCache[account] = SecureKeyBox(key)
        return key
    }

    private static func keychainKey(_ account: AccountNamespace, create: Bool) throws -> SymmetricKey {
        try LocalKeychainKeyStore.loadOrCreate(
            service: LocalKeychainKeyStore.cacheService,
            account: account.identifier,
            create: create
        )
    }
}

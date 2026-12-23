import CryptoKit
import Foundation
#if canImport(Darwin)
import Darwin
#endif

/// 可零化的 256-bit 对称密钥容器：`wipe()` 主动覆写字节缓冲区，`deinit` 兜底擦除。
///
/// 纵深防御而非数学保证：`CryptoKit` / `Foundation` 在加解密调用瞬间仍会产生临时明文拷贝，
/// 这里的价值只是把「长期驻留内存的密钥」窗口缩到最短，并让屏锁驱逐有确定的落点。
public final class SecureKeyBox {
    private var bytes: [UInt8]

    public init(_ key: SymmetricKey) {
        bytes = key.withUnsafeBytes { Array($0) }
    }

    public init(bytes: [UInt8]) {
        self.bytes = bytes
    }

    /// 每次取用生成一份新的 `SymmetricKey` 值；不要在外部长期持有它。
    public var symmetricKey: SymmetricKey {
        SymmetricKey(data: Data(bytes))
    }

    public var isWiped: Bool { bytes.allSatisfy { $0 == 0 } }

    /// 用 `memset_s` 覆写并释放缓冲区（`memset_s` 语义上保证不被优化器消除）。
    public func wipe() {
        guard !bytes.isEmpty else { return }
        bytes.withUnsafeMutableBytes { raw in
            guard let base = raw.baseAddress, raw.count > 0 else { return }
            #if canImport(Darwin)
            _ = memset_s(base, raw.count, 0, raw.count)
            #else
            _ = memset(base, 0, raw.count)
            #endif
        }
        bytes.removeAll(keepingCapacity: false)
    }

    deinit {
        wipe()
    }
}

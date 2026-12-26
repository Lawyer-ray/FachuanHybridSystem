package top.xlaw.fachuan.data.draft

import android.content.Context
import top.xlaw.fachuan.core.security.CryptoProvider
import top.xlaw.fachuan.core.state.DraftStorage
import top.xlaw.fachuan.data.crypto.KeystoreCryptoProvider
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.security.MessageDigest
import java.util.concurrent.ConcurrentHashMap

/**
 * 生产 [DraftStorage]：按 `accountId` 把草稿档案加密原子写入
 * `context.filesDir/drafts/<accountId>.v1`（对齐 REVIEW §2.3「CryptoProvider + 私有文件密文原子写，
 * allowBackup=false」与 §3 `DraftBook` 按账号隔离；Apple `ProtectedDraftStorage` 同口径）。
 *
 * - `accountId` 只允许 `[A-Za-z0-9_-]`，其余抛 [IllegalArgumentException]（杜绝路径穿越）。
 * - [read] 文件不存在返回 null；读取/解密失败原样抛异常（`DraftBook` 据此转内存-only，绝不以空档案覆盖原件）。
 * - [write] 先 `CryptoProvider.encrypt` 再 tmp → rename 原子替换；失败抛异常。
 *   同步契约不变；额外维护「上次落盘/读出的明文 SHA-256」内存指纹：同一账号内容未变且文件仍在时跳过
 *   重新加密 + fsync（AES-GCM 随机 IV 使密文每次不同，必须按明文判重），避免无谓的 Keystore IPC 与闪存写。
 * - [wipe] 删除密文与临时文件（幂等），同时清除指纹。
 */
class EncryptedDraftStorage internal constructor(directory: File, private val crypto: CryptoProvider) : DraftStorage {
    constructor(context: Context, crypto: CryptoProvider = KeystoreCryptoProvider(context)) :
        this(File(context.filesDir, DRAFTS_DIR), crypto)

    private val directory: File = directory
    private val lastWrittenDigest = ConcurrentHashMap<String, String>()

    override fun read(accountId: String): ByteArray? {
        val file = fileFor(accountId)
        if (!file.exists()) return null
        val ciphertext = file.readText(Charsets.UTF_8)
        val plaintext = crypto.decrypt(ciphertext)
        val bytes = plaintext.toByteArray(Charsets.UTF_8)
        lastWrittenDigest[accountId] = digest(bytes)
        return bytes
    }

    override fun write(accountId: String, data: ByteArray) {
        val file = fileFor(accountId)
        val fingerprint = digest(data)
        if (lastWrittenDigest[accountId] == fingerprint && file.isFile) return
        val ciphertext = crypto.encrypt(String(data, Charsets.UTF_8))
        writeAtomically(file, ciphertext)
        lastWrittenDigest[accountId] = fingerprint
    }

    override fun wipe(accountId: String) {
        val file = fileFor(accountId)
        file.delete()
        tempFileFor(file).delete()
        lastWrittenDigest.remove(accountId)
    }

    private fun fileFor(accountId: String): File {
        require(ACCOUNT_ID_PATTERN.matches(accountId)) { "accountId 只允许 [A-Za-z0-9_-]" }
        return File(directory, "$accountId.v1")
    }

    private fun tempFileFor(file: File): File = File(directory, "${file.name}.tmp")

    private fun digest(data: ByteArray): String {
        val hash = MessageDigest.getInstance("SHA-256").digest(data)
        return hash.joinToString(separator = "") { (it.toInt() and 0xFF).toString(16).padStart(2, '0') }
    }

    private fun writeAtomically(file: File, ciphertext: String) {
        if (!directory.exists() && !directory.mkdirs()) {
            throw IOException("无法创建草稿目录")
        }
        val tempFile = tempFileFor(file)
        try {
            FileOutputStream(tempFile).use { out ->
                out.write(ciphertext.toByteArray(Charsets.UTF_8))
                out.flush()
                out.fd.sync()
            }
            if (!tempFile.renameTo(file)) {
                throw IOException("草稿文件原子重命名失败")
            }
        } catch (e: Exception) {
            // 失败不留半截临时文件
            tempFile.delete()
            throw e
        }
    }

    companion object {
        const val DRAFTS_DIR = "drafts"
        private val ACCOUNT_ID_PATTERN = Regex("[A-Za-z0-9_-]+")
    }
}

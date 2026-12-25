package top.xlaw.fachuan.data.draft

import android.content.Context
import top.xlaw.fachuan.core.security.CryptoProvider
import top.xlaw.fachuan.core.state.DraftStorage
import top.xlaw.fachuan.data.crypto.KeystoreCryptoProvider
import java.io.File
import java.io.FileOutputStream
import java.io.IOException

/**
 * 生产 [DraftStorage]：按 `accountId` 把草稿档案加密原子写入
 * `context.filesDir/drafts/<accountId>.v1`（对齐 REVIEW §2.3「CryptoProvider + 私有文件密文原子写，
 * allowBackup=false」与 §3 `DraftBook` 按账号隔离；Apple `ProtectedDraftStorage` 同口径）。
 *
 * - `accountId` 只允许 `[A-Za-z0-9_-]`，其余抛 [IllegalArgumentException]（杜绝路径穿越）。
 * - [read] 文件不存在返回 null；读取/解密失败原样抛异常（`DraftBook` 据此转内存-only，绝不以空档案覆盖原件）。
 * - [write] 先 `CryptoProvider.encrypt` 再 tmp → rename 原子替换；失败抛异常。
 * - [wipe] 删除密文与临时文件（幂等）。
 */
class EncryptedDraftStorage(context: Context, private val crypto: CryptoProvider = KeystoreCryptoProvider(context)) :
    DraftStorage {
    private val directory: File = File(context.filesDir, DRAFTS_DIR)

    override fun read(accountId: String): ByteArray? {
        val file = fileFor(accountId)
        if (!file.exists()) return null
        val ciphertext = file.readText(Charsets.UTF_8)
        val plaintext = crypto.decrypt(ciphertext)
        return plaintext.toByteArray(Charsets.UTF_8)
    }

    override fun write(accountId: String, data: ByteArray) {
        val file = fileFor(accountId)
        val ciphertext = crypto.encrypt(String(data, Charsets.UTF_8))
        writeAtomically(file, ciphertext)
    }

    override fun wipe(accountId: String) {
        val file = fileFor(accountId)
        file.delete()
        tempFileFor(file).delete()
    }

    private fun fileFor(accountId: String): File {
        require(ACCOUNT_ID_PATTERN.matches(accountId)) { "accountId 只允许 [A-Za-z0-9_-]" }
        return File(directory, "$accountId.v1")
    }

    private fun tempFileFor(file: File): File = File(directory, "${file.name}.tmp")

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
            tempFile.delete()
            throw e
        }
    }

    companion object {
        const val DRAFTS_DIR = "drafts"
        private val ACCOUNT_ID_PATTERN = Regex("[A-Za-z0-9_-]+")
    }
}

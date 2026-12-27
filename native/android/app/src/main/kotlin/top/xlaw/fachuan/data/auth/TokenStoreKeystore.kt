package top.xlaw.fachuan.data.auth

import android.content.Context
import top.xlaw.fachuan.core.auth.TokenStore
import top.xlaw.fachuan.core.model.FachuanJson
import top.xlaw.fachuan.core.model.TokenPair
import top.xlaw.fachuan.core.security.CryptoProvider
import top.xlaw.fachuan.core.security.CryptoUnavailableException
import top.xlaw.fachuan.data.crypto.KeystoreCryptoProvider
import java.io.File
import java.io.FileOutputStream
import java.io.IOException

/**
 * 生产 [TokenStore]：`TokenPair` 序列化 JSON 后用 Keystore AES-GCM 加密，原子写入应用私有目录
 * `context.filesDir/token_pair.v1`（对齐 REVIEW §2.3「加密底座：CryptoProvider + 私有文件密文原子写，
 * allowBackup=false」与 §3 `auth/TokenStore`）。
 *
 * - [load] 文件不存在 / 读取失败 / 解密失败 / JSON 损坏一律返回 null，不抛异常；
 *   唯一例外是 Keystore 密钥暂时不可用（C-16：设备未解锁，`CryptoUnavailableException`）时原样抛出，
 *   由 `AuthManager` 视为「本次读不到、稍后重试」，避免把暂时态误判为未登录。
 * - [save] 失败统一抛 [IllegalStateException]（`AuthManager.persist` 只捕获 `RuntimeException`，
 *   借此走内存副本兜底，避免已到手的新 token 因落盘失败而丢失）。
 * - [clear] 删除密文与临时文件，可重复调用（幂等）。
 *
 * 读盘频率由 [top.xlaw.fachuan.core.auth.AuthManager] 的内存常驻副本收敛（首次 `load()` 后不再读盘）；
 * 本类每次 `load()` 仍只做一次文件读 + 一次解密。
 */
class TokenStoreKeystore internal constructor(directory: File, private val crypto: CryptoProvider) : TokenStore {
    constructor(context: Context, crypto: CryptoProvider = KeystoreCryptoProvider(context)) :
        this(context.filesDir, crypto)

    private val directory: File = directory
    private val file = File(directory, FILE_NAME)
    private val tempFile = File(directory, "$FILE_NAME.tmp")

    override fun load(): TokenPair? = try {
        if (file.exists()) {
            val ciphertext = file.readText(Charsets.UTF_8)
            val json = crypto.decrypt(ciphertext)
            FachuanJson.decodeFromString(TokenPair.serializer(), json)
        } else {
            null
        }
    } catch (e: CryptoUnavailableException) {
        throw e
    } catch (_: Exception) {
        null
    }

    override fun save(tokens: TokenPair) {
        try {
            val json = FachuanJson.encodeToString(TokenPair.serializer(), tokens)
            val ciphertext = crypto.encrypt(json)
            writeAtomically(ciphertext)
        } catch (e: Exception) {
            throw IllegalStateException("凭证加密落盘失败", e)
        }
    }

    override fun clear() {
        file.delete()
        tempFile.delete()
    }

    private fun writeAtomically(ciphertext: String) {
        if (!directory.exists() && !directory.mkdirs()) {
            throw IOException("无法创建凭证目录")
        }
        try {
            FileOutputStream(tempFile).use { out ->
                out.write(ciphertext.toByteArray(Charsets.UTF_8))
                out.flush()
                out.fd.sync()
            }
            if (!tempFile.renameTo(file)) {
                throw IOException("凭证文件原子重命名失败")
            }
        } catch (e: Exception) {
            tempFile.delete()
            throw e
        }
    }

    companion object {
        const val FILE_NAME = "token_pair.v1"
    }
}

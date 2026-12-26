package top.xlaw.fachuan.core.sms

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import java.security.MessageDigest
import java.time.Instant

/**
 * 法院短信本地过滤引擎（纯 Kotlin/JVM，零 Android 依赖；对齐后端
 * `apps/automation/services/sms/sms_parser_service.py` 与 `court_sms_delivery_dedup.py`）。
 *
 * 隐私原则：宁可保守放行高置信法院/仲裁短信，绝不把登录验证码、银行交易、快递、私人聊天发往服务器。
 */
object CourtSmsFilter {
    enum class MatchReason(val label: String) {
        DELIVERY_LINK("法院送达链接"),
        CASE_NUMBER("法院案号"),
        SENDER_12368_KEYWORD("12368 号段+法院词"),
        SENDER_AND_KEYWORDS("服务号段+法院词"),
    }

    data class MatchResult(val reason: MatchReason, val normalizedSender: String)

    /** 10 分钟幂等时间窗（与后端 `DUPLICATE_WINDOW_SECONDS = 600` 一致）。 */
    private const val DEDUP_WINDOW_SECONDS = 600L

    // 五大法院送达链接特征（与后端 SMSParserService 保持同构）
    private val zxfwLinkRegex = Regex(
        """https?://[^\s/]+/zxfw/#/pagesAjkj/app/wssd/index\?[^\s]*?(?=.*qdbh=[^\s&]+)(?=.*sdbh=[^\s&]+)(?=.*sdsin=[^\s&]+)[^\s]*""",
        RegexOption.IGNORE_CASE,
    )
    private val gdemsLinkRegex = Regex("""https?://[^\s/]+/v3/dzsd/[a-zA-Z0-9]+""", RegexOption.IGNORE_CASE)
    private val jysdLinkRegex = Regex("""https?://[^\s/]+/sd\?key=[a-zA-Z0-9_\-]+""", RegexOption.IGNORE_CASE)
    private val hbfyPublicLinkRegex = Regex("""https?://[^\s/]+/hb/msg=[a-zA-Z0-9]+""", RegexOption.IGNORE_CASE)
    private val hbfyAccountLinkRegex = Regex("""https?://[^\s/]+/sfsddz\b""", RegexOption.IGNORE_CASE)
    private val sfdwLinkRegex = Regex("""https?://[^\s/]+/sfsdw//?r/[a-zA-Z0-9]+""", RegexOption.IGNORE_CASE)

    // 标准中国法院/仲裁案号（如（20XX）某某民初某某号）
    private val caseNumberRegex = Regex(
        """[（(](?:19|20)\d{2}[）)][\u4e00-\u9fa5A-Za-z0-9]{1,12}[民刑行执赔破知海财保督认管诉协仲调][\u4e00-\u9fa5]{0,4}\d+号""",
    )

    private val otpExcludeKeywords = listOf(
        "验证码",
        "校验码",
        "动态码",
        "动态密码",
        "随机码",
        "登录码",
        "授权码",
    )

    private val courtKeywords = listOf(
        "法院",
        "人民法庭",
        "审判庭",
        "仲裁",
        "送达",
        "开庭",
        "传票",
        "立案",
        "判决书",
        "裁定书",
        "调解书",
        "应诉",
        "举证",
        "执行通知",
        "执行裁定",
        "财产保全",
        "保全",
        "查封",
        "冻结",
        "诉讼费",
        "交费通知",
        "结案",
        "撤诉",
        "质证",
        "听证",
        "庭审",
        "合议庭",
        "书记员",
        "法官",
        "电子送达",
        "诉讼服务",
    )

    /** 号码归一化：只留数字，剥掉前导国家码 `86`（与后端 `_device_sender_allowed` 同口径）。 */
    fun normalizeSender(raw: String): String {
        val digits = buildString(raw.length) {
            for (ch in raw) {
                if (ch in '0'..'9') append(ch)
            }
        }
        return if (digits.startsWith("86") && digits.length > 6) digits.substring(2) else digits
    }

    /** 是否属于 `12368` 司法服务热线号段（用于权限自检与高置信判定）。 */
    fun is12368Sender(raw: String): Boolean {
        val normalized = normalizeSender(raw)
        return normalized.startsWith("12368") || normalized.contains("12368")
    }

    /** 是否属于常见法院/机构下行号段（`12368` / `1069*` / `1068*` / `1065*` / 固话）。 */
    fun isCourtServiceSender(normalized: String): Boolean {
        if (normalized.isEmpty()) return false
        if (normalized.startsWith("12368") || normalized.contains("12368")) return true
        if (normalized.startsWith("1069") || normalized.startsWith("1068") || normalized.startsWith("1065")) return true
        // 国内区号座机（如 010/020/0755 等 10~12 位，以 0 开头）
        if (normalized.startsWith("0") && normalized.length in 10..12) return true
        return false
    }

    fun hasCourtDeliveryLink(body: String): Boolean = zxfwLinkRegex.containsMatchIn(body) ||
        gdemsLinkRegex.containsMatchIn(body) ||
        jysdLinkRegex.containsMatchIn(body) ||
        hbfyPublicLinkRegex.containsMatchIn(body) ||
        hbfyAccountLinkRegex.containsMatchIn(body) ||
        sfdwLinkRegex.containsMatchIn(body)

    fun hasCaseNumber(body: String): Boolean = caseNumberRegex.containsMatchIn(body)

    /** 判定单条短信是否属于应上报的法院/仲裁短信；非目标短信返回 null。 */
    fun match(sender: String, body: String): MatchResult? {
        val trimmed = body.trim()
        if (trimmed.isEmpty()) return null
        val normalized = normalizeSender(sender)

        // 1. 电子送达链接（最高置信，优先于验证码排除——司法送达网短信常同时含链接与查阅验证码）
        if (hasCourtDeliveryLink(trimmed)) {
            return MatchResult(MatchReason.DELIVERY_LINK, normalized)
        }

        // 2. 强排除：纯登录/业务验证码（即使来自 12368/1069 且含“法院在线服务”，也不进法院文书流程）
        val isOtpLike = otpExcludeKeywords.any { trimmed.contains(it) }
        val hasCase = hasCaseNumber(trimmed)
        if (isOtpLike && !hasCase) {
            return null
        }

        // 3. 标准法院案号
        if (hasCase) {
            return MatchResult(MatchReason.CASE_NUMBER, normalized)
        }

        // 4. 服务号段 + 法院语义关键词组合
        if (!isCourtServiceSender(normalized)) return null
        val hitCount = courtKeywords.count { trimmed.contains(it) }
        if (is12368Sender(normalized) && hitCount >= 1) {
            return MatchResult(MatchReason.SENDER_12368_KEYWORD, normalized)
        }
        if (hitCount >= 2) {
            return MatchResult(MatchReason.SENDER_AND_KEYWORDS, normalized)
        }
        return null
    }

    /** 生成与后端 `build_delivery_event_key` 同口径的 10 分钟幂等去重哈希（SHA-256 十六进制）。 */
    fun dedupHash(receivedAtMillis: Long, content: String): String {
        val bucket = (receivedAtMillis / 1000L) / DEDUP_WINDOW_SECONDS
        val payload = "$bucket|${content.trim()}"
        val digest = MessageDigest.getInstance("SHA-256").digest(payload.toByteArray(Charsets.UTF_8))
        return buildString(digest.size * 2) {
            for (b in digest) {
                val v = b.toInt() and 0xFF
                append("0123456789abcdef"[v ushr 4])
                append("0123456789abcdef"[v and 0x0F])
            }
        }
    }

    /** 转成带时区的 ISO-8601 字符串（后端 `CourtSMSSubmitIn.received_at` 要求带时区）。 */
    fun formatReceivedAtIso(receivedAtMillis: Long): String = Instant.ofEpochMilli(receivedAtMillis).toString()

    /** 清洗手机号后四位：仅保留 4 位字母/数字，不足或超长返回 null。 */
    fun normalizePhoneTail4(raw: String?): String? {
        val cleaned = buildString {
            for (ch in raw.orEmpty()) {
                if (ch.isLetterOrDigit()) append(ch)
            }
        }
        return cleaned.takeIf { it.length == 4 }
    }
}

/** 后端 `POST /api/v1/automation/court-sms` 返回结构（宽容字段）。 */
@Serializable
data class CourtSmsSubmitResponse(val success: Boolean = false, val data: CourtSmsSubmitData? = null)

@Serializable
data class CourtSmsSubmitData(
    val id: Int = 0,
    val status: String = "",
    @SerialName("created_at") val createdAt: String? = null,
)

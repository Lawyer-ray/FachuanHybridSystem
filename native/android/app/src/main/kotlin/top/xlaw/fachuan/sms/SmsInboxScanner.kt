package top.xlaw.fachuan.sms

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.os.PowerManager
import android.provider.Telephony
import androidx.core.content.ContextCompat
import top.xlaw.fachuan.core.sms.CourtSmsFilter

/** 命中本地法院规则的系统收件箱短信。 */
data class MatchedInboxSms(
    val systemSmsId: Long,
    val sender: String,
    val body: String,
    val receivedAtMs: Long,
    val matchReason: CourtSmsFilter.MatchReason,
)

/** 增量扫描结果（`maxSystemId` 写回游标；未读到任何行时保持原游标）。 */
data class IncrementalScanResult(val matched: List<MatchedInboxSms>, val maxSystemId: Long, val totalChecked: Int)

/** 收件箱可见性体检报告（专治小米 HyperOS 等国产 ROM 默认拦截 12368 通知类短信）。 */
data class InboxVisibilityReport(
    val hasReadSmsPermission: Boolean,
    val hasReceiveSmsPermission: Boolean,
    val ignoringBatteryOptimizations: Boolean,
    val totalScanned: Int,
    val count12368: Int,
    val countMatchedRecent7Days: Int,
    val latestSystemId: Long,
    val romGuide: RomPermissionGuide,
    val queryError: String? = null,
)

/** 按手机厂商给出的后台自启动与通知类短信指引。 */
data class RomPermissionGuide(val brandLabel: String, val needsNotificationSmsNote: Boolean, val steps: String) {
    companion object {
        fun detect(manufacturer: String = Build.MANUFACTURER, brand: String = Build.BRAND): RomPermissionGuide {
            val m = "$manufacturer $brand".lowercase()
            return when {
                m.contains("xiaomi") || m.contains("redmi") || m.contains("poco") -> RomPermissionGuide(
                    brandLabel = "小米 / HyperOS",
                    needsNotificationSmsNote = true,
                    steps = "1) 权限管理 → 短信 → 同时开启「读取短信」与「通知类短信（始终允许）」（若开关置灰提示受限，先在应用信息右上角 ⋮ 点「允许受限设置」）；" +
                        "2) 开启「自启动」；3) 省电策略选「无限制」。",
                )

                m.contains("huawei") || m.contains("honor") -> RomPermissionGuide(
                    brandLabel = "华为 / 荣耀",
                    needsNotificationSmsNote = true,
                    steps = "1) 权限管理开启短信读取；2) 应用启动管理改为「手动管理」并允许自启动/后台活动；" +
                        "3) 如收不到 12368，检查短信权限中的通知类短信选项。",
                )

                m.contains("oppo") || m.contains("oneplus") || m.contains("realme") -> RomPermissionGuide(
                    brandLabel = "OPPO / 一加 / ColorOS",
                    needsNotificationSmsNote = true,
                    steps = "1) 应用权限开启短信权限；2) 电池管理开启「允许自启动」与「允许后台运行」。",
                )

                m.contains("vivo") || m.contains("iqoo") -> RomPermissionGuide(
                    brandLabel = "vivo / OriginOS",
                    needsNotificationSmsNote = true,
                    steps = "1) 应用权限开启「读取短信」与「通知类短信」；2) 电池管理允许后台高耗电与自启动。",
                )

                else -> RomPermissionGuide(
                    brandLabel = manufacturer.ifBlank { "Android" },
                    needsNotificationSmsNote = false,
                    steps = "开启「读取短信」权限并加入电池优化白名单即可。",
                )
            }
        }
    }
}

/**
 * 系统短信收件箱（`content://sms/inbox`）扫描器。
 *
 * 系统默认短信 App 落库时已将运营商拆分的长短信完整拼接，因此扫描收件箱天然避免
 * `SMS_RECEIVED` 分片截断丢 `sdsin` 的问题。所有路径均不记录短信正文与号码到日志。
 */
object SmsInboxScanner {
    private const val DAY_MS = 24L * 60L * 60L * 1000L
    private const val DIAGNOSE_SCAN_LIMIT = 2000
    private val PROJECTION = arrayOf(
        Telephony.Sms._ID,
        Telephony.Sms.ADDRESS,
        Telephony.Sms.BODY,
        Telephony.Sms.DATE,
    )

    fun hasReadSmsPermission(context: Context): Boolean =
        ContextCompat.checkSelfPermission(context, Manifest.permission.READ_SMS) ==
            PackageManager.PERMISSION_GRANTED

    fun hasReceiveSmsPermission(context: Context): Boolean =
        ContextCompat.checkSelfPermission(context, Manifest.permission.RECEIVE_SMS) ==
            PackageManager.PERMISSION_GRANTED

    fun isIgnoringBatteryOptimizations(context: Context): Boolean {
        val pm = context.getSystemService(PowerManager::class.java) ?: return false
        return pm.isIgnoringBatteryOptimizations(context.packageName)
    }

    /**
     * 增量扫描新短信：
     * - 已有游标（`afterSystemId > 0`）：仅查 `_id > afterSystemId`，毫秒级完成；
     * - 首次开启（`afterSystemId <= 0`）：只回溯最近 [firstRunLookbackMs]（默认 24 小时），
     *   避免一次性把几年前的历史短信全量灌入后端，同时将游标推进到当前最新 `_id`。
     */
    fun scanIncremental(
        context: Context,
        afterSystemId: Long,
        nowMs: Long = System.currentTimeMillis(),
        firstRunLookbackMs: Long = DAY_MS,
        maxRows: Int = 200,
    ): IncrementalScanResult {
        if (!hasReadSmsPermission(context)) {
            return IncrementalScanResult(emptyList(), afterSystemId, 0)
        }
        val selection: String
        val selectionArgs: Array<String>
        val sortOrder: String
        if (afterSystemId > 0L) {
            selection = "${Telephony.Sms._ID} > ?"
            selectionArgs = arrayOf(afterSystemId.toString())
            sortOrder = "${Telephony.Sms._ID} ASC"
        } else {
            val cutoff = (nowMs - firstRunLookbackMs).coerceAtLeast(0L)
            selection = "${Telephony.Sms.DATE} >= ?"
            selectionArgs = arrayOf(cutoff.toString())
            sortOrder = "${Telephony.Sms._ID} DESC"
        }

        val matched = mutableListOf<MatchedInboxSms>()
        var maxId = afterSystemId
        var checked = 0

        try {
            context.contentResolver.query(
                Telephony.Sms.Inbox.CONTENT_URI,
                PROJECTION,
                selection,
                selectionArgs,
                sortOrder,
            )?.use { cursor ->
                val idIdx = cursor.getColumnIndex(Telephony.Sms._ID)
                val addrIdx = cursor.getColumnIndex(Telephony.Sms.ADDRESS)
                val bodyIdx = cursor.getColumnIndex(Telephony.Sms.BODY)
                val dateIdx = cursor.getColumnIndex(Telephony.Sms.DATE)
                if (idIdx < 0 || addrIdx < 0 || bodyIdx < 0 || dateIdx < 0) return@use
                while (cursor.moveToNext() && checked < maxRows) {
                    checked += 1
                    val id = cursor.getLong(idIdx)
                    if (id > maxId) maxId = id
                    val address = cursor.getString(addrIdx).orEmpty()
                    val body = cursor.getString(bodyIdx).orEmpty()
                    val dateMs = cursor.getLong(dateIdx)
                    val hit = CourtSmsFilter.match(address, body) ?: continue
                    matched.add(
                        MatchedInboxSms(
                            systemSmsId = id,
                            sender = hit.normalizedSender.ifEmpty { address.trim() },
                            body = body.trim(),
                            receivedAtMs = dateMs,
                            matchReason = hit.reason,
                        ),
                    )
                }
            }
        } catch (_: SecurityException) {
            return IncrementalScanResult(emptyList(), afterSystemId, 0)
        }

        // 首次开启且最近 24 小时没有任何短信时，仍需取一次最新 _id 作为基线游标
        if (afterSystemId <= 0L && maxId <= 0L) {
            maxId = queryLatestSystemId(context)
        }
        return IncrementalScanResult(
            matched = matched.sortedBy { it.receivedAtMs },
            maxSystemId = maxId,
            totalChecked = checked,
        )
    }

    /** 手动回溯扫描最近 [days] 天收件箱，返回命中的法院短信（新 → 旧）。 */
    fun scanRecentDays(
        context: Context,
        days: Int = 7,
        nowMs: Long = System.currentTimeMillis(),
        maxRows: Int = 500,
    ): List<MatchedInboxSms> {
        if (!hasReadSmsPermission(context)) return emptyList()
        val cutoff = (nowMs - days.coerceAtLeast(1) * DAY_MS).coerceAtLeast(0L)
        val matched = mutableListOf<MatchedInboxSms>()
        var checked = 0
        try {
            context.contentResolver.query(
                Telephony.Sms.Inbox.CONTENT_URI,
                PROJECTION,
                "${Telephony.Sms.DATE} >= ?",
                arrayOf(cutoff.toString()),
                "${Telephony.Sms.DATE} DESC",
            )?.use { cursor ->
                val idIdx = cursor.getColumnIndex(Telephony.Sms._ID)
                val addrIdx = cursor.getColumnIndex(Telephony.Sms.ADDRESS)
                val bodyIdx = cursor.getColumnIndex(Telephony.Sms.BODY)
                val dateIdx = cursor.getColumnIndex(Telephony.Sms.DATE)
                if (idIdx < 0 || addrIdx < 0 || bodyIdx < 0 || dateIdx < 0) return@use
                while (cursor.moveToNext() && checked < maxRows) {
                    checked += 1
                    val id = cursor.getLong(idIdx)
                    val address = cursor.getString(addrIdx).orEmpty()
                    val body = cursor.getString(bodyIdx).orEmpty()
                    val dateMs = cursor.getLong(dateIdx)
                    val hit = CourtSmsFilter.match(address, body) ?: continue
                    matched.add(
                        MatchedInboxSms(
                            systemSmsId = id,
                            sender = hit.normalizedSender.ifEmpty { address.trim() },
                            body = body.trim(),
                            receivedAtMs = dateMs,
                            matchReason = hit.reason,
                        ),
                    )
                }
            }
        } catch (_: SecurityException) {
            return emptyList()
        }
        return matched
    }

    /**
     * 真机权限与 12368 可见性自检：直接以当前 App 身份查收件箱，统计可读总条数与 12368 条数。
     * 小米 HyperOS 未开「通知类短信」时 `count12368` 会是 0，界面据此给出精准提示。
     */
    fun diagnoseVisibility(context: Context, nowMs: Long = System.currentTimeMillis()): InboxVisibilityReport {
        val readGranted = hasReadSmsPermission(context)
        val receiveGranted = hasReceiveSmsPermission(context)
        val batteryOk = isIgnoringBatteryOptimizations(context)
        val rom = RomPermissionGuide.detect()
        if (!readGranted) {
            return InboxVisibilityReport(
                hasReadSmsPermission = false,
                hasReceiveSmsPermission = receiveGranted,
                ignoringBatteryOptimizations = batteryOk,
                totalScanned = 0,
                count12368 = 0,
                countMatchedRecent7Days = 0,
                latestSystemId = 0L,
                romGuide = rom,
            )
        }

        val sevenDaysAgo = (nowMs - 7L * DAY_MS).coerceAtLeast(0L)
        var total = 0
        var count12368 = 0
        var matchedRecent7 = 0
        var latestId = 0L
        var err: String? = null
        try {
            context.contentResolver.query(
                Telephony.Sms.Inbox.CONTENT_URI,
                PROJECTION,
                null,
                null,
                "${Telephony.Sms._ID} DESC",
            )?.use { cursor ->
                val idIdx = cursor.getColumnIndex(Telephony.Sms._ID)
                val addrIdx = cursor.getColumnIndex(Telephony.Sms.ADDRESS)
                val bodyIdx = cursor.getColumnIndex(Telephony.Sms.BODY)
                val dateIdx = cursor.getColumnIndex(Telephony.Sms.DATE)
                if (idIdx < 0 || addrIdx < 0 || bodyIdx < 0 || dateIdx < 0) return@use
                while (cursor.moveToNext() && total < DIAGNOSE_SCAN_LIMIT) {
                    total += 1
                    val id = cursor.getLong(idIdx)
                    if (id > latestId) latestId = id
                    val address = cursor.getString(addrIdx).orEmpty()
                    val body = cursor.getString(bodyIdx).orEmpty()
                    val dateMs = cursor.getLong(dateIdx)
                    if (CourtSmsFilter.is12368Sender(address)) {
                        count12368 += 1
                    }
                    if (dateMs >= sevenDaysAgo && CourtSmsFilter.match(address, body) != null) {
                        matchedRecent7 += 1
                    }
                }
            }
        } catch (e: SecurityException) {
            err = "系统拒绝读取收件箱（SecurityException）"
        }

        return InboxVisibilityReport(
            hasReadSmsPermission = true,
            hasReceiveSmsPermission = receiveGranted,
            ignoringBatteryOptimizations = batteryOk,
            totalScanned = total,
            count12368 = count12368,
            countMatchedRecent7Days = matchedRecent7,
            latestSystemId = latestId,
            romGuide = rom,
            queryError = err,
        )
    }

    private fun queryLatestSystemId(context: Context): Long = try {
        context.contentResolver.query(
            Telephony.Sms.Inbox.CONTENT_URI,
            arrayOf(Telephony.Sms._ID),
            null,
            null,
            "${Telephony.Sms._ID} DESC",
        )?.use { cursor ->
            val idx = cursor.getColumnIndex(Telephony.Sms._ID)
            if (idx >= 0 && cursor.moveToFirst()) cursor.getLong(idx) else 0L
        } ?: 0L
    } catch (_: SecurityException) {
        0L
    }
}

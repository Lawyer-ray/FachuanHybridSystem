package top.xlaw.fachuan.ui.settings

import android.Manifest
import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.input.TextFieldLineLimits
import androidx.compose.foundation.text.input.rememberTextFieldState
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.koin.compose.koinInject
import top.xlaw.fachuan.core.sms.CourtSmsFilter
import top.xlaw.fachuan.data.settings.AppSettings
import top.xlaw.fachuan.data.settings.SettingsStore
import top.xlaw.fachuan.sms.CourtSmsQueueItem
import top.xlaw.fachuan.sms.CourtSmsQueueStatus
import top.xlaw.fachuan.sms.CourtSmsRepository
import top.xlaw.fachuan.sms.CourtSmsScheduler
import top.xlaw.fachuan.sms.CourtSmsSyncEngine
import top.xlaw.fachuan.sms.CourtSmsSyncReport
import top.xlaw.fachuan.sms.InboxVisibilityReport
import top.xlaw.fachuan.sms.SmsInboxScanner
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.theme.LocalFachuanColors
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * 设置页「法院短信自动收集」区块：
 * - 总开关（15 分钟定时扫收件箱 + 来信门铃延迟 3 秒补扫 + 切前台即扫）；
 * - 真机 12368 可见性体检（直接暴露小米 HyperOS 等国产 ROM 通知类短信拦截问题）；
 * - 立即扫描最近 7 天并上报、可选本机 4 位尾号、最近上传队列状态与重试入口。
 */
@Composable
fun CourtSmsSettingsSection(settings: AppSettings, settingsStore: SettingsStore) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val semantic = LocalFachuanColors.current
    val syncEngine: CourtSmsSyncEngine = koinInject()
    val repository: CourtSmsRepository = koinInject()
    val recentItems by repository.observeRecent(limit = 10).collectAsState(initial = emptyList())

    var report by remember { mutableStateOf<InboxVisibilityReport?>(null) }
    var busy by remember { mutableStateOf(false) }
    var actionBanner by remember { mutableStateOf<String?>(null) }
    val tail4State = rememberTextFieldState(initialText = settings.courtSmsPhoneTail4)

    LaunchedEffect(settings.courtSmsPhoneTail4) {
        if (tail4State.text.toString() != settings.courtSmsPhoneTail4) {
            tail4State.edit { replace(0, length, settings.courtSmsPhoneTail4) }
        }
    }

    fun refreshDiagnosis() {
        scope.launch {
            report = withContext(Dispatchers.IO) { SmsInboxScanner.diagnoseVisibility(context) }
        }
    }

    LaunchedEffect(Unit) {
        report = withContext(Dispatchers.IO) { SmsInboxScanner.diagnoseVisibility(context) }
    }

    // 从系统权限页返回时自动重检权限与 12368 可见性，无需手动再点「重新检测权限」
    val lifecycleOwner = LocalLifecycleOwner.current
    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) {
                refreshDiagnosis()
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }

    val smsPermissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions(),
    ) {
        refreshDiagnosis()
        if (SmsInboxScanner.hasReadSmsPermission(context) && settings.courtSmsSyncEnabled) {
            CourtSmsScheduler.syncSchedule(context, enabled = true)
            CourtSmsScheduler.triggerSoon(context, delaySeconds = 1L)
        }
    }

    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text(
            text = "法院短信自动收集",
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )

        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Column(modifier = Modifier.weight(1f).padding(end = 12.dp)) {
                Text(
                    text = "自动扫描收件箱并上报后端",
                    style = MaterialTheme.typography.bodyMedium,
                )
                Text(
                    text = "仅上报命中法院规则的短信，验证码与私人短信留在本地",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Switch(
                checked = settings.courtSmsSyncEnabled,
                modifier = Modifier.testTag(UiTestTags.SETTINGS_COURT_SMS_SWITCH),
                onCheckedChange = { enabled ->
                    scope.launch {
                        settingsStore.update { it.copy(courtSmsSyncEnabled = enabled) }
                        CourtSmsScheduler.syncSchedule(context, enabled = enabled)
                        if (enabled) {
                            val missing = buildList {
                                if (!SmsInboxScanner.hasReadSmsPermission(context)) {
                                    add(Manifest.permission.READ_SMS)
                                }
                                if (!SmsInboxScanner.hasReceiveSmsPermission(context)) {
                                    add(Manifest.permission.RECEIVE_SMS)
                                }
                            }
                            if (missing.isNotEmpty()) {
                                smsPermissionLauncher.launch(missing.toTypedArray())
                            } else {
                                CourtSmsScheduler.triggerSoon(context, delaySeconds = 1L)
                            }
                        }
                        refreshDiagnosis()
                    }
                },
            )
        }

        val currentReport = report
        if (currentReport != null) {
            VisibilityDiagnosticCard(
                report = currentReport,
                lastScanAtMs = settings.courtSmsLastScanAtMs,
                onRequestSmsPermission = {
                    smsPermissionLauncher.launch(
                        arrayOf(Manifest.permission.READ_SMS, Manifest.permission.RECEIVE_SMS),
                    )
                },
                onRequestBatteryWhitelist = {
                    requestBatteryOptimizationExemption(context)
                    refreshDiagnosis()
                },
                onOpenAppDetails = { openAppDetailsSettings(context) },
            )
        }

        // 操作按钮：重新体检 + 扫描近 7 天并上报
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            OutlinedButton(
                onClick = {
                    actionBanner = null
                    refreshDiagnosis()
                },
                enabled = !busy,
                modifier = Modifier.weight(1f).testTag(UiTestTags.SETTINGS_COURT_SMS_DIAGNOSE),
            ) {
                Text("重新检测权限")
            }
            FilledTonalButton(
                onClick = {
                    if (!SmsInboxScanner.hasReadSmsPermission(context)) {
                        smsPermissionLauncher.launch(
                            arrayOf(Manifest.permission.READ_SMS, Manifest.permission.RECEIVE_SMS),
                        )
                        return@FilledTonalButton
                    }
                    scope.launch {
                        busy = true
                        actionBanner = "正在扫描最近 7 天收件箱…"
                        val res = syncEngine.scanRecentDaysAndUpload(days = 7)
                        actionBanner = formatSyncReport(res)
                        report = withContext(Dispatchers.IO) { SmsInboxScanner.diagnoseVisibility(context) }
                        busy = false
                    }
                },
                enabled = !busy,
                modifier = Modifier.weight(1f).testTag(UiTestTags.SETTINGS_COURT_SMS_SCAN_NOW),
            ) {
                Text(if (busy) "扫描中…" else "扫描近 7 天并上报")
            }
        }

        if (!actionBanner.isNullOrBlank()) {
            Text(
                text = actionBanner.orEmpty(),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.primary,
            )
        }

        // 可选：手机号后四位（无私有插件后端用于自动通过一张网身份核验）
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            OutlinedTextField(
                state = tail4State,
                modifier = Modifier.weight(1f),
                lineLimits = TextFieldLineLimits.SingleLine,
                label = { Text("手机号后四位（可选）") },
                placeholder = { Text("无插件后端核验用，可留空") },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                shape = RoundedCornerShape(10.dp),
            )
            TextButton(
                onClick = {
                    val raw = tail4State.text.toString().trim()
                    val normalized = if (raw.isEmpty()) "" else CourtSmsFilter.normalizePhoneTail4(raw)
                    if (normalized == null) {
                        actionBanner = "手机号后四位需为 4 位数字，或留空清空"
                    } else {
                        scope.launch {
                            settingsStore.update { it.copy(courtSmsPhoneTail4 = normalized) }
                            actionBanner = if (normalized.isEmpty()) "已清空手机号后四位" else "已保存手机号后四位"
                        }
                    }
                },
                colors = ButtonDefaults.textButtonColors(),
            ) {
                Text("保存")
            }
        }

        if (recentItems.isNotEmpty()) {
            Surface(
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(10.dp),
                color = MaterialTheme.colorScheme.surfaceContainer,
                border = BorderStroke(0.75.dp, semantic.border),
            ) {
                Column(
                    modifier = Modifier.padding(12.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text(
                        text = "最近捕获与上报（${recentItems.size}）",
                        style = MaterialTheme.typography.labelMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    recentItems.forEach { item ->
                        CourtSmsQueueRow(
                            item = item,
                            busy = busy,
                            onRetry = {
                                scope.launch {
                                    busy = true
                                    val res = syncEngine.retryQueuedItem(item.id)
                                    actionBanner = formatSyncReport(res)
                                    busy = false
                                }
                            },
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun VisibilityDiagnosticCard(
    report: InboxVisibilityReport,
    lastScanAtMs: Long,
    onRequestSmsPermission: () -> Unit,
    onRequestBatteryWhitelist: () -> Unit,
    onOpenAppDetails: () -> Unit,
) {
    val semantic = LocalFachuanColors.current
    val likelyBlockedByNotificationSms =
        report.hasReadSmsPermission && report.count12368 == 0 && report.romGuide.needsNotificationSmsNote

    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(10.dp),
        color = MaterialTheme.colorScheme.surfaceContainer,
        border = BorderStroke(
            0.75.dp,
            if (likelyBlockedByNotificationSms || !report.hasReadSmsPermission) {
                MaterialTheme.colorScheme.error.copy(alpha = 0.5f)
            } else {
                semantic.border
            },
        ),
    ) {
        Column(
            modifier = Modifier.padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Text(
                text = "真机权限体检（${report.romGuide.brandLabel}）",
                style = MaterialTheme.typography.labelMedium.copy(fontWeight = FontWeight.SemiBold),
            )
            StatusLine(
                label = "读取收件箱（READ_SMS）",
                ok = report.hasReadSmsPermission,
                detail = if (report.hasReadSmsPermission) "已授权" else "未授权",
            )
            StatusLine(
                label = "来信唤醒门铃（RECEIVE_SMS）",
                ok = report.hasReceiveSmsPermission,
                detail = if (report.hasReceiveSmsPermission) "已授权" else "未授权（仅定时扫）",
            )
            StatusLine(
                label = "电池省电白名单",
                ok = report.ignoringBatteryOptimizations,
                detail = if (report.ignoringBatteryOptimizations) "无限制" else "建议设为无限制",
            )

            if (report.hasReadSmsPermission) {
                val scanSummary = if (report.queryError != null) {
                    report.queryError
                } else {
                    "收件箱可读 ${report.totalScanned} 条 · 12368 短信 ${report.count12368} 条 · " +
                        "近 7 天命中法院短信 ${report.countMatchedRecent7Days} 条"
                }
                Text(
                    text = scanSummary,
                    style = MaterialTheme.typography.bodySmall,
                    color = if (report.count12368 > 0) {
                        MaterialTheme.colorScheme.primary
                    } else {
                        MaterialTheme.colorScheme.error
                    },
                )
            }

            if (likelyBlockedByNotificationSms) {
                Text(
                    text = "当前读到 0 条 12368 短信：${report.romGuide.brandLabel} 默认拦截第三方读取「通知类短信」。" +
                        report.romGuide.steps,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error,
                )
            } else if (report.romGuide.needsNotificationSmsNote) {
                Text(
                    text = "后台保活提示：${report.romGuide.steps}",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }

            if (lastScanAtMs > 0L) {
                Text(
                    text = "上次扫描：${formatTimestamp(lastScanAtMs)}",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                if (!report.hasReadSmsPermission) {
                    TextButton(onClick = onRequestSmsPermission) { Text("授予短信权限") }
                }
                if (!report.ignoringBatteryOptimizations) {
                    TextButton(onClick = onRequestBatteryWhitelist) { Text("忽略电池优化") }
                }
                TextButton(onClick = onOpenAppDetails) { Text("打开系统权限页") }
            }
        }
    }
}

@Composable
private fun StatusLine(label: String, ok: Boolean, detail: String) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Text(
            text = detail,
            style = MaterialTheme.typography.bodySmall.copy(fontWeight = FontWeight.Medium),
            color = if (ok) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error,
        )
    }
}

@Composable
private fun CourtSmsQueueRow(item: CourtSmsQueueItem, busy: Boolean, onRetry: () -> Unit) {
    val statusText = when (item.status) {
        CourtSmsQueueStatus.UPLOADED -> {
            val idLabel = item.remoteSmsId?.takeIf { it > 0 }?.let { " #$it" }.orEmpty()
            "已入库$idLabel"
        }

        CourtSmsQueueStatus.UPLOADING -> "上传中"

        CourtSmsQueueStatus.FAILED -> "失败(${item.retryCount})"

        else -> "待上传"
    }
    val statusColor = when (item.status) {
        CourtSmsQueueStatus.UPLOADED -> MaterialTheme.colorScheme.primary
        CourtSmsQueueStatus.FAILED -> MaterialTheme.colorScheme.error
        else -> MaterialTheme.colorScheme.onSurfaceVariant
    }

    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = "${item.sender} · ${formatTimestamp(item.receivedAtMs)}",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Text(
                text = statusText,
                style = MaterialTheme.typography.labelSmall.copy(fontWeight = FontWeight.SemiBold),
                color = statusColor,
            )
        }
        Text(
            text = item.preview,
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurface,
        )
        if (item.status == CourtSmsQueueStatus.FAILED) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = item.lastError.ifBlank { "上传失败" },
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error,
                    modifier = Modifier.weight(1f),
                )
                TextButton(onClick = onRetry, enabled = !busy) {
                    Text("重试")
                }
            }
        }
    }
}

private fun formatSyncReport(res: CourtSmsSyncReport): String {
    if (res.skippedReason != null) return res.skippedReason
    if (res.authExpired) return "已入队 ${res.enqueuedCount} 条；登录态已失效，请重新登录后自动续传"
    if (res.matchedCount == 0 && res.uploadedCount == 0 && res.failedCount == 0) {
        return "扫描完成，暂无新的法院短信"
    }
    val parts = buildList {
        if (res.matchedCount > 0) add("命中 ${res.matchedCount} 条")
        if (res.enqueuedCount > 0) add("新增 ${res.enqueuedCount} 条")
        if (res.uploadedCount > 0) add("成功上报 ${res.uploadedCount} 条")
        if (res.failedCount > 0) add("失败 ${res.failedCount} 条（已排队自动重试）")
    }
    return parts.joinToString("，")
}

private val TIME_FMT: DateTimeFormatter = DateTimeFormatter.ofPattern("MM-dd HH:mm")

private fun formatTimestamp(epochMs: Long): String = runCatching {
    Instant.ofEpochMilli(epochMs).atZone(ZoneId.systemDefault()).format(TIME_FMT)
}.getOrDefault("")

@SuppressLint("BatteryLife")
private fun requestBatteryOptimizationExemption(context: Context) {
    try {
        val intent = Intent(
            Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
            Uri.parse("package:${context.packageName}"),
        ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        context.startActivity(intent)
    } catch (_: ActivityNotFoundException) {
        openAppDetailsSettings(context)
    }
}

private fun openAppDetailsSettings(context: Context) {
    // 小米 / HyperOS 优先直达 MIUI 权限管理页（含「读取通知类短信」开关），失败再退回系统应用详情页
    val miuiIntent = Intent("miui.intent.action.APP_PERM_EDITOR")
        .putExtra("extra_pkgname", context.packageName)
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    try {
        context.startActivity(miuiIntent)
        return
    } catch (_: ActivityNotFoundException) {
        // 非小米机型走下方通用入口
    } catch (_: SecurityException) {
        // 权限限制时退回通用入口
    }
    try {
        context.startActivity(
            Intent(
                Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                Uri.parse("package:${context.packageName}"),
            ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
        )
    } catch (_: ActivityNotFoundException) {
        // 忽略无系统设置页的环境
    }
}

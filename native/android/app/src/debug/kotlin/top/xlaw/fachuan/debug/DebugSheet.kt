package top.xlaw.fachuan.debug

import android.content.ClipData
import android.content.ClipboardManager
import android.os.Build
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.testTagsAsResourceId
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import top.xlaw.fachuan.BuildConfig
import top.xlaw.fachuan.data.AppConfig
import top.xlaw.fachuan.store.BotUiState
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.theme.LocalFachuanColors
import java.util.Locale

/**
 * 仅 Debug 变体：应用内真机调试工作台（零第三方依赖，适配手机与平板，登录页与主壳均可唤起）。
 * 分 5 个页签：快捷触发 / 环境 / 网络+SSE / Web 桥 / 诊断+掉帧。
 */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class, ExperimentalComposeUiApi::class)
@Suppress("LongParameterList")
@Composable
fun DebugSheet(
    config: AppConfig,
    uiState: BotUiState,
    shellSnapshot: DebugShellSnapshot?,
    hudVisible: Boolean,
    shakeEnabled: Boolean,
    strictDiskEnabled: Boolean,
    webViewRemoteDebugEnabled: Boolean = false,
    onToggleHud: (Boolean) -> Unit,
    onToggleShake: (Boolean) -> Unit,
    onToggleStrictDisk: (Boolean) -> Unit,
    onToggleWebViewRemoteDebug: (Boolean) -> Unit = {},
    onDispatch: (DebugCommand) -> Unit,
    onBuildDiagnosticJson: () -> String,
    onDismiss: () -> Unit,
) {
    val context = LocalContext.current
    val semantic = LocalFachuanColors.current
    val netRecords by DebugNetInspector.records.collectAsState()
    val sseRecords by DebugNetInspector.sseRecords.collectAsState()
    val adbReverseSuspected by DebugNetInspector.adbReverseSuspected.collectAsState()
    val webRecords by DebugWebInspector.records.collectAsState()
    val jankSummary by DebugJankTracker.summary.collectAsState()
    var activeTab by remember { mutableIntStateOf(0) }
    var feedback by remember { mutableStateOf<String?>(null) }

    val tabs = listOf(
        "快捷触发",
        "环境",
        "网络(${netRecords.size}/${sseRecords.size})",
        "Web(${webRecords.size})",
        "诊断",
    )

    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
        containerColor = MaterialTheme.colorScheme.surfaceContainerLowest,
        modifier = Modifier
            .semantics { testTagsAsResourceId = true }
            .testTag(UiTestTags.DEBUG_SHEET),
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 18.dp, vertical = 6.dp)
                .navigationBarsPadding(),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Column {
                    Text(
                        text = "真机调试台（Debug Only）",
                        style = MaterialTheme.typography.titleMedium.copy(fontWeight = FontWeight.SemiBold),
                    )
                    val devInfo = "${Build.MANUFACTURER} ${Build.MODEL} · API ${Build.VERSION.SDK_INT}"
                    Text(
                        text = "$devInfo · ${BuildConfig.APPLICATION_ID}",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Text("HUD", style = MaterialTheme.typography.labelMedium)
                    Switch(checked = hudVisible, onCheckedChange = onToggleHud)
                }
            }

            if (adbReverseSuspected) {
                Surface(
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(10.dp),
                    color = MaterialTheme.colorScheme.errorContainer,
                ) {
                    Text(
                        text = "检测到 127.0.0.1 连接失败：USB 重插或休眠后 adb reverse 可能已断开。" +
                            "请在宿主机运行 dev-device.sh reverse all；局域网 http 已被明文策略拦截，请改用 HTTPS 或 adb reverse。",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onErrorContainer,
                        modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                    )
                }
            }

            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                tabs.forEachIndexed { idx, label ->
                    FilterChip(
                        selected = activeTab == idx,
                        onClick = { activeTab = idx },
                        label = { Text(label, style = MaterialTheme.typography.labelMedium) },
                    )
                }
            }

            feedback?.let { msg ->
                Surface(
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(8.dp),
                    color = MaterialTheme.colorScheme.secondaryContainer,
                ) {
                    Text(
                        text = msg,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSecondaryContainer,
                        modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                    )
                }
            }

            HorizontalDivider(color = semantic.border, thickness = 0.75.dp)

            when (activeTab) {
                0 -> QuickTriggersTab(
                    onDispatch = { cmd, hint ->
                        onDispatch(cmd)
                        feedback = hint
                    },
                    onDismiss = onDismiss,
                )

                1 -> EnvironmentTab(
                    currentConfig = config,
                    onApplyEnv = { api, web ->
                        val issue = DebugEnvStore.validateOverride(api, web)
                        if (issue != null) {
                            feedback = issue
                        } else {
                            DebugEnvStore.saveOverride(context, api, web)
                            DebugEnvStore.restartApp(context)
                        }
                    },
                    onResetEnv = {
                        DebugEnvStore.clearOverride(context)
                        DebugEnvStore.restartApp(context)
                    },
                )

                2 -> NetworkLogTab(
                    records = netRecords,
                    sseRecords = sseRecords,
                    onClear = {
                        DebugNetInspector.clear()
                        feedback = "已清空网络与 SSE 记录"
                    },
                )

                3 -> WebBridgeTab(
                    records = webRecords,
                    onClear = {
                        DebugWebInspector.clear()
                        feedback = "已清空 Web 桥事件记录"
                    },
                    onProbe = {
                        onDispatch(DebugCommand.WebProbe)
                        feedback = "已触发 WebView 视口探针"
                    },
                    onReload = {
                        onDispatch(DebugCommand.WebReload)
                        feedback = "已强刷 WebView"
                    },
                )

                else -> DiagnosticsTab(
                    config = config,
                    uiState = uiState,
                    shellSnapshot = shellSnapshot,
                    jankSummary = jankSummary,
                    shakeEnabled = shakeEnabled,
                    strictDiskEnabled = strictDiskEnabled,
                    webViewRemoteDebugEnabled = webViewRemoteDebugEnabled,
                    onToggleShake = onToggleShake,
                    onToggleStrictDisk = onToggleStrictDisk,
                    onToggleWebViewRemoteDebug = onToggleWebViewRemoteDebug,
                    onResetJank = {
                        DebugJankTracker.reset()
                        feedback = "已重置实时掉帧统计"
                    },
                    onClearCache = { target, hint ->
                        onDispatch(DebugCommand.ClearCache(target))
                        feedback = hint
                    },
                    onCopySnapshot = {
                        val json = onBuildDiagnosticJson()
                        val clipboard = context.getSystemService(ClipboardManager::class.java)
                        clipboard?.setPrimaryClip(ClipData.newPlainText("fachuan-debug", json))
                        onDispatch(DebugCommand.DumpState)
                        feedback = "已复制脱敏诊断快照并输出至 logcat(FachuanDebug)"
                    },
                )
            }

            Spacer(modifier = Modifier.height(12.dp))
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun QuickTriggersTab(onDispatch: (DebugCommand, String) -> Unit, onDismiss: () -> Unit) {
    Text(
        "模拟难复现状态（零后端等待）",
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        ActionChip("模拟审批卡") {
            onDispatch(DebugCommand.Mock("approval"), "已注入模拟审批卡")
            onDismiss()
        }
        ActionChip("模拟提问卡") {
            onDispatch(DebugCommand.Mock("question"), "已注入模拟提问卡")
            onDismiss()
        }
        ActionChip("SSE 错误气泡") {
            onDispatch(DebugCommand.Mock("stream_error"), "已注入 SSE 失败气泡")
            onDismiss()
        }
        ActionChip("上下文 88%") {
            onDispatch(DebugCommand.Mock("context_high"), "已模拟 88% 上下文水位")
            onDismiss()
        }
        ActionChip("上下文 96%") {
            onDispatch(DebugCommand.Mock("context_critical"), "已模拟 96% 上下文水位")
            onDismiss()
        }
        ActionChip("切离线态") {
            onDispatch(DebugCommand.Mock("offline"), "已切换模拟离线态")
        }
        ActionChip("清理模拟项") {
            onDispatch(DebugCommand.Mock("clear"), "已清理所有模拟注入")
        }
    }

    Text(
        "主链路 & 鉴权快捷动作",
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        ActionChip("使 Token 过期") {
            onDispatch(DebugCommand.ExpireToken, "已置过期 JWT，下次请求将触发真实单飞刷新")
        }
        ActionChip("模拟分享入站") {
            onDispatch(DebugCommand.Share("【调试分享】请帮我审查该违约金条款是否存在过高风险。"), "已注入模拟分享草稿")
            onDismiss()
        }
        ActionChip("打开归属弹窗") {
            onDispatch(DebugCommand.Nav("scope"), "已打开归属选择弹窗")
            onDismiss()
        }
        ActionChip("切 Bot Tab") {
            onDispatch(DebugCommand.Nav("bot"), "已切到 Bot Tab")
            onDismiss()
        }
        ActionChip("切 Web Tab") {
            onDispatch(DebugCommand.Nav("web"), "已切到 Web Tab")
            onDismiss()
        }
        ActionChip("浅色主题") {
            onDispatch(DebugCommand.Theme("light"), "已切换浅色主题")
        }
        ActionChip("深色主题") {
            onDispatch(DebugCommand.Theme("dark"), "已切换深色主题")
        }
        ActionChip("跟随系统") {
            onDispatch(DebugCommand.Theme("system"), "已恢复跟随系统外观")
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun EnvironmentTab(currentConfig: AppConfig, onApplyEnv: (String, String) -> Unit, onResetEnv: () -> Unit) {
    var apiInput by remember(currentConfig) { mutableStateOf(currentConfig.apiBaseUrl) }
    var webInput by remember(currentConfig) { mutableStateOf(currentConfig.webBaseUrl) }
    var lanIp by remember { mutableStateOf("192.168.") }

    Text(
        "快速预设（保存后自动重启生效）",
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        ActionChip("本机 127.0.0.1 (adb reverse)") {
            apiInput = DebugEnvStore.LOCAL_API
            webInput = DebugEnvStore.LOCAL_WEB
        }
        ActionChip("模拟器 10.0.2.2") {
            apiInput = DebugEnvStore.EMULATOR_API
            webInput = DebugEnvStore.EMULATOR_WEB
        }
    }
    Text(
        "Debug 包禁止连接生产域（线上 app.xlaw.top 请用 Release 包），仅允许本机/模拟器/局域网私网地址。",
        style = MaterialTheme.typography.labelSmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )

    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        OutlinedTextField(
            value = lanIp,
            onValueChange = { lanIp = it },
            label = { Text("局域网 IP") },
            singleLine = true,
            modifier = Modifier.weight(1f),
        )
        OutlinedButton(
            onClick = {
                val pair = DebugEnvStore.resolvePreset("lan", lanIp)
                if (pair != null) {
                    apiInput = pair.first
                    webInput = pair.second
                }
            },
        ) {
            Text("套用 LAN")
        }
    }

    OutlinedTextField(
        value = apiInput,
        onValueChange = { apiInput = it },
        label = { Text("API 基地址") },
        singleLine = true,
        modifier = Modifier.fillMaxWidth(),
    )
    OutlinedTextField(
        value = webInput,
        onValueChange = { webInput = it },
        label = { Text("Web 入口地址") },
        singleLine = true,
        modifier = Modifier.fillMaxWidth(),
    )

    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End),
    ) {
        TextButton(onClick = onResetEnv) { Text("恢复默认并重启") }
        Button(
            enabled = apiInput.isNotBlank() && webInput.isNotBlank(),
            onClick = { onApplyEnv(apiInput, webInput) },
        ) {
            Text("保存并重启")
        }
    }
}

@Composable
private fun NetworkLogTab(records: List<DebugHttpRecord>, sseRecords: List<DebugSseRecord>, onClear: () -> Unit) {
    val semantic = LocalFachuanColors.current
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Text(
            text = "SSE(${sseRecords.size}) · HTTP(${records.size})（脱敏元数据，不缓冲流）",
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        TextButton(onClick = onClear) { Text("清空") }
    }

    if (sseRecords.isNotEmpty()) {
        Text(
            text = "SSE 流式帧时间线",
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.primary,
        )
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            sseRecords.take(8).forEach { sse ->
                val counts = sse.eventCounts.entries
                    .sortedByDescending { it.value }
                    .take(5)
                    .joinToString(" ") { "${it.key}×${it.value}" }
                val timing = buildString {
                    sse.firstEventMs?.let { append("首帧 ${it}ms") }
                    sse.totalMs?.let {
                        if (isNotEmpty()) append(" · ")
                        append("总计 ${it}ms")
                    }
                }.ifEmpty { "流式传输中" }
                Surface(
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(8.dp),
                    color = MaterialTheme.colorScheme.surfaceContainer,
                    border = BorderStroke(0.5.dp, semantic.border),
                ) {
                    Column(modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                        ) {
                            Text(
                                text = "SSE [${sse.status}] · ${sse.frameCount} 帧",
                                fontSize = 11.sp,
                                fontFamily = FontFamily.Monospace,
                                fontWeight = FontWeight.SemiBold,
                                color = if (sse.status in setOf("completed", "streaming", "eof")) {
                                    MaterialTheme.colorScheme.primary
                                } else {
                                    MaterialTheme.colorScheme.error
                                },
                            )
                            Text(
                                text = timing,
                                fontSize = 11.sp,
                                fontFamily = FontFamily.Monospace,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                        if (counts.isNotEmpty()) {
                            Text(
                                text = counts,
                                fontSize = 11.sp,
                                fontFamily = FontFamily.Monospace,
                                maxLines = 2,
                                overflow = TextOverflow.Ellipsis,
                                color = MaterialTheme.colorScheme.onSurface,
                            )
                        }
                    }
                }
            }
        }
    }

    if (records.isEmpty()) {
        Text(
            text = "暂无 HTTP 请求记录",
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        return
    }
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        records.forEach { rec ->
            val badge = when {
                rec.errorSummary != null -> "ERR"
                rec.isSse -> "SSE ${rec.statusCode ?: "-"}"
                else -> "${rec.statusCode ?: "-"}"
            }
            val badgeColor = when {
                rec.errorSummary != null || (rec.statusCode != null && rec.statusCode >= 400) ->
                    MaterialTheme.colorScheme.error

                rec.isSse -> MaterialTheme.colorScheme.primary

                else -> MaterialTheme.colorScheme.onSurfaceVariant
            }
            val phases = buildList {
                rec.dnsMs?.let { add("DNS:${it}ms") }
                rec.connectMs?.let { add("TCP:${it}ms") }
                rec.tlsMs?.let { add("TLS:${it}ms") }
            }.joinToString(" ")
            Surface(
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(8.dp),
                color = MaterialTheme.colorScheme.surfaceContainer,
                border = BorderStroke(0.5.dp, semantic.border),
            ) {
                Column(modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Text(
                            text = "${rec.method} $badge",
                            fontSize = 11.sp,
                            fontFamily = FontFamily.Monospace,
                            fontWeight = FontWeight.SemiBold,
                            color = badgeColor,
                        )
                        Text(
                            text = if (rec.isSse) "TTFB ${rec.durationMs}ms" else "${rec.durationMs}ms",
                            fontSize = 11.sp,
                            fontFamily = FontFamily.Monospace,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    Text(
                        text = rec.errorSummary?.let { "${rec.path} ($it)" } ?: rec.path,
                        fontSize = 11.sp,
                        fontFamily = FontFamily.Monospace,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                        color = MaterialTheme.colorScheme.onSurface,
                    )
                    if (phases.isNotEmpty()) {
                        Text(
                            text = phases,
                            fontSize = 10.sp,
                            fontFamily = FontFamily.Monospace,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun WebBridgeTab(
    records: List<DebugWebRecord>,
    onClear: () -> Unit,
    onProbe: () -> Unit,
    onReload: () -> Unit,
) {
    val semantic = LocalFachuanColors.current
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        ActionChip("探针 Web 视口") { onProbe() }
        ActionChip("强刷 WebView") { onReload() }
        ActionChip("清空事件") { onClear() }
    }
    if (records.isEmpty()) {
        Text(
            text = "暂无 WebView 双桥或错误记录（切到 Web Tab 后自动采集）",
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        return
    }
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        records.forEach { rec ->
            Surface(
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(8.dp),
                color = MaterialTheme.colorScheme.surfaceContainer,
                border = BorderStroke(0.5.dp, semantic.border),
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth().padding(horizontal = 10.dp, vertical = 6.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    val textColor = if (rec.isError) {
                        MaterialTheme.colorScheme.error
                    } else {
                        MaterialTheme.colorScheme.onSurface
                    }
                    Text(
                        text = "[${rec.kind}] ${rec.detail}",
                        fontSize = 11.sp,
                        fontFamily = FontFamily.Monospace,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                        color = textColor,
                        modifier = Modifier.weight(1f),
                    )
                    rec.durationMs?.let { ms ->
                        Text(
                            text = "${ms}ms",
                            fontSize = 10.sp,
                            fontFamily = FontFamily.Monospace,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Suppress("LongParameterList")
@Composable
private fun DiagnosticsTab(
    config: AppConfig,
    uiState: BotUiState,
    shellSnapshot: DebugShellSnapshot?,
    jankSummary: DebugJankSummary,
    shakeEnabled: Boolean,
    strictDiskEnabled: Boolean,
    webViewRemoteDebugEnabled: Boolean,
    onToggleShake: (Boolean) -> Unit,
    onToggleStrictDisk: (Boolean) -> Unit,
    onToggleWebViewRemoteDebug: (Boolean) -> Unit,
    onResetJank: () -> Unit,
    onClearCache: (String, String) -> Unit,
    onCopySnapshot: () -> Unit,
) {
    val jankPct = String.format(Locale.US, "%.1f%%", jankSummary.jankPercent)
    val topStates = jankSummary.stateJanks.entries
        .sortedByDescending { it.value }
        .take(4)
        .joinToString(", ") { "${it.key}:${it.value}" }
        .ifEmpty { "无掉帧" }
    val lines = listOf(
        "版本: ${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE}) · ${BuildConfig.APPLICATION_ID}",
        "设备: ${Build.MANUFACTURER} ${Build.MODEL} (SDK ${Build.VERSION.SDK_INT})",
        "窗口: ${shellSnapshot?.let {
            "${it.widthDp}×${it.heightDp}dp, twoPane=${it.twoPane}, land=${it.isLandscape}"
        } ?: "未进主壳"}",
        "壳层: ${shellSnapshot?.let {
            "tab=${it.selectedTab}, drawer=${it.drawerOpen}, WV=${it.webViewVersion}"
        } ?: "-"}",
        "服务: API=${config.apiBaseUrl} | Web=${config.webBaseUrl}",
        "状态: loggedIn=${uiState.user != null}, sessions=${uiState.sessions.size}, " +
            "msgs=${uiState.messages.size}, approvals=${uiState.approvals.size}, " +
            "questions=${uiState.questions.size}, streaming=${uiState.streaming}, offline=${uiState.offline}",
        "帧率: total=${jankSummary.totalFrames}, jank=${jankSummary.jankyFrames} ($jankPct), " +
            "frozen=${jankSummary.frozenFrames}, worst=${jankSummary.worstFrameMs}ms",
        "掉帧分桶: $topStates",
    )
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(10.dp),
        color = MaterialTheme.colorScheme.surfaceContainer,
    ) {
        Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            lines.forEach { line ->
                Text(
                    text = line,
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                    color = MaterialTheme.colorScheme.onSurface,
                )
            }
        }
    }

    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Text("摇一摇唤起调试台（含登录页）", style = MaterialTheme.typography.bodySmall)
        Switch(checked = shakeEnabled, onCheckedChange = onToggleShake)
    }
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Text("StrictMode 主线程磁盘读日志", style = MaterialTheme.typography.bodySmall)
        Switch(checked = strictDiskEnabled, onCheckedChange = onToggleStrictDisk)
    }
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text("WebView 远程调试（CDP）", style = MaterialTheme.typography.bodySmall)
            Text(
                "默认关。开启后 WebView 可被本机 adb 附着并读取页面 token（C-23），重启 App 后生效。",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Switch(checked = webViewRemoteDebugEnabled, onCheckedChange = onToggleWebViewRemoteDebug)
    }

    Text(
        "缓存清理与统计重置（仅本机）",
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        ActionChip("重置帧统计") { onResetJank() }
        ActionChip("清 Room 缓存") { onClearCache("room", "已清空 Room 会话与历史缓存") }
        ActionChip("清加密草稿") { onClearCache("draft", "已清空当前账号加密草稿") }
        ActionChip("清 WebView") { onClearCache("web", "已清空 WebView Cookie 与存储") }
        ActionChip("全清缓存") { onClearCache("all", "已清空全部本地缓存") }
    }

    Button(onClick = onCopySnapshot, modifier = Modifier.fillMaxWidth()) {
        Text("复制脱敏诊断 JSON（同步写 Logcat）")
    }
}

@Composable
private fun ActionChip(label: String, onClick: () -> Unit) {
    OutlinedButton(onClick = onClick, shape = RoundedCornerShape(10.dp)) {
        Text(text = label, style = MaterialTheme.typography.labelMedium)
    }
}

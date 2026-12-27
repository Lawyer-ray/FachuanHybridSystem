package top.xlaw.fachuan.ui.settings

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.testTagsAsResourceId
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import kotlinx.coroutines.launch
import org.koin.compose.koinInject
import top.xlaw.fachuan.BuildConfig
import top.xlaw.fachuan.core.model.AppearanceMode
import top.xlaw.fachuan.data.AppConfig
import top.xlaw.fachuan.data.settings.AppSettings
import top.xlaw.fachuan.data.settings.DefaultsSync
import top.xlaw.fachuan.data.settings.SettingsStore
import top.xlaw.fachuan.data.settings.StoredDefaults
import top.xlaw.fachuan.debug.appDebugBridge
import top.xlaw.fachuan.notify.PendingNotifier
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.theme.LocalFachuanColors
import top.xlaw.fachuan.ui.theme.ThemePolicy

/**
 * 设置面板：外观（含动态取色）、通知开关与权限入口、只读服务地址、关于版本。
 *
 * - 通知开关持久化到 [SettingsStore]；打开且尚未授权时请求 `POST_NOTIFICATIONS`（Android 13+）；
 * - 未授权时提示当前状态，并可跳转系统应用详情页手动授权；
 * - 外观三选一 + 动态取色开关（Android 12+ 可用，默认关闭以保持品牌色）；
 * - 服务地址与版本号只读展示。
 */
internal const val SETTINGS_DYNAMIC_COLOR_SWITCH_TAG = "settings.appearance.dynamicColor"

/** 动态取色开关是否可用（纯函数，供 JVM 单测）：仅 Android 12 / API 31+。 */
internal fun isDynamicColorAvailable(sdkInt: Int): Boolean = ThemePolicy.isDynamicColorSupported(sdkInt)

/** 动态取色开关的说明文案（纯函数，供 JVM 单测）。 */
internal fun dynamicColorDescription(supported: Boolean): String = if (supported) {
    "使用系统壁纸取色替换 Material 组件配色，品牌紫与状态色保持不变"
} else {
    "需要 Android 12+，当前系统不支持动态取色"
}

@OptIn(ExperimentalMaterial3Api::class, ExperimentalComposeUiApi::class)
@Composable
fun SettingsSheet(onDismiss: () -> Unit, modifier: Modifier = Modifier) {
    val settingsStore: SettingsStore = koinInject()
    val config: AppConfig = koinInject()
    val settings by settingsStore.flow.collectAsState(initial = AppSettings())
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val semantic = LocalFachuanColors.current
    var notificationPermissionGranted by remember {
        mutableStateOf(PendingNotifier.hasPostNotificationPermission(context))
    }
    val permissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        notificationPermissionGranted = granted || PendingNotifier.hasPostNotificationPermission(context)
    }
    val lifecycleOwner = LocalLifecycleOwner.current
    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) {
                notificationPermissionGranted = PendingNotifier.hasPostNotificationPermission(context)
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }

    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
        containerColor = MaterialTheme.colorScheme.surfaceContainerLowest,
        modifier = modifier
            .semantics { testTagsAsResourceId = true }
            .testTag(UiTestTags.SETTINGS_SHEET),
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 20.dp, vertical = 8.dp)
                .navigationBarsPadding(),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text(
                text = "设置",
                style = MaterialTheme.typography.titleMedium.copy(fontWeight = FontWeight.SemiBold),
            )

            SectionLabel(text = "外观")
            AppearancePicker(
                current = AppearanceMode.from(settings.appearance),
                onPick = { mode ->
                    scope.launch { settingsStore.update { it.copy(appearance = mode.wire) } }
                },
            )
            DynamicColorRow(
                supported = isDynamicColorAvailable(Build.VERSION.SDK_INT),
                checked = settings.dynamicColor,
                onCheckedChange = { enabled ->
                    scope.launch { settingsStore.update { it.copy(dynamicColor = enabled) } }
                },
            )

            HorizontalDivider(color = semantic.border, thickness = 0.75.dp)

            SectionLabel(text = "通知")
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Text(
                    text = "待办与后台任务通知",
                    style = MaterialTheme.typography.bodyMedium,
                )
                Switch(
                    checked = settings.notificationsEnabled,
                    modifier = Modifier.testTag(UiTestTags.SETTINGS_NOTIFICATION_SWITCH),
                    onCheckedChange = { enabled ->
                        scope.launch {
                            settingsStore.update { it.copy(notificationsEnabled = enabled) }
                            if (PendingNotifier.requestNotificationPermissionIfNeeded(context, enabled)) {
                                permissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                            }
                        }
                    },
                )
            }
            Text(
                text = if (notificationPermissionGranted) {
                    "已授权"
                } else {
                    "未授权（Android 13+ 需授权才能收到通知）"
                },
                style = MaterialTheme.typography.bodySmall,
                color = if (notificationPermissionGranted) {
                    MaterialTheme.colorScheme.onSurfaceVariant
                } else {
                    MaterialTheme.colorScheme.error
                },
            )
            if (!notificationPermissionGranted) {
                TextButton(
                    onClick = {
                        try {
                            context.startActivity(
                                Intent(
                                    Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                                    Uri.parse("package:${context.packageName}"),
                                ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                            )
                        } catch (_: ActivityNotFoundException) {
                            // 系统设置页不可用时忽略
                        }
                    },
                ) {
                    Text("打开系统通知设置")
                }
            }

            HorizontalDivider(color = semantic.border, thickness = 0.75.dp)

            // 对话默认引擎/模型/思考强度（F-08 / X8）：由 Bot 页模型胶囊选择后自动写回，此处只读展示；
            // 重启/重登时 FachuanRoot 会用这里记住的默认值回填 store，不再回到后端默认 kimi-2.6。
            SectionLabel(text = "对话默认值")
            ReadOnlyValueRow(
                label = "默认模型与思考强度",
                value = DefaultsSync.summary(
                    StoredDefaults(
                        agentKind = settings.defaultAgentKind,
                        model = settings.defaultModel,
                        thinkingLevel = settings.defaultThinkingLevel,
                    ),
                ),
            )
            Text(
                text = "在 Bot 页底部模型胶囊中切换后会自动记住，下次启动或重新登录仍保持。",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )

            HorizontalDivider(color = semantic.border, thickness = 0.75.dp)

            CourtSmsSettingsSection(settings = settings, settingsStore = settingsStore)

            HorizontalDivider(color = semantic.border, thickness = 0.75.dp)

            SectionLabel(text = "服务")
            ReadOnlyValueRow(label = "后端地址", value = config.apiBaseUrl)
            ReadOnlyValueRow(label = "网页地址", value = config.webBaseUrl)

            HorizontalDivider(color = semantic.border, thickness = 0.75.dp)

            SectionLabel(text = "关于")
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Text(
                    text = "法穿 Android",
                    style = MaterialTheme.typography.bodyMedium,
                )
                Text(
                    text = "版本 ${BuildConfig.VERSION_NAME}（${BuildConfig.VERSION_CODE}）",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }

            appDebugBridge.SettingsDebugSection(onCloseSettings = onDismiss)
        }
    }
}

/** 动态取色开关：Android 12+ 可切换；低版本保留入口但禁用并说明。 */
@Composable
private fun DynamicColorRow(supported: Boolean, checked: Boolean, onCheckedChange: (Boolean) -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(
                text = "使用系统动态取色（Android 12+）",
                style = MaterialTheme.typography.bodyMedium,
                color = if (supported) {
                    MaterialTheme.colorScheme.onSurface
                } else {
                    MaterialTheme.colorScheme.onSurfaceVariant
                },
            )
            Switch(
                checked = supported && checked,
                enabled = supported,
                modifier = Modifier.testTag(SETTINGS_DYNAMIC_COLOR_SWITCH_TAG),
                onCheckedChange = onCheckedChange,
            )
        }
        Text(
            text = dynamicColorDescription(supported),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

/** 外观三选一：跟随系统 / 浅色 / 深色（对齐 Apple `SettingsStore.appearance`）。 */
@Composable
private fun AppearancePicker(current: AppearanceMode, onPick: (AppearanceMode) -> Unit) {
    val options = listOf(
        AppearanceMode.System to "跟随系统",
        AppearanceMode.Light to "浅色",
        AppearanceMode.Dark to "深色",
    )
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        options.forEach { (mode, label) ->
            val selected = mode == current
            Surface(
                onClick = { onPick(mode) },
                modifier = Modifier.weight(1f).testTag(UiTestTags.settingsAppearance(mode.wire)),
                shape = RoundedCornerShape(10.dp),
                color = if (selected) {
                    MaterialTheme.colorScheme.secondaryContainer
                } else {
                    MaterialTheme.colorScheme.surfaceContainer
                },
                border = BorderStroke(
                    1.dp,
                    if (selected) MaterialTheme.colorScheme.secondary else LocalFachuanColors.current.border,
                ),
            ) {
                Box(
                    modifier = Modifier.fillMaxWidth().padding(vertical = 10.dp),
                    contentAlignment = Alignment.Center,
                ) {
                    Text(
                        text = label,
                        style = MaterialTheme.typography.bodyMedium,
                        color = if (selected) {
                            MaterialTheme.colorScheme.onSecondaryContainer
                        } else {
                            MaterialTheme.colorScheme.onSurface
                        },
                    )
                }
            }
        }
    }
}

@Composable
private fun SectionLabel(text: String) {
    Text(
        text = text,
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
}

@Composable
private fun ReadOnlyValueRow(label: String, value: String) {
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Text(
            text = label,
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Text(
            text = value,
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurface,
        )
    }
}

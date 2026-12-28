package top.xlaw.fachuan.ui.settings

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.biometric.BiometricManager
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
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
import top.xlaw.fachuan.core.model.BackendOption
import top.xlaw.fachuan.core.security.AppLockPolicy
import top.xlaw.fachuan.data.AppConfig
import top.xlaw.fachuan.data.settings.AppSettings
import top.xlaw.fachuan.data.settings.DefaultsSync
import top.xlaw.fachuan.data.settings.SettingsStore
import top.xlaw.fachuan.data.settings.StoredDefaults
import top.xlaw.fachuan.debug.appDebugBridge
import top.xlaw.fachuan.notify.PendingNotifier
import top.xlaw.fachuan.store.AppSessionStore
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.stateSlice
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
    val store: AppSessionStore = koinInject()
    val settings by settingsStore.flow.collectAsState(initial = AppSettings())
    val backends by store.stateSlice { it.backends }
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val semantic = LocalFachuanColors.current
    var notificationPermissionGranted by remember {
        mutableStateOf(PendingNotifier.hasPostNotificationPermission(context))
    }
    var biometricAvailable by remember { mutableStateOf(isBiometricUnlockAvailable(context)) }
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
                biometricAvailable = isBiometricUnlockAvailable(context)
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

            SectionLabel(text = "隐私安全")
            AppLockSettingsSection(
                settings = settings,
                biometricAvailable = biometricAvailable,
                onUpdate = { transform -> scope.launch { settingsStore.update(transform) } },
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

            // 对话默认引擎/模型/思考强度（F-08 / X8 收尾）：与 Bot 页模型胶囊双向同步的设置页入口。
            // 选择后同时写 settings 与当前 store 选择（ShellScreen.ModelDefaultsSyncEffect 负责启动回填与
            // Bot 页改动的写回；这里写入相同的值，收敛判重后不会再触发重复写回）。
            SectionLabel(text = "对话默认值")
            DefaultsEditor(
                stored = StoredDefaults(
                    agentKind = settings.defaultAgentKind,
                    model = settings.defaultModel,
                    thinkingLevel = settings.defaultThinkingLevel,
                ),
                backends = backends,
                onPickBackend = { backend ->
                    val levels = backend.thinkingLevels.orEmpty()
                    // 与 AppSessionStore.selectBackend 同口径：白名单为空保留原思考档；非空则不在白名单内清空。
                    val nextThinking = if (levels.isEmpty()) {
                        settings.defaultThinkingLevel
                    } else {
                        settings.defaultThinkingLevel.takeIf { it in levels }.orEmpty()
                    }
                    scope.launch {
                        // 写 settings 时直接写后端默认模型（不写 null），与 ModelDefaultsSyncEffect 的写回结果一致，
                        // 避免设置→store→设置的二次写回。
                        settingsStore.update {
                            it.copy(
                                defaultAgentKind = backend.kind,
                                defaultModel = backend.defaultModel,
                                defaultThinkingLevel = nextThinking,
                            )
                        }
                        store.selectBackend(backend.kind)
                        store.selectThinkingLevel(nextThinking)
                    }
                },
                onPickModel = { model ->
                    val defaultKind = settings.defaultAgentKind
                    scope.launch {
                        settingsStore.update { it.copy(defaultModel = model) }
                        if (store.state.value.selectedBackend == defaultKind) store.selectModel(model)
                    }
                },
                onPickThinking = { level ->
                    val defaultKind = settings.defaultAgentKind
                    scope.launch {
                        settingsStore.update { it.copy(defaultThinkingLevel = level) }
                        if (store.state.value.selectedBackend == defaultKind) store.selectThinkingLevel(level)
                    }
                },
            )
            Text(
                text = "改动会立即同步到当前 Bot 选择；在 Bot 页模型胶囊中切换也会自动记住，下次启动或重新登录仍保持。",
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

/** 设备是否具备可用的生物识别或设备凭证（关闭/未设置时返回 false，不抛异常）。 */
internal fun isBiometricUnlockAvailable(context: android.content.Context): Boolean = runCatching {
    val allowed = BiometricManager.Authenticators.BIOMETRIC_WEAK or
        BiometricManager.Authenticators.DEVICE_CREDENTIAL
    BiometricManager.from(context).canAuthenticate(allowed) == BiometricManager.BIOMETRIC_SUCCESS
}.getOrDefault(false)

/** 超时档位显示文案（分钟 → 中文）。 */
internal fun appLockTimeoutLabel(minutes: Int): String = when (minutes) {
    0 -> "立即"
    else -> "$minutes 分钟"
}

/** 「隐私安全」节：生物识别锁总开关、设备能力提示、后台锁定超时与切后台遮挡。 */
@Composable
private fun AppLockSettingsSection(
    settings: AppSettings,
    biometricAvailable: Boolean,
    onUpdate: ((AppSettings) -> AppSettings) -> Unit,
) {
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(
                text = "启用生物识别锁",
                style = MaterialTheme.typography.bodyMedium,
            )
            Switch(
                checked = settings.biometricLockEnabled,
                modifier = Modifier.testTag(UiTestTags.SETTINGS_APP_LOCK_SWITCH),
                onCheckedChange = { enabled ->
                    onUpdate { it.copy(biometricLockEnabled = enabled) }
                },
            )
        }
        if (settings.biometricLockEnabled) {
            if (!biometricAvailable) {
                Text(
                    text = "当前设备未录入指纹/未设置锁屏密码，解锁时可能不可用",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error,
                )
            }
            Text(
                text = "后台锁定超时",
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                AppLockPolicy.TIMEOUT_OPTIONS_MINUTES.forEach { minutes ->
                    val selected = settings.biometricLockTimeoutMinutes == minutes
                    Surface(
                        onClick = {
                            onUpdate { it.copy(biometricLockTimeoutMinutes = minutes) }
                        },
                        modifier = Modifier.weight(1f).testTag(UiTestTags.settingsAppLockTimeout(minutes)),
                        shape = RoundedCornerShape(10.dp),
                        color = if (selected) {
                            MaterialTheme.colorScheme.secondaryContainer
                        } else {
                            MaterialTheme.colorScheme.surfaceContainer
                        },
                        border = BorderStroke(
                            1.dp,
                            if (selected) {
                                MaterialTheme.colorScheme.secondary
                            } else {
                                LocalFachuanColors.current.border
                            },
                        ),
                    ) {
                        Box(
                            modifier = Modifier.fillMaxWidth().padding(vertical = 10.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(
                                text = appLockTimeoutLabel(minutes),
                                style = MaterialTheme.typography.bodySmall,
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
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Text(
                    text = "切入后台时自动遮挡画面",
                    style = MaterialTheme.typography.bodyMedium,
                )
                Switch(
                    checked = settings.lockOnInactive,
                    modifier = Modifier.testTag(UiTestTags.SETTINGS_APP_LOCK_LOCK_ON_INACTIVE),
                    onCheckedChange = { enabled ->
                        onUpdate { it.copy(lockOnInactive = enabled) }
                    },
                )
            }
            Text(
                text = "开启后切到其他应用立即遮挡；关闭时仅超过上面超时后才锁定",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        } else {
            Text(
                text = "开启后离开应用需验证生物识别或锁屏密码才能继续查看案件内容",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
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

/** 对话默认值编辑器：默认引擎 / 默认模型 / 默认思考强度（列表由后端 `BackendOption` 提供，缺列表时回退只读）。 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun DefaultsEditor(
    stored: StoredDefaults,
    backends: List<BackendOption>,
    onPickBackend: (BackendOption) -> Unit,
    onPickModel: (String?) -> Unit,
    onPickThinking: (String) -> Unit,
) {
    val available = backends.filter { it.available }
    if (available.isEmpty()) {
        // 后端列表尚未加载（离线/刚登录）：保留旧只读摘要，不造假选项。
        ReadOnlyValueRow(label = "默认模型与思考强度", value = DefaultsSync.summary(stored))
        return
    }
    val defaultBackend = backends.firstOrNull { it.kind == stored.agentKind }
    val models = defaultBackend?.models.orEmpty().toMutableList().apply {
        val remembered = stored.model?.takeIf { it.isNotBlank() }
        if (remembered != null && remembered !in this) add(remembered)
    }
    val thinkingLevels = defaultBackend?.thinkingLevels.orEmpty()

    Text(
        text = "默认引擎",
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    FlowRow(
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        available.forEach { backend ->
            DefaultsChip(
                label = backend.label.ifBlank { backend.kind },
                selected = backend.kind == stored.agentKind,
                onClick = { onPickBackend(backend) },
                modifier = Modifier.testTag("settings.defaults.backend.${backend.kind}"),
            )
        }
    }

    Text(
        text = "默认模型",
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    if (models.isNotEmpty()) {
        FlowRow(
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            DefaultsChip(
                label = "默认模型",
                selected = stored.model.isNullOrBlank(),
                onClick = { onPickModel(null) },
                modifier = Modifier.testTag("settings.defaults.model.default"),
            )
            models.forEach { model ->
                DefaultsChip(
                    label = model,
                    selected = stored.model == model,
                    onClick = { onPickModel(model) },
                    modifier = Modifier.testTag("settings.defaults.model.$model"),
                )
            }
        }
    } else {
        ReadOnlyValueRow(
            label = "默认模型",
            value = stored.model?.takeIf { it.isNotBlank() } ?: "跟随后端默认（由 Bot 页模型胶囊记忆）",
        )
    }

    Text(
        text = "默认思考强度",
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    if (thinkingLevels.isNotEmpty()) {
        FlowRow(
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            DefaultsChip(
                label = "默认",
                selected = stored.thinkingLevel.isBlank(),
                onClick = { onPickThinking("") },
                modifier = Modifier.testTag("settings.defaults.thinking.default"),
            )
            thinkingLevels.forEach { level ->
                DefaultsChip(
                    label = level.ifBlank { "默认" },
                    selected = stored.thinkingLevel == level,
                    onClick = { onPickThinking(level) },
                    modifier = Modifier.testTag("settings.defaults.thinking.$level"),
                )
            }
        }
        if (stored.thinkingLevel.isNotBlank() && stored.thinkingLevel !in thinkingLevels) {
            Text(
                text = "已记住的思考强度 ${stored.thinkingLevel} 不在当前默认引擎的可选列表内，请重新选择。",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.error,
            )
        }
    } else {
        ReadOnlyValueRow(
            label = "默认思考强度",
            value = stored.thinkingLevel.ifBlank { "默认（由 Bot 页后端白名单决定）" },
        )
    }
}

@Composable
private fun DefaultsChip(label: String, selected: Boolean, onClick: () -> Unit, modifier: Modifier = Modifier) {
    Surface(
        onClick = onClick,
        modifier = modifier,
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
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
            contentAlignment = Alignment.Center,
        ) {
            Text(
                text = label,
                style = MaterialTheme.typography.bodySmall,
                color = if (selected) {
                    MaterialTheme.colorScheme.onSecondaryContainer
                } else {
                    MaterialTheme.colorScheme.onSurface
                },
            )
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

package top.xlaw.fachuan.ui.auth

import android.app.Activity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.input.TextFieldLineLimits
import androidx.compose.foundation.text.input.TextObfuscationMode
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedSecureTextField
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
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
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import org.koin.androidx.compose.koinViewModel
import org.koin.compose.koinInject
import top.xlaw.fachuan.data.AppConfig
import top.xlaw.fachuan.debug.appDebugBridge
import top.xlaw.fachuan.store.AppSessionStore
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.theme.FachuanBrandMark
import top.xlaw.fachuan.ui.theme.FachuanIcons
import top.xlaw.fachuan.ui.theme.LocalFachuanColors
import top.xlaw.fachuan.ui.web.AccessVerificationActivity

/**
 * 登录 / 注册页（对齐 macOS `LoginView` 视觉语言 + 原生 Material 3 规范）：
 * - Zinc 中性冷灰画布 + 品牌徽章 + 居中卡片容器（兼容手机/平板宽屏）；
 * - 统一 `OutlinedTextField` + `OutlinedSecureTextField`（12dp 圆角、密码显隐切换）；
 * - 登录主按钮使用法穿品牌紫（`LocalFachuanColors.current.loginAction`），支持注册入口切换。
 */
@Composable
fun LoginScreen(store: AppSessionStore, onLoggedIn: () -> Unit) {
    val viewModel: LoginViewModel = koinViewModel()
    val config: AppConfig = koinInject()
    val context = LocalContext.current
    val uiState by viewModel.uiState.collectAsState()
    val storeState by store.state.collectAsState()
    val scope = rememberCoroutineScope()
    val scrollState = rememberScrollState()
    val semantic = LocalFachuanColors.current
    var passwordVisible by remember { mutableStateOf(false) }
    var autoLaunchedVerification by remember { mutableStateOf(false) }

    val accessVerificationLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.StartActivityForResult(),
    ) { result ->
        if (result.resultCode == Activity.RESULT_OK) {
            store.onAccessVerified()
            viewModel.clearError()
            scope.launch {
                if (store.restoreSession()) {
                    onLoggedIn()
                } else if (viewModel.canSubmit()) {
                    if (viewModel.submit(store)) onLoggedIn()
                } else {
                    viewModel.showNotice("Cloudflare 访问验证已完成，请登录")
                }
            }
        }
    }

    LaunchedEffect(storeState.needsAccessVerification) {
        if (storeState.needsAccessVerification && !autoLaunchedVerification &&
            config.webOrigin.startsWith("https://")
        ) {
            autoLaunchedVerification = true
            accessVerificationLauncher.launch(AccessVerificationActivity.createIntent(context, config.webOrigin))
        } else if (!storeState.needsAccessVerification) {
            autoLaunchedVerification = false
        }
    }

    val fieldShape = RoundedCornerShape(12.dp)
    val fieldColors = OutlinedTextFieldDefaults.colors(
        focusedBorderColor = semantic.brandAccent,
        unfocusedBorderColor = semantic.border,
        focusedContainerColor = MaterialTheme.colorScheme.surfaceContainerLowest,
        unfocusedContainerColor = MaterialTheme.colorScheme.surfaceContainerLowest,
    )

    Scaffold(containerColor = MaterialTheme.colorScheme.background) { padding ->
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .imePadding()
                .verticalScroll(scrollState)
                .padding(horizontal = 24.dp, vertical = 32.dp),
            contentAlignment = Alignment.Center,
        ) {
            Column(
                modifier = Modifier.widthIn(max = 400.dp).fillMaxWidth(),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(20.dp),
            ) {
                // 品牌头
                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    FachuanBrandMark(size = 56.dp)
                    Text(
                        text = if (uiState.registerMode) "创建法穿账号" else "欢迎回来",
                        style = MaterialTheme.typography.headlineSmall.copy(fontWeight = FontWeight.SemiBold),
                        color = MaterialTheme.colorScheme.onBackground,
                    )
                    Text(
                        text = "法穿 AI 法律事务协同工作台",
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }

                // 表单卡片
                Surface(
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(16.dp),
                    color = MaterialTheme.colorScheme.surfaceContainerLowest,
                    border = BorderStroke(1.dp, semantic.border),
                ) {
                    Column(
                        modifier = Modifier.fillMaxWidth().padding(20.dp),
                        verticalArrangement = Arrangement.spacedBy(14.dp),
                    ) {
                        OutlinedTextField(
                            state = viewModel.username,
                            modifier = Modifier.fillMaxWidth().testTag(UiTestTags.AUTH_USERNAME),
                            label = { Text("账号") },
                            lineLimits = TextFieldLineLimits.SingleLine,
                            shape = fieldShape,
                            colors = fieldColors,
                            keyboardOptions = KeyboardOptions(
                                keyboardType = KeyboardType.Email,
                                imeAction = ImeAction.Next,
                            ),
                        )

                        OutlinedSecureTextField(
                            state = viewModel.password,
                            modifier = Modifier.fillMaxWidth().testTag(UiTestTags.AUTH_PASSWORD),
                            label = { Text("密码") },
                            shape = fieldShape,
                            colors = fieldColors,
                            textObfuscationMode = if (passwordVisible) {
                                TextObfuscationMode.Visible
                            } else {
                                TextObfuscationMode.RevealLastTyped
                            },
                            trailingIcon = {
                                IconButton(onClick = { passwordVisible = !passwordVisible }) {
                                    Icon(
                                        imageVector = if (passwordVisible) {
                                            FachuanIcons.EyeOff
                                        } else {
                                            FachuanIcons.Eye
                                        },
                                        contentDescription = if (passwordVisible) "隐藏密码" else "显示密码",
                                        modifier = Modifier.size(20.dp),
                                        tint = MaterialTheme.colorScheme.onSurfaceVariant,
                                    )
                                }
                            },
                        )

                        if (uiState.registerMode) {
                            OutlinedTextField(
                                state = viewModel.realName,
                                modifier = Modifier.fillMaxWidth(),
                                label = { Text("姓名（选填）") },
                                lineLimits = TextFieldLineLimits.SingleLine,
                                shape = fieldShape,
                                colors = fieldColors,
                                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Next),
                            )
                            OutlinedTextField(
                                state = viewModel.phone,
                                modifier = Modifier.fillMaxWidth(),
                                label = { Text("手机号（选填）") },
                                lineLimits = TextFieldLineLimits.SingleLine,
                                shape = fieldShape,
                                colors = fieldColors,
                                keyboardOptions = KeyboardOptions(
                                    keyboardType = KeyboardType.Phone,
                                    imeAction = ImeAction.Done,
                                ),
                            )
                        }

                        uiState.notice?.let { message ->
                            Surface(
                                modifier = Modifier.fillMaxWidth(),
                                shape = RoundedCornerShape(10.dp),
                                color = MaterialTheme.colorScheme.secondaryContainer,
                            ) {
                                Text(
                                    text = message,
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSecondaryContainer,
                                    modifier = Modifier.padding(horizontal = 12.dp, vertical = 10.dp),
                                )
                            }
                        }

                        uiState.error?.let { message ->
                            Surface(
                                modifier = Modifier.fillMaxWidth().testTag(UiTestTags.AUTH_ERROR),
                                shape = RoundedCornerShape(10.dp),
                                color = MaterialTheme.colorScheme.errorContainer,
                            ) {
                                Text(
                                    text = message,
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onErrorContainer,
                                    modifier = Modifier.padding(horizontal = 12.dp, vertical = 10.dp),
                                )
                            }
                        }

                        if (storeState.needsAccessVerification && config.webOrigin.startsWith("https://")) {
                            OutlinedButton(
                                modifier = Modifier.fillMaxWidth().height(44.dp),
                                shape = RoundedCornerShape(12.dp),
                                border = BorderStroke(1.dp, semantic.border),
                                onClick = {
                                    accessVerificationLauncher.launch(
                                        AccessVerificationActivity.createIntent(context, config.webOrigin),
                                    )
                                },
                            ) {
                                Text("完成 Cloudflare 访问验证")
                            }
                        }

                        Spacer(modifier = Modifier.height(2.dp))

                        Button(
                            modifier = Modifier.fillMaxWidth().height(48.dp).testTag(UiTestTags.AUTH_SUBMIT),
                            enabled = !uiState.loading,
                            shape = RoundedCornerShape(12.dp),
                            colors = ButtonDefaults.buttonColors(
                                containerColor = semantic.loginAction,
                                contentColor = semantic.loginActionContent,
                            ),
                            onClick = {
                                scope.launch {
                                    if (viewModel.submit(store)) onLoggedIn()
                                }
                            },
                        ) {
                            if (uiState.loading) {
                                CircularProgressIndicator(
                                    modifier = Modifier.size(20.dp),
                                    strokeWidth = 2.dp,
                                    color = semantic.loginActionContent,
                                )
                            } else {
                                Text(
                                    text = if (uiState.registerMode) "提交注册" else "登录",
                                    style = MaterialTheme.typography.labelLarge.copy(fontWeight = FontWeight.Medium),
                                )
                            }
                        }
                    }
                }

                TextButton(
                    onClick = { viewModel.toggleMode() },
                    modifier = Modifier.testTag(UiTestTags.AUTH_TOGGLE_MODE),
                ) {
                    Text(
                        text = if (uiState.registerMode) "已有账号？返回登录" else "还没有账号？申请注册",
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }

                appDebugBridge.LoginDebugEntry(modifier = Modifier.padding(top = 4.dp))
            }
        }
    }
}

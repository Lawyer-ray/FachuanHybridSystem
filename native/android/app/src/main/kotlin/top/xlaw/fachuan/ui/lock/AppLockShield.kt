package top.xlaw.fachuan.ui.lock

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.path
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.zIndex
import top.xlaw.fachuan.core.security.AppLockBlock
import top.xlaw.fachuan.core.security.AppLockState
import top.xlaw.fachuan.ui.UiTestTags

/**
 * 隐私遮罩（对齐 Apple `PrivacyShieldView`）：锁定时在最顶层盖住整屏内容（含调试浮层）。
 *
 * 只展示固定通用文案，不读取/渲染任何姓名、案名、文件名或正文；底层 Shell 不销毁，
 * 解锁后原会话、草稿与流式状态继续。不透明 [Surface] + 背景消费指针事件，锁定时不可穿透点击底层。
 */
@Composable
fun AppLockShield(
    state: AppLockState,
    onUnlock: () -> Unit,
    onLogout: () -> Unit = {},
    modifier: Modifier = Modifier,
) {
    if (!state.isLocked) return
    Surface(
        modifier = modifier
            .fillMaxSize()
            .zIndex(10f)
            .testTag(UiTestTags.APP_LOCK_SHIELD),
        color = MaterialTheme.colorScheme.surface,
    ) {
        Box(modifier = Modifier.fillMaxSize()) {
            // 吞掉底层点击/滑动，避免遮罩下方 NavDisplay/DebugHost 仍可交互。
            Box(
                modifier = Modifier
                    .matchParentSize()
                    .pointerInput(Unit) {
                        awaitPointerEventScope {
                            while (true) {
                                awaitPointerEvent().changes.forEach { it.consume() }
                            }
                        }
                    },
            )
            Column(
                modifier = Modifier
                    .align(Alignment.Center)
                    .padding(24.dp)
                    .widthIn(max = 360.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Icon(
                    imageVector = LockGlyph,
                    contentDescription = null,
                    tint = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.size(40.dp),
                )
                Text(
                    text = "已锁定",
                    style = MaterialTheme.typography.titleLarge,
                    color = MaterialTheme.colorScheme.onSurface,
                )
                Text(
                    text = "离开应用后需验证身份再查看案件内容",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    textAlign = TextAlign.Center,
                )
                when (state.unlockBlocked) {
                    AppLockBlock.Unavailable -> Text(
                        text = "无法启动生物识别/设备凭证，请先在系统设置中设置锁屏密码或录指纹",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.error,
                        textAlign = TextAlign.Center,
                    )

                    AppLockBlock.Denied -> Text(
                        text = "验证未通过，可重试",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.error,
                        textAlign = TextAlign.Center,
                    )

                    null -> Unit
                }
                Button(
                    onClick = onUnlock,
                    modifier = Modifier.testTag(UiTestTags.APP_LOCK_UNLOCK),
                ) {
                    Text("解锁")
                }
                TextButton(
                    onClick = onLogout,
                    modifier = Modifier.testTag(UiTestTags.APP_LOCK_LOGOUT),
                ) {
                    Text("退出登录")
                }
            }
        }
    }
}

/** 自绘锁图标（不引 material-icons-extended，CONTRACT §4.2）。 */
private val LockGlyph: ImageVector by lazy {
    ImageVector.Builder(
        name = "AppLock",
        defaultWidth = 24.dp,
        defaultHeight = 24.dp,
        viewportWidth = 24f,
        viewportHeight = 24f,
    ).apply {
        path(
            fill = null,
            stroke = SolidColor(Color.Black),
            strokeLineWidth = 1.8f,
            strokeLineCap = StrokeCap.Round,
            strokeLineJoin = StrokeJoin.Round,
        ) {
            // 锁梁
            moveTo(7.5f, 10.5f)
            verticalLineTo(8f)
            curveTo(7.5f, 5.5f, 9.5f, 3.5f, 12f, 3.5f)
            curveTo(14.5f, 3.5f, 16.5f, 5.5f, 16.5f, 8f)
            verticalLineTo(10.5f)
            // 锁体
            moveTo(5.5f, 10.5f)
            horizontalLineTo(18.5f)
            curveTo(19.6f, 10.5f, 20.5f, 11.4f, 20.5f, 12.5f)
            verticalLineTo(19f)
            curveTo(20.5f, 20.1f, 19.6f, 21f, 18.5f, 21f)
            horizontalLineTo(5.5f)
            curveTo(4.4f, 21f, 3.5f, 20.1f, 3.5f, 19f)
            verticalLineTo(12.5f)
            curveTo(3.5f, 11.4f, 4.4f, 10.5f, 5.5f, 10.5f)
            close()
            // 锁孔
            moveTo(12f, 14.5f)
            verticalLineTo(17f)
        }
    }.build()
}

package top.xlaw.fachuan.ui.auth

import androidx.compose.foundation.text.input.TextFieldState
import androidx.lifecycle.ViewModel

/**
 * 登录页 ViewModel：按 REVIEW §2.2 使用 `TextFieldState`（而非已废弃的 value/onValueChange）。
 * Phase 0 仅持有本地草稿状态；Phase 1 接入 AuthManager（token 单飞 + 轮换 + epoch）。
 */
class LoginViewModel : ViewModel() {
    val username = TextFieldState()
    val password = TextFieldState()

    fun canSubmit(): Boolean = username.text.toString().isNotBlank() && password.text.toString().isNotBlank()
}

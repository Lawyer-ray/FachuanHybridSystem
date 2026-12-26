package top.xlaw.fachuan.ui.auth

import androidx.compose.foundation.text.input.TextFieldState
import androidx.lifecycle.ViewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import top.xlaw.fachuan.core.net.ErrorCopy
import top.xlaw.fachuan.store.AppSessionStore

/**
 * 登录/注册页 ViewModel：`TextFieldState` 持输入（REVIEW §2.2），
 * 登录与注册均走 [AppSessionStore]（AuthManager 单飞 + 轮换 + epoch）。
 */
class LoginViewModel : ViewModel() {
    val username = TextFieldState()
    val password = TextFieldState()
    val realName = TextFieldState()
    val phone = TextFieldState()

    data class UiState(
        val registerMode: Boolean = false,
        val loading: Boolean = false,
        val error: String? = null,
        val notice: String? = null,
    )

    private val _uiState = MutableStateFlow(UiState())
    val uiState: StateFlow<UiState> = _uiState.asStateFlow()

    fun canSubmit(): Boolean = username.text.toString().isNotBlank() && password.text.toString().isNotBlank()

    fun toggleMode() {
        _uiState.update { it.copy(registerMode = !it.registerMode, error = null, notice = null) }
    }

    suspend fun submit(store: AppSessionStore): Boolean {
        if (!canSubmit()) {
            _uiState.update { it.copy(error = "请输入账号与密码") }
            return false
        }
        val mode = _uiState.value.registerMode
        _uiState.update { it.copy(loading = true, error = null, notice = null) }
        if (!mode) {
            val error = store.login(username.text.toString().trim(), password.text.toString())
            _uiState.update { it.copy(loading = false, error = error) }
            return error == null
        }
        val result = store.register(
            username = username.text.toString().trim(),
            password = password.text.toString(),
            realName = realName.text.toString().trim().takeIf { it.isNotEmpty() },
            phone = phone.text.toString().trim().takeIf { it.isNotEmpty() },
        )
        return result.fold(
            onSuccess = { resp ->
                // 后端注册接口用 HTTP 200 + success=false 表达业务拒绝（用户名已存在 / 密码不合规），
                // 必须把 message 当错误展示，不能仅凭 HTTP 200 就停在「待审批」提示。
                when (val outcome = ErrorCopy.classifyRegister(resp)) {
                    is ErrorCopy.RegisterOutcome.Ok -> _uiState.update {
                        it.copy(loading = false, registerMode = false, error = null, notice = outcome.notice)
                    }

                    is ErrorCopy.RegisterOutcome.Rejected -> _uiState.update {
                        it.copy(loading = false, error = outcome.message)
                    }
                }
                false
            },
            onFailure = { err ->
                _uiState.update { it.copy(loading = false, error = err.message ?: "注册失败") }
                false
            },
        )
    }

    fun clearError() = _uiState.update { it.copy(error = null) }

    fun showNotice(message: String) = _uiState.update { it.copy(error = null, notice = message) }
}

package top.xlaw.fachuan.ui.auth

import androidx.compose.foundation.text.input.TextFieldState
import androidx.lifecycle.ViewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import top.xlaw.fachuan.store.AppSessionStore

/**
 * 登录页 ViewModel：`TextFieldState` 持输入（REVIEW §2.2：value/onValueChange 已废弃），
 * 登录调用共用 [AppSessionStore]（AuthManager 单飞 + 轮换 + epoch）。
 */
class LoginViewModel : ViewModel() {
    val username = TextFieldState()
    val password = TextFieldState()

    data class UiState(val loading: Boolean = false, val error: String? = null)

    private val _uiState = MutableStateFlow(UiState())
    val uiState: StateFlow<UiState> = _uiState.asStateFlow()

    fun canSubmit(): Boolean = username.text.toString().isNotBlank() && password.text.toString().isNotBlank()

    suspend fun submit(store: AppSessionStore): Boolean {
        if (!canSubmit()) {
            _uiState.update { it.copy(error = "请输入账号与密码") }
            return false
        }
        _uiState.update { it.copy(loading = true, error = null) }
        val error = store.login(username.text.toString().trim(), password.text.toString())
        _uiState.update { it.copy(loading = false, error = error) }
        return error == null
    }

    fun clearError() = _uiState.update { it.copy(error = null) }
}

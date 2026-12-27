package top.xlaw.fachuan.core.state

import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.intOrNull

/**
 * `ui_action` / `ui_snapshot_request` 回执的纯逻辑裁决（对齐 Apple
 * `CopilotStore+Events.swift` 的 `handleUIFrame` / `uiActionTargetPath` / `trustedRelativePath`）。
 *
 * Android 原生端只直接执行 `ui_copilot_open`（切到 Web 标签落到案件/项目详情页）；其它页面动作一律
 * 回 `aborted + unsupported`，让模型知道原生端没做、并提示可切 Web 标签打开。页面状态快照则固定回
 * 「原生端无页面状态」的空快照（与 Apple 同口径）。
 */
object UiActionPolicy {
    const val ACTION_COPILOT_OPEN = "ui_copilot_open"
    const val ACTION_NAVIGATE = "ui_navigate"
    const val BANNER_RUNNING = "running"
    const val BANNER_OK = "ok"
    const val BANNER_ERROR = "error"
    const val BANNER_ABORTED = "aborted"
    const val OUTCOME_OK = "ok"
    const val OUTCOME_ABORTED = "aborted"
    const val CODE_UNSUPPORTED = "unsupported"
    const val DETAIL_UNSUPPORTED = "原生端暂不直接执行该页面动作，可切到 Web 标签打开"
    const val OBSERVED_LOCATION_NATIVE = "native"
    const val SNAPSHOT_DEFAULT_ROUTE = "native"
    const val SNAPSHOT_DEFAULT_NOTE = "原生端无页面状态"

    /** 动作名 → 中文名；未知动作原样回落（对齐 Apple `uiActionLabel`）。 */
    fun uiActionLabel(action: String): String = when (action) {
        ACTION_NAVIGATE -> "跳转页面"
        ACTION_COPILOT_OPEN -> "打开助手"
        else -> action
    }

    /**
     * 动作执行态 → 反馈条文案（逐字对齐 Apple `uiActionBannerText`）：
     * ok 只说完成，其余带动作名；未知 state 按「正在操作」处理。
     */
    fun uiActionBannerText(action: String, state: String): String = when (state) {
        BANNER_OK -> "AI 已完成"
        BANNER_ERROR -> "AI 操作失败：${uiActionLabel(action)}"
        BANNER_ABORTED -> "AI 操作已取消：${uiActionLabel(action)}"
        else -> "AI 正在操作：${uiActionLabel(action)}"
    }

    /** 反馈条停留时长（毫秒）：成功 1.2s，失败/取消 8s 留出「在 Web 标签打开」点击时间（对齐 Apple）。 */
    fun bannerDurationMs(state: String): Long = if (state == BANNER_OK) 1_200L else 8_000L

    /** 站内相对路径白名单：必须以单个 `/` 开头、不含反斜杠/控制字符（对齐 Apple `trustedRelativePath`）。 */
    fun trustedRelativePath(raw: String): String? {
        if (!raw.startsWith("/") || raw.startsWith("//")) return null
        if (raw.contains('\\')) return null
        if (raw.any { it.code < 0x20 || it.code == 0x7F }) return null
        return raw
    }

    /**
     * `ui_copilot_open` 的站内目标路径：`origin=case` → `/cases/{refId}`，`origin=contract` → `/projects/{refId}`。
     *
     * 对齐后端 `ui_action/manifest.py`：「三项（origin/refId/title）都可省：不带参数=普通打开；三项齐全=业务内
     * 会话，缺一个自行降级为普通打开」。原生端不维护业务内会话，因此 `title` 只是可选装饰字段——缺失或空白
     * 时仍按 `origin + refId` 直接打开对应 Web 页面（N-R7-01）；只有 `origin` 未知或 `refId` 非法（<=0/缺失/
     * 非数字）才返回 null。
     */
    fun targetPath(action: String, arguments: JsonElement?): String? {
        if (action != ACTION_COPILOT_OPEN) return null
        val fields = arguments as? JsonObject ?: return null
        val origin = fields["origin"].stringValue() ?: return null
        val refId = fields["refId"].intValue() ?: fields["ref_id"].intValue() ?: return null
        if (refId <= 0) return null
        val raw = when (origin) {
            "case" -> "/cases/$refId"
            "contract" -> "/projects/$refId"
            else -> return null
        }
        return trustedRelativePath(raw)
    }

    /** 一次 `ui_action` 的回执裁决结果（直接映射到 `POST /agent/ui-action-results` 的字段）。 */
    fun decideUiAction(action: String, arguments: JsonElement?): UiActionDecision {
        val path = targetPath(action, arguments)
        return if (path != null) {
            UiActionDecision(
                outcome = OUTCOME_OK,
                code = "",
                detail = "",
                observedLocation = OBSERVED_LOCATION_NATIVE,
                webPath = path,
            )
        } else {
            UiActionDecision(
                outcome = OUTCOME_ABORTED,
                code = CODE_UNSUPPORTED,
                detail = DETAIL_UNSUPPORTED,
                observedLocation = OBSERVED_LOCATION_NATIVE,
                webPath = null,
            )
        }
    }

    /** 原生端固定回的空快照（页面状态不在原生端）。 */
    fun emptyUiSnapshot(route: String = SNAPSHOT_DEFAULT_ROUTE): UiSnapshotPayload = UiSnapshotPayload(
        state = emptyMap(),
        route = route,
        note = SNAPSHOT_DEFAULT_NOTE,
        availableActions = emptyList(),
        blockedActions = emptyList(),
        privateState = emptyMap(),
    )

    private fun JsonElement?.stringValue(): String? {
        val primitive = this as? JsonPrimitive ?: return null
        if (primitive is JsonNull) return null
        if (!primitive.isString) return null
        return primitive.content
    }

    private fun JsonElement?.intValue(): Int? {
        val primitive = this as? JsonPrimitive ?: return null
        if (primitive is JsonNull || primitive.isString) return null
        return primitive.intOrNull
    }
}

/** `ui_action` 的裁决（`outcome` / `code` / `detail` / `observed_location` / 可选 Web 目标路径）。 */
data class UiActionDecision(
    val outcome: String,
    val code: String,
    val detail: String,
    val observedLocation: String,
    val webPath: String?,
)

/** `ui_snapshot_request` 的回包载荷（字段与后端 `UiSnapshotIn` 对齐，序列化在 ApiClient 层做 snake_case）。 */
data class UiSnapshotPayload(
    val state: Map<String, JsonElement> = emptyMap(),
    val route: String = UiActionPolicy.SNAPSHOT_DEFAULT_ROUTE,
    val note: String? = UiActionPolicy.SNAPSHOT_DEFAULT_NOTE,
    val availableActions: List<String> = emptyList(),
    val blockedActions: List<String> = emptyList(),
    val privateState: Map<String, JsonElement> = emptyMap(),
)

package top.xlaw.fachuan.core.model

import kotlinx.serialization.Serializable

/**
 * 会话列表的宽容 DTO（Phase 0 最小模型；完整 17 类 SSE 事件与对账模型在 Phase 1）。
 */
@Serializable
data class SessionSummary(
    val sessionId: String,
    val title: String? = null,
    val origin: String = "agent",
    val caseId: Int? = null,
    val contractId: Int? = null,
    val updatedAt: String? = null,
    val lastEventId: Long? = null,
)

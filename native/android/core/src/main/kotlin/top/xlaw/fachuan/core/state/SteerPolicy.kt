package top.xlaw.fachuan.core.state

import top.xlaw.fachuan.core.model.BackendOption

/**
 * 运行中插话 / 追问（L2）的纯逻辑裁决（对齐 Apple `CopilotStore+Actions.supportsSteering` / `enqueue`）：
 *
 * - 仅「单栏」且当前选中后端声明 `capabilities.steer == true` 才允许。多专家合议（`selectedAgentKinds`
 *   非空）时后端按 `base.py` 口径不提供插话（前端按 capabilities 过滤，行为一致）；
 * - 回执分类：`success && (disposition in {queued, follow_up})` → 已排队；`success && disposition == handled`
 *   → 已插入当前回答；其余（含 `success=false` / `dropped` / `queue_full` / 空回执）→ 未被接受；
 * - 文案集中在这里，便于 JVM 单测（store 只负责 IO 与状态写入）。
 */
object SteerPolicy {
    /** 插话 / 追问两种动作（label 用于提示与按钮语义）。 */
    enum class Kind(val label: String) {
        Steer("插话"),
        FollowUp("追问"),
    }

    /** 一次投递的回执归类。 */
    enum class Outcome { Queued, Handled, Rejected }

    const val NOTICE_QUEUED = "已排队，本轮结束后送达"
    const val NOTICE_HANDLED = "已插入当前回答"
    const val NOTICE_REVOKE_FAILED = "撤回排队消息失败，请稍后重试"

    private const val DISPOSITION_QUEUED = "queued"
    private const val DISPOSITION_FOLLOW_UP = "follow_up"
    private const val DISPOSITION_HANDLED = "handled"

    /**
     * 当前选择是否支持运行中插话（对齐 Apple `supportsSteering`）：
     * 必须是单栏（未开多专家合议）+ 当前后端可用且声明 `capabilities.steer == true`。
     */
    fun supportsSteering(
        selectedAgentKinds: List<String>,
        selectedBackend: String?,
        backends: List<BackendOption>,
    ): Boolean {
        if (selectedAgentKinds.isNotEmpty()) return false
        val kind = selectedBackend?.takeIf { it.isNotBlank() } ?: return false
        val backend = backends.firstOrNull { it.kind == kind && it.available } ?: return false
        return backend.capabilities?.steer == true
    }

    /** 能否发起插话 / 追问：流式中 + 已有会话 + 当前后端支持插话。 */
    fun canSteer(
        streaming: Boolean,
        currentSessionId: String?,
        selectedAgentKinds: List<String>,
        selectedBackend: String?,
        backends: List<BackendOption>,
    ): Boolean = streaming && !currentSessionId.isNullOrBlank() &&
        supportsSteering(selectedAgentKinds, selectedBackend, backends)

    /** 把后端回执（`success` + `disposition`）归类成 [Outcome]。 */
    fun outcome(success: Boolean, disposition: String): Outcome {
        if (!success) return Outcome.Rejected
        return when (disposition.trim().lowercase()) {
            DISPOSITION_QUEUED, DISPOSITION_FOLLOW_UP -> Outcome.Queued
            DISPOSITION_HANDLED -> Outcome.Handled
            else -> Outcome.Rejected
        }
    }

    /** 投递成功时的一次性提示（失败返回 null，由拒绝/冲突文案接管）。 */
    fun successNotice(outcome: Outcome): String? = when (outcome) {
        Outcome.Queued -> NOTICE_QUEUED
        Outcome.Handled -> NOTICE_HANDLED
        Outcome.Rejected -> null
    }

    /** 后端明确未接受（`success=false` / `dropped` / `queue_full`）：草稿已保留。 */
    fun rejectedNotice(kind: Kind): String = "${kind.label}未被接受，草稿已保留。"

    /** 409（本轮对话已结束）：插话/追问未送达，草稿已保留。 */
    fun conflictNotice(kind: Kind): String = "本轮对话已结束，${kind.label}未送达"

    /** 撤回排队消息的提示（`revokedCount` 为后端返回的撤回条数）。 */
    fun clearQueueNotice(revokedCount: Int): String = if (revokedCount > 0) {
        "已撤回 $revokedCount 条排队消息"
    } else {
        "已撤回排队消息"
    }

    /** 排队条文案：`已排队 N 条：最新一条…`（UI 负责单行省略）。 */
    fun queuedBarLabel(queued: List<String>): String {
        if (queued.isEmpty()) return ""
        val last = queued.last().replace('\n', ' ').trim()
        return "已排队 ${queued.size} 条：$last"
    }
}

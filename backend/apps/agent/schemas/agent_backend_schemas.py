"""agent 后端可用性查询契约（前端切换器用）。

只描述「有哪些后端可选、各能不能用」——运行期行为仍归 ``backends`` 包。
"""

from __future__ import annotations

from typing import Any

from ninja import Schema


class BackendOptionOut(Schema):
    """一个可选 agent 后端（``GET /agent/backends`` 的列表项）。

    ``available`` 与 ``reason`` 是这个契约存在的理由：dsh 的 SDK / 运行时 /
    模型凭据任意一项缺失时，用户只能在**选了之后**报错——那时已经建了会话
    （``agent_kind`` 是会话级属性，建完不能改），只能换个后端重开。所以后端
    自检结果要能提前问出来，让选项置灰而不是让用户撞墙。

    能力字段是 :class:`apps.agent.backends.base.BackendCapabilities` 的逐项
    展开（而不是嵌套对象）：前端据此隐藏插话框、逐字动画等，嵌套一层只会让
    UI 里多写一层解引用。
    """

    #: 注册表里的 kind（同时也是 ``SessionIn.agent_kind`` 的合法取值）
    kind: str
    #: 给用户看的名字（"Pi" / "DeepSeek Harness"）
    label: str
    #: 一句话说明（切换器里的副标题；未注册的 kind 说明它是什么）
    description: str
    #: 现在能不能新建这个后端的会话。``False`` 时必须读 ``reason``。
    available: bool
    #: 不可用的原因（面向用户的中文短句；``available=True`` 时为空串）。
    reason: str
    #: 能力声明，见 ``BackendCapabilities`` 各字段注释。
    capabilities: dict[str, Any]
    #: 该后端可选的模型清单（来自启用的 ``LLMProvider``：``default_model`` +
    #: ``extra_models``）。空列表 = 该后端当前没有可用模型（前端不显示下拉 / 综合工具条
    #: 禁用该执行 agent）。OpenAI 兼容通道的后端共用整份清单；claude-agent 走 Anthropic
    #: 协议，按 ``session_api._models_for_kind`` 收窄成它能用的那几个。
    models: list[str] = []
    #: 未指定模型时该后端会用的那个（UI 预填用）。
    #: ``None`` = 没有可用平台/默认模型，此时 ``models`` 也应为空。
    default_model: str | None = None
    #: 本轮可选的思考档位（来自 ``gateway_profile.selectable_efforts()``，
    #: 即 ``["off", "low", "high", "xhigh", "max"]``）。
    thinking_levels: list[str] = []
    #: 这份 ``models`` 有多旧（秒）；``None`` = 不适用（该后端没有会过期的清单，
    #: 或还没有清单可发）。
    models_age_seconds: int | None = None
    #: 本次发的是**过期清单**（后台正在刷新，先拿旧的顶着）。
    #:
    #: 为什么 staleness 由后端给、而不是前端拿 ``models_age_seconds`` 自己比阈值：
    #: TTL 的真相在 ``backends/qoder_models.py``（``FACHUAN_QODER_MODELS_TTL`` 可覆盖），
    #: 前端再写一份阈值就是两份真相——改一边另一边静默漂移，而且漂移的表现是
    #: 「界面说不旧、日志说旧」这种自相矛盾的现场。
    models_stale: bool = False
    #: 这一行需要用户**点一下**才能用（空串 = 不需要）。当前取值只有 ``login``：
    #: qoder 要浏览器授权，而律师没有服务器 shell，只能由前端把入口摆出来。
    #:
    #: 为什么不是前端硬编码 ``if (kind === 'qoder')``：后端接入第四个需要登录的运行时时，
    #: 那种写法会让前端漏改一处就变成一个「点不动也没有解释」的置灰行。
    action: str = ""
    #: 那个按钮的文字（``action`` 为空时忽略）。写成前端文案而不是后端拼句子，
    #: 是为了让按钮说清「登谁的录」——授权的是一**个部署级账号**，不是律师本人。
    action_label: str = ""

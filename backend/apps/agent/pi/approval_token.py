"""pi 子进程审批回调的**会话级**短期凭证（A-13）。

## 为什么不再把 ``FACHUAN_INTERNAL_TOKEN`` 注入子进程

``FACHUAN_INTERNAL_TOKEN`` 是服务间共享密钥：它同时用于 worker 间控制面转发与
审批回调鉴权，且持有它就能配任意 ``X-Internal-User-Id``。把它整份放进每一个 pi
子进程环境，等于把「跨用户冒充」的钥匙交给了第三方 agent 进程；令牌随子进程的
崩溃日志 / 调试输出 / 被提示注入的工具调用外泄后，可跨用户操作别人的会话。

这里改为按「本次运行」铸造一枚**作用域受限**的短期 token：

- 绑定 ``session_id`` / ``user_id`` / ``run_id`` —— 审批端点收到请求时按请求体里
  的同名字段逐项比对，换一个会话或用户即失效；
- 用途单一（``scope="approval"``）—— 控制面端点只认共享密钥（常数时间比对），
  不认这枚 token；
- 由 ``DJANGO_SECRET_KEY`` 经 ``django.core.signing`` 签名并带时间戳，寿命限制在
  :data:`APPROVAL_TOKEN_MAX_AGE` 内（与律师 access token 同量级 2 小时）。

模块顶层只依赖标准库 + Django signing，不碰模型，便于在无 Django 进程里做纯单测。
"""

from __future__ import annotations

from typing import Any

from django.core import signing

#: pi 子进程 env 里承载审批凭证的变量名（``approval-gate.ts`` 读取并放进
#: ``X-Internal-Token`` 头；服务端不再向子进程注入共享密钥）。
APPROVAL_TOKEN_ENV = "FACHUAN_APPROVAL_TOKEN"

#: 独立的签名盐：与下载票据等其它 ``signing`` 用途隔离，避免跨用途重放。
APPROVAL_TOKEN_SALT = "fachuan.agent.approval-callback"  # pragma: allowlist secret

#: 单枚会话级审批 token 的最长寿命（秒）：2 小时，与律师 access token 同量级。
#: 单轮对话的审批请求都发生在 token 铸造之后、轮次结束之前，远短于该窗口。
APPROVAL_TOKEN_MAX_AGE = 7200

#: token 的唯一合法用途（防被拿去当别的签名用途使用）。
APPROVAL_TOKEN_SCOPE = "approval"


def mint_approval_token(*, session_id: str | None, user_id: int | None, run_id: str = "") -> str:
    """为一次 pi 运行铸造会话级审批 token（绑定 session / user / run）。"""
    payload: dict[str, Any] = {
        "scope": APPROVAL_TOKEN_SCOPE,
        "s": str(session_id or ""),
        "u": int(user_id) if user_id is not None else None,
        "r": str(run_id or ""),
    }
    return signing.dumps(payload, salt=APPROVAL_TOKEN_SALT, compress=True)


def verify_approval_token(
    token: str,
    *,
    session_id: str | None,
    user_id: int | None,
    run_id: str = "",
) -> bool:
    """校验会话级审批 token 的签名、时效与绑定字段；任一不符都返回 ``False``。"""
    if not token:
        return False
    try:
        payload = signing.loads(token, salt=APPROVAL_TOKEN_SALT, max_age=APPROVAL_TOKEN_MAX_AGE)
    except (signing.BadSignature, signing.SignatureExpired):
        return False
    if not isinstance(payload, dict):
        return False
    if payload.get("scope") != APPROVAL_TOKEN_SCOPE:
        return False
    expected_user = int(user_id) if user_id is not None else None
    return (
        str(payload.get("s") or "") == str(session_id or "")
        and payload.get("u") == expected_user
        and str(payload.get("r") or "") == str(run_id or "")
    )

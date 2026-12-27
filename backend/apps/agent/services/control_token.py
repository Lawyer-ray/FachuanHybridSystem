"""跨 worker 控制面转发的**会话绑定**签名断言（A-13）。

## 为什么有了共享密钥还不够

``chat_api._resolve_caller`` 对 ``X-Internal-Token`` + ``X-Internal-User-Id`` 的内部
通路原本只比对共享密钥、然后信任自报的用户 id：拿到 ``FACHUAN_INTERNAL_TOKEN``
的人只需换一个 ``X-Internal-User-Id``，就能对**任意用户的会话**发起
steer / follow-up / abort / clear-queue。

A-13 之后有两道收敛：

1. 共享密钥**不再注入 pi 子进程**（子进程只拿作用域受限的会话级审批 token，
   见 :mod:`apps.agent.pi.approval_token`）；
2. 控制面内部转发额外携带一枚由 ``DJANGO_SECRET_KEY`` 签名的**会话绑定断言**：
   绑定 ``(session_id, user_id, action)`` 且寿命极短。只泄漏共享密钥（没有
   ``DJANGO_SECRET_KEY``）无法伪造断言；断言只对这一场会话的这一个动作有效，
   不能换到别人的会话或别的动作上复用。
"""

from __future__ import annotations

from django.core import signing

#: 请求头名：与 ``X-Internal-Token`` / ``X-Internal-User-Id`` 并列的内部转发头。
CONTROL_TOKEN_HEADER = "X-Internal-Control-Token"

#: 独立签名盐：与控制面断言之外的其它 ``signing`` 用途隔离。
CONTROL_TOKEN_SALT = "fachuan.agent.control-forward"  # pragma: allowlist secret

#: 断言的寿命（秒）：只覆盖一次 worker 间 HTTP 转发的在途时间。
#: abort 转发的超时是 20s，这里留 30s 余量即可（它不是长期凭证）。
CONTROL_TOKEN_MAX_AGE = 30

#: 断言唯一合法用途。
CONTROL_TOKEN_SCOPE = "agent-control"


def mint_control_assertion(*, session_id: str, user_id: int | None, action: str) -> str:
    """铸造一枚绑定 ``(session_id, user_id, action)`` 的短期控制面断言。"""
    payload = {
        "scope": CONTROL_TOKEN_SCOPE,
        "s": str(session_id),
        "u": int(user_id) if user_id is not None else None,
        "a": str(action),
    }
    return signing.dumps(payload, salt=CONTROL_TOKEN_SALT, compress=True)


def verify_control_assertion(
    token: str,
    *,
    session_id: str,
    user_id: int | None,
    action: str,
) -> bool:
    """校验断言签名、时效与绑定字段；任一不符返回 ``False``（fail-closed）。"""
    if not token:
        return False
    try:
        payload = signing.loads(token, salt=CONTROL_TOKEN_SALT, max_age=CONTROL_TOKEN_MAX_AGE)
    except (signing.BadSignature, signing.SignatureExpired):
        return False
    if not isinstance(payload, dict):
        return False
    if payload.get("scope") != CONTROL_TOKEN_SCOPE:
        return False
    expected_user = int(user_id) if user_id is not None else None
    return (
        str(payload.get("s") or "") == str(session_id)
        and payload.get("u") == expected_user
        and str(payload.get("a") or "") == str(action)
    )

"""会话级环境变量与用户凭证铸造。

``session_env`` / ``mint_user_token`` 是 chat 包对外共享的公开助手：
除 stream 编排外，``compact_service`` 也复用同一套会话 env 与凭证铸造逻辑。

注入的变量清单：``FACHUAN_SESSION_ID`` / ``FACHUAN_USER_ID`` / ``FACHUAN_RUN_ID``
/ ``FACHUAN_USER_TOKEN`` / ``FACHUAN_APPROVAL_URL`` / ``FACHUAN_APPROVAL_TOKEN``。

**绝不注入**共享密钥 ``FACHUAN_INTERNAL_TOKEN``（A-13）：该密钥同时用于 worker 间
控制面转发，泄漏后可跨用户冒充。pi 子进程只拿按本次会话/用户/run 铸造的短期
审批 token（见 ``pi/approval_token.py``），只能为这一场会话发审批请求。

跨 worker 转发的可达地址由 ``FACHUAN_WORKER_ADDR``（``host:port``）覆盖；未配置时
回退 ``127.0.0.1:FACHUAN_WORKER_PORT``（默认 8002）。多实例 / 跨主机部署必须
显式配置，否则转发可能落到不可达的回环地址。
"""

from __future__ import annotations

import os
import uuid

from asgiref.sync import sync_to_async

from ...models import AgentSession
from ...pi.approval_token import APPROVAL_TOKEN_ENV, mint_approval_token
from ...pi.user_token import USER_TOKEN_ENV, mint_user_access_token

#: 本进程对其它 worker 的可达地址（``host:port``）。多实例 / 跨主机部署必须显式
#: 配置；不配时回退回环地址 + 端口，因为同一主机上的 gunicorn worker 共享监听
#: 端口，路由值里真正区分进程的是后面的唯一码。
WORKER_ADDR_ENV = "FACHUAN_WORKER_ADDR"
#: 回退地址使用的端口（开发栈 8002）。
WORKER_PORT_ENV = "FACHUAN_WORKER_PORT"
DEFAULT_WORKER_PORT = "8002"

#: 进程级唯一码：pid + uuid4 短码。缓存到第一次调用，而不是模块导入时——
#: gunicorn ``--preload`` 会让 master 先导入模块再 fork，导入时算出的值会被所有
#: worker 继承；按 pid 变化重新生成才能真做到「进程级」。uuid 段让 pid 复用
#: （滚动重启）不会把上一条陈旧路由认成自己。
_WORKER_TOKEN_PID = 0
_WORKER_TOKEN = ""


def _worker_token() -> str:
    global _WORKER_TOKEN, _WORKER_TOKEN_PID
    pid = os.getpid()
    if pid != _WORKER_TOKEN_PID:
        _WORKER_TOKEN = f"{pid}-{uuid.uuid4().hex[:8]}"
        _WORKER_TOKEN_PID = pid
    return _WORKER_TOKEN


def _worker_id() -> str:
    """本 worker 的路由值：``host:port#进程唯一码``（P2-3 跨 worker 路由用）。

    不能只用 ``HOSTNAME`` 作标识：同一容器/主机里的多个 worker 会得到同一个值，
    路由表因此把「别的进程」认成自己，跨 worker steer 被静默跳过。唯一性由
    pid + uuid4 短码保证；前半段仍是转发需要的可达地址，**必须带端口**——
    只给主机名时 httpx 会连 80，而本服务监听 8002/8003。
    """
    address = os.environ.get(WORKER_ADDR_ENV, "").strip()
    if not address:
        port = os.environ.get(WORKER_PORT_ENV, "").strip() or DEFAULT_WORKER_PORT
        address = f"127.0.0.1:{port}"
    return f"{address.rstrip('/')}#{_worker_token()}"


def session_env(
    session: AgentSession | None,
    user_id: int | None,
    user_token: str = "",
    run_id: str = "",
) -> dict[str, str]:
    """注入给 pi 子进程的会话级环境变量。

    - ``FACHUAN_SESSION_ID`` / ``FACHUAN_USER_ID``：审批 extension 回调路由
    - ``FACHUAN_RUN_ID``：审批回调的**二级寻址键**（``{session_id}:{agent_kind}:{seq}``）。
      同会话内可并行多个 agent，只按 session 寻址会让审批弹窗分不清是哪次调用；
      为空时不注入，审批侧回退到只按 session 寻址（兼容旧行为）。
    - ``FACHUAN_USER_TOKEN``：律师本人的 access token，mcp.json 以 ``${...}`` 引用
      作为 Authorization 头（见 ``pi/user_token.py``）。**无 token 也要写空串**：
      让 pi 的变量展开得到空值而不是保留字面量，mcp_server 据此回退服务账号。
    - ``FACHUAN_APPROVAL_TOKEN``：本场会话的短期审批凭证（绑定 session/user/run）。
      子进程**不再**拿到共享密钥 ``FACHUAN_INTERNAL_TOKEN``（A-13）：共享密钥能配
      任意 ``X-Internal-User-Id``，泄漏即可跨用户控制会话。
    """
    env: dict[str, str] = {USER_TOKEN_ENV: user_token}
    if session is not None:
        env["FACHUAN_SESSION_ID"] = str(session.session_id)
    if user_id is not None:
        env["FACHUAN_USER_ID"] = str(user_id)
    # 二级寻址键：调用方不传（旧调用方 / 单 agent 场景）即保持原有行为。
    if run_id:
        env["FACHUAN_RUN_ID"] = run_id
    approval_url = os.environ.get("FACHUAN_APPROVAL_URL", "").strip()
    if approval_url:
        env["FACHUAN_APPROVAL_URL"] = approval_url
    env[APPROVAL_TOKEN_ENV] = mint_approval_token(
        session_id=str(session.session_id) if session is not None else "",
        user_id=user_id,
        run_id=run_id,
    )
    return env


async def mint_user_token(user_id: int | None) -> str:
    """为本轮对话铸律师 access token；无用户身份时返回空串。

    铸造走同步 ORM（取用户）, 放线程里跑；失败直接抛给调用方——宁可本轮对话
    不跑，也不能让工具退回超管服务账号（fail-closed）。
    """
    if user_id is None:
        return ""
    return await sync_to_async(mint_user_access_token, thread_sensitive=True)(user_id)

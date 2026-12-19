"""MCP Server 配置 - 从环境变量读取法穿连接信息"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from dotenv import load_dotenv

# ⚠️ 必须显式给 .env 路径：裸 ``load_dotenv()`` 按 CWD 找文件，本模块被 Django 后端
# 进程 import 时（apps/agent 挂共享 MCP 客户端）CWD 并不是 backend/，静默什么都不加载。
_ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(_ENV_FILE)

# ⚠️ 载入 .env 之后，必须让「出站代理健康闸门」重新裁决一次（2026-12-04 要素式转换 502 事故）。
#
# 事故链：``apiSystem/settings.py`` 导入期按闸门把没在监听的 ``127.0.0.1:7897`` 代理变量
# 从 ``os.environ`` 摘掉了；随后**运行期** import 到本模块，裸 ``load_dotenv()`` 见环境里
# 已没有 ``HTTPS_PROXY``（override=False 只补缺失键），于是把 ``backend/.env`` 里的
# ``HTTPS_PROXY/HTTP_PROXY`` 又写了回去 —— 闸门被悄悄撤销。
# 结果：所有 ``trust_env=True`` 的 httpx 客户端（znszj 要素式转换、法院抓取等）改走一个
# 没人监听的代理，报 ``ConnectError: [Errno 61] Connection refused``，接口回家 502，
# 而日志里只有「服务暂时不可用」，看不出是代理。
#
# 闸门是幂等的（再摘一次没有副作用），所以这里补一次即可：**代理变量的最后一个说话人
# 永远是闸门**，任何后加载 .env 的模块都必须跟着补这一句。
# 判定逻辑见 apps/core/config/outbound_proxy.py。
try:
    from apps.core.config.outbound_proxy import apply_outbound_proxy_policy, proxy_policy_summary
except ImportError:  # 独立进程（单独跑 MCP Server）里没有 apps 包，忽略即可
    pass
else:
    # 闸门本身不抛（幂等、探测带 0.2s 超时）；真抛了就是 bug，别在这儿吞掉——
    # 这正是 known-reds 规矩 4 与 forbid-new-broad-except 要拦的那类写法。
    _proxy_report = apply_outbound_proxy_policy()
    if _proxy_report.applied:
        logging.getLogger(__name__).warning(proxy_policy_summary(_proxy_report))

BASE_URL: str = os.getenv("FACHUAN_BASE_URL", "http://127.0.0.1:8002/api/v1")
USERNAME: str = os.getenv("FACHUAN_USERNAME", "")
PASSWORD: str = os.getenv("FACHUAN_PASSWORD", "")


def http_transport_enabled() -> bool:
    """当前进程是否以 streamable-http 模式运行（共享 MCP）。

    HTTP 模式下一份常驻进程服务所有律师，**禁止**回退到服务账号（超管）：
    那样任何能发本机 HTTP 请求的进程都能以超管身份读写全所数据。
    身份只能来自每个请求自带的 ``Authorization`` 头。
    """
    return os.getenv("FACHUAN_MCP_TRANSPORT", "stdio").strip().lower() in {"streamable-http", "http"}


def require_request_auth() -> bool:
    """是否强制每个请求必须带 Authorization（HTTP 模式 = True）。

    ``FACHUAN_MCP_REQUIRE_AUTH=0`` 仅供本机调试临时关闭，默认开启。
    """
    if not http_transport_enabled():
        return False
    return os.getenv("FACHUAN_MCP_REQUIRE_AUTH", "1").strip().lower() not in {"0", "false", "no", "off"}


def mcp_file_roots() -> list[Path]:
    """MCP 工具被允许读取本机文件的根目录白名单（``FACHUAN_MCP_FILE_ROOTS``，``os.pathsep`` 分隔）。

    为什么要有白名单：共享 MCP 进程里传给工具的 file_paths 由模型生成，等于让任何能
    发请求的人读服务器上任意文件；收件箱附件与上传件都在约定目录下，故默认只放这两类。
    显式配置了环境变量就**只**认配置值（不叠加默认），测试据此把根收敛到 ``tmp_path``。
    """
    configured = os.getenv("FACHUAN_MCP_FILE_ROOTS", "").strip()
    if configured:
        return [Path(entry.strip()).expanduser() for entry in configured.split(os.pathsep) if entry.strip()]
    home = Path(os.getenv("FACHUAN_AGENT_HOME", "").strip() or Path.home() / ".fachuan-agent").expanduser()
    return [home / "inbox", home / "uploads", Path.cwd() / "inbox", Path.cwd() / "uploads"]

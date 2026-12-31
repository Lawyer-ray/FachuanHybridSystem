"""Qoder 侧可选模型清单（``qodercli --list-models`` 的缓存）。

## 为什么不能把平台的模型清单给它

``LLMProvider`` 里那批模型是**律所网关**的（kimi / glm …），qoder 云不认识；送给
它必然报错。反过来，qoder 这批（``Auto`` / ``Ultimate`` / ``Qwen4-Max`` / ``Kimi-K3.1-Pro`` …）
也只有它的账号认得。

所以「可选模型」必须**按后端各自问各自的来源**（``session_api._models_for_kind``）：

| 后端 | 模型来源 |
|:--|:--|
| pi / dsh / openai-agents / antigravity / claude-agent | ``LLMProvider``（Admin 里配） |
| qoder（默认） | **本模块**：Qoder 账号能用的模型 |
| qoder（``MODEL_SOURCE=gateway``） | ``LLMProvider``（BYOK 直连，需 ``allow_byok>=2``） |

## 为什么必须有缓存

``--list-models`` 要**起进程 + 联网**（2026-11-28 实测 **10～20s**），而
``GET /agent/backends`` 每次打开切换器都会被调。不缓存 = 每次开菜单卡 20 秒。缓存
TTL 默认 10 分钟，登录成功时主动失效（新账号的可用模型可能不同）。

失败时**返回上一次的清单**（而不是空）：模型清单不是安全边界，短暂网络故障不该让
已经选好的模型从下拉里消失——那会被理解成「模型没了」，用户只会重启页面。

## 刷新必须离开请求路径（2026-11-28 修）

上一版「失败也缓存 60 秒」只解决了**重复重试**，没解决**一直失败**：

1. CLI 耗时从记录的 2.5s 涨到 **10～20s**，而 ``TIMEOUT_SECONDS`` 还是 15s —— 缓存
   一过期就必然超时；
2. 超时后只把 ``failed_at`` 记下、继续发**旧清单**，60 秒后再试还是超时；
3. 于是**永远刷新不了**：实测磁盘缓存停在 5 小时前（333 分钟），里面少了
   ``fachuan-gw/*`` 那 3 个律所模型 → 默认模型退化成 ``Auto``（本所账号对它无权限）
   → 律师一发消息就报 ``You do not have access to this model service``。

所以现在：**有过期清单就立刻返回，刷新丢到后台线程**（单飞，一次只跑一个子进程）；
只有「一个清单都没有」的冷启动才等（``COLD_WAIT_SECONDS``），且等不到也不杀掉刷新。
超时同时放宽到 60s——它已经不在请求的关键路径上，宁可慢也不要在 10～20s 的边缘
反复撞线。
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import logging
import os
import subprocess
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: 缓存 TTL（秒）。10 分钟：菜单卡顿的最小代价 vs 「运营给账号升级了套餐」的滞后。
CACHE_TTL_ENV = "FACHUAN_QODER_MODELS_TTL"
DEFAULT_TTL_SECONDS = 600.0
#: 单次 ``--list-models`` 的超时（秒）。
#:
#: 2026-11-28 实测 **10～20s**（同一台机器连跑多次：17.9s / 10.2s / 20.5s）：CLI 每次都要
#: 联网问一次 Qoder 云侧的模型目录。原来的 15s 正好卡在实测区间的中间，于是随机超时
#: 并让缓存**永远**停在过期状态（见模块 docstring）。刷新已挪到后台线程后，这里只需要
#: 「比真实耗时明显宽」——宁可多等也不要在边缘反复失败。
TIMEOUT_ENV = "FACHUAN_QODER_MODELS_TIMEOUT"
DEFAULT_TIMEOUT_SECONDS = 60.0
TIMEOUT_SECONDS = DEFAULT_TIMEOUT_SECONDS
#: 冷启动（一个清单都没有）时，请求最多等多久。
#:
#: **必须小于前端的请求超时**（``frontend/src/features/copilot/api.ts`` 的
#: ``BACKENDS_TIMEOUT_MS`` = 15s；ky 默认只有 10s）：实测 ``--list-models`` 慢的时候
#: 12～20s，若后端等 20s，浏览器早就判超时，用户看到「AI 清单没拉到」——后端等得再久
#: 也没人收。取 8s：实测慢值 12～20s 之内的请求本来也等不到，不如早点回空让前端重试。
#:
#: 等不到就返回空/旧清单，但**刷新不会被杀**：下一次请求就能拿到。
COLD_WAIT_SECONDS = 8.0
#: 输出里的表头行（跳过）。
_HEADER = "model"


#: 失败后的「别再的重试」窗口（秒）。见 `list_models` 里的说明。
FAILURE_TTL_SECONDS = 60.0

#: 磁盘缓存文件名（放 ``<FACHUAN_AGENT_HOME>/qoder/`` 下，与账号配置同目录）。
#:
#: 为什么除了内存还要落盘：内存缓存只活在一个进程里。开发态 ``--reload`` 每次改
#: 后端文件就丢一次；生产态 gunicorn 每个 worker 各丢一次——而每次冷启动要起子进程
#: 跑 ``--list-models``（实测 5.13s，最坏跑满 15s 超时）。落盘之后只有「这台机器第一次」
#: 要付这笔钱，菜单不再长时间空着，发言时也能直接拿到律所模型当默认。
CACHE_FILE_NAME = "models.json"

#: 磁盘缓存的**内容格式版本**。解析规则一变（例如 id 里带括号的那条修好之后）
#: 就必须让旧文件失效：里面存的是「已经解析好的 id」，旧文件会继续把坏 id 喂给
#: CLI，而新代码没有任何机会纠正它。
CACHE_FORMAT = 2


@dataclass(frozen=True)
class ModelSnapshot:
    """一份模型清单 + 它有多旧（``GET /agent/backends`` 的新鲜度字段来源）。

    为什么清单之外还要有它：2026-11-28 的事故里接口**一直有值**（5 小时前的旧清单），
    没有任何字段能看出它已经那么旧——前端只能把它当最新，默认模型也因此指着旧清单里
    的 ``Auto``。所以「多旧」必须和清单一起给出去，而不是让调用方各自去猜。
    """

    #: 本次发出去的清单（已按 ``show_byok`` 过滤）。
    models: list[str]
    #: 与 ``models`` 同口径的默认项（``None`` = 清单为空）。
    default_model: str | None
    #: 这份清单有多旧（秒）；``None`` = 不适用（没有清单 / 时间戳不可知）。
    age_seconds: int | None
    #: 本次发的是过期清单（后台正在刷新）。
    stale: bool


@dataclass
class _Cache:
    """模型清单的内存缓存。

    合成**一个对象**而不是三个模块级变量：三者是同一个状态（清单 + 成功时刻 + 失败时刻），
    而且分开写时每个函数都要 ``global`` 声明，CodeQL 的 ``py/unused-global-variable``
    会把「只在本函数里写、读取发生在别处」的那几个报成 unused（note 级棘轮会记着它们）。
    """

    models: list[str] = field(default_factory=list)
    at: float = 0.0
    failed_at: float = 0.0
    #: 失效代数：``invalidate()`` 递增；在途刷新凭它判断结果是否还属于当前账号
    generation: int = 0


_cache = _Cache()

#: 后台刷新的单飞闸：同一进程内同一时刻最多一个 ``--list-models`` 子进程。
#:
#: 跨进程（gunicorn 多 worker）不共享 ``threading`` 状态：真正的跨 worker 互斥由
#: :func:`_refresh_process_lock` 的旁挂文件 ``flock`` 负责，本闸只挡同进程并发请求。
_lock = threading.Lock()
_inflight = False
#: 当前这次刷新「有没有结束」。初值必须是 set（= 没有正在进行的刷新）。
_done = threading.Event()
_done.set()


def _ttl() -> float:
    raw = os.environ.get(CACHE_TTL_ENV, "").strip()
    if not raw:
        return DEFAULT_TTL_SECONDS
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_TTL_SECONDS
    return value if value >= 0 else DEFAULT_TTL_SECONDS


def _timeout() -> float:
    raw = os.environ.get(TIMEOUT_ENV, "").strip()
    if not raw:
        return DEFAULT_TIMEOUT_SECONDS
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_TIMEOUT_SECONDS
    return value if value > 0 else DEFAULT_TIMEOUT_SECONDS


def invalidate() -> None:
    """丢掉缓存（登录成功 / 账号增删后调）。

    内存、磁盘缓存与在途刷新结果一起作废：只清 ``at`` 会被 TTL 内的磁盘清单回填，
    仍在跑的旧账号刷新也会凭旧 ``config_dir`` 写回清单（按代数丢弃）。
    """
    _cache.models = []
    _cache.at = 0.0
    # 失败窗口也必须清：刚登录成功就要允许立刻重试，否则用户得再等一分钟
    _cache.failed_at = 0.0
    _cache.generation += 1
    try:
        _cache_path().unlink(missing_ok=True)
    except OSError as exc:
        logger.info("qoder 模型清单磁盘缓存清理失败（忽略）: %s", exc)
    # 下一次 list_models / snapshot 读到「一个清单都没有」会立刻发起后台刷新并等冷启动，
    # 不再有磁盘旧清单把旧账号的模型回填成 fresh 的 10 分钟滞后。


def _parse(output: str) -> list[str]:
    """``--list-models`` 输出 → 模型 **id** 列表（去掉表头与空行，保序去重）。

    ## BYOK 自定义模型的行长这样

    ``kimi-2.6 (fachuan-gw/kimi-2.6)`` —— 括号里才是 ``--model`` 要的 id，
    括号外只是给人看的显示名。把整行当 id 传给 CLI 必然「模型不存在」，所以这里
    只取括号内的部分（没有括号的行本身就是 id，如 ``Auto`` / ``Ultimate``）。
    """
    models: list[str] = []
    seen: set[str] = set()
    for line in output.splitlines():
        name = line.strip()
        if not name or name.lower() == _HEADER:
            continue
        model_id = _strip_display_name(name)
        if model_id in seen:
            continue
        seen.add(model_id)
        models.append(model_id)
    return models


def _strip_display_name(line: str) -> str:
    """``显示名 (id)`` → ``id``；没有这层包装就原样返回。

    从**行尾往前配对括号**，不能靠正则的「第一个/最后一个括号」：实测有一条
    ``kimi-2.6(Anthropic) (fachuan-gw/kimi-2.6(Anthropic))``——id 自己带括号，
    用「非贪婪匹配到第一个括号」的写法会从中间切开、拼出一个不存在的模型名，选它必然
    「模型不存在」。括号里含空格（``(beta 版)`` 这类显示名后缀）不当 id。
    """
    if not line.endswith(")"):
        return line
    depth = 0
    for idx in range(len(line) - 1, -1, -1):
        char = line[idx]
        if char == ")":
            depth += 1
        elif char == "(":
            depth -= 1
            if depth:
                continue
            head = line[:idx].strip()
            inside = line[idx + 1 : -1].strip()
            if not head or not inside or any(ch.isspace() for ch in inside):
                return line
            return inside
    return line


def _models_env(config_dir: Path) -> dict[str, str]:
    """子进程环境：按 ``subprocess_env`` 白名单重建，不整份继承宿主 ``os.environ``。

    008-be-agent-1：以前直接复制宿主环境再叠加 ``build_env``，导致 Django 的
    ``DJANGO_SECRET_KEY`` / DB 口令 / 内部 token / LLM API key 全部进入第三方
    Node CLI ``qodercli --list-models``。这里改为以 ``child_env`` 为基底：只继承
    基础白名单 + ``NODE_EXTRA_CA_CERTS`` + ``build_env`` 显式注入的键。
    """
    from .qoder_backend import build_env
    from .subprocess_env import child_env

    return dict(child_env(build_env(config_dir=config_dir), allow=("NODE_EXTRA_CA_CERTS",)))


def _run(config_dir: Path) -> list[str]:
    from .qoder_backend import resolve_cli_binary

    binary = resolve_cli_binary()
    if binary is None:
        return []
    env = _models_env(config_dir)
    started = time.monotonic()
    try:
        proc = subprocess.run(
            [binary, "--list-models"],
            capture_output=True,
            timeout=_timeout(),
            env=env,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        # WARNING 不是 INFO：这条日志是「清单为什么是旧的」的唯一线索，INFO 会被
        # 默认级别吞掉，2026-11-28 的现场就是靠重现才发现耗时已经涨到 10～20s。
        logger.warning("qoder 模型清单获取失败（%.1fs，沿用上次结果）: %s", time.monotonic() - started, exc)
        return []
    elapsed = time.monotonic() - started
    if proc.returncode != 0:
        stderr_text = (proc.stderr or b"").decode(errors="replace").strip()
        # 非零退出（未登录 / 云端报错）的 stdout 可能是错误话术，绝不能当模型 id 缓存
        logger.warning(
            "qoder 模型清单获取失败（rc=%s，%.1fs，沿用上次结果）: %s",
            proc.returncode,
            elapsed,
            stderr_text[:300],
        )
        return []
    if elapsed >= 5.0:
        # 慢但成功也要留痕：15s 那条线是怎么被撞上的，只有这类日志能回答。
        logger.info("qoder 模型清单获取成功但偏慢：%.1fs", elapsed)
    return _parse((proc.stdout or b"").decode(errors="replace"))


def _cache_path() -> Path:
    from .qoder_accounts import qoder_home

    return qoder_home() / CACHE_FILE_NAME


def _read_disk_cache() -> tuple[list[str], float]:
    """读磁盘缓存；坏了（手改、半截写、权限变）就当没有——缓存不是真相来源。"""
    try:
        payload = json.loads(_cache_path().read_text("utf-8"))
    except (OSError, ValueError):
        return [], 0.0
    if not isinstance(payload, dict):
        return [], 0.0
    try:
        version = int(payload.get("v") or 0)
    except (TypeError, ValueError):
        version = 0
    if version != CACHE_FORMAT:
        return [], 0.0
    raw_models = payload.get("models")
    models = (
        [str(name) for name in raw_models if isinstance(name, str) and name] if isinstance(raw_models, list) else []
    )
    try:
        at = float(payload.get("at") or 0.0)
    except (TypeError, ValueError):
        at = 0.0
    return models, at


def _write_disk_cache(models: list[str], at: float) -> None:
    """**原子**落盘：先写临时文件再 ``os.replace``。

    刷新已经在后台线程里跑，而 gunicorn 每个 worker 都会写同一个文件：直接
    ``write_text`` 会在并发时被读方看到半截 JSON（读方会当缓存不存在，于是又起一个
    子进程——白等）。
    """
    try:
        path = _cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"v": CACHE_FORMAT, "models": models, "at": at}, ensure_ascii=False), "utf-8")
        os.replace(tmp, path)
    except OSError as exc:  # 目录只读 / 磁盘满：缓存写不进去不该影响本轮
        logger.info("qoder 模型清单落盘失败（忽略）: %s", exc)


def cached_models() -> list[str]:
    """**绝不跑子进程**的清单：读取口径与 :func:`_lookup` 完全相同。

    给「发言路径」用（``QoderBackend`` 决定默认模型）：那里不能为了一份模型清单
    等子进程，拿不到就让 CLI 用自己的默认。

    **它也不起后台刷新**：发言路径只读，刷新由 ``list_models``（切换器端点）驱动。
    """
    return _lookup()[0]


def cached_default_model() -> str | None:
    """``default_model()`` 的**不阻塞**版本（只用已缓存的清单）。"""
    return _pick_default(cached_models())


def _configured_byok_models(config_dir: Path) -> list[str]:
    """本地 ``settings.json`` 里已注册的 provider 模型 id（``<providerId>/<model>``）。

    ## 为什么不靠 ``--list-models`` 报出来（2026-11-28）

    那个子进程每次启动都要问 Qoder 云侧（日志里是反复的
    ``syncEndpointAsync … center.qoder.sh`` 端点选举超时），**云侧请求不顺时它只报自己
    那批原生模型、不报 provider 模型**：实测同一台机器同一配置，快时 1.9s 报 20 个
    （含 3 个 ``fachuan-gw/*``），慢时 12～15s 只报 17 个（一个都没有）。而旧清单里
    没有律所模型 → 默认模型退化成本所账号无权限的 ``Auto`` → 律师一发消息就报
    ``You do not have access to this model service``。

    provider 配置就在本地（``qoder_byok`` 写的 ``settings.json``），运行时也是拿同
    一份 payload 注入的（``settings_payload``）—— 我们从它自己拼 id，既不联网也不会
    与「实际能不能跑」漂开。
    """
    from .qoder_byok import settings_payload

    payload = settings_payload(config_dir)
    if not payload:
        return []
    try:
        data = json.loads(payload)
    except ValueError:
        return []
    providers = data.get("providers") if isinstance(data, dict) else None
    if not isinstance(providers, dict):
        return []
    models: list[str] = []
    for provider_id, provider in providers.items():
        entries = provider.get("models") if isinstance(provider, dict) else None
        if not isinstance(entries, list):
            continue
        for entry in entries:
            name = entry.get("model") if isinstance(entry, dict) else None
            if isinstance(name, str) and name:
                model_id = f"{provider_id}/{name}"
                if model_id not in models:
                    models.append(model_id)
    return models


def _with_configured_byok(models: list[str], config_dir: Path) -> list[str]:
    """把本地已配好的 BYOK 模型补进 CLI 报的清单（保序、去重）。"""
    merged = list(models)
    for name in _configured_byok_models(config_dir):
        if name not in merged:
            merged.append(name)
    return merged


def _refresh_now() -> list[str]:
    """跑一次刷新，结果写进内存 + 磁盘（失败只记时间戳，保留旧清单）。

    同步函数，但**只允许从后台线程或测试里调**：它会阻塞到 ``_timeout()``。
    """
    from .qoder_accounts import any_config_dir

    generation = _cache.generation
    config_dir = any_config_dir()
    if config_dir is None:
        if _cache.generation != generation:
            return []
        # 没账号就没有可问的来源：记失败时刻，等登录（登录会 ``invalidate``）
        _cache.failed_at = time.time()
        return []
    with _refresh_process_lock() as acquired:
        if not acquired:
            return []
        cli_models = _run(config_dir)
    now = time.time()
    if _cache.generation != generation:
        # 刷新期间登录/换号/BYOK 变更过（invalidate 递增代数）：旧 config_dir 的清单不能覆盖新状态
        logger.info("qoder 模型清单刷新结果已过期（期间缓存被失效），丢弃")
        return []
    if cli_models:
        # 成功路径才合并本地 provider 模型；空清单仍算失败（否则「未登录 / 云端全挂」
        # 会被当成成功缓存 10 分钟，连旧清单都保不住）
        models = _with_configured_byok(cli_models, config_dir)
        _cache.models = models
        _cache.at = now
        _cache.failed_at = 0.0
        _write_disk_cache(models, now)
        return models
    _cache.failed_at = now
    return []


def refresh_now() -> list[str]:
    """同步刷一次清单（**只给诊断/测试用**：会阻塞到 ``_timeout()``）。

    ``--list-models`` 实测 10～20s，请求路径调它正是 2026-11-28「切换器被拖到超时、
    清单永远陈旧」的成因。请求路径只用 :func:`list_models`（过期清单立刻返回、刷新丢
    后台）；这里留给 ``agent_backend_diag --refresh`` 和测试。
    """
    return _refresh_now()


@contextlib.contextmanager
def _refresh_process_lock() -> Iterator[bool]:
    """跨进程只允许一个 worker 跑 ``--list-models``（旁挂 ``.refresh.lock`` + flock）。

    非阻塞：抢不到锁说明别的 worker 正在刷新，本次直接跳过而不是再起一个 20s 子进程。
    锁文件目录不可写时退回进程内单飞（``yield True``），不因缓存目录权限阻断刷新。
    """
    lock_path = _cache_path().with_suffix(".refresh.lock")
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        yield True
        return
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            logger.info("qoder 模型清单刷新已由其它进程进行，本次跳过")
            yield False
            return
        yield True
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _start_refresh() -> bool:
    """起一个后台刷新（单飞）。已经有一个在跑就返回 False、什么都不做。"""
    global _inflight
    with _lock:
        if _inflight:
            return False
        _inflight = True
        _done.clear()
    threading.Thread(target=_refresh_worker, name="qoder-models-refresh", daemon=True).start()
    return True


def _is_refreshing() -> bool:
    """后台刷新是否在跑（加锁读：``_inflight`` 由刷新线程写）。"""
    with _lock:
        return _inflight


def _refresh_worker() -> None:
    """后台线程体：异常绝不允许漏到解释器（daemon 线程里抛异常没人收）。"""
    global _inflight
    try:
        _refresh_now()
    except (OSError, ValueError, TypeError, RuntimeError):
        # 后台线程必须自吞：账号文件读写、settings.json 形状、子进程收尾的任何意外都在
        # 这里留痕（daemon 线程里抛出去的异常没人收）。用具体类型而不是 ``Exception``：
        # 编程错误应该当场炸，不该被后台线程吞成一条 warning。
        logger.warning("qoder 模型清单后台刷新异常（沿用上次结果）", exc_info=True)
    finally:
        with _lock:
            _inflight = False
        _done.set()


def _lookup() -> tuple[list[str], float, bool]:
    """当前能拿到的清单、那份清单的时间戳、以及它是否仍在 TTL 内。

    **绝不跑子进程、绝不起刷新**。``list_models`` / :func:`snapshot` /
    :func:`diagnostics` 共用这一条读取口径（热内存 → 热磁盘 → 过期清单），否则
    「age 说的是哪份清单」会变成三处各答一次。
    """
    now = time.time()
    if _cache.models and now - _cache.at < _ttl():
        return list(_cache.models), _cache.at, True
    disk_models, disk_at = _read_disk_cache()
    if disk_models and now - disk_at < _ttl():
        _cache.models, _cache.at = disk_models, disk_at
        return list(disk_models), disk_at, True
    if _cache.models:
        return list(_cache.models), _cache.at, False
    return disk_models, disk_at, False


def _current() -> tuple[list[str], float]:
    """:func:`list_models` 的读路径，额外带上「这份清单的时间戳」。

    时间戳是**实际发出去的那份清单**的，不是「上次刷新尝试」的：刷新失败时我们发的
    仍是旧清单，把失败时刻当 age 会让界面显示「刚刚更新」（比不显示更糟）。
    """
    models, at, fresh = _lookup()
    if fresh:
        return models, at
    if _cache.failed_at and time.time() - _cache.failed_at < FAILURE_TTL_SECONDS:
        return models, at
    _start_refresh()
    if not models:
        # 冷启动：值得等这一小会儿（否则前端看到的是「一个模型都没有」）。
        # 已经有一个刷新在跑时 ``_done`` 也是未置位的，这里同样会等它。
        _done.wait(COLD_WAIT_SECONDS)
    refreshed_models, refreshed_at, refreshed_fresh = _lookup()
    if refreshed_fresh:
        return refreshed_models, refreshed_at
    return models, at


def list_models() -> list[str]:
    """当前账号能用的模型 id（带缓存；取不到时返回上一次的结果）。

    ## 两种失败都要挡住（2026-11-27 / 2026-11-28 两次现场）

    1. **重复重试**：`--list-models` 持续失败时，`GET /agent/backends` 每次都重跑
       子进程直到超时——切换器被拖到十几秒。→ 失败窗口 ``FAILURE_TTL_SECONDS``
       （60s，不是 TTL 的 10 分钟：修好之后不该让人再等十分钟）。
    2. **永远刷新不了**（2026-11-28）：CLI 耗时涨到 10～20s > 15s 超时，于是每次
       刷新都失败、每次都只能发旧清单，磁盘缓存实际停在了 5 小时前，且旧清单里没有
       ``fachuan-gw/*`` → 默认模型退化成无权限的 ``Auto``。→ 有过期清单就**立刻返回**，
       刷新交给后台线程；超时同时放宽到 60s（``DEFAULT_TIMEOUT_SECONDS``）。

    唯一的阻塞点是「一个清单都没有」的冷启动：等 ``COLD_WAIT_SECONDS``（8s，
    取在前端请求超时之下）。等不到也不杀刷新，下一次请求就能拿到。
    """
    return _current()[0]


#: 律所网关 provider 的 id 前缀。**必须与 ``qoder_byok.PLATFORM_PROVIDER_ID`` 一致**
#: （有测试锁）。这里不 import 它：`qoder_models → qoder_byok → qoder_backend →
#: qoder_models` 会构成 import cycle，CodeQL 的 ``py/cyclic-import`` 会记一条 note。
#: 它只是个字符串常量，复制一份 + 一条等值断言，比为一个常量拆新模块便宜。
PLATFORM_PREFIX = "fachuan-gw/"


def platform_models(models: list[str] | None = None) -> list[str]:
    """律所网关那批模型（id 形如 ``fachuan-gw/<model>``），保持清单原顺序。"""
    source = list_models() if models is None else models
    return [name for name in source if name.startswith(PLATFORM_PREFIX)]


def default_model() -> str | None:
    """不指定模型时该用哪个 —— **律所网关模型优先**，其次 ``Auto``。

    ## 为什么不默认 ``Auto``（2026-11-27 改）

    ``Auto`` 是**Qoder 云侧**的型号，用哪个由它的账号套餐决定：本所账号实测报
    ``You do not have access to this model service. Please check your account permissions.``
    也就是说「不选模型」= 有一半概率直接失败，而失败信息还是英文的账号权限话术。
    ``fachuan-gw/*`` 这一批走律所自己的网关（BYOK，见 ``qoder_byok``），已经跑通。

    律师不选模型时的真实意图就是「和别处一样用律所自己的模型」，所以这里把
    律所模型排在前面；一个都没有（没登录 / 没接 BYOK / 关掉了 ``show_byok``）
    才回落到 ``Auto``。

    这个值同时被两处用，必须一致：
    - ``/agent/backends`` 的 ``default_model``（前端未选态显示「用什么」）；
    - ``QoderBackend`` 真正下发给 CLI 的 ``model``（不选时也照这个跑）。
    """
    return _pick_default(list_models())


def _pick_default(models: list[str]) -> str | None:
    """清单里该当默认的那个：律所网关模型 → ``Auto`` → 第一项。"""
    platform = platform_models(models)
    if platform:
        return platform[0]
    for candidate in ("Auto", "auto"):
        if candidate in models:
            return candidate
    return models[0] if models else None


#: 是否在模型下拉里列出 BYOK 自定义模型（``fachuan-gw/kimi-2.6`` 这种）。
#:
#: 默认**开**（2026-11-27 已跑通）：SDK 起 CLI 时必须带
#: ``QODER_SDK_CUSTOM_BASE_URL_BYOK=1`` 才会加载 BYOK provider（见 ``build_env``），
#: 加上之后 ``fachuan-gw/kimi-2.6`` 实测能回答且 ``model_usage`` 是它自己。
#: 留这个开关是为了「怀疑 BYOK 把栏弄坏」时能一键回到只有 Qoder 自有模型的形态。
SHOW_BYOK_ENV = "FACHUAN_QODER_SHOW_BYOK"


def show_byok() -> bool:
    raw = os.environ.get(SHOW_BYOK_ENV, "").strip().lower()
    if not raw:
        return True
    return raw in {"1", "true", "yes", "on"}


def _visible_models(models: list[str]) -> list[str]:
    """按 ``show_byok`` 过滤后的清单（``snapshot`` / ``for_display`` 同一口径）。"""
    if show_byok():
        return list(models)
    return [name for name in models if "/" not in name]


def _age_seconds(at: float) -> int | None:
    """那份清单有多旧（秒）。``at <= 0`` = 时间戳不可知（没有清单 / ``invalidate`` 刚清掉）。"""
    if at <= 0:
        return None
    return max(0, int(time.time() - at))


def _snapshot_of(models: list[str], at: float) -> ModelSnapshot:
    """把「清单 + 时间戳」换算成对外口径（未过滤的缓存原文 → 要发出去的视图）。"""
    visible = _visible_models(models)
    # 没有清单就没有「这份清单多旧」：即使缓存文件里残留了时间戳，也只算不适用。
    age = _age_seconds(at) if models else None
    return ModelSnapshot(
        models=visible,
        # 默认项与 `default_model()` 同一口径（律所模型优先）：两处不一致时前端会
        # 显示「默认 fachuan-gw/kimi-2.6」而实际跑的是 Auto——比不记住更糟。
        default_model=_pick_default(visible),
        age_seconds=age,
        # 被 ``show_byok`` 过滤成空时不算 stale：没有东西在发，标「旧」只会让人
        # 以为「清单存在但过期」，而真相是「这次一个都不展示」。
        stale=bool(visible) and age is not None and age > _ttl(),
    )


def snapshot() -> ModelSnapshot:
    """当前要发出去的清单 + 它有多旧（``GET /agent/backends`` 与诊断命令的契约来源）。

    读取口径与 :func:`list_models` **完全相同**（热内存 → 热磁盘 → 过期清单立刻返回
    并触发后台刷新 → 冷启动最多等 ``COLD_WAIT_SECONDS``），所以它不新增任何阻塞。

    ``age_seconds`` 取的是**实际发出去的那份清单**的时间戳：刷新失败时我们发的仍是
    旧清单，这份 age 必须跟着旧清单走，否则界面会把「5 小时前的清单」显示成「刚刚更新」。
    """
    models, at = _current()
    return _snapshot_of(models, at)


def for_display() -> tuple[list[str], str | None]:
    """``(models, default_model)``：``/agent/backends`` 直接用这个。

    委托 :func:`snapshot`：清单与默认项只能有一处口径（``snapshot`` 多给的
    ``age_seconds`` / ``stale`` 由 ``session_api`` 一并填进契约）。
    """
    snap = snapshot()
    return snap.models, snap.default_model


def diagnostics() -> dict[str, Any]:
    """一条命令排障用的只读快照（``agent_backend_diag`` 的输出源）。

    ## 为什么要有它

    2026-11-28 那次事故的最后一道线索——``--list-models`` 已经要 **10～20s**——不是
    从日志或错误信息里读出来的，而是靠人复现、掐表量出来的。所以排障入口必须一条命令
    同时看到「清单多旧 / 上次失败多久前 / 刷新在不在跑 / TTL 与超时各是多少 / 这份清单
    来自哪个缓存文件」，而不是让人再复现一遍。

    **不触发刷新、不等待**（只读 :func:`_lookup`）：诊断命令是一次性进程，它踢起来的
    后台刷新会随进程退出被丢掉。要真刷用 :func:`refresh_now`（``--refresh``）。
    """
    from .qoder_accounts import any_config_dir
    from .qoder_backend import resolve_cli_binary

    config_dir = any_config_dir()
    models, at, _ = _lookup()
    snap = _snapshot_of(models, at)
    return {
        # models/default/age/stale 与 `snapshot()` 同口径，只是不踢刷新
        "models": snap.models,
        "default_model": snap.default_model,
        "age_seconds": snap.age_seconds,
        "stale": snap.stale,
        "refreshing": _is_refreshing(),
        "failed_age_seconds": _age_seconds(_cache.failed_at),
        "ttl_seconds": _ttl(),
        "timeout_seconds": _timeout(),
        "cache_path": str(_cache_path()),
        "cache_format": CACHE_FORMAT,
        "config_dir": str(config_dir) if config_dir is not None else None,
        "cli_binary": resolve_cli_binary(),
        "byok_models": _configured_byok_models(config_dir) if config_dir is not None else [],
        "show_byok": show_byok(),
    }


__all__ = [
    "CACHE_FILE_NAME",
    "CACHE_FORMAT",
    "CACHE_TTL_ENV",
    "COLD_WAIT_SECONDS",
    "DEFAULT_TIMEOUT_SECONDS",
    "DEFAULT_TTL_SECONDS",
    "FAILURE_TTL_SECONDS",
    "PLATFORM_PREFIX",
    "TIMEOUT_ENV",
    "TIMEOUT_SECONDS",
    "ModelSnapshot",
    "cached_default_model",
    "cached_models",
    "default_model",
    "diagnostics",
    "for_display",
    "invalidate",
    "list_models",
    "platform_models",
    "refresh_now",
    "show_byok",
    "snapshot",
]

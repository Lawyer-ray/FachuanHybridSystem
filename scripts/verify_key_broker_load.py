#!/usr/bin/env python
"""压测验收：中央 Key Broker 在 N 并发下的 429 比例 / P99 / 是否超发。

## 为什么需要它

``backend/apps/core/llm/broker.py`` 是所有外部 Agent（pi / dsh / codex / antigravity /
claude）与 Django 服务通道唯一的 LLM 出口，靠 Redis ZSET 原子租约把「每把 Key 最多
3 个在飞」这条上游硬限**跨进程**守住。它此前只有单测覆盖：

- 300 并发下的 429 比例与 P99 完全是未知数；
- 「峰值在飞 > 容量」这类超发**不报错**，只表现为网关侧偶发 429，随后被 Broker
  的换 Key 重试吃掉，现场极难复现。

所以这里补一把「自带仿真上游」的尺子：不给它真实网关 / 真实 Key 也能跑，换来的是
**可回归的数字**（429 比例、P50/P95/P99、峰值/容量）。

## 两种目标

- ``--target self-test``（默认，不碰真实网关）：同一进程内起两个 uvicorn ——

  1. 假上游（OpenAI 兼容 ``POST /v1/chat/completions``，**每把 Key 严格限 3 并发**，
     超限直接 429 + ``retry-after: 1``；``stream=true`` 按 SSE 分块回）；
  2. 真 Broker（``create_broker_app(provider_loader=<注入 loader>)``，随机空闲端口）。

  链路因此是「压测客户端 → 真 Broker → 真 Redis 租约 → 假上游」：假上游的 429 是
  **上游视角**的超发证据，``/broker/status`` 的峰值是 **Broker 视角**的在飞数。
- ``--target broker``：打真实 Broker（``--model`` 必填；``--base-url`` 缺省取
  ``FACHUAN_KEY_BROKER_URL``，再缺省 ``http://127.0.0.1:8012/v1``）。

## 判据（非零退出）

1. 出现任何 5xx；
2. self-test 下**峰值 ``active_total`` > ``total_capacity``**（超发）；
3. 全部请求都没成功。

429 **不算失败**：并发超过容量时它是预期结果。报告里单列「按容量换算的预期 429
比例」做对照 —— ``max(0, 1 - 容量/并发)`` 是「立即拒绝」上界；实测低于上界说明
Broker 用 15s 有界排队把请求等出来了，而不是直接拒绝。想让它**真的拒**（复现 429
形状与 429 延迟）：把排队上限调小，例如 ``FACHUAN_KEY_WAIT_SECONDS=0``——self-test
里 Broker 与脚本同一个进程，这个 env 直接生效。

## Redis

self-test 要验的正是 Redis 原子租约，所以 Django 就绪后若
``redis_leases_available()`` 为假（本机没配 ``REDIS_URL``，cache 落到 LocMem），
脚本**仍然跑完**，但会显著提示「本次未走 Redis 租约」：此时容量由进程内记账守，
峰值口径不变，结论含金量下降。想真验 Redis：

```bash
REDIS_URL=redis://127.0.0.1:6379/0 python scripts/verify_key_broker_load.py --self-test
```

退出时用 ``SCAN`` + ``DEL`` 清掉自己造的租约键（``llm:lease:<provider>:*``），
**绝不** ``FLUSHDB``。

## 用法

```bash
# 自带仿真上游（默认两档并发、每档 200 请求）
python scripts/verify_key_broker_load.py

# 打真实 Broker（token 也走环境变量）
FACHUAN_KEY_BROKER_TOKEN=... python scripts/verify_key_broker_load.py \\
    --target broker --model kimi-k2 --concurrency 50,100,300

# 机器可读
python scripts/verify_key_broker_load.py --self-test --json > load.json
```

退出码：0 通过 / 1 失败 / 2 环境缺失（Django、uvicorn 或端口不可用）。
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import itertools
import json
import os
import socket
import sys
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
for _entry in (str(BACKEND), str(BACKEND / "apiSystem")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

#: self-test 要 Django 就绪（``get_redis_client()`` 走 ``settings.CACHES``）；用
#: ``setdefault`` 让命令行/CI 显式给的设置优先。
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "apiSystem.settings")
os.environ.setdefault("DJANGO_DEBUG", "true")

EXIT_PASS, EXIT_FAIL, EXIT_ENV = 0, 1, 2

#: self-test 假平台的 provider 名 —— 租约键前缀就是 ``llm:lease:<这个名字>:*``。
SELF_TEST_PROVIDER = "load-selftest"
#: self-test 假模型名（假上游不校验模型，假 provider 也不设 Key 级模型白名单）。
SELF_TEST_MODEL = "load-test-model"
#: self-test 的 Broker 令牌（只为走一遍鉴权路径，不是凭据）。
SELF_TEST_TOKEN = "load-selftest-token"
#: 真实 Broker 的缺省地址（与 ``broker.py`` 的 ``BROKER_URL_ENV`` 同契约）。
DEFAULT_BASE_URL = "http://127.0.0.1:8012/v1"
#: 上游网关的硬限：每把 Key 最多 3 个在飞（与生产 ``concurrency_per_key`` 一致）。
GATEWAY_CONCURRENCY_PER_KEY = 3
#: ``/broker/status`` 采样周期（秒）。
STATUS_SAMPLE_SECONDS = 0.2
#: 少于这个采样次数就不敢说「未超发」（200ms 一次，太短的档位只会采到 1~2 个点）。
MIN_STATUS_SAMPLES = 3
#: 假上游每次请求的耗时（秒）。没有重叠就没有「在飞」，峰值与 429 都无从谈起。
UPSTREAM_THINK_SECONDS = 0.05
#: 假上游流式响应分几块吐（每块之间再等 ``UPSTREAM_THINK_SECONDS / N``）。
SSE_CHUNKS = 4
#: uvicorn 启动等待上限（秒）。
SERVER_START_SECONDS = 10.0
#: 每个并发档最多留几条错误响应样本（``--verbose`` 时打印，用于排障）。
ERROR_SAMPLES = 3
PROMPT = "只回复一个字：好"

#: Broker 的环境变量契约（``apps/core/llm/broker.py`` 的 ``BROKER_URL_ENV`` /
#: ``BROKER_TOKEN_ENV``；此处复制字面量是为了让 ``--target broker`` 不必导入 Django）。
_BROKER_URL_ENV = "FACHUAN_KEY_BROKER_URL"
_BROKER_TOKEN_ENV = "FACHUAN_KEY_BROKER_TOKEN"

KIND_OK = "ok"
KIND_429 = "429"
KIND_4XX = "client_error"
KIND_5XX = "server_error"
KIND_TIMEOUT = "timeout"
KIND_TRANSPORT = "transport"
KIND_OTHER = "other"

#: 报告里的显示顺序与中文名（顺序即阅读顺序）。
KIND_LABELS: tuple[tuple[str, str], ...] = (
    (KIND_OK, "2xx"),
    (KIND_429, "429"),
    (KIND_4XX, "其它 4xx"),
    (KIND_5XX, "5xx"),
    (KIND_TIMEOUT, "超时"),
    (KIND_TRANSPORT, "传输失败"),
    (KIND_OTHER, "其它非 2xx"),
)


class _EnvError(RuntimeError):
    """环境缺失（Django / uvicorn / 端口），对应退出码 2。"""


# ── 指标容器 ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Outcome:
    """单次请求的结果：``latency`` 是**完整响应**（含 body / SSE 读完）的耗时。"""

    kind: str
    latency: float


@dataclass
class LevelStats:
    """一档并发的全部结果（人类报告与 ``--json`` 都从这里出）。"""

    concurrency: int
    requests: int
    counts: dict[str, int] = field(default_factory=dict)
    latencies: dict[str, list[float]] = field(default_factory=dict)
    error_samples: list[str] = field(default_factory=list)
    elapsed: float = 0.0
    peak_active: int = 0
    total_capacity: int = 0
    status_samples: int = 0
    status_errors: int = 0
    redis_available: bool | None = None
    upstream: dict[str, Any] = field(default_factory=dict)

    def record(self, outcome: Outcome) -> None:
        self.counts[outcome.kind] = self.counts.get(outcome.kind, 0) + 1
        self.latencies.setdefault(outcome.kind, []).append(outcome.latency)

    @property
    def ok_count(self) -> int:
        return self.counts.get(KIND_OK, 0)

    def percentiles(self, kind: str) -> dict[str, float | None]:
        values = sorted(self.latencies.get(kind) or [])
        return {f"p{q}": _percentile(values, q) for q in (50, 95, 99)}

    def expected_429_ratio(self) -> float:
        """按容量换算的预期 429 比例上界：并发超出容量的那部分只能被拒绝。"""
        if self.total_capacity <= 0:
            return 0.0
        return max(0.0, 1.0 - self.total_capacity / self.concurrency)

    def over_capacity(self) -> bool:
        """峰值 ``active_total`` 是否越过 ``total_capacity``（= 超发）。"""
        return self.total_capacity > 0 and self.peak_active > self.total_capacity

    def summary(self) -> dict[str, Any]:
        return {
            "concurrency": self.concurrency,
            "requests": self.requests,
            "elapsed_seconds": round(self.elapsed, 3),
            "counts": {kind: self.counts.get(kind, 0) for kind, _ in KIND_LABELS},
            "ratios": {
                kind: round(self.counts.get(kind, 0) / max(1, self.requests), 4)
                for kind, _ in KIND_LABELS
            },
            "latency_ms": {
                "ok": _to_ms(self.percentiles(KIND_OK)),
                "429": _to_ms(self.percentiles(KIND_429)),
            },
            "throughput_ok_per_second": round(self.ok_count / self.elapsed, 2)
            if self.elapsed > 0
            else 0.0,
            "expected_429_ratio_capacity_model": round(self.expected_429_ratio(), 4),
            "peak_active_total": self.peak_active,
            "total_capacity": self.total_capacity,
            "over_capacity": self.over_capacity(),
            "redis_available": self.redis_available,
            "status_samples": self.status_samples,
            "status_sample_errors": self.status_errors,
            "upstream": self.upstream,
        }


@dataclass
class RunResult:
    """一次完整运行的产物（每个并发档 + 目标相关的事实）。"""

    target: str
    model: str
    stream: bool
    info: dict[str, Any] = field(default_factory=dict)
    levels: list[LevelStats] = field(default_factory=list)


def _percentile(sorted_values: list[float], q: float) -> float | None:
    """线性插值分位（与 numpy 默认口径一致）；空样本返回 ``None``。"""
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = (len(sorted_values) - 1) * (q / 100.0)
    low = int(pos)
    high = min(low + 1, len(sorted_values) - 1)
    frac = pos - low
    return sorted_values[low] * (1.0 - frac) + sorted_values[high] * frac


def _to_ms(percentiles: dict[str, float | None]) -> dict[str, float | None]:
    return {
        key: (None if value is None else round(value * 1000.0, 1))
        for key, value in percentiles.items()
    }


def _fmt_ms(value: float | None) -> str:
    return "—" if value is None else f"{value * 1000.0:.1f}ms"


def _pad(text: str, width: int) -> str:
    """按**显示宽度**补空格（中文占 2 列）；不这样做报告的列会斜。"""
    used = sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)
    return text + " " * max(0, width - used)


# ── 假上游（OpenAI 兼容，每把 Key 严格限 N 并发）───────────────────────────


class FakeUpstream:
    """OpenAI 兼容假上游：**每把 Key 严格限 ``per_key_limit`` 并发**，超限 429。

    「严格」是本脚本最重要的判据来源：Broker 的 Redis 租约若漏放槽位、抢跑，或
    事件循环被卡住后重复占槽，这里就会真的看到第 N+1 个并发请求 —— 于是
    ``over_limit_rejections > 0`` 是**上游视角**的超发证据，补上 ``/broker/status``
    采样（200ms 一次，可能错过尖峰）看不到的盲区。
    """

    def __init__(self, *, per_key_limit: int, model: str) -> None:
        self._per_key_limit = per_key_limit
        self._model = model
        self._active: dict[str, int] = {}
        self._peak_per_key: dict[str, int] = {}
        self._peak_total = 0
        self._keys_seen: set[str] = set()
        self._completions = 0
        self._streams = 0
        self._rejections = 0
        self._win_peak_per_key: dict[str, int] = {}
        self._win_peak_total = 0
        self._win_rejections = 0
        self._win_completions = 0

    def build(self) -> Any:
        """构造 ASGI 应用（只暴露 OpenAI 兼容的那一个端点）。"""
        from starlette.applications import Starlette
        from starlette.routing import Route

        return Starlette(
            routes=[Route("/v1/chat/completions", self.handle_chat, methods=["POST"])],
        )

    async def handle_chat(self, request: Any) -> Any:
        from starlette.responses import JSONResponse, StreamingResponse

        payload = await _read_json(request)
        if payload is None:
            return _fake_error(
                400, "request body must be a JSON object", "invalid_request_error"
            )
        api_key = _bearer_token(request.headers.get("authorization"))
        self._keys_seen.add(api_key)
        if not self._enter(api_key):
            self._rejections += 1
            self._win_rejections += 1
            return JSONResponse(
                {
                    "error": {
                        "message": f"upstream hard limit {self._per_key_limit} concurrent per key",
                        "type": "rate_limit_error",
                        "code": "rate_limit_error",
                    },
                },
                status_code=429,
                headers={"retry-after": "1"},
            )
        if bool(payload.get("stream")):
            return StreamingResponse(
                self._stream_body(api_key, payload),
                media_type="text/event-stream",
            )
        try:
            await asyncio.sleep(UPSTREAM_THINK_SECONDS)
            self._completions += 1
            self._win_completions += 1
            return JSONResponse(self._completion_body(payload))
        finally:
            self._leave(api_key)

    def begin_window(self) -> None:
        """开始一个新的并发档（窗口计数清零，累计计数保留）。"""
        self._win_peak_per_key = {}
        self._win_peak_total = 0
        self._win_rejections = 0
        self._win_completions = 0

    def window_snapshot(self) -> dict[str, Any]:
        return {
            "per_key_limit": self._per_key_limit,
            "peak_per_key_concurrency": max(self._win_peak_per_key.values(), default=0),
            "peak_total_concurrency": self._win_peak_total,
            "over_limit_rejections": self._win_rejections,
            "completions": self._win_completions,
            "keys_used": len(self._win_peak_per_key),
        }

    def cumulative_snapshot(self) -> dict[str, Any]:
        return {
            "per_key_limit": self._per_key_limit,
            "peak_per_key_concurrency": max(self._peak_per_key.values(), default=0),
            "peak_total_concurrency": self._peak_total,
            "over_limit_rejections": self._rejections,
            "completions": self._completions,
            "streams": self._streams,
            "keys_used": len(self._keys_seen),
        }

    async def _stream_body(self, api_key: str, payload: dict[str, Any]) -> Any:
        try:
            for index in range(SSE_CHUNKS):
                await asyncio.sleep(UPSTREAM_THINK_SECONDS / SSE_CHUNKS)
                yield _sse_chunk(self._model, index)
            yield b"data: [DONE]\n\n"
            self._streams += 1
        finally:
            self._leave(api_key)

    def _completion_body(self, payload: dict[str, Any]) -> dict[str, Any]:
        model = str(payload.get("model") or self._model)
        return {
            "id": "chatcmpl-load-selftest",
            "object": "chat.completion",
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "好"},
                    "finish_reason": "stop",
                },
            ],
            "usage": {"prompt_tokens": 8, "completion_tokens": 1, "total_tokens": 9},
        }

    def _enter(self, api_key: str) -> bool:
        current = self._active.get(api_key, 0)
        if current >= self._per_key_limit:
            return False
        self._active[api_key] = current + 1
        self._peak_per_key[api_key] = max(
            self._peak_per_key.get(api_key, 0), current + 1
        )
        self._win_peak_per_key[api_key] = max(
            self._win_peak_per_key.get(api_key, 0), current + 1
        )
        total = sum(self._active.values())
        self._peak_total = max(self._peak_total, total)
        self._win_peak_total = max(self._win_peak_total, total)
        return True

    def _leave(self, api_key: str) -> None:
        remaining = self._active.get(api_key, 1) - 1
        if remaining > 0:
            self._active[api_key] = remaining
        else:
            self._active.pop(api_key, None)


async def _read_json(request: Any) -> dict[str, Any] | None:
    try:
        payload = await request.json()
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def _bearer_token(raw: Any) -> str:
    text = str(raw or "").strip()
    if text.lower().startswith("bearer "):
        return text[7:].strip()
    return text


def _sse_chunk(model: str, index: int) -> bytes:
    chunk = {
        "id": "chatcmpl-load-selftest",
        "object": "chat.completion.chunk",
        "model": model,
        "choices": [
            {
                "index": 0,
                "delta": {"content": "好" if index == 0 else "。"},
                "finish_reason": None,
            },
        ],
    }
    return f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode()


def _fake_error(status_code: int, message: str, error_type: str) -> Any:
    from starlette.responses import JSONResponse

    return JSONResponse(
        {"error": {"message": message, "type": error_type, "code": error_type}},
        status_code=status_code,
    )


# ── 进程内 uvicorn ──────────────────────────────────────────────────────────


class InProcessServer:
    """在**当前事件循环**里用 uvicorn 跑一个 ASGI 应用（随机空闲端口，不起子进程）。"""

    def __init__(self, label: str, app: Any) -> None:
        self._label = label
        self._app = app
        self._server: Any = None
        self._task: asyncio.Task[None] | None = None
        self._sock: socket.socket | None = None
        self.port = 0

    async def start(self) -> None:
        import uvicorn

        sock = _bind_loopback(self._label)
        self._sock = sock
        self.port = int(sock.getsockname()[1])
        config = uvicorn.Config(
            self._app,
            host="127.0.0.1",
            port=self.port,
            log_level="warning",
            access_log=False,
            lifespan="on",
            loop="asyncio",
        )
        self._server = uvicorn.Server(config)
        # 把已 bind 的 socket 直接交给 uvicorn：避免「先探空闲端口再启动」的竞态。
        self._task = asyncio.create_task(
            self._server.serve(sockets=[sock]),
            name=f"uvicorn-{self._label}",
        )
        await self._wait_started()

    async def _wait_started(self) -> None:
        deadline = time.monotonic() + SERVER_START_SECONDS
        while not self._server.started:
            if self._task is not None and self._task.done():
                raise _EnvError(f"{self._label} 启动失败：{self._task.exception()!r}")
            if time.monotonic() >= deadline:
                raise _EnvError(f"{self._label} 启动超时（{SERVER_START_SECONDS}s）")
            await asyncio.sleep(0.02)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._task is not None:
            with contextlib.suppress(asyncio.CancelledError, TimeoutError):
                await asyncio.wait_for(self._task, timeout=SERVER_START_SECONDS)
            self._task = None
        if self._sock is not None:
            with contextlib.suppress(OSError):
                self._sock.close()
            self._sock = None


def _bind_loopback(label: str) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        sock.listen(1024)
    except OSError as exc:
        sock.close()
        raise _EnvError(f"{label} 无法绑定 127.0.0.1 空闲端口：{exc}") from exc
    return sock


# ── 状态采样：/broker/status 的 active_total 峰值 ────────────────────────────


class StatusSampler:
    """后台每 ``STATUS_SAMPLE_SECONDS`` 读一次 ``/broker/status``，记在飞峰值与容量。"""

    def __init__(
        self, client: httpx.AsyncClient, url: str, headers: dict[str, str]
    ) -> None:
        self._client = client
        self._url = url
        self._headers = headers
        self._stopped = False
        self.peak_active = 0
        self.total_capacity = 0
        self.samples = 0
        self.errors = 0
        self.redis_available: bool | None = None

    def stop(self) -> None:
        self._stopped = True

    async def run(self) -> None:
        while not self._stopped:
            await self._sample_once()
            await asyncio.sleep(STATUS_SAMPLE_SECONDS)

    async def _sample_once(self) -> None:
        try:
            resp = await self._client.get(self._url, headers=self._headers)
            data = resp.json()
        except (httpx.HTTPError, OSError, ValueError):
            self.errors += 1
            return
        if not isinstance(data, dict):
            self.errors += 1
            return
        rows = [row for row in (data.get("providers") or []) if isinstance(row, dict)]
        self.samples += 1
        self.peak_active = max(
            self.peak_active, sum(int(row.get("active_total") or 0) for row in rows)
        )
        self.total_capacity = max(
            self.total_capacity,
            sum(int(row.get("total_capacity") or 0) for row in rows),
        )
        self.redis_available = bool(data.get("redis_available"))


# ── 打流 ────────────────────────────────────────────────────────────────────


@dataclass
class LoadTarget:
    """被打的一方：self-test 的进程内 Broker，或真实 Broker。"""

    root_url: str
    model: str
    stream: bool
    timeout: float
    token: str = ""
    status_url: str = ""
    upstream: FakeUpstream | None = None


async def _send(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    *,
    stream: bool,
    samples: list[str],
) -> Outcome:
    started = time.perf_counter()
    try:
        if stream:
            async with client.stream(
                "POST", url, headers=headers, json=payload
            ) as resp:
                status = resp.status_code
                body = b"".join([chunk async for chunk in resp.aiter_bytes()])
        else:
            resp = await client.post(url, headers=headers, json=payload)
            status = resp.status_code
            body = resp.content
    except httpx.TimeoutException:
        return Outcome(KIND_TIMEOUT, time.perf_counter() - started)
    except (httpx.HTTPError, OSError):
        return Outcome(KIND_TRANSPORT, time.perf_counter() - started)
    kind = _classify(status)
    if kind not in (KIND_OK, KIND_429) and len(samples) < ERROR_SAMPLES:
        samples.append(f"HTTP {status}: {_snip(body)}")
    return Outcome(kind, time.perf_counter() - started)


def _classify(status: int) -> str:
    if 200 <= status < 300:
        return KIND_OK
    if status == 429:
        return KIND_429
    if 400 <= status < 500:
        return KIND_4XX
    if 500 <= status < 600:
        return KIND_5XX
    return KIND_OTHER


def _snip(body: bytes) -> str:
    text = body.decode("utf-8", errors="replace")
    return " ".join(text.split())[:160] or "（空 body）"


async def _run_level(
    target: LoadTarget,
    concurrency: int,
    requests: int,
) -> LevelStats:
    stats = LevelStats(concurrency=concurrency, requests=requests)
    headers = {"content-type": "application/json"}
    if target.token:
        headers["authorization"] = f"Bearer {target.token}"
    payload: dict[str, Any] = {
        "model": target.model,
        "messages": [{"role": "user", "content": PROMPT}],
        "stream": target.stream,
        "max_tokens": 16,
    }
    limits = httpx.Limits(
        max_connections=concurrency + 8,
        max_keepalive_connections=concurrency + 4,
    )
    async with httpx.AsyncClient(
        trust_env=False,
        timeout=httpx.Timeout(target.timeout),
        limits=limits,
    ) as client:
        sampler = (
            StatusSampler(client, target.status_url, headers)
            if target.status_url
            else None
        )
        sampler_task = (
            asyncio.create_task(sampler.run(), name="broker-status-sampler")
            if sampler
            else None
        )
        if target.upstream is not None:
            target.upstream.begin_window()
        started = time.perf_counter()
        await _drive(client, target, headers, payload, stats)
        stats.elapsed = time.perf_counter() - started
        if sampler is not None:
            sampler.stop()
        if sampler_task is not None:
            await sampler_task
        if sampler is not None:
            stats.peak_active = sampler.peak_active
            stats.total_capacity = sampler.total_capacity
            stats.status_samples = sampler.samples
            stats.status_errors = sampler.errors
            stats.redis_available = sampler.redis_available
        if target.upstream is not None:
            stats.upstream = target.upstream.window_snapshot()
    return stats


async def _drive(
    client: httpx.AsyncClient,
    target: LoadTarget,
    headers: dict[str, str],
    payload: dict[str, Any],
    stats: LevelStats,
) -> None:
    """``requests`` 个请求压到 ``concurrency`` 个 worker 上（worker 完成一个再取下一个）。"""
    url = f"{target.root_url}/v1/chat/completions"
    cursor = itertools.count()

    async def worker() -> None:
        for index in cursor:
            if index >= stats.requests:
                return
            stats.record(
                await _send(
                    client,
                    url,
                    headers,
                    payload,
                    stream=target.stream,
                    samples=stats.error_samples,
                ),
            )

    await asyncio.gather(*[worker() for _ in range(stats.concurrency)])


# ── 两个目标 ────────────────────────────────────────────────────────────────


def _root_url(base_url: str) -> str:
    """``base_url`` 允许带或不带 ``/v1``，统一收敛到「不含 /v1 的根」。"""
    root = (base_url or "").strip().rstrip("/")
    return root.removesuffix("/v1").rstrip("/")


def _bootstrap_django() -> None:
    try:
        import django
    except ImportError as exc:  # pragma: no cover - 只在没装依赖时触发
        raise _EnvError(
            f"Django 不可用（{exc}）：--target self-test 需要后端依赖"
        ) from exc
    django.setup()


def _fake_provider(*, base_url: str, key_count: int, model: str) -> Any:
    from apps.core.llm.backends.base import OpenAIProviderConfig

    return OpenAIProviderConfig(
        name=SELF_TEST_PROVIDER,
        base_url=base_url,
        api_keys=[f"sk-load-selftest-{index:02d}" for index in range(key_count)],
        default_model=model,
        timeout=60,
        concurrency_per_key=GATEWAY_CONCURRENCY_PER_KEY,
    )


async def _run_self_test(args: argparse.Namespace) -> RunResult:
    _bootstrap_django()
    from apps.core.llm import redis_lease
    from apps.core.llm.broker import create_broker_app

    model = (args.model or SELF_TEST_MODEL).strip()
    upstream = FakeUpstream(per_key_limit=GATEWAY_CONCURRENCY_PER_KEY, model=model)
    upstream_server = InProcessServer("假上游", upstream.build())
    await upstream_server.start()
    broker_server: InProcessServer | None = None
    try:
        provider = _fake_provider(
            base_url=f"http://127.0.0.1:{upstream_server.port}/v1",
            key_count=args.key_count,
            model=model,
        )

        async def load_providers() -> list[Any]:
            return [provider]

        broker_server = InProcessServer(
            "Key Broker",
            create_broker_app(
                provider_loader=load_providers, auth_token=SELF_TEST_TOKEN
            ),
        )
        await broker_server.start()
        root = f"http://127.0.0.1:{broker_server.port}"
        target = LoadTarget(
            root_url=root,
            model=model,
            stream=args.stream,
            timeout=args.timeout,
            token=SELF_TEST_TOKEN,
            status_url=f"{root}/broker/status",
            upstream=upstream,
        )
        result = RunResult(target="self-test", model=model, stream=args.stream)
        result.info = {
            "provider": SELF_TEST_PROVIDER,
            "key_count": args.key_count,
            "concurrency_per_key": GATEWAY_CONCURRENCY_PER_KEY,
            "declared_capacity": args.key_count * GATEWAY_CONCURRENCY_PER_KEY,
            "broker_url": f"{root}/v1",
            "upstream_url": f"http://127.0.0.1:{upstream_server.port}/v1",
            "redis_leases": redis_lease.redis_leases_available(),
            "timeout_seconds": args.timeout,
            "requests_per_level": args.requests,
            "stream": args.stream,
        }
        _out(args, "=== 目标 self-test：假上游（每 Key 限 3 并发）+ 进程内 Broker ===")
        _out(
            args,
            f"provider={SELF_TEST_PROVIDER}  keys={args.key_count}  "
            f"concurrency_per_key={GATEWAY_CONCURRENCY_PER_KEY}  "
            f"理论容量={result.info['declared_capacity']}",
        )
        _out(
            args,
            f"Broker={result.info['broker_url']}  假上游={result.info['upstream_url']}",
        )
        _out(
            args,
            f"stream={'是（SSE）' if args.stream else '否（整包 JSON）'}  "
            f"timeout={args.timeout}s  每档请求={args.requests}",
        )
        if result.info["redis_leases"]:
            _out(args, "Redis 租约：可用（走跨进程原子租约，这才是要验的路径）")
        else:
            _out(args, "Redis 租约：不可用 ⚠ 本次退化到进程内记账（结论含金量下降）")
            _out(args, "  —— 想真验 Redis：REDIS_URL=redis://127.0.0.1:6379/0 重跑")
        for level in args.concurrency:
            stats = await _run_level(target, level, args.requests)
            result.levels.append(stats)
            _print_level(args, stats, verbose=args.verbose)
        result.info["upstream"] = upstream.cumulative_snapshot()
    finally:
        if broker_server is not None:
            await broker_server.stop()
        await upstream_server.stop()
        cleanup = _cleanup_redis_leases(SELF_TEST_PROVIDER)
    result.info["redis_cleanup"] = cleanup
    return result


async def _run_broker_target(args: argparse.Namespace) -> RunResult:
    base = (
        args.base_url or os.environ.get(_BROKER_URL_ENV) or DEFAULT_BASE_URL
    ).strip()
    token = (args.token or os.environ.get(_BROKER_TOKEN_ENV) or "").strip()
    model = (args.model or "").strip()
    root = _root_url(base)
    target = LoadTarget(
        root_url=root,
        model=model,
        stream=args.stream,
        timeout=args.timeout,
        token=token,
    )
    result = RunResult(target="broker", model=model, stream=args.stream)
    result.info = {
        "broker_url": f"{root}/v1",
        "token": "已提供" if token else "未提供",
        "timeout_seconds": args.timeout,
        "requests_per_level": args.requests,
        "stream": args.stream,
    }
    _out(args, f"=== 目标 broker：真打 {root}/v1/chat/completions ===")
    _out(
        args,
        f"model={model}  token={result.info['token']}  "
        f"stream={'是（SSE）' if args.stream else '否（整包 JSON）'}  "
        f"timeout={args.timeout}s  每档请求={args.requests}",
    )
    for level in args.concurrency:
        stats = await _run_level(target, level, args.requests)
        result.levels.append(stats)
        _print_level(args, stats, verbose=args.verbose)
    return result


# ── Redis 清理 ──────────────────────────────────────────────────────────────


def _key_name(key: Any) -> str:
    """SCAN 回的键可能是 bytes（租约客户端没开 ``decode_responses``）。"""
    return key.decode("utf-8", errors="replace") if isinstance(key, bytes) else str(key)


def _cleanup_redis_leases(provider: str) -> dict[str, Any]:
    """``SCAN`` + ``DEL`` 掉本脚本在 ``llm:lease:<provider>:*`` 下造的键（绝不 FLUSHDB）。

    命中里除 ``cursor`` 之外的键就是**压测结束后仍占着槽位**的残留：正常的
    ``ZREM`` 会把空 ZSET 一并删掉，所以「还活着」= 有租约没释放。这是脚本自己要
    报的事实（只当警告，不改退出码：退出码只表达压测结论）。
    """
    from apps.core.infrastructure.cache import CACHE_ERRORS
    from apps.core.llm import redis_lease

    summary: dict[str, Any] = {
        "matched": 0,
        "leftover_leases": 0,
        "removed": 0,
        "keys": [],
    }
    client = redis_lease.get_redis_client()
    if client is None:
        return summary
    # 用公共 API 推前缀：provider 名可能被 ``_safe_provider_segment`` 改写，别自己拼。
    prefix = redis_lease.cursor_key(provider).rsplit(":", 1)[0]
    try:
        found = sorted(client.scan_iter(match=f"{prefix}:*", count=200))
        names = [_key_name(key) for key in found]
        summary["matched"] = len(found)
        summary["keys"] = names
        summary["leftover_leases"] = sum(
            1 for name in names if not name.endswith(":cursor")
        )
        for start in range(0, len(found), 100):
            summary["removed"] += int(client.delete(*found[start : start + 100]))
    except CACHE_ERRORS as exc:
        # 清理失败不该盖掉压测结论：报出来但不改退出码。
        print(f"⚠ Redis 租约键清理失败：{type(exc).__name__}: {exc}", file=sys.stderr)
    return summary


# ── 报告 ────────────────────────────────────────────────────────────────────


def _out(args: argparse.Namespace, text: str = "") -> None:
    """人类可读输出的唯一出口：``--json`` 时走 stderr，保证 stdout 只有一份 JSON。"""
    print(text, file=sys.stderr if args.json else sys.stdout)


def _print_level(args: argparse.Namespace, stats: LevelStats, *, verbose: bool) -> None:
    total = max(1, stats.requests)
    _out(args, f"\n--- 并发 {stats.concurrency} / 请求 {stats.requests} ---")
    for kind, label in KIND_LABELS:
        count = stats.counts.get(kind, 0)
        _out(args, f"  {_pad(label, 12)}{count:>6}  {count / total * 100:>6.1f}%")
    ok_pct = stats.percentiles(KIND_OK)
    wait_pct = stats.percentiles(KIND_429)
    _out(
        args,
        f"  成功延迟  P50={_fmt_ms(ok_pct['p50'])}  P95={_fmt_ms(ok_pct['p95'])}  "
        f"P99={_fmt_ms(ok_pct['p99'])}",
    )
    _out(
        args,
        f"  429 延迟  P50={_fmt_ms(wait_pct['p50'])}  P95={_fmt_ms(wait_pct['p95'])}  "
        f"P99={_fmt_ms(wait_pct['p99'])}",
    )
    throughput = stats.ok_count / stats.elapsed if stats.elapsed > 0 else 0.0
    _out(
        args,
        f"  吞吐      {throughput:.1f} 成功/秒（总耗时 {stats.elapsed:.2f}s）",
    )
    if stats.total_capacity > 0:
        if stats.over_capacity():
            flag = "超发 ⚠"
        elif stats.status_samples >= MIN_STATUS_SAMPLES:
            flag = "未超发 ✅"
        else:
            flag = "采样不足 ⚠（本次没采到足够的点，不代表没超发）"
        _out(
            args,
            f"  峰值      active_total={stats.peak_active} / "
            f"total_capacity={stats.total_capacity}"
            f"（采样 {stats.status_samples} 次 / {STATUS_SAMPLE_SECONDS * 1000:.0f}ms）→ {flag}",
        )
        expected_429 = stats.expected_429_ratio()
        observed_429 = stats.counts.get(KIND_429, 0) / total
        note = ""
        if expected_429 - observed_429 > 0.05:
            note = "（差额被 15s 有界排队吸收：等到槽位就不拒）"
        _out(
            args,
            f"  预期 429  按容量换算上界 {expected_429 * 100:.1f}%"
            f"（max(0, 1 - 容量/并发)），实测 {observed_429 * 100:.1f}%{note}",
        )
    else:
        _out(args, "  峰值      —（--target broker 不采样 /broker/status，容量未知）")
        _out(
            args,
            f"  预期 429  —（容量未知，无法换算）；实测 429 {stats.counts.get(KIND_429, 0) / total * 100:.1f}%",
        )
    if verbose and stats.upstream:
        up = stats.upstream
        _out(
            args,
            f"  上游     每 Key 峰值并发={up['peak_per_key_concurrency']}"
            f"（限 {up['per_key_limit']}）  超限 429={up['over_limit_rejections']} 次  "
            f"用到的 Key={up['keys_used']}",
        )
    if verbose and stats.redis_available is not None:
        _out(args, f"  Redis    Broker 自报 redis_available={stats.redis_available}")
    if verbose:
        for sample in stats.error_samples:
            _out(args, f"  错误样本 {sample}")


def _verdict(result: RunResult) -> tuple[list[str], list[str]]:
    failures: list[str] = []
    warnings: list[str] = []
    for stats in result.levels:
        server_errors = stats.counts.get(KIND_5XX, 0)
        if server_errors:
            failures.append(f"并发 {stats.concurrency}：出现 {server_errors} 个 5xx")
        if stats.over_capacity():
            failures.append(
                f"并发 {stats.concurrency}：超发 —— 峰值 active_total={stats.peak_active} "
                f"> total_capacity={stats.total_capacity}",
            )
        if stats.ok_count == 0:
            warnings.append(f"并发 {stats.concurrency}：没有一个请求成功")
        if stats.status_errors:
            warnings.append(
                f"并发 {stats.concurrency}：/broker/status 采样失败 {stats.status_errors} 次"
                f"（峰值可能不准）",
            )
        if stats.total_capacity > 0 and stats.status_samples < MIN_STATUS_SAMPLES:
            warnings.append(
                f"并发 {stats.concurrency}：/broker/status 只采到 {stats.status_samples} 次"
                f"（{STATUS_SAMPLE_SECONDS * 1000:.0f}ms 一次，本次只跑了 {stats.elapsed:.2f}s）："
                "峰值不可信，把 --requests 调大或看上游每 Key 峰值",
            )
        upstream = stats.upstream
        if upstream and upstream.get("over_limit_rejections"):
            warnings.append(
                f"并发 {stats.concurrency}：假上游按硬限拒了 "
                f"{upstream['over_limit_rejections']} 次（每 Key > {upstream['per_key_limit']} 并发，"
                "上游视角的超发证据）",
            )
        if stats.total_capacity > 0 and stats.counts.get(KIND_429, 0) / max(
            1, stats.requests
        ) > (stats.expected_429_ratio() + 0.05):
            warnings.append(
                f"并发 {stats.concurrency}：429 比例高于容量换算上界"
                "（容量不是唯一瓶颈，可能有 Key 在冷却）",
            )
    if result.target == "self-test":
        if not result.info.get("redis_leases"):
            warnings.append(
                "Redis 租约本次不可用（进程内记账降级）：超发结论只覆盖单进程",
            )
        if result.info.get("upstream", {}).get("over_limit_rejections"):
            warnings.append("整轮出现过上游超限 429（见上方每档明细）")
        leftover = (result.info.get("redis_cleanup") or {}).get("leftover_leases", 0)
        if leftover:
            warnings.append(
                f"压测结束后仍有 {leftover} 个租约 ZSET 活着（正常释放会把空 ZSET 一并删掉）："
                "有请求没还槽位",
            )
    if result.levels and all(stats.ok_count == 0 for stats in result.levels):
        failures.append("全部请求都失败（没有任何 2xx）")
    return failures, warnings


def _print_summary(args: argparse.Namespace, result: RunResult) -> None:
    info = result.info
    _out(args, "\n" + "=" * 70)
    _out(args, f"汇总（target={result.target}，model={result.model}）")
    peaks = "、".join(
        f"{stats.concurrency}→{stats.peak_active}/{stats.total_capacity}"
        if stats.total_capacity > 0
        else f"{stats.concurrency}→—"
        for stats in result.levels
    )
    _out(args, f"  各档峰值 active_total/容量：{peaks}")
    upstream = info.get("upstream")
    if upstream:
        _out(
            args,
            f"  上游视角：全部 Key 在飞峰值={upstream['peak_total_concurrency']}  "
            f"每 Key 峰值={upstream['peak_per_key_concurrency']}（限 {upstream['per_key_limit']}）  "
            f"超限 429={upstream['over_limit_rejections']} 次  "
            f"用到的 Key={upstream['keys_used']}/{info.get('key_count')}",
        )
    if result.target == "self-test":
        _out(
            args,
            f"  Redis 租约：{'可用' if info.get('redis_leases') else '不可用（降级）⚠'}",
        )
        cleanup = info.get("redis_cleanup") or {}
        _out(
            args,
            f"  清理租约键：SCAN llm:lease:{info.get('provider')}:* → 命中 "
            f"{cleanup.get('matched', 0)} 个、删除 {cleanup.get('removed', 0)} 个"
            f"（残留租约 {cleanup.get('leftover_leases', 0)} 个）",
        )
        if args.verbose:
            for key in cleanup.get("keys") or []:
                _out(args, f"    {key}")
    _out(args, f"  Broker：{info.get('broker_url')}")


def _json_payload(
    result: RunResult, failures: list[str], warnings: list[str]
) -> dict[str, Any]:
    return {
        "tool": "verify_key_broker_load",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "target": result.target,
        "model": result.model,
        "stream": result.stream,
        "info": result.info,
        "levels": [stats.summary() for stats in result.levels],
        "verdict": {
            "passed": not failures,
            "failures": failures,
            "warnings": warnings,
        },
    }


# ── 入口 ────────────────────────────────────────────────────────────────────


def _parse_levels(raw: str) -> list[int]:
    levels: list[int] = []
    for piece in str(raw).split(","):
        text = piece.strip()
        if not text:
            continue
        try:
            value = int(text)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(f"并发档位必须是整数：{text!r}") from exc
        if value <= 0:
            raise argparse.ArgumentTypeError(f"并发档位必须 > 0：{value}")
        levels.append(value)
    if not levels:
        raise argparse.ArgumentTypeError("至少给一个并发档位，如 --concurrency 20,50")
    return levels


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="中央 Key Broker 压测验收（自带仿真上游；默认 --target self-test 不碰真实网关）",
        epilog=(
            "判据：出现任何 5xx / self-test 峰值 active_total > total_capacity（超发）/ "
            "全部请求失败 → 非零退出；429 不算失败。"
        ),
    )
    parser.add_argument(
        "--target",
        choices=("self-test", "broker"),
        default="self-test",
        help="压谁：self-test=进程内假上游+真 Broker（默认）；broker=真实 Broker",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="等价 --target self-test（显式写法，便于脚本里直读）",
    )
    parser.add_argument(
        "--base-url",
        default="",
        help=f"真实 Broker 地址（缺省读 {_BROKER_URL_ENV}，再缺省 {DEFAULT_BASE_URL}；带 /v1 与否都行）",
    )
    parser.add_argument(
        "--token",
        default="",
        help=f"真实 Broker 令牌（缺省读 {_BROKER_TOKEN_ENV}）",
    )
    parser.add_argument(
        "--model",
        default="",
        help="模型名（--target broker 必填；self-test 有默认假模型）",
    )
    parser.add_argument(
        "--concurrency",
        type=_parse_levels,
        default=[20, 50],
        help="并发档位，逗号分隔（默认 20,50）",
    )
    parser.add_argument(
        "--requests", type=int, default=200, help="每档总请求数（默认 200）"
    )
    parser.add_argument(
        "--timeout", type=float, default=30.0, help="单请求超时秒数（默认 30）"
    )
    parser.add_argument(
        "--stream",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="请求 stream=true 走 SSE（默认开）；--no-stream 走整包 JSON",
    )
    parser.add_argument(
        "--key-count",
        type=int,
        default=10,
        help="self-test 假 Key 数（默认 10 → 容量 30）",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="把机器可读结果打到 stdout（人类报告转 stderr）",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="打印每档诊断细节（上游快照 / 采样 / 错误样本）",
    )
    args = parser.parse_args(argv)
    if args.self_test:
        args.target = "self-test"
    if args.requests < 1:
        parser.error("--requests 必须 >= 1")
    if args.timeout <= 0:
        parser.error("--timeout 必须 > 0")
    if args.key_count < 1 and args.target == "self-test":
        parser.error("--key-count 必须 >= 1")
    if args.target == "broker" and not (args.model or "").strip():
        parser.error("--target broker 必须给 --model（Broker 按模型挑 provider）")
    return args


async def main_async(args: argparse.Namespace) -> RunResult:
    if args.target == "broker":
        return await _run_broker_target(args)
    return await _run_self_test(args)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    real_stdout = sys.stdout
    if args.json:
        # Django 的日志 handler 在 setup() 时会绑到当时的 sys.stdout；先把它换掉，
        # 否则模型注册 / 调度注册那一堆日志会混进 JSON（实测出现过）。
        sys.stdout = sys.stderr
    try:
        try:
            result = asyncio.run(main_async(args))
        except _EnvError as exc:
            print(f"❌ 环境缺失：{exc}", file=sys.stderr)
            return EXIT_ENV
        failures, warnings = _verdict(result)
        _print_summary(args, result)
        _out(args, "-" * 70)
        for warning in warnings:
            _out(args, f"  ⚠ {warning}")
        for failure in failures:
            _out(args, f"  ✗ {failure}")
        if args.json:
            print(
                json.dumps(
                    _json_payload(result, failures, warnings),
                    ensure_ascii=False,
                    indent=2,
                ),
                file=real_stdout,
                flush=True,
            )
        if failures:
            _out(args, f"结论：失败 {len(failures)} 项（警告 {len(warnings)} 项）❌")
            return EXIT_FAIL
        _out(args, f"结论：通过 ✅（警告 {len(warnings)} 项）")
        return EXIT_PASS
    finally:
        sys.stdout = real_stdout


if __name__ == "__main__":
    sys.exit(main())

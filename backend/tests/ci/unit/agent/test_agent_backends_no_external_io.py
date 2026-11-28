"""行为守卫：``GET /agent/backends`` 全链路不起外部进程，也不替后台刷新陪跑超时。

背景（2026-11-28 现场）
------------------------
这条端点背后是 ``qodercli --list-models``（起进程 + 联网），实测 **10～20s**。后端肯等
20s、前端 ky 默认只等 10s → 浏览器先判死：用户看到「AI 清单没拉到」，后端还在等一个
没人收的结果。同一事故里刷新**同步跑在请求路径上**：缓存一过期，每个切换器请求都陪跑
一次直到超时——清单没刷到，面板还更慢了。

修法（见 ``apps/agent/backends/qoder_models.py`` 的模块 docstring）把刷新挪进后台线程。
本文件从**端点入口** ``session_api._collect_backend_options`` 出发钉三件事，不 mock 端点
本身、也不绕开真实路径（`test_qoder_models.py` 守的是模块内的规则，这里守的是「整条
链路」）：

A. **热缓存**：qoder 行带上模型清单，整条链路一个子进程都不起；
B. **过期清单**：立刻返回旧清单、恰好发起一次后台刷新，读路径仍然不起子进程；
C. **失败窗口**：连后台刷新都不发起（否则切换器每分钟被拖一次）。

为什么把 ``subprocess`` 全局替成「一调就炸」
--------------------------------------------
断言「某个函数没被调用」只证明我们**想到的**那条路没走。把 ``subprocess.run`` /
``Popen`` / ``check_output`` 全局换成抛 ``AssertionError``，任何新增的、还没被想到的
起进程路径（版本号探测、健康检查、另一个后端的握手）都会当场红。这条请求在产品里每次
打开切换器都会被拉一次，任何同步子进程都是事故。
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from apps.agent.api import session_api
from apps.agent.backends import builtin as builtin_module
from apps.agent.backends import qoder_backend, qoder_models
from apps.agent.schemas import BackendOptionOut

#: 端点真的会查 ``LLMProvider``（``session_api._available_models``），所以必须给库；
#: ``unit`` 与同目录其它模块同口径。
pytestmark = [pytest.mark.django_db, pytest.mark.unit]

#: 测试里把 TTL 钉死：开发机 / CI 的 ``FACHUAN_QODER_MODELS_TTL`` 会决定「新鲜还是过期」，
#: 让 A/B 两条用例变成「取决于环境」。
PINNED_TTL_SECONDS = 600.0


class _Recorder:
    """替 ``_run`` / ``_start_refresh``：只记「被叫了几次」，不真的刷新。"""

    def __init__(self) -> None:
        self.run_calls = 0
        self.refresh_calls = 0

    def run(self, _config_dir: Path) -> list[str]:
        self.run_calls += 1
        return []

    def start_refresh(self) -> bool:
        self.refresh_calls += 1
        return True


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """每条用例：干净缓存 + 临时 qoder home + qoder 已注册 + 真进程一律炸。"""
    monkeypatch.setattr(qoder_models, "_cache", qoder_models._Cache())
    monkeypatch.setattr(qoder_models, "_ttl", lambda: PINNED_TTL_SECONDS)
    # 磁盘缓存也必须落在 tmp：真机 ``~/.fachuan-agent/qoder/models.json`` 一旦存在，
    # 用例就会变成「取决于我上次跑过什么」。
    monkeypatch.setattr("apps.agent.backends.qoder_accounts.qoder_home", lambda: tmp_path)
    # 配置目录存在（= 有账号可问）：否则同步刷新会在「没账号」处提前返回、``_run`` 的
    # 计数永远是 0，那条断言就变得测不出东西。
    monkeypatch.setattr("apps.agent.backends.qoder_accounts.any_config_dir", lambda: tmp_path / "config")
    # 没装 qoder-agent-sdk 的机器上也要有 qoder 这一行：本守卫测的是「清单从哪来」，
    # 不是 SDK 装没装。``is_available`` 本身是纯 ``find_spec``，不起进程。
    monkeypatch.setattr(qoder_backend, "is_available", lambda: True)
    # ``_register_qoder`` 把「探测失败过」记在模块全局里就再也不注册了；清掉它，
    # 免得上一条用例的结论泄漏到这一条。
    monkeypatch.setattr(builtin_module, "_attempted", set())

    def _forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError(
            "``GET /agent/backends`` 全链路不许起外部进程：这条请求每次打开切换器都会被调，"
            "而 ``qodercli --list-models`` 实测 10～20s。刷新走 qoder_models._start_refresh"
            "（后台线程），读路径只准读缓存。"
        )

    monkeypatch.setattr(subprocess, "run", _forbidden)
    monkeypatch.setattr(subprocess, "Popen", _forbidden)
    monkeypatch.setattr(subprocess, "check_output", _forbidden)


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    """读路径的探针：``_run`` 被同步调用过几次、后台刷新被发起过几次。"""
    rec = _Recorder()
    monkeypatch.setattr(qoder_models, "_run", rec.run)
    monkeypatch.setattr(qoder_models, "_start_refresh", rec.start_refresh)
    return rec


def _qoder_option() -> BackendOptionOut:
    """真调端点本体（``list_backends`` 的同步实现），取 qoder 那一行。

    走 ``_collect_backend_options`` 而不是只测 ``qoder_models.for_display()``：事故发生在
    「端点 → 模型来源」这条链上，只测最后一步会漏掉有人在中间加一次同步探测。
    """
    for option in session_api._collect_backend_options():
        if option.kind == "qoder":
            return option
    raise AssertionError(
        "端点清单里没有 qoder 一行：本守卫要求真实的 QoderBackend 已注册（见 _isolated 夹具里 "
        "is_available 的打桩）。不要改成「没有就跳过」——那正好放走「qoder 行没清单」的回归。"
    )


def test_hot_cache_fills_the_qoder_row_without_any_process(
    monkeypatch: pytest.MonkeyPatch, recorder: _Recorder
) -> None:
    """A. 热缓存：qoder 行的 models 来自缓存，``_run`` 与后台刷新都不该被叫。"""
    monkeypatch.setattr(
        qoder_models,
        "_cache",
        qoder_models._Cache(models=["Auto", "fachuan-gw/kimi-2.6"], at=time.time()),
    )

    option = _qoder_option()

    assert option.models == ["Auto", "fachuan-gw/kimi-2.6"]
    # 默认项也必须来自同一份缓存（律所网关模型优先），否则前端显示的和实际跑的不一致
    assert option.default_model == "fachuan-gw/kimi-2.6"
    assert recorder.run_calls == 0, "热缓存还去问 CLI，正是把切换器拖到 10～20s 的那条路"
    assert recorder.refresh_calls == 0, "清单还在 TTL 内，不该发起后台刷新"


def test_stale_cache_returns_the_old_list_and_refreshes_in_the_background(
    monkeypatch: pytest.MonkeyPatch, recorder: _Recorder
) -> None:
    """B. 过期清单：立刻返回旧清单 + 恰好发起一次后台刷新，读路径不跑子进程。"""
    stale = ["Auto", "fachuan-gw/kimi-2.6"]
    # 内存和磁盘都停在 TTL 外：磁盘这份代表「新进程（reload / 另一个 worker）」也能读到
    qoder_models._write_disk_cache(stale, time.time() - 10 * 3600)
    monkeypatch.setattr(
        qoder_models,
        "_cache",
        qoder_models._Cache(models=stale, at=time.time() - 10 * 3600),
    )

    option = _qoder_option()

    assert option.models == stale, "过期清单就是这次的返回值：绝不为它等子进程"
    assert recorder.run_calls == 0, "过期清单不能同步跑 --list-models（CLI 实测 10～20s）"
    assert recorder.refresh_calls == 1, "过期后要发起且只发起一次后台刷新（单飞由 _start_refresh 保证）"


def test_failure_window_returns_the_old_list_without_any_attempt(
    monkeypatch: pytest.MonkeyPatch, recorder: _Recorder
) -> None:
    """C. 失败窗口内：既不跑子进程，也不发起后台刷新（否则每个请求都去撞一次超时）。"""
    stale = ["Auto"]
    monkeypatch.setattr(
        qoder_models,
        "_cache",
        qoder_models._Cache(models=stale, at=0.0, failed_at=time.time()),
    )

    option = _qoder_option()

    assert option.models == stale, "短暂失败不该让已经拿到的清单从下拉里消失"
    assert recorder.run_calls == 0
    assert recorder.refresh_calls == 0, "失败窗口内又发起刷新，等于每个切换器请求都去撞一次超时"

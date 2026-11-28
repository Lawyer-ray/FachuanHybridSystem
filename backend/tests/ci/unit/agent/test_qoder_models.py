"""qoder 模型清单的缓存口径（全离线：``_run`` 与配置目录都替身，不起子进程、不联网）。

守的是 2026-11-27 的那次现场：``--list-models`` 持续失败时，`GET /agent/backends`
每次都重跑子进程直到超时（实测端点被拖到 **15 秒**），而前端在首屏就打开切换器，
看到的是「后端清单暂不可用」——一个可以自愈的慢请求被显示成了功能坏掉。

所以这里钉两件事：
1. **成功进缓存**：TTL 内不再起子进程；
2. **失败也进缓存**（``FAILURE_TTL_SECONDS``）：窗口内不再起子进程，窗口外才重试；
   而 ``invalidate()``（登录成功时调）要把失败窗口一起清掉——刚登录就要能立刻重试。

2026-11-28 又修了一次（那条规则没盖住）：CLI 耗时涨到 **10～20s** 而超时还是 15s，
于是**每次**刷新都超时 → 磁盘缓存停在 5 小时前、且少了 ``fachuan-gw/*`` → 默认模型
退化成无权限的 ``Auto``。新契约：**有过期清单就立刻返回，刷新在后台线程里跑**；
只有冷启动（一个清单都没有）才等。下面另有一组用例专门钉这条：它们把
``_start_refresh`` 换成「什么都不做」的探测器，从而断言「读路径不再阻塞」。
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from apps.agent.backends import qoder_models

#: 真实实现（autouse fixture 会把它换成同步版，钉单飞的用例要把它换回来）。
_REAL_START_REFRESH = qoder_models._start_refresh


@pytest.fixture(autouse=True)
def _clean_cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """每条用例从干净缓存开始（模块级变量会跨用例留存）。

    **磁盘缓存也必须指到 tmp**：真机 `~/.fachuan-agent/qoder/models.json` 一旦存在，
    `list_models()` 会直接命中它、不再起子进程，用例就会变成「取决于我上次跑过什么」。
    """
    monkeypatch.setattr(qoder_models, "_cache", qoder_models._Cache())
    monkeypatch.setattr(qoder_models, "_ttl", lambda: 600.0)
    monkeypatch.setattr("apps.agent.backends.qoder_accounts.qoder_home", lambda: tmp_path)
    # 配置目录存在（= 有账号可问），这样失败来自 _run 而不是「没有账号」
    monkeypatch.setattr("apps.agent.backends.qoder_accounts.any_config_dir", lambda: Path("/tmp/qoder-test"))
    # 刷新默认**同步执行**：真实实现会起后台线程，用例就会变成「取决于线程什么时候跑完」，
    # 而线程手里的 monkeypatch 在用例结束后已被撤销（会写进真实 ~/.fachuan-agent）。
    # 钉「读路径不阻塞」的用例会再把它替成探测用的空实现。
    monkeypatch.setattr(qoder_models, "_start_refresh", _run_refresh_inline)


def _run_refresh_inline() -> bool:
    """测试用的 ``_start_refresh`` 替身：原地刷一次，不起线程。"""
    qoder_models._refresh_now()
    return True


def _patch_run(monkeypatch: pytest.MonkeyPatch, results: list[list[str]]) -> list[int]:
    """按调用顺序返回 results 里的结果，并记下子进程被起了几次。"""
    calls: list[int] = []

    def _fake_run(_config_dir: Path) -> list[str]:
        calls.append(1)
        return results[min(len(calls), len(results)) - 1]

    monkeypatch.setattr(qoder_models, "_run", _fake_run)
    return calls


def test_success_is_cached_within_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch_run(monkeypatch, [["Auto", "Ultimate"]])

    assert qoder_models.list_models() == ["Auto", "Ultimate"]
    assert qoder_models.list_models() == ["Auto", "Ultimate"]

    assert len(calls) == 1, "TTL 内不该再起子进程"


def test_failure_is_not_retried_within_failure_window(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch_run(monkeypatch, [[]])

    assert qoder_models.list_models() == []
    assert qoder_models.list_models() == []

    assert len(calls) == 1, "刚失败过就重跑子进程，正是把端点拖到 15 秒的那条路"


def test_failure_window_expires_and_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch_run(monkeypatch, [[], ["Auto"]])
    qoder_models.list_models()
    assert len(calls) == 1

    # 把失败时刻挪到窗口之外（不 sleep，直接改时间戳）
    qoder_models._cache.failed_at = 1.0

    assert qoder_models.list_models() == ["Auto"]
    assert len(calls) == 2


def test_previous_list_survives_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """短暂失败不该让已经拿到的清单消失（下拉里的模型会突然「没了」）。"""
    _patch_run(monkeypatch, [["Auto", "Ultimate"], []])
    assert qoder_models.list_models() == ["Auto", "Ultimate"]

    # 让成功缓存过期，但失败窗口内仍有上次结果可用
    qoder_models._cache.at = 0.0
    qoder_models._cache.failed_at = 0.0

    assert qoder_models.list_models() == ["Auto", "Ultimate"]


def test_invalidate_clears_failure_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """登录成功后要能立刻重试：失败窗口不清就等于「刚登录还得再等一分钟」。"""
    calls = _patch_run(monkeypatch, [[], ["Auto"]])
    qoder_models.list_models()
    assert len(calls) == 1

    qoder_models.invalidate()

    assert qoder_models.list_models() == ["Auto"]
    assert len(calls) == 2


def test_disk_cache_lets_a_new_process_skip_the_subprocess(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """落盘的意义：换进程（reload / 另一个 worker）不该再付一次 5 秒子进程。"""
    calls = _patch_run(monkeypatch, [["Auto", "fachuan-gw/kimi-2.6"]])
    assert qoder_models.list_models() == ["Auto", "fachuan-gw/kimi-2.6"]
    assert len(calls) == 1
    assert (tmp_path / qoder_models.CACHE_FILE_NAME).exists()

    # 模拟「新进程」：内存清空，磁盘还在
    monkeypatch.setattr(qoder_models, "_cache", qoder_models._Cache())

    assert qoder_models.list_models() == ["Auto", "fachuan-gw/kimi-2.6"]
    assert len(calls) == 1, "磁盘命中后不该再起子进程"


def test_corrupt_disk_cache_is_ignored(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / qoder_models.CACHE_FILE_NAME).write_text("{半截 json", encoding="utf-8")
    calls = _patch_run(monkeypatch, [["Auto"]])

    assert qoder_models.list_models() == ["Auto"]
    assert len(calls) == 1


def test_default_model_prefers_the_firm_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    """2026-11-27：不选模型时该跑律所的模型，不是 Qoder 云侧的 Auto。

    理由（见 `qoder_models.default_model` 的说明）：Auto 由 Qoder 账号套餐决定，
    本所账号实测报「You do not have access to this model service」；而
    `fachuan-gw/*` 走律所自己的网关，已经跑通。
    """
    _patch_run(monkeypatch, [["Auto", "Ultimate", "fachuan-gw/kimi-2.6", "fachuan-gw/glm53"]])

    assert qoder_models.default_model() == "fachuan-gw/kimi-2.6"
    # `/agent/backends` 报给前端的默认项必须与真正下发的一致
    assert qoder_models.for_display() == (
        ["Auto", "Ultimate", "fachuan-gw/kimi-2.6", "fachuan-gw/glm53"],
        "fachuan-gw/kimi-2.6",
    )


def test_default_model_falls_back_to_auto_without_firm_models(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_run(monkeypatch, [["Auto", "Ultimate"]])
    assert qoder_models.default_model() == "Auto"


def test_cached_default_model_never_runs_the_subprocess(monkeypatch: pytest.MonkeyPatch) -> None:
    """发言路径的约束：拿默认模型不能等子进程。"""
    calls = _patch_run(monkeypatch, [["fachuan-gw/kimi-2.6"]])

    # 冷缓存：绝不触发子进程，返回 None（交给 CLI 默认）
    assert qoder_models.cached_default_model() is None
    assert len(calls) == 0

    # 缓存热了之后才给出律所模型
    assert qoder_models.list_models() == ["fachuan-gw/kimi-2.6"]
    assert qoder_models.cached_default_model() == "fachuan-gw/kimi-2.6"
    assert len(calls) == 1


def test_show_byok_off_hides_firm_models_and_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """关掉 BYOK 时不能让默认项还指向一个列不出来的模型。"""
    monkeypatch.setenv(qoder_models.SHOW_BYOK_ENV, "0")
    _patch_run(monkeypatch, [["Auto", "fachuan-gw/kimi-2.6"]])

    assert qoder_models.for_display() == (["Auto"], "Auto")


def test_parse_strips_display_name_even_when_the_id_has_parens() -> None:
    """BYOK 那一批的 id 本身可能带括号，不能因此把整行当 id 发给 CLI。"""
    output = "\n".join(
        [
            "model",
            "Auto",
            "kimi-2.6 (fachuan-gw/kimi-2.6)",
            "kimi-2.6(Anthropic) (fachuan-gw/kimi-2.6(Anthropic))",
            "",
        ]
    )

    assert qoder_models._parse(output) == [
        "Auto",
        "fachuan-gw/kimi-2.6",
        "fachuan-gw/kimi-2.6(Anthropic)",
    ]


def test_old_cache_format_is_discarded(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """解析规则改了就必须重跑：旧缓存里存的是「已解析的 id」，新代码没机会纠正。"""
    import json

    (tmp_path / qoder_models.CACHE_FILE_NAME).write_text(
        json.dumps({"models": ["显示名 (fachuan-gw/kimi-2.6)"], "at": 9e18}),  # 无版本号 = 旧格式
        encoding="utf-8",
    )
    calls = _patch_run(monkeypatch, [["fachuan-gw/kimi-2.6"]])

    assert qoder_models.list_models() == ["fachuan-gw/kimi-2.6"]
    assert len(calls) == 1
    payload = json.loads((tmp_path / qoder_models.CACHE_FILE_NAME).read_text(encoding="utf-8"))
    assert payload["v"] == qoder_models.CACHE_FORMAT


def test_stale_cache_is_served_without_waiting_for_the_subprocess(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """2026-11-28 现场：过期清单必须**立刻**返回，刷新交给后台。

    原来这里会原地跑一次 ``--list-models``：CLI 耗时 10～20s 时，每个切换器请求
    都要等一次超时（前端看到的就是「清单坏了」）。
    """
    qoder_models._write_disk_cache(["Auto", "fachuan-gw/kimi-2.6"], time.time() - 10 * 3600)
    started: list[int] = []
    monkeypatch.setattr(qoder_models, "_start_refresh", lambda: started.append(1) or True)
    calls = _patch_run(monkeypatch, [["不该被同步调用"]])

    assert qoder_models.list_models() == ["Auto", "fachuan-gw/kimi-2.6"]
    assert calls == [], "过期清单不能等子进程"
    assert started == [1], "要发起一次后台刷新"


def test_background_refresh_replaces_the_stale_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """后台刷新真的能把清单换掉（否则「一直失败」会变成「一直是旧的」）。"""
    monkeypatch.setattr(qoder_models, "_cache", qoder_models._Cache(models=["Auto"], at=0.0))
    _patch_run(monkeypatch, [["Auto", "fachuan-gw/kimi-2.6"]])

    qoder_models._refresh_now()

    assert qoder_models.list_models() == ["Auto", "fachuan-gw/kimi-2.6"]
    assert qoder_models.default_model() == "fachuan-gw/kimi-2.6"


def _write_settings(config_dir: Path) -> None:
    """在配置目录里放一份「已注册律所网关」的 settings.json（qoder_byok 写的形状）。"""
    import json

    payload = {
        "providers": {
            "fachuan-gw": {
                "baseUrl": "http://gw.invalid/v1",
                "models": [{"model": "kimi-2.6"}, {"model": "glm53"}],
            }
        }
    }
    (config_dir / "settings.json").write_text(json.dumps(payload), encoding="utf-8")


def test_configured_byok_models_are_merged_when_the_cli_omits_them(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """2026-11-28 现场：CLI 慢/云端不顺时**只报原生模型**，不报 provider 模型。

    实测同一台机器同一配置：快时 1.9s 报 20 个（含 3 个 ``fachuan-gw/*``），
    慢时 12～15s 只报 17 个（一个都没有）。旧清单里没有律所模型 → 默认模型退化成
    本所账号无权限的 ``Auto`` → 发消息直接报账号权限错。

    所以 provider 模型不能再「听 CLI 的」：本地 settings.json 里有，就必须在清单里。
    """
    _write_settings(tmp_path)
    monkeypatch.setattr("apps.agent.backends.qoder_accounts.any_config_dir", lambda: tmp_path)
    _patch_run(monkeypatch, [["Auto", "Ultimate"]])

    assert qoder_models.list_models() == ["Auto", "Ultimate", "fachuan-gw/kimi-2.6", "fachuan-gw/glm53"]
    assert qoder_models.default_model() == "fachuan-gw/kimi-2.6"
    assert qoder_models.for_display()[1] == "fachuan-gw/kimi-2.6"


def test_byok_models_are_not_duplicated_when_the_cli_reports_them(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _write_settings(tmp_path)
    monkeypatch.setattr("apps.agent.backends.qoder_accounts.any_config_dir", lambda: tmp_path)
    _patch_run(monkeypatch, [["Auto", "fachuan-gw/kimi-2.6"]])

    assert qoder_models.list_models() == ["Auto", "fachuan-gw/kimi-2.6", "fachuan-gw/glm53"]


def test_byok_only_list_is_not_treated_as_a_successful_refresh(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """CLI 完全拿不到清单时仍算失败：不能把「本地那三个模型」当成刷新成功缓存 10 分钟。"""
    _write_settings(tmp_path)
    monkeypatch.setattr("apps.agent.backends.qoder_accounts.any_config_dir", lambda: tmp_path)
    calls = _patch_run(monkeypatch, [[]])

    assert qoder_models.list_models() == []
    assert len(calls) == 1
    assert qoder_models._cache.at == 0.0, "失败不得更新成功时刻"


def test_cold_cache_waits_once_and_returns_the_fresh_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """一个清单都没有时值得等一小会儿：否则前端看到的是「一个模型都没有」。"""
    calls = _patch_run(monkeypatch, [["Auto"]])

    assert qoder_models.list_models() == ["Auto"]
    assert len(calls) == 1


def test_no_refresh_is_started_inside_the_failure_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """刚失败过就不要再起子进程（否则切换器每分钟被拖一次）。"""
    qoder_models._cache.failed_at = time.time()
    started: list[int] = []
    monkeypatch.setattr(qoder_models, "_start_refresh", lambda: started.append(1) or True)
    calls = _patch_run(monkeypatch, [["不该被调用"]])

    assert qoder_models.list_models() == []
    assert calls == []
    assert started == []


def test_only_one_refresh_runs_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """单飞：N 个切换器请求不能变成 N 个 20 秒的子进程。"""
    release = threading.Event()
    started: list[int] = []

    def _slow_refresh() -> list[str]:
        started.append(1)
        release.wait(5.0)
        return ["Auto"]

    monkeypatch.setattr(qoder_models, "_refresh_now", _slow_refresh)
    monkeypatch.setattr(qoder_models, "_start_refresh", _REAL_START_REFRESH)
    try:
        assert qoder_models._start_refresh() is True
        assert qoder_models._start_refresh() is False, "第二次必须被单飞闸挡住"
    finally:
        release.set()
        qoder_models._done.wait(5.0)
    assert len(started) == 1


def test_timeout_outlives_the_measured_cli_latency(monkeypatch: pytest.MonkeyPatch) -> None:
    """15s 那条线就写在 10～20s 实测区间的中间——超时必须明显宽于真实耗时。"""
    assert qoder_models.DEFAULT_TIMEOUT_SECONDS >= 45.0
    assert qoder_models.TIMEOUT_SECONDS == qoder_models.DEFAULT_TIMEOUT_SECONDS

    monkeypatch.setenv(qoder_models.TIMEOUT_ENV, "90")
    assert qoder_models._timeout() == 90.0
    monkeypatch.setenv(qoder_models.TIMEOUT_ENV, "不是数字")
    assert qoder_models._timeout() == qoder_models.DEFAULT_TIMEOUT_SECONDS


def test_platform_prefix_matches_the_byok_provider_id() -> None:
    """`qoder_models.PLATFORM_PREFIX` 是 `qoder_byok.PLATFORM_PROVIDER_ID` 的副本。

    复制而不是 import 的原因见那边的注释（import cycle）。这条断言就是那份复制的代价：
    两边一漂，这里立刻红。
    """
    from apps.agent.backends.qoder_byok import PLATFORM_PROVIDER_ID

    assert f"{PLATFORM_PROVIDER_ID}/" == qoder_models.PLATFORM_PREFIX


# ---------------------------------------------------------------------------
# 新鲜度可观测性（snapshot / diagnostics）
#
# 2026-11-28 的事故里接口**一直有值**：那是 5 小时前的旧清单，没有任何字段能看出
# 它已经那么旧。下面这组用例钉住「age 是实际发出去那份清单的年龄」「过期清单立刻
# 返回并标 stale」「没有清单时 age 是 None 而不是 0」，以及诊断字段的键集。
# ---------------------------------------------------------------------------

#: ``diagnostics()`` 的键集是给 ``agent_backend_diag`` / 工单脚本消费的契约：少一个
#: 键就等于排障时少一条线索，所以在这里整份钉死（改名/删键必须同时改这里）。
_DIAGNOSTIC_KEYS = {
    "models",
    "default_model",
    "age_seconds",
    "stale",
    "refreshing",
    "failed_age_seconds",
    "ttl_seconds",
    "timeout_seconds",
    "cache_path",
    "cache_format",
    "config_dir",
    "cli_binary",
    "byok_models",
    "show_byok",
}


def test_snapshot_reports_a_small_age_for_a_hot_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """TTL 内的清单：age 就是它被写下的时间差，stale 必须是 False（不是恒 True）。"""
    monkeypatch.setattr(
        qoder_models,
        "_cache",
        qoder_models._Cache(models=["Auto", "fachuan-gw/kimi-2.6"], at=time.time() - 30),
    )
    calls = _patch_run(monkeypatch, [["不该被调用"]])

    snap = qoder_models.snapshot()

    assert snap.models == ["Auto", "fachuan-gw/kimi-2.6"]
    assert snap.default_model == "fachuan-gw/kimi-2.6"
    assert snap.age_seconds is not None and 30 <= snap.age_seconds <= 31
    assert snap.stale is False
    assert calls == [], "TTL 内不该起子进程"


def test_snapshot_returns_the_expired_list_immediately_and_says_how_old(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """过期清单：**立刻**返回旧清单 + 触发后台刷新，age 必须描述旧清单本身。"""
    old_at = time.time() - 5 * 3600
    qoder_models._write_disk_cache(["Auto", "fachuan-gw/kimi-2.6"], old_at)
    started: list[int] = []
    monkeypatch.setattr(qoder_models, "_start_refresh", lambda: started.append(1) or True)
    calls = _patch_run(monkeypatch, [["不该被同步调用"]])

    snap = qoder_models.snapshot()

    assert snap.models == ["Auto", "fachuan-gw/kimi-2.6"]
    assert snap.age_seconds is not None and 5 * 3600 <= snap.age_seconds <= 5 * 3600 + 2
    assert snap.stale is True
    assert calls == [], "过期清单不能等子进程"
    assert started == [1], "要发起一次后台刷新"


def test_snapshot_age_follows_the_served_list_not_the_failed_attempt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """刷新刚失败过时，age 仍是**发出去的旧清单**的年龄，不是「刚刚试过」的时间。

    把失败时刻当 age 会让界面显示「刚更新」——比不显示更糟（这正是 2026-11-28 的现场：
    磁盘清单停在 5 小时前，而失败时刻一直在刷新）。
    """
    old_at = time.time() - 4 * 3600
    qoder_models._write_disk_cache(["Auto"], old_at)
    monkeypatch.setattr(qoder_models, "_cache", qoder_models._Cache(failed_at=time.time() - 5))
    started: list[int] = []
    monkeypatch.setattr(qoder_models, "_start_refresh", lambda: started.append(1) or True)

    snap = qoder_models.snapshot()

    assert snap.stale is True
    assert snap.age_seconds is not None and snap.age_seconds >= 4 * 3600
    assert started == [], "失败窗口内不再起刷新"


def test_snapshot_without_any_list_has_no_age(monkeypatch: pytest.MonkeyPatch) -> None:
    """一个清单都没有：age 是 None（不适用），不是 0——0 会被前端读成「刚刚更新」。"""
    calls = _patch_run(monkeypatch, [[]])

    snap = qoder_models.snapshot()

    assert snap.models == []
    assert snap.default_model is None
    assert snap.age_seconds is None
    assert snap.stale is False
    assert len(calls) == 1


def test_snapshot_hides_byok_models_and_downgrades_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """``show_byok`` 关掉时，snapshot 的清单与默认项必须与 for_display 同口径。"""
    monkeypatch.setenv(qoder_models.SHOW_BYOK_ENV, "0")
    monkeypatch.setattr(
        qoder_models,
        "_cache",
        qoder_models._Cache(models=["Auto", "fachuan-gw/kimi-2.6"], at=time.time() - 10),
    )

    snap = qoder_models.snapshot()

    assert snap.models == ["Auto"]
    assert snap.default_model == "Auto", "默认项不能还指向一个列不出来的模型"


def test_diagnostics_exposes_the_contract_keys_and_reads_inflight_under_lock(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """诊断字段是排障契约：键齐全、数字来自同一份清单、``refreshing`` 反映 ``_inflight``。"""
    now = time.time()
    monkeypatch.setattr(
        qoder_models,
        "_cache",
        qoder_models._Cache(models=["Auto"], at=now - 45, failed_at=now - 300),
    )
    monkeypatch.setattr(qoder_models, "_inflight", True)
    monkeypatch.setattr("apps.agent.backends.qoder_accounts.any_config_dir", lambda: tmp_path)
    monkeypatch.setattr("apps.agent.backends.qoder_backend.resolve_cli_binary", lambda: "/fake/qodercli")

    payload = qoder_models.diagnostics()

    assert set(payload) == _DIAGNOSTIC_KEYS
    assert payload["refreshing"] is True
    assert payload["models"] == ["Auto"]
    assert payload["default_model"] == "Auto"
    assert payload["age_seconds"] is not None and 45 <= payload["age_seconds"] <= 46
    assert payload["stale"] is False
    assert payload["failed_age_seconds"] is not None and 300 <= payload["failed_age_seconds"] <= 301
    assert payload["ttl_seconds"] == 600.0
    assert payload["timeout_seconds"] == qoder_models.DEFAULT_TIMEOUT_SECONDS
    assert payload["cache_path"] == str(tmp_path / qoder_models.CACHE_FILE_NAME)
    assert payload["cache_format"] == qoder_models.CACHE_FORMAT
    assert payload["config_dir"] == str(tmp_path)
    assert payload["cli_binary"] == "/fake/qodercli"
    assert payload["byok_models"] == []
    assert payload["show_byok"] is True


def test_diagnostics_reports_idle_without_a_running_refresh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qoder_models, "_inflight", False)

    assert qoder_models.diagnostics()["refreshing"] is False


def test_refresh_now_is_the_public_blocking_refresh(monkeypatch: pytest.MonkeyPatch) -> None:
    """诊断命令（``--refresh``）与测试用公开入口；它必须真的落到 ``_refresh_now``。"""
    monkeypatch.setattr(qoder_models, "_refresh_now", lambda: ["Auto"])

    assert qoder_models.refresh_now() == ["Auto"]

"""``agent_backend_diag``：一条命令看到 age / 来源 / 刷新状态（2026-11-28 事故的排障入口）。

那次事故的最后一道线索是「``--list-models`` 要 10～20s」，靠人复现才看出来；命令的
价值就是让下一个人**不用复现**也能看到它。所以这里钉三件事：

1. 表格里有 ``age`` / ``stale`` 列与 qoder 段的关键字段（多旧、从哪个文件来、TTL/超时）；
2. ``--json`` 的输出能被 ``json.loads``（工单里贴的证据必须可解析）；
3. ``--refresh`` 真的落到同步刷新（用 ``qoder_models._run`` 替身，不起真子进程）。

全部离线：``_run`` 用替身顶掉（真实现会起 ``qodercli`` 连网），``_start_refresh`` 不再
起后台线程（一次性进程里的后台线程会被退出丢掉）。
"""

from __future__ import annotations

import json
import threading
import time
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command

from apps.agent.api import session_api
from apps.agent.backends import qoder_models

pytestmark = pytest.mark.django_db

#: ``diagnostics()`` 的键集（与 test_qoder_models 里那份同源；命令的 JSON 直接透传）。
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


@pytest.fixture(autouse=True)
def _offline_qoder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """与 ``test_qoder_models`` 同一套替身：缓存指 tmp、子进程是假的、刷新不起线程。"""
    monkeypatch.setattr(qoder_models, "_cache", qoder_models._Cache())
    monkeypatch.setattr(qoder_models, "_ttl", lambda: 600.0)
    monkeypatch.setattr(qoder_models, "_inflight", False)
    # ``_done`` 初值必须是「没有刷新在进行」：否则冷启动分支会真等 COLD_WAIT_SECONDS
    finished = threading.Event()
    finished.set()
    monkeypatch.setattr(qoder_models, "_done", finished)
    monkeypatch.setattr("apps.agent.backends.qoder_accounts.qoder_home", lambda: tmp_path)
    monkeypatch.setattr("apps.agent.backends.qoder_accounts.any_config_dir", lambda: Path("/tmp/qoder-test"))
    monkeypatch.setattr(
        qoder_models,
        "_run",
        lambda _config_dir: ["Auto", "fachuan-gw/kimi-2.6"],
    )
    monkeypatch.setattr(qoder_models, "_start_refresh", lambda: True)
    # 可用性探测不查库、不碰真机（后端清单来自注册表，本命令只读它）
    monkeypatch.setattr(session_api, "_available_models", lambda: [])
    monkeypatch.setattr(session_api, "_qoder_probe", lambda: (True, "", ""))


def test_table_shows_age_stale_and_the_qoder_section() -> None:
    out = StringIO()

    call_command("agent_backend_diag", stdout=out)

    text = out.getvalue()
    for column in ("kind", "available", "models", "default", "age", "stale", "reason"):
        assert column in text, f"表格缺列：{column}"
    assert "[qoder 模型清单]" in text
    for label in ("config_dir", "cli_binary", "cache_path", "cache_format", "刷新中", "TTL", "超时", "BYOK 模型"):
        assert label in text, f"qoder 段缺字段：{label}"


def test_json_output_is_machine_readable() -> None:
    out = StringIO()

    call_command("agent_backend_diag", "--json", stdout=out)

    payload = json.loads(out.getvalue())
    assert set(payload) == {"backends", "qoder"}
    assert set(payload["qoder"]) == _DIAGNOSTIC_KEYS
    assert payload["backends"], "未注册的后端也会以置灰条目出现，这里不该是空表"
    row = payload["backends"][0]
    assert {
        "kind",
        "available",
        "models",
        "models_count",
        "default_model",
        "models_age_seconds",
        "models_stale",
        "reason",
    } <= set(row)


def test_json_reports_a_stale_cache_with_its_age() -> None:
    """有过期清单时，命令必须把「多旧」说清楚（事故里就是看不出这一点）。"""
    qoder_models._write_disk_cache(["Auto", "fachuan-gw/kimi-2.6"], time.time() - 2 * 3600)
    out = StringIO()

    call_command("agent_backend_diag", "--json", stdout=out)

    qoder = json.loads(out.getvalue())["qoder"]
    assert qoder["stale"] is True
    assert qoder["age_seconds"] is not None and qoder["age_seconds"] >= 2 * 3600
    assert qoder["models"] == ["Auto", "fachuan-gw/kimi-2.6"]


def test_refresh_flag_synchronously_replaces_the_cache(tmp_path: Path) -> None:
    """``--refresh`` 先同步刷一次：JSON 里看到的就是新清单（工单能直接贴）。"""
    out = StringIO()

    call_command("agent_backend_diag", "--refresh", "--json", stdout=out)

    qoder = json.loads(out.getvalue())["qoder"]
    assert qoder["models"] == ["Auto", "fachuan-gw/kimi-2.6"]
    assert qoder["default_model"] == "fachuan-gw/kimi-2.6"
    assert qoder["age_seconds"] == 0
    assert qoder["stale"] is False
    assert (tmp_path / qoder_models.CACHE_FILE_NAME).exists(), "刷新必须落盘（下一次进程直接用）"


def test_json_stays_parseable_when_refreshing(monkeypatch: pytest.MonkeyPatch) -> None:
    """``--refresh`` 的提示只能走 stderr：stdout 混进一行人话，工单里的 JSON 就废了。"""
    err = StringIO()
    out = StringIO()

    call_command("agent_backend_diag", "--refresh", "--json", stdout=out, stderr=err)

    json.loads(out.getvalue())
    assert "已刷新" in err.getvalue()

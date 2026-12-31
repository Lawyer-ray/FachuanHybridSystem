"""S1 回归：AI 子进程环境必须是白名单，宿主凭据不得进子进程。

钉住的是一条信息外泄红线：Django 进程环境里有 DB 密码、``DJANGO_SECRET_KEY``、
Redis URL、内部 token 与开发机代理，整份继承给第三方 agent 子进程（Node CLI /
pi）会让这些值随对方的崩溃日志、遥测、调试输出外流。
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from apps.agent.backends.subprocess_env import child_env

#: 绝不能出现在任何子进程环境里的宿主敏感键（值也是明显的假值，只为断言「没透传」）。
SENSITIVE_HOST_ENV = {
    "DB_PASSWORD": "fake-db-password",  # pragma: allowlist secret
    "DJANGO_SECRET_KEY": "fake-django-key",  # pragma: allowlist secret
    "REDIS_URL": "redis://127.0.0.1:6379/0",
    "FACHUAN_INTERNAL_TOKEN": "fake-internal-token",  # pragma: allowlist secret
    "FACHUAN_USER_TOKEN": "fake-user-token",  # pragma: allowlist secret
    "HTTPS_PROXY": "http://127.0.0.1:7897",
}
#: 注：``ANTHROPIC_API_KEY`` / ``OPENAI_API_KEY`` 不列入——后端自己会注入网关 key
#: （与宿主那个值无关），断言注入值见各个后端自己的用例。


@pytest.fixture
def host_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """把敏感键塞进宿主环境（被测代码看到的 ``os.environ``）。"""
    for key, value in SENSITIVE_HOST_ENV.items():
        monkeypatch.setenv(key, value)


def _assert_no_sensitive(env: dict[str, Any]) -> None:
    """敏感键要么不在环境里，要么被显式置空（``""`` / ``None``）——不得带宿主的值。

    置空不算漏：SDK 的 ``env`` 是叠加语义时，置空正是「把宿主同名变量挤掉」的手段
    （claude 后端代理变量写 ``""``、qoder 后端写 ``None``）。
    """
    for key, host_value in SENSITIVE_HOST_ENV.items():
        assert env.get(key) in (None, ""), f"宿主敏感变量漏进子进程环境: {key}={env.get(key)!r}"
        assert env.get(key) != host_value


# ── 1. child_env 本身 ────────────────────────────────────────────────


def test_child_env_drops_host_secrets(host_env: None) -> None:
    env = child_env()
    assert "DB_PASSWORD" not in env
    _assert_no_sensitive(env)


def test_child_env_keeps_runtime_baseline(host_env: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """PATH / HOME / LC_* 必须在：子进程找不到可执行文件或 locale 崩了更糟。"""
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.setenv("LC_CTYPE", "C.UTF-8")
    env = child_env()
    assert env["PATH"] == "/usr/bin:/bin"
    assert env["HOME"] == str(tmp_path)
    assert env["LC_ALL"] == "C.UTF-8"
    assert env["LC_CTYPE"] == "C.UTF-8"


def test_child_env_extra_overrides_and_none_deletes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7897")
    env = child_env({"PATH": "/custom/bin", "NO_PROXY": "*", "HTTPS_PROXY": None})
    assert env["PATH"] == "/custom/bin"
    assert env["NO_PROXY"] == "*"
    assert "HTTPS_PROXY" not in env


def test_child_env_allow_is_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """``allow`` 是唯一透传宿主任意键的口子：写了才透传，没写就是没有。"""
    monkeypatch.setenv("NODE_EXTRA_CA_CERTS", "/etc/ssl/internal-ca.pem")
    assert "NODE_EXTRA_CA_CERTS" not in child_env()
    assert child_env(allow=("NODE_EXTRA_CA_CERTS",))["NODE_EXTRA_CA_CERTS"] == "/etc/ssl/internal-ca.pem"
    # 宿主没有的键不编造空值。
    assert "NOT_SET_ANYWHERE" not in child_env(allow=("NOT_SET_ANYWHERE",))


def test_child_env_values_are_strings() -> None:
    raw: dict[str, Any] = {"COUNT": 3, "FLAG": True}
    env = child_env(raw)
    assert env["COUNT"] == "3"
    assert env["FLAG"] == "True"


# ── 2. 各后端的 env 构造入口 ─────────────────────────────────────────


def test_pi_clean_env_is_whitelist(host_env: None) -> None:
    from apps.agent.pi.rpc_client import _clean_env

    env = _clean_env()
    assert "DB_PASSWORD" not in env
    _assert_no_sensitive(env)


def test_codex_build_env_is_whitelist(host_env: None, tmp_path: Path) -> None:
    from apps.agent.backends.codex_backend import build_env

    env = build_env(tmp_path, "fake-gateway-key")  # pragma: allowlist secret
    _assert_no_sensitive(env)
    assert env["CODEX_HOME"] == str(tmp_path)
    assert env["OPENAI_API_KEY"] == "fake-gateway-key"  # pragma: allowlist secret
    assert env["NO_PROXY"] == "*"


def test_cline_build_env_is_whitelist(host_env: None, tmp_path: Path) -> None:
    from apps.agent.backends.cline_backend import build_env

    env = build_env(
        run_dir=tmp_path,
        base_url="http://127.0.0.1:4000",
        api_key="fake-gateway-key",  # pragma: allowlist secret
        model="m",
        mcp_url=None,
        mcp_headers={},
    )
    _assert_no_sensitive(env)
    assert env["CLINE_API_KEY"] == "fake-gateway-key"  # pragma: allowlist secret
    assert env["NO_PROXY"] == "*"


def test_claude_build_env_is_whitelist(host_env: None, tmp_path: Path) -> None:
    from apps.agent.backends.claude_agent_backend import build_env

    env = build_env(
        base_url="http://gw/v1",
        api_key="fake-gateway-key",  # pragma: allowlist secret
        model="m",
        config_dir=tmp_path,
    )
    _assert_no_sensitive(env)
    # 代理键显式置空：SDK 的 env 是叠加语义，宿主 Clash 会渗进子进程。
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        assert env[key] == ""


def test_qoder_build_env_is_whitelist(host_env: None) -> None:
    from apps.agent.backends.qoder_backend import build_env

    env = build_env(config_dir=None, direct=True)
    _assert_no_sensitive(env)
    # SDK 的 env 是叠加语义：direct 时必须显式 None 才能把宿主代理从子进程里删掉。
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        assert env[key] is None
    assert env["NO_PROXY"] == "127.0.0.1,localhost"


def test_dsh_runtime_version_probe_env_is_whitelist(host_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """dsh 的引导子进程（问版本）同样不许带宿主凭据。"""
    from apps.agent.backends import dsh_config

    captured: dict[str, Any] = {}

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        captured["env"] = kwargs.get("env") or {}
        return subprocess.CompletedProcess(cmd, 0, stdout="1.2.3\n", stderr="")

    monkeypatch.setattr(dsh_config, "shutil_which", lambda name: "/usr/bin/dsh")
    monkeypatch.setattr(subprocess, "run", fake_run)
    assert dsh_config._runtime_version() == "1.2.3"
    env = captured["env"]
    _assert_no_sensitive(env)
    assert "DSH_HOME" in env
    assert env.get("PATH")


def test_qoder_login_env_is_whitelist(host_env: None, tmp_path: Path) -> None:
    """013-be-agent-1：qodercli login 子进程环境必须按白名单重建，不得整份继承宿主。"""
    from apps.agent.backends.qoder_login import build_login_env

    env = build_login_env(tmp_path)
    _assert_no_sensitive(env)
    assert env["QODER_CONFIG_DIR"] == str(tmp_path)
    assert env["BROWSER"] == "true"
    assert env["QODER_DISABLE_TELEMETRY"] == "1"


def test_qoder_models_run_env_is_whitelist(host_env: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """008-be-agent-1：``qodercli --list-models`` 子进程环境不得整份继承宿主。"""
    from apps.agent.backends import qoder_backend, qoder_models

    captured: dict[str, Any] = {}

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        captured["env"] = kwargs.get("env") or {}
        return subprocess.CompletedProcess(cmd, 0, stdout=b"Auto\n", stderr=b"")

    monkeypatch.setattr(qoder_backend, "resolve_cli_binary", lambda: "/usr/bin/qodercli")
    monkeypatch.setattr(qoder_models.subprocess, "run", fake_run)
    assert qoder_models._run(tmp_path) == ["Auto"]
    env = captured["env"]
    _assert_no_sensitive(env)
    assert env["QODER_CONFIG_DIR"] == str(tmp_path)
    assert env["QODER_DISABLE_TELEMETRY"] == "1"

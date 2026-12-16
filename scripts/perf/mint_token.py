#!/usr/bin/env python3
"""为基准脚本铸造一名律师的 JWT access token（stdout 只输出一行 token，不落盘）。

用法::

    backend/.venv/bin/python scripts/perf/mint_token.py --username bench_admin

stdout：单行 token（供 ``--token-file`` / 管道消费）；stderr：username 与 user_id。
底层用 ``apps.agent.pi.user_token.mint_user_access_token``，凭证形态与前端登录票一致。
"""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND_DIR = _REPO_ROOT / "backend"
_BACKEND_API_DIR = _BACKEND_DIR / "apiSystem"


def _bootstrap_django() -> None:
    """设置基准库环境并初始化 Django；``sys.argv`` 注入 test 跳过启动期迁移检查。"""
    sys.argv = ["bench", "test"]
    os.environ["DJANGO_SETTINGS_MODULE"] = "apiSystem.settings"
    os.environ.setdefault("DB_NAME", "perf_fachuan")
    os.environ.setdefault("DB_HOST", "127.0.0.1")
    os.environ.setdefault("DB_PORT", "18084")
    os.environ.setdefault("DB_USER", "postgres")
    os.environ.setdefault("DJANGO_DEBUG", "true")
    os.environ.setdefault("SMOKE_ADMIN_PASSWORD", "x")
    sys.path.insert(0, str(_BACKEND_DIR))
    sys.path.insert(0, str(_BACKEND_API_DIR))

    import django

    django.setup()


def mint_token_for_username(username: str) -> str:
    """按 username 找到启用律师并铸一张 access token（需先完成 Django 初始化）。"""
    from django.contrib.auth import get_user_model

    from apps.agent.pi.user_token import mint_user_access_token

    user_model = get_user_model()
    try:
        user = user_model.objects.get(username=username)
    except user_model.DoesNotExist as exc:
        raise SystemExit(f"用户不存在：{username}") from exc
    token = mint_user_access_token(user.pk)
    print(f"username={user.get_username()} user_id={user.pk}", file=sys.stderr)
    return token


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="为基准脚本铸造 JWT access token")
    parser.add_argument("--username", default="bench_admin", help="目标律师用户名（默认 bench_admin）")
    args = parser.parse_args(argv)
    # 启动期日志/横幅统一拐到 stderr，保证 stdout 严格只有一行 token
    with contextlib.redirect_stdout(sys.stderr):
        _bootstrap_django()
        token = mint_token_for_username(args.username)
    sys.stdout.write(token + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

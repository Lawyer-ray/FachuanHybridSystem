"""访问日志隐私守卫：nginx 模板不记 query + uvicorn 关 access log（安全审查 V3-08-2）。

V3 只读复核确认：

- ``scripts/ops/nginx/fachuan.conf.example`` 曾在 ``/api/``、``/media/``、兜底 ``/``、
  ``/api/v1/agent/`` 使用 nginx 默认 combined 格式，记录完整 ``$request``（含 query
  string）。项目里多个敏感参数在 query / path：OnlyOffice 文件代理可重用 4 小时的
  ``?sig=``/``?src=``、公开结果文件下载 ``?name=``、律师端 ``?ticket=``/``?subpath=``、
  公开页 ``/u/{token}``。
- ``scripts/ops/systemd/fachuan-web.service`` 与 ``backend/docker-entrypoint.sh`` 的
  uvicorn 启动命令没有 ``--no-access-log``；uvicorn 自带 ``uvicorn.access`` handler
  直接写 journald/stdout，不经 Django ``LOGGING`` 的 ``SensitiveDataFilter``。

本文件用静态文本断言钉死修复：模板定义 ``fachuan_safe`` 脱敏格式（以 ``$uri`` 替代
``$request``，不含 query），server 级与每个 location 都显式落该格式（探针/静态仍可
``access_log off``）；所有 CLI 启动 uvicorn 的地方统一带 ``--no-access-log``。

不需要起服务/连库。
"""

from __future__ import annotations

import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[4]
_NGINX_CONF = "scripts/ops/nginx/fachuan.conf.example"


def _read(rel: str) -> str:
    return (_REPO / rel).read_text(encoding="utf-8")


def _logical_lines(text: str) -> list[str]:
    """把以 ``\\`` 续行的 shell/Makefile 物理行合并成逻辑命令行。"""
    merged: list[str] = []
    buffer = ""
    for line in text.splitlines():
        stripped = line.rstrip()
        if stripped.endswith("\\"):
            buffer += stripped[:-1] + " "
            continue
        merged.append(buffer + line)
        buffer = ""
    if buffer:
        merged.append(buffer)
    return merged


def _strip_nginx_comments(text: str) -> str:
    """去掉 nginx 配置里的 ``#`` 行内注释，只留真正生效的指令。"""
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


def _nginx_location_blocks(active: str) -> dict[str, str]:
    """按花括号配对切出每个 ``location`` 块（键 = 块首行，值 = 块内文本）。"""
    blocks: dict[str, str] = {}
    for match in re.finditer(r"^\s*location\s+[^{]+\{", active, re.MULTILINE):
        start = match.end() - 1  # `{`
        depth = 0
        end = start
        for idx in range(start, len(active)):
            char = active[idx]
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    end = idx
                    break
        blocks[match.group(0).strip()] = active[start : end + 1]
    return blocks


def test_nginx_uses_safe_log_format_without_query() -> None:
    """模板必须定义 fachuan_safe 格式，用 $uri 替代 $request，不引用 query 相关变量。"""
    active = _strip_nginx_comments(_read(_NGINX_CONF))
    assert "log_format fachuan_safe" in active
    assert '"$request_method $uri $server_protocol"' in active
    # 构建请求行的必要字段都用上了
    for var in (
        "$remote_addr",
        "$status",
        "$body_bytes_sent",
        "$request_time",
        "$upstream_response_time",
    ):
        assert var in active, f"fachuan_safe 缺少常用字段 {var}"
    # 生效配置（非注释）里不得再出现带 query 的原始请求行或 query 变量；
    # $request_time 不算（后跟下划线，正则用前瞻排除）。
    forbidden = re.compile(r"\$(?:request|request_uri|args|query_string|http_referer|http_cookie)(?![A-Za-z0-9_])")
    hits = sorted(set(forbidden.findall(active)))
    assert not hits, f"nginx 生效配置仍引用会记录敏感 query/path 的变量：{hits}"
    # 注释里必须说明为什么不用 $request（防止后人改回去时无上下文）
    raw = _read(_NGINX_CONF)
    assert "为什么不用" in raw and "$request" in raw


def test_nginx_every_server_and_location_logs_to_safe_format() -> None:
    """server 级与每个 location 必须显式走 fachuan_safe（或明确 access_log off）。"""
    active = _strip_nginx_comments(_read(_NGINX_CONF))
    assert active.count("access_log /var/log/nginx/fachuan.access.log fachuan_safe;") >= 2
    # server 块在 client_max_body_size 之前有一行兜底
    server_head = active.split("location", 1)[0]
    assert "access_log /var/log/nginx/fachuan.access.log fachuan_safe;" in server_head

    blocks = _nginx_location_blocks(active)
    assert blocks, "nginx 模板里应能解析出 location 块"
    for header, body in blocks.items():
        has_safe = "access_log /var/log/nginx/fachuan.access.log fachuan_safe;" in body
        has_off = "access_log off;" in body
        assert has_safe or has_off, f"{header} 未显式配置脱敏 access_log（也未 off）：可能落回默认 combined"


def test_nginx_https_skeleton_syncs_safe_access_log() -> None:
    """HTTPS 骨架注释里两个 server 块都要显式写 fachuan_safe，不能落回默认格式。"""
    raw = _read(_NGINX_CONF)
    skeleton = raw.split("log_format fachuan_safe", 1)[0]
    assert skeleton.count("access_log /var/log/nginx/fachuan.access.log fachuan_safe;") >= 2
    assert "return 301 https://$host$request_uri;" in skeleton  # 跳转头保留原行为


def test_uvicorn_cli_starts_disable_access_log() -> None:
    """所有 CLI 起 uvicorn 的位置都必须带 --no-access-log。"""
    expected = {
        "scripts/ops/systemd/fachuan-web.service": "-m uvicorn apiSystem.asgi:application",
        "backend/docker-entrypoint.sh": "uvicorn apiSystem.asgi:application",
        "scripts/dev-stack.sh": "uvicorn apiSystem.asgi:application",
        "scripts/perf/run_bench_server.sh": 'nohup "$UVICORN" apiSystem.asgi:application',
    }
    for rel, marker in expected.items():
        lines = [line for line in _logical_lines(_read(rel)) if marker in line]
        assert lines, f"{rel} 里找不到 uvicorn 启动命令行"
        for line in lines:
            assert "--no-access-log" in line, f"{rel} 的 uvicorn 启动缺少 --no-access-log：{line.strip()}"

    # Makefile 里所有带 `$(UVICORN)` 的命令行也必须带 --no-access-log
    makefile_uvicorn_lines = [
        line for line in _logical_lines(_read("backend/Makefile")) if "$(UVICORN)" in line and "apiSystem.asgi" in line
    ]
    assert len(makefile_uvicorn_lines) >= 3
    for line in makefile_uvicorn_lines:
        assert "--no-access-log" in line, f"backend/Makefile 有漏网 uvicorn 命令行：{line.strip()}"

    # 程序内 uvicorn.Config 入口已显式关 access log（既有关卡，顺带钉住回归）
    assert '"access_log": False' in _read("backend/apps/core/llm/broker.py")
    assert "access_log=False" in _read("backend/apps/agent/backends/antigravity_gateway.py")
    assert "access_log=False" in _read("scripts/verify_key_broker_load.py")

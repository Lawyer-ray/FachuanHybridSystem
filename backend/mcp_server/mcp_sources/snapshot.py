"""外部 MCP 源的工具快照：**import 期只读本地文件，绝不联网**。

## 为什么要把「拉工具」和「注册工具」拆开

``make mcp-fingerprint`` 走 ``python -m mcp_server.tool_face``（离线工具面指纹），
它会 import ``mcp_server.server``，也就触发了外部源工具注册。指纹是「要不要重启
共享 MCP」的判据；如果注册期去连远端拉 ``tools/list``，任何一个外部源慢或挂都会
让指纹命令卡住甚至失败——**工具面变没变**不该取决于第三方此刻是否可用。

所以职责切成两半：

- :mod:`apps.enterprise_data.management.commands.sync_mcp_sources`（显式执行）：
  联网拉 ``tools/list``，把工具定义写进本模块管理的快照文件；
- 注册器（import 期）：只读快照。**没快照就没有工具**，绝不现场补拉。

## 文件位置与格式

``backend/.cache/mcp_sources/<source name>.json``（``.cache/`` 已被 ``.gitignore``
忽略，快照是本机运行期产物，不入库）。payload::

    {
      "source": "jufa",
      "synced_at": "2026-12-09T12:00:00+00:00",
      "tools": [{"name": "...", "description": "...", "input_schema": {...}}]
    }

写盘走「同目录临时文件 + ``os.replace``」：注册进程随时可能并发读这份文件，
半截 JSON 会让它判定「快照坏了」而静默少一批工具。
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: 快照目录：``backend/.cache/mcp_sources``（相对本文件上溯三层）。
SNAPSHOT_DIR = Path(__file__).resolve().parents[2] / ".cache" / "mcp_sources"

#: payload 的三个契约键（``tools`` 缺失即视为坏快照，另外两个键只用于排障时看新鲜度）。
_PAYLOAD_KEYS = ("source", "synced_at", "tools")


def snapshot_path(name: str) -> Path:
    """源名 → 快照文件路径。

    源名来自库（``SlugField``），但这里仍挡住路径分隔符 / ``..``：一个写错的源名
    不该让管理命令写到 ``.cache/`` 之外去。
    """
    safe = str(name or "").strip()
    if not safe or safe.startswith(".") or safe != Path(safe).name:
        raise ValueError(f"非法的外部 MCP 源名：{name!r}")
    return SNAPSHOT_DIR / f"{safe}.json"


def load_snapshot(name: str) -> dict[str, Any] | None:
    """读一个源的快照；缺失 / 坏 JSON / 结构不对一律 ``None`` + warning。

    调用方（注册器）把 ``None`` 当成「这个源没有工具」：外部源工具整体缺席远好过
    MCP 起不来，也好过注册出一批参数未知的假工具。
    """
    path = snapshot_path(name)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        logger.warning("外部 MCP 源 %s 没有工具快照（先跑 make mcp-sources-sync），本次不注册该源的工具", name)
        return None
    except OSError as exc:
        logger.warning("外部 MCP 源 %s 的工具快照读取失败：%s", name, exc)
        return None

    try:
        payload = json.loads(raw)
    except ValueError as exc:
        logger.warning("外部 MCP 源 %s 的工具快照不是合法 JSON（%s），按无快照处理", name, exc)
        return None
    if not isinstance(payload, dict):
        logger.warning("外部 MCP 源 %s 的工具快照根节点不是对象，按无快照处理", name)
        return None
    if not isinstance(payload.get("tools"), list):
        logger.warning(
            "外部 MCP 源 %s 的工具快照缺 tools 数组（键应有 %s），按无快照处理", name, "/".join(_PAYLOAD_KEYS)
        )
        return None
    return payload


def save_snapshot(name: str, tools: Sequence[Mapping[str, Any]]) -> Path:
    """原子写一个源的快照，返回落盘路径。

    只保留 payload 契约里的三个工具字段（``name`` / ``description`` /
    ``input_schema``）：远端可能多回几列，写进快照只会变成无主的死数据。
    """
    path = snapshot_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "source": str(name).strip(),
        "synced_at": datetime.now(UTC).isoformat(),
        "tools": [item for item in (_normalize_tool(tool) for tool in tools) if item is not None],
    }

    # 同目录临时文件：``os.replace`` 只在同一文件系统内是原子的，跨目录（如 /tmp）不是。
    handle_fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(handle_fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
    logger.info("外部 MCP 源 %s 的工具快照已更新：%d 个工具 → %s", name, len(payload["tools"]), path)
    return path


def _normalize_tool(tool: Any) -> dict[str, Any] | None:
    """一条远端工具定义 → 快照里的一行；名字缺失的丢弃（注册器无法给它起名）。"""
    if not isinstance(tool, Mapping):
        logger.warning("工具快照里有一条定义不是对象，已丢弃：%r", tool)
        return None
    tool_name = str(tool.get("name") or "").strip()
    if not tool_name:
        logger.warning("工具快照里有一条定义缺 name，已丢弃")
        return None
    raw_schema = tool.get("input_schema")
    input_schema = dict(raw_schema) if isinstance(raw_schema, Mapping) else {}
    return {
        "name": tool_name,
        "description": str(tool.get("description") or "").strip(),
        "input_schema": input_schema,
    }


__all__ = ["SNAPSHOT_DIR", "load_snapshot", "save_snapshot", "snapshot_path"]

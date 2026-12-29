"""模型请求的部署级来源限制，按协议、主机和有效端口比对。"""

from __future__ import annotations

import os

import httpx


def _origin(value: str, *, rule: bool = False) -> tuple[str, str, int]:
    url = httpx.URL(value)
    if url.scheme not in {"https", "http"} or not url.host or url.userinfo or "*" in url.host:
        raise ValueError("需要明确的 HTTP(S) 来源")
    if url.fragment or (rule and (url.path != "/" or url.query)):
        raise ValueError("来源配置不接受路径、查询或片段")
    return url.scheme, url.host, url.port if url.port is not None else (443 if url.scheme == "https" else 80)


def model_origin_allowed(url: str) -> bool:
    """空配置保留原部署行为；非空配置任何一项无效时拒绝外发。"""
    policy = os.environ.get("FACHUAN_MODEL_ALLOWED_ORIGINS", "").strip()
    if not policy:
        return True
    try:
        allowed = {_origin(item.strip(), rule=True) for item in policy.split(",")}
        return _origin(url) in allowed
    except (httpx.InvalidURL, ValueError):
        return False

"""手机号后四位代收：探测这台机型该走哪条路取文书。

## 两种模式

- ``api``：私有机型有 `backend/plugins` 子模块 —— 直接用纯 HTTP 调法院接口
  （`checkSdryxx` 核验后四位，再 `getWsListBySdbhNew` 取文书清单，OSS 预签名直链下载）。
  不启浏览器，几百毫秒就完事。
- ``browser``：公开克隆没有这个子模块 —— 用 Playwright 打开短信里的送达页，
  把后四位填进「身份核验」输入框、点确定，从页面自己的请求里把文书清单捞回来。
  这条路谁都能跑，代价是慢一点（要起 Chromium）。

## 为什么用 `importlib.util.find_spec` 而不是导入

`find_spec` 只查存在性，不会执行插件模块（插件里挂了 gmssl / playwright 之类的
重依赖，导入代价和副作用都不该背在「点开卡片」这一下）。父包不存在时
`find_spec` 会抛 `ModuleNotFoundError` / `ValueError`，按「没有插件」处理。

**检测不到 ≠ 出错**：公开克隆没有插件是设计内形态，前端据此显示
「会用浏览器打开送达页核验」，而不是报错。
"""

from __future__ import annotations

import importlib.util
from enum import StrEnum
from typing import TypedDict

#: 私有插件的入口模块（存在 = 这台机型可以直接调法院接口）
_PLUGIN_MODULE = "plugins.court_automation.login.http_login"


class CollectMode(StrEnum):
    """取文书的两条路。"""

    API = "api"
    BROWSER = "browser"


class CapabilityDescriptor(TypedDict):
    """给前端的口径（TypedDict 是为了 API 层 `**data` 时 mypy 仍能守住类型）。"""

    mode: str
    plugins: bool
    uses_browser: bool


def module_available(dotted_path: str) -> bool:
    """模块是否可被导入（只探测，不执行）。"""
    try:
        return importlib.util.find_spec(dotted_path) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        # 父包不存在 / 名字里带非法段 / 已损坏的命名空间包，一律当「没有」
        return False


def plugins_available() -> bool:
    """是否装了私有插件（`backend/plugins` 子模块）。"""
    return module_available(_PLUGIN_MODULE)


def resolve_mode() -> CollectMode:
    """当前机型默认走哪条路：有插件直连接口，没插件用浏览器。"""
    return CollectMode.API if plugins_available() else CollectMode.BROWSER


def describe_capability() -> CapabilityDescriptor:
    """给前端的口径：走哪条路 + 会不会起浏览器。"""
    mode = resolve_mode()
    return CapabilityDescriptor(
        mode=str(mode),
        plugins=plugins_available(),
        uses_browser=mode is CollectMode.BROWSER,
    )

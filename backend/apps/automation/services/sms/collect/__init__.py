"""手机号后四位代收法院送达 ——「短信 + 后四位 → 系统替律师把文书取回来」。

## 为什么要有这一层

法院短信里的那张网链接，点开以后页面会先做一次身份核验：「请输入手机号后四位」
（也可切换成证件号码后四位），核验过了才显示文书。律师手上只有那条短信，
**后四位是他唯一需要补的信息**——所以收短信卡片的默认入口就是「短信 + 后四位」。

## 两条取数路（用户裁定：有 plugins 才走 API 直连）

| 部署形态 | 取数方式 | 说明 |
|---|---|---|
| 有 `backend/plugins` 子模块 | `checkSdryxx` → `getWsListBySdbhNew` → OSS 直链 | 不启浏览器，几百毫秒 |
| 没有插件（公开克隆） | Playwright 打开送达页、填后四位、点确定，抄页面的文书清单响应 | 慢几秒，但不怕页面改版 |

两条路都**不需要登录**：链接里的 `sdsin` 就是这条送达的签名凭证。

## 文件分工

- `capability.py` —— 探测该走哪条路；
- `zxfw_api.py` —— 三步接口（要不要核验 / 核验 / 文书清单）+ OSS 下载；
- `browser.py` —— 无插件机型的 Playwright 兜底；
- `service.py` —— 编排：解析链接 → 核验 → 下载 → `CourtSMS`（按 `sdbh` 幂等）；
- `jobs.py` —— 后台任务状态（起浏览器的那几秒不该压在 HTTP 请求上）。
"""

from __future__ import annotations

from .capability import CollectMode, describe_capability, plugins_available, resolve_mode
from .service import CollectOutcome, CourtSmsCollectService, ImportedSms, build_collect_service

__all__ = [
    "CollectMode",
    "CollectOutcome",
    "CourtSmsCollectService",
    "ImportedSms",
    "build_collect_service",
    "describe_capability",
    "plugins_available",
    "resolve_mode",
]

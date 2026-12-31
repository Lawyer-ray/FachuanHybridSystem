"""法规引用核查服务。

承载 legal_research_api ``/law-verification/check`` 端点下沉的业务：
入参校验、插件可用性探测、威科先行凭证解析（归属校验 + 解密）、
HTTP 会话建立与法规引用核查执行。

失败语义沿用 API 时期的约定——ValidationException / NotFoundError /
PermissionDenied / ExternalServiceError（均为 apps.core.exceptions，
经全局异常处理器渲染），成功返回 ``{"references": [...], "total": N}``。
"""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urlparse

from apps.core.exceptions import ExternalServiceError, NotFoundError, PermissionDenied, ValidationException

logger = logging.getLogger(__name__)


def sanitize_weike_login_url(raw_url: Any) -> str | None:
    """仅接受 https 的 wkinfo.com.cn（或其子域）登录页，其余回退默认（安全审计 E-13）。"""
    login_url = str(raw_url or "").strip()
    if not login_url:
        return None
    parsed = urlparse(login_url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and (host == "wkinfo.com.cn" or host.endswith(".wkinfo.com.cn")):
        return login_url
    return None


#: 条号内的空白归一化：`第 874 条` → `第874条`。
#:
#: 下游（私有插件的 `verify_references`）按无空格的写法抽引用，而模型很喜欢写
#: 「第 874 条」（实测 2026-11-22：一篇综合稿全是这种写法，一条都抽不到 → 核验
#: 返回 0 条 → 被上层当成"文里没有引用"的假绿）。归一化放在**服务入口**：所有
#: 调用方（MCP 工具 / 综合核验 / 管理端）都经过这里，一处修好全链路生效。
_ARTICLE_SPACING_RE = re.compile(r"第\s*([0-9０-９]+)\s*条")


def normalize_article_spacing(text: str) -> str:
    """把「第 N 条」里的空白去掉，只用于**核验前的抽取**，不改任何落库内容。"""
    return _ARTICLE_SPACING_RE.sub(r"第\1条", text)


def _is_weike_credential(credential: Any) -> bool:
    """判断凭证是否为威科先行账号（与 LegalResearchTaskService._is_weike_credential 同口径）。"""
    site_name = str(getattr(credential, "site_name", "") or "").strip().lower()
    url = str(getattr(credential, "url", "") or "").strip().lower()
    return (
        ("wkxx" in site_name)
        or (site_name == "wk")
        or ("weike" in site_name)
        or ("wkinfo" in site_name)
        or ("wkinfo.com.cn" in url)
    )


class LawVerificationService:
    """文档法规引用核查（基于威科先行私有 API）。"""

    def check_references(self, *, text: str, credential_id: int, user: Any) -> dict[str, Any]:
        """核查文档中的法规引用（同步阻塞，含 Playwright/HTTP IO，调用方自行调度线程）。

        Raises:
            ValidationException: text 为空 / 插件未安装 / 非威科凭证（HTTP 400）
            NotFoundError: 凭证不存在（HTTP 404）
            PermissionDenied: 凭证不属于当前律所（HTTP 403）
            ExternalServiceError: 登录失败 / 核查失败（HTTP 502）
        """
        stripped_text = normalize_article_spacing(str(text or "").strip())
        if not stripped_text:
            raise ValidationException("text 不能为空", code="TEXT_REQUIRED")

        # 检测插件是否可用（CI 类型检查环境无 plugins 子模块，用 getattr 动态获取
        # 避免 import 语句在有/无 plugins 两环境下互斥的 mypy 报错）
        import plugins as _plugins

        has_law_verification_plugin = getattr(_plugins, "has_law_verification_plugin", None)

        if not callable(has_law_verification_plugin):
            raise ValidationException("法规核查插件未安装", code="PLUGIN_NOT_INSTALLED")

        # 获取威科先行凭证
        from apps.core.security.secret_codec import SecretCodec
        from apps.organization.models import AccountCredential

        try:
            cred = AccountCredential.objects.select_related("lawyer").get(id=credential_id)
        except AccountCredential.DoesNotExist:
            raise NotFoundError(
                message=f"凭证 ID {credential_id} 不存在", code="CREDENTIAL_NOT_FOUND", errors={}
            ) from None

        # 安全审计 A-07 / 159-be-legal_research-1：凭证归属 fail-closed（NULL==NULL 不放行）
        from apps.legal_research.services.credential_resolver import ensure_credential_firm_access

        ensure_credential_firm_access(
            user=user,
            credential=cred,
            forbidden_message="无权限使用该账号凭证",
            forbidden_code="CREDENTIAL_FORBIDDEN",
        )

        # 安全审计 B199-87：显式传入的凭证也必须是威科账号，避免把其他平台
        # （法院/OA/邮箱）的账号密码 POST 到 wkinfo.com.cn 登录页。
        if not _is_weike_credential(cred):
            raise ValidationException("当前仅支持wkxx账号，请选择wkxx凭证")

        codec = SecretCodec()
        password = codec.try_decrypt(cred.password)

        # 建立威科先行会话
        from apps.legal_research.services.sources.weike.client import WeikeCaseClient

        from plugins.weike_api_private.adapter import PrivateWeikeApiAdapter  # isort: skip

        adapter = PrivateWeikeApiAdapter()
        client = WeikeCaseClient()

        try:
            session = adapter.open_http_session(
                client=client,
                username=cred.account,
                password=password,
                # 安全审计 E-13：login_url 强制 wkinfo 域白名单 + https，
                # 防止经凭证 url 字段把账号密码提交到任意站点。
                login_url=sanitize_weike_login_url(cred.url),
            )
        except Exception as e:
            raise ExternalServiceError(f"威科先行登录失败: {e}", code="WEIKE_LOGIN_FAILED") from e

        # 安全审计 B199-101：WeikeSession 持有 httpx.Client，异常/成功都要 close，
        # 否则每次请求泄漏一个连接池（与 executor.py / case_download_service.py 同写法）。
        try:
            # 定义回调函数
            def search_laws(law_name: str) -> list[dict[str, Any]]:
                # adapter 的返回类型随 plugins 子模块存在与否在 list[dict]/Any 间变化，
                # 显式构造结果让两种环境都通过类型检查
                results: list[dict[str, Any]] = list(adapter.search_laws_via_api(session=session, keyword=law_name))
                return results

            def fetch_article(doc_id: str, article_num: int) -> str | None:
                article: str | None = adapter.fetch_law_article_via_api(
                    session=session, doc_id=doc_id, article_num=article_num
                )
                return article

            # 执行核查
            from plugins.weike_api_private.law_verification import verify_references

            try:
                results = verify_references(stripped_text, search_laws_fn=search_laws, fetch_article_fn=fetch_article)
            except Exception as e:
                raise ExternalServiceError(f"核查失败: {e}", code="VERIFY_FAILED") from e

            return {
                "references": [
                    {
                        "law_name": r.get("law_name", ""),
                        "article_num": r.get("article_num"),
                        "status": r.get("status"),
                        "validity": r.get("validity"),
                        "article_text": r.get("article_text"),
                        "reference_text": r.get("reference_text"),
                        "similarity": r.get("similarity"),
                        "weike_url": r.get("weike_url"),
                    }
                    for r in results
                ],
                "total": len(results),
            }
        finally:
            session.close()

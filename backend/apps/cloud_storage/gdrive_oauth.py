"""Google Drive OAuth2 个人账号授权与 Token 管理（支持 Google One 5TB 空间）。

采用标准 OAuth 2.0 Authorization Code 网页回调流：
- 支持 ``drive.file``（最小权限，备份专用）与 ``drive``（完整读写，文件夹绑定专用）两种 scope；
- 使用 Django ``TimestampSigner`` 签名 ``state`` 参数，跨 worker / runserver 重启无状态；
- Access / Refresh Token 经 ``SecretCodec`` 加密落库，到期前 5 分钟自动静默刷新；
- 显式支持 ``gdrive_proxy_url``（留空时自动继承系统 ``HTTPS_PROXY``）。
"""

from __future__ import annotations

import logging
import urllib.parse
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from django.core.signing import BadSignature, SignatureExpired, TimestampSigner

logger = logging.getLogger(__name__)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
DEFAULT_GDRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"
_OAUTH_STATE_SALT = "cloud_storage.gdrive.oauth.v1"
_OAUTH_STATE_MAX_AGE = 600


@dataclass(frozen=True)
class GDriveTokenData:
    """一次 Google OAuth2 令牌交换或刷新得到的凭据快照。"""

    access_token: str
    refresh_token: str
    expires_at: datetime


def sign_oauth_state(account_id: int) -> str:
    """生成带时间戳签名的 OAuth state，防止 CSRF 并在回调时还原 account_id。"""
    signer = TimestampSigner(salt=_OAUTH_STATE_SALT)
    return signer.sign(str(int(account_id)))


def verify_oauth_state(state: str, *, max_age: int = _OAUTH_STATE_MAX_AGE) -> int:
    """验签 OAuth state 并返回 account_id。

    Raises:
        ValueError: state 缺失、过期或签名无效。
    """
    if not state:
        raise ValueError("缺少 OAuth state 参数")
    signer = TimestampSigner(salt=_OAUTH_STATE_SALT)
    try:
        raw = signer.unsign(state, max_age=max_age)
        return int(raw)
    except SignatureExpired as exc:
        raise ValueError("Google 授权链接已过期（超过 10 分钟），请重新点击「授权 Google Drive」") from exc
    except (BadSignature, ValueError) as exc:
        raise ValueError("无效的 OAuth state 签名，请从 Admin 页面重新发起授权") from exc


def resolve_gdrive_scope(account: Any) -> str:
    """读取账号配置的 OAuth scope，缺省回落 ``drive.file``。"""
    scope = str(getattr(account, "gdrive_oauth_scope", "") or "").strip()
    return scope or DEFAULT_GDRIVE_SCOPE


def resolve_proxy_url(account: Any) -> str | None:
    """读取账号显式配置的代理地址；未配置时返回 None（由 httpx 自动继承环境代理）。"""
    proxy = str(getattr(account, "gdrive_proxy_url", "") or "").strip()
    return proxy or None


def build_authorization_url(account: Any, *, redirect_uri: str, state: str) -> str:
    """构造 Google OAuth 2.0 授权跳转链接。"""
    client_id = str(getattr(account, "gdrive_client_id", "") or "").strip()
    client_secret = str(account.get_decrypted_gdrive_client_secret() or "").strip()
    if not client_id or not client_secret:
        raise ValueError("请先填写 OAuth Client ID 和 Client Secret 并保存，再点击授权")

    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": resolve_gdrive_scope(account),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    }
    return f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}"


def _post_token_endpoint(payload: dict[str, str], *, proxy_url: str | None) -> dict[str, Any]:
    """向 Google OAuth token 端点发请求并返回解析后的 JSON。"""
    with httpx.Client(proxy=proxy_url, timeout=30) as client:
        resp = client.post(GOOGLE_TOKEN_URL, data=payload)
    if resp.status_code >= 400:
        detail = _extract_oauth_error(resp)
        raise RuntimeError(f"Google OAuth 令牌请求失败（HTTP {resp.status_code}）：{detail}")
    data: dict[str, Any] = resp.json()
    if not isinstance(data, dict) or not data.get("access_token"):
        raise RuntimeError("Google OAuth 响应缺少 access_token")
    return data


def _extract_oauth_error(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return resp.text[:200] or "未知错误"
    if isinstance(body, dict):
        err = body.get("error", "")
        desc = body.get("error_description", "")
        return f"{err}: {desc}".strip(": ") or "未知错误"
    return str(body)[:200]


def save_gdrive_tokens(account: Any, token_data: GDriveTokenData) -> None:
    """加密保存 Google Drive OAuth2 令牌到账号记录。"""
    from apps.core.security.secret_codec import SecretCodec

    codec = SecretCodec()
    account.gdrive_access_token = codec.encrypt(token_data.access_token)
    if token_data.refresh_token:
        account.gdrive_refresh_token = codec.encrypt(token_data.refresh_token)
    account.gdrive_token_expires_at = token_data.expires_at
    account.save(
        update_fields=[
            "gdrive_access_token",
            "gdrive_refresh_token",
            "gdrive_token_expires_at",
            "updated_at",
        ]
    )


def exchange_code_for_tokens(account: Any, *, code: str, redirect_uri: str) -> GDriveTokenData:
    """用回调授权码换取 access_token + refresh_token 并加密落库。"""
    client_id = str(getattr(account, "gdrive_client_id", "") or "").strip()
    client_secret = str(account.get_decrypted_gdrive_client_secret() or "").strip()
    if not client_id or not client_secret:
        raise ValueError("账号缺少 OAuth Client ID 或 Client Secret")

    data = _post_token_endpoint(
        {
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        },
        proxy_url=resolve_proxy_url(account),
    )
    existing_refresh = str(account.get_decrypted_gdrive_refresh_token() or "")
    refresh_token = str(data.get("refresh_token") or existing_refresh)
    if not refresh_token:
        raise RuntimeError(
            "Google 未返回 refresh_token。请到 Google 账号安全设置中撤销本应用旧授权后，重新点击「授权 Google Drive」。"
        )
    expires_in = int(data.get("expires_in", 3600))
    token_data = GDriveTokenData(
        access_token=str(data["access_token"]),
        refresh_token=refresh_token,
        expires_at=datetime.now(UTC) + timedelta(seconds=expires_in),
    )
    save_gdrive_tokens(account, token_data)
    return token_data


class GDriveOAuthTokenManager:
    """管理 Google Drive OAuth2 令牌生命周期（自动刷新并回写数据库）。"""

    def __init__(self, account: Any) -> None:
        self._account = account

    def get_valid_token(self) -> str:
        """返回可用的 access_token；临近过期时自动用 refresh_token 刷新。"""
        token = str(self._account.get_decrypted_gdrive_access_token() or "")
        expires_at = getattr(self._account, "gdrive_token_expires_at", None)
        if token and expires_at and expires_at > datetime.now(UTC) + timedelta(minutes=5):
            return token

        refresh_token = str(self._account.get_decrypted_gdrive_refresh_token() or "")
        if not refresh_token:
            raise RuntimeError(
                "Google Drive 尚未完成 OAuth2 授权。请在 Admin 后台 -> 云存储账号 中点击「授权 Google Drive」。"
            )
        return self._refresh_token(refresh_token)

    def _refresh_token(self, refresh_token: str) -> str:
        client_id = str(getattr(self._account, "gdrive_client_id", "") or "").strip()
        client_secret = str(self._account.get_decrypted_gdrive_client_secret() or "").strip()
        if not client_id or not client_secret:
            raise RuntimeError("Google Drive 账号缺少 OAuth Client ID 或 Client Secret")

        try:
            data = _post_token_endpoint(
                {
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                },
                proxy_url=resolve_proxy_url(self._account),
            )
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            raise RuntimeError(
                "Google Drive 授权刷新失败（可能是 OAuth 仍处于 Testing 模式导致 7 天过期，或代理不可达）："
                f"{exc}。请确认 OAuth 应用已发布到 Production，并在 Admin 后台重新点击「授权 Google Drive」。"
            ) from exc

        expires_in = int(data.get("expires_in", 3600))
        token_data = GDriveTokenData(
            access_token=str(data["access_token"]),
            refresh_token=str(data.get("refresh_token") or refresh_token),
            expires_at=datetime.now(UTC) + timedelta(seconds=expires_in),
        )
        save_gdrive_tokens(self._account, token_data)
        return token_data.access_token

    def build_credentials(self) -> Any:
        """构造已刷新、可直接传给 ``GDriveProvider`` 的 ``google.oauth2.credentials.Credentials``。"""
        from google.oauth2.credentials import Credentials

        access_token = self.get_valid_token()
        refresh_token = str(self._account.get_decrypted_gdrive_refresh_token() or "")
        client_id = str(getattr(self._account, "gdrive_client_id", "") or "").strip()
        client_secret = str(self._account.get_decrypted_gdrive_client_secret() or "").strip()
        return Credentials(
            token=access_token,
            refresh_token=refresh_token,
            token_uri=GOOGLE_TOKEN_URL,
            client_id=client_id,
            client_secret=client_secret,
            scopes=[resolve_gdrive_scope(self._account)],
        )

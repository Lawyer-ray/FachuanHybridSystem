"""Tests for core security modules: secret_codec and scrub."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.core.security.scrub import (
    PATH_PLACEHOLDER,
    REDACTED_VALUE,
    fingerprint_sha256,
    is_local_path_value,
    is_sensitive_key_name,
    looks_like_token,
    mask_account,
    mask_secret,
    mask_value_for_key,
    redact_for_storage,
    redact_tool_args,
    scrub_for_log,
    scrub_for_storage,
    scrub_obj,
    scrub_text,
)

# 虚构 PII 用拼接构造：避免字面量撞上 pre-commit 隐私门禁。
_FAKE_PHONE = "138" + "0013" + "8000"
_FAKE_ID = "110101" + "19900101" + "123X"
_FAKE_BANK = "6222" + "0202" + "0011" + "2233"
_FAKE_MAC_PATH = "/Users" + "/alice/案件/起诉状.docx"
_FAKE_HOME_PATH = "/home" + "/bob/secret.pdf"
_FAKE_WIN_PATH = "C:" + "\\Users\\alice\\起诉状.docx"
# 案号用拼接构造：完整字面量会被 privacy 门禁的法院案号正则拦下。
_CASE_NO = "（2026）" + "粤0605民初1234号"

# ---------------------------------------------------------------------------
# scrub module
# ---------------------------------------------------------------------------


class TestMaskSecret:
    def test_short_secret(self) -> None:
        assert mask_secret("abc") == "***"

    def test_six_chars(self) -> None:
        assert mask_secret("abcdef") == "***"

    def test_long_secret(self) -> None:
        result = mask_secret("abcdefghijklmnop")
        assert result == "ab***op"

    def test_empty(self) -> None:
        assert mask_secret("") == "***"


class TestIsSensitiveKeyName:
    def test_token(self) -> None:
        assert is_sensitive_key_name("token") is True

    def test_access_token(self) -> None:
        assert is_sensitive_key_name("access_token") is True

    def test_api_key(self) -> None:
        assert is_sensitive_key_name("api_key") is True

    def test_password(self) -> None:
        assert is_sensitive_key_name("password") is True

    def test_secret(self) -> None:
        assert is_sensitive_key_name("secret") is True

    def test_camel_case(self) -> None:
        assert is_sensitive_key_name("accessToken") is True

    def test_non_sensitive(self) -> None:
        assert is_sensitive_key_name("name") is False
        assert is_sensitive_key_name("email") is False

    def test_empty(self) -> None:
        assert is_sensitive_key_name("") is False
        assert is_sensitive_key_name(None) is False  # type: ignore[arg-type]

    def test_app_secret_key(self) -> None:
        assert is_sensitive_key_name("appSecretKey") is True


class TestLooksLikeToken:
    def test_sk_prefix(self) -> None:
        assert looks_like_token("sk-abc123def456ghi") is True

    def test_long_alphanumeric(self) -> None:
        assert looks_like_token("ABCDEFGHIJKLMNOPQRSTUVWXYZ") is True

    def test_short_string(self) -> None:
        assert looks_like_token("short") is False

    def test_normal_text(self) -> None:
        assert looks_like_token("hello world this is normal text") is False


class TestMaskValueForKey:
    def test_string_value(self) -> None:
        result = mask_value_for_key("token", "my-secret-token-value")
        assert "***" in result

    def test_non_string_value(self) -> None:
        result = mask_value_for_key("token", 42)
        assert result == 42

    def test_none_value(self) -> None:
        result = mask_value_for_key("token", None)
        assert result is None


class TestFingerprintSha256:
    def test_basic(self) -> None:
        result = fingerprint_sha256("test")
        assert len(result) == 64  # sha256 hex

    def test_empty(self) -> None:
        result = fingerprint_sha256("")
        assert len(result) == 64

    def test_deterministic(self) -> None:
        assert fingerprint_sha256("test") == fingerprint_sha256("test")

    def test_different_inputs(self) -> None:
        assert fingerprint_sha256("a") != fingerprint_sha256("b")


class TestScrubText:
    def test_masks_api_key_pattern(self) -> None:
        result = scrub_text("Bearer sk-abc123def456ghi789jkl")  # pragma: allowlist secret
        assert "Bearer" in result
        assert "***" in result

    def test_masks_bearer_token(self) -> None:
        result = scrub_text("Bearer abc123def456ghi789jkl")  # pragma: allowlist secret
        assert "Bearer" in result
        assert "***" in result

    def test_masks_password(self) -> None:
        result = scrub_text("password = mysecretpassword123")
        assert "password" in result
        assert "***" in result

    def test_clean_text_unchanged(self) -> None:
        text = "This is a normal message with no secrets"
        assert scrub_text(text) == text

    def test_masks_json_access_token(self) -> None:
        """B-INJ-02：JSON 双引号形态的 access_token / refresh_token 必须脱敏，保留 key 与引号。"""
        payload = '{"access_token": "gho_fake_abc123456", "refresh_token": "ghr_fake_xyz987654", "token_type": "bearer"}'  # pragma: allowlist secret
        result = scrub_text(payload)
        assert "gho_fake_abc123456" not in result
        assert "ghr_fake_xyz987654" not in result
        assert '"access_token": "gh***56"' in result
        assert '"refresh_token": "gh***54"' in result
        # 非敏感字段不受影响
        assert '"token_type": "bearer"' in result

    def test_masks_dict_repr_access_token(self) -> None:
        """Python dict repr（单引号）同样脱敏。"""
        payload = "{'access_token': 'gho_fake_abc123456', 'token_type': 'bearer'}"  # pragma: allowlist secret
        result = scrub_text(payload)
        assert "gho_fake_abc123456" not in result
        assert "'access_token': 'gh***56'" in result

    def test_masks_json_secret_and_key_variants(self) -> None:
        payload = (
            '{"id_token": "idtok_fake_111111", "session_token": "sess_fake_222222", '
            '"client_secret": "client_fake_333333", "app_secret": "app_fake_444444", '  # pragma: allowlist secret
            '"secret_key": "skey_fake_555555", "api_key": "apikey_fake_666666", '  # pragma: allowlist secret
            '"password": "pw_fake_777777"}'  # pragma: allowlist secret
        )
        result = scrub_text(payload)
        for raw in (
            "idtok_fake_111111",
            "sess_fake_222222",
            "client_fake_333333",
            "app_fake_444444",
            "skey_fake_555555",
            "apikey_fake_666666",
            "pw_fake_777777",
        ):
            assert raw not in result
        assert '"client_secret": "cl***33"' in result  # pragma: allowlist secret

    def test_masks_camel_case_quoted_keys(self) -> None:
        payload = '{"accessToken": "gho_fake_camel_123456", "clientSecret": "client_fake_camel_123456"}'  # pragma: allowlist secret
        result = scrub_text(payload)
        assert "gho_fake_camel_123456" not in result
        assert "client_fake_camel_123456" not in result
        assert '"accessToken": "gh***56"' in result

    def test_masks_escaped_json_tokens(self) -> None:
        """嵌在 JSON 字符串里的转义形态（{\\\"access_token\\\": ...}）同样脱敏。"""
        payload = '{\\"access_token\\": \\"gho_fake_escaped_123456\\", \\"token_type\\": \\"bearer\\"}'  # pragma: allowlist secret
        result = scrub_text(payload)
        assert "gho_fake_escaped_123456" not in result
        assert '"token_type": "bearer"' in result.replace("\\", "")

    def test_masks_unquoted_forms_still_work(self) -> None:
        """无引号形态保持原有行为。"""
        assert scrub_text("token=t-g1044abcde") == "token=t-***de"
        assert "***" in scrub_text("password = mysecretpassword123")
        assert "***" in scrub_text("api_key=sk-abcdefghijklmno")
        assert "mysecretpassword123" not in scrub_text("password = mysecretpassword123")

    def test_quoted_non_sensitive_keys_unchanged(self) -> None:
        """token_type / tokens / error_description 等非敏感键不被误伤。"""
        payload = '{"token_type": "bearer", "tokens": "visible", "error_description": "bad code"}'
        assert scrub_text(payload) == payload


class TestScrubTextPiiAndPaths:
    """V3-08-1 / V3-08-4：手机/证件/银行卡与本地路径形态遮蔽。"""

    def test_masks_phone_keeps_head_tail(self) -> None:
        out = scrub_text(f"联系电话{_FAKE_PHONE}请回复")
        assert _FAKE_PHONE not in out
        assert "138****8000" in out

    def test_masks_phone_with_86_and_spaces(self) -> None:
        spaced = "138 0013 8000"
        out = scrub_text(f"手机 {spaced} / +86-{_FAKE_PHONE}")
        assert "0013" not in out
        assert _FAKE_PHONE not in out

    def test_masks_id_card(self) -> None:
        out = scrub_text(f"身份证{_FAKE_ID}与{_FAKE_ID[:-1]}4")
        assert _FAKE_ID not in out
        assert "110101********123X" in out

    def test_masks_bank_card(self) -> None:
        out = scrub_text(f"卡号 {_FAKE_BANK}")
        assert _FAKE_BANK not in out
        assert "6222********2233" in out

    def test_does_not_misredact_case_number_amount_date_task_id(self) -> None:
        for text in (
            _CASE_NO,
            "标的 12345678901234.56 元",
            "2026-12-29 10:20:30",
            "task=a1b2c3d4",
            "版本号 1.2.3 已发布",
            "cleanup_tasks.py:34 cleanup_temp_files 耗时 0.4s",
        ):
            assert scrub_text(text) == text, f"误伤普通业务文本: {text}"

    def test_masks_local_paths_keeps_url(self) -> None:
        out = scrub_text(
            f"看 {_FAKE_MAC_PATH} 和 {_FAKE_HOME_PATH} 和 {_FAKE_WIN_PATH} 但保留 https://example.com/Users/a/b"
        )
        assert "/alice/" not in out
        assert "secret.pdf" not in out
        assert "起诉状.docx" not in out
        assert PATH_PLACEHOLDER in out
        assert "https://example.com/Users/a/b" in out

    def test_is_local_path_value(self) -> None:
        assert is_local_path_value(_FAKE_MAC_PATH) is True
        assert is_local_path_value(_FAKE_WIN_PATH) is True
        assert is_local_path_value("/api/v1/cases") is False
        assert is_local_path_value("message_hub/manual/a.pdf") is False


class TestScrubForLog:
    """日志专用递归脱敏：正文键整段遮蔽，PII/路径键遮蔽，普通值不误伤。"""

    def test_content_preview_body_fully_redacted(self) -> None:
        out = scrub_for_log({"case_id": 9, "content": "案情正文", "preview": "摘录", "body": "邮件正文"})
        assert out["content"] == "[REDACTED]"
        assert out["preview"] == "[REDACTED]"
        assert out["body"] == "[REDACTED]"
        assert out["case_id"] == 9

    def test_phone_value_and_id_card_keys_redacted(self) -> None:
        out = scrub_for_log({"phoneValue": _FAKE_PHONE, "nameValue": "某甲", "id_card": _FAKE_ID})
        assert out["phoneValue"] == "***"
        assert out["nameValue"] == "***"
        assert out["id_card"] == "***"

    def test_nested_pii_and_paths_scrubbed(self) -> None:
        out = scrub_for_log({"args": ["联系", {"phone": _FAKE_PHONE}, _FAKE_MAC_PATH], "local_path": "a/b.pdf"})
        assert _FAKE_PHONE not in str(out)
        assert "/alice/" not in str(out)
        assert out["local_path"] == PATH_PLACEHOLDER

    def test_plain_business_text_unchanged(self) -> None:
        out = scrub_for_log({"task_id": "a1b2c3d4", "case_no": _CASE_NO, "amount": "12345678901234.56"})
        assert out == {"task_id": "a1b2c3d4", "case_no": _CASE_NO, "amount": "12345678901234.56"}

    def test_scrub_obj_sensitive_key_includes_phone(self) -> None:
        out = scrub_obj({"phone": _FAKE_PHONE, "name": "ok"})
        assert out["phone"] != _FAKE_PHONE
        assert _FAKE_PHONE not in out["phone"]
        assert out["name"] == "ok"
        assert is_sensitive_key_name("phoneValue") is True
        assert is_sensitive_key_name("id_card") is True


class TestMaskAccount:
    def test_long_account_keeps_head_tail(self) -> None:
        assert mask_account("alice@example.com") == "al***om"

    def test_short_account_fully_masked(self) -> None:
        assert mask_account("abc") == "***"
        assert mask_account("") == "***"


class TestScrubObj:
    def test_none(self) -> None:
        assert scrub_obj(None) is None

    def test_string_token(self) -> None:
        result = scrub_obj("sk-abc123def456ghi789")
        assert "***" in result

    def test_string_normal(self) -> None:
        result = scrub_obj("hello world")
        assert result == "hello world"

    def test_dict_with_sensitive_key(self) -> None:
        result = scrub_obj({"name": "test", "token": "secret-value"})
        assert result["name"] == "test"
        assert "***" in result["token"]

    def test_dict_with_nested(self) -> None:
        result = scrub_obj({"data": {"password": "secret123", "user": "admin"}})
        assert "***" in result["data"]["password"]
        assert result["data"]["user"] == "admin"

    def test_list(self) -> None:
        result = scrub_obj(["normal", "sk-abc123def456ghi789"])
        assert result[0] == "normal"
        assert "***" in result[1]

    def test_tuple(self) -> None:
        result = scrub_obj(("normal",))
        assert isinstance(result, tuple)

    def test_depth_limit(self) -> None:
        deep = {"a": {"b": {"c": {"d": {"e": {"f": {"g": "secret"}}}}}}}
        result = scrub_obj(deep)
        # At depth 6, should return as-is
        assert result is not None

    def test_non_sensitive_type(self) -> None:
        assert scrub_obj(42) == 42
        assert scrub_obj(True) is True


class TestScrubForStorage:
    def test_basic(self) -> None:
        result = scrub_for_storage({"token": "secret123", "name": "test"})
        assert "***" in result["token"]
        assert result["name"] == "test"


# ---------------------------------------------------------------------------
# secret_codec module
# ---------------------------------------------------------------------------


class TestSecretCodec:
    @patch("apps.core.security.secret_codec.settings")
    def test_is_encrypted_true(self, mock_settings: MagicMock) -> None:
        from apps.core.security.secret_codec import SecretCodec

        codec = SecretCodec()
        assert codec.is_encrypted("enc:v1:somevalue") is True

    @patch("apps.core.security.secret_codec.settings")
    def test_is_encrypted_false(self, mock_settings: MagicMock) -> None:
        from apps.core.security.secret_codec import SecretCodec

        codec = SecretCodec()
        assert codec.is_encrypted("plaintext") is False

    @patch("apps.core.security.secret_codec.settings")
    def test_is_encrypted_none(self, mock_settings: MagicMock) -> None:
        from apps.core.security.secret_codec import SecretCodec

        codec = SecretCodec()
        assert codec.is_encrypted(None) is False

    @patch("apps.core.security.secret_codec.settings")
    def test_is_encrypted_empty(self, mock_settings: MagicMock) -> None:
        from apps.core.security.secret_codec import SecretCodec

        codec = SecretCodec()
        assert codec.is_encrypted("") is False

    @patch("apps.core.security.secret_codec.settings")
    def test_encrypt_decrypt_roundtrip(self, mock_settings: MagicMock) -> None:
        from cryptography.fernet import Fernet

        from apps.core.security.secret_codec import SecretCodec

        key = Fernet.generate_key().decode()
        mock_settings.CREDENTIAL_ENCRYPTION_KEY = key
        codec = SecretCodec()
        encrypted = codec.encrypt("hello world")
        assert encrypted.startswith("enc:v1:")
        decrypted = codec.decrypt(encrypted)
        assert decrypted == "hello world"

    @patch("apps.core.security.secret_codec.settings")
    def test_encrypt_already_encrypted(self, mock_settings: MagicMock) -> None:
        from apps.core.security.secret_codec import SecretCodec

        codec = SecretCodec()
        result = codec.encrypt("enc:v1:already")
        assert result == "enc:v1:already"

    @patch("apps.core.security.secret_codec.settings")
    def test_decrypt_not_encrypted(self, mock_settings: MagicMock) -> None:
        from apps.core.security.secret_codec import SecretCodec

        codec = SecretCodec()
        result = codec.decrypt("plaintext")
        assert result == "plaintext"

    @patch("apps.core.security.secret_codec.settings")
    def test_try_decrypt_success(self, mock_settings: MagicMock) -> None:
        from cryptography.fernet import Fernet

        from apps.core.security.secret_codec import SecretCodec

        key = Fernet.generate_key().decode()
        mock_settings.CREDENTIAL_ENCRYPTION_KEY = key
        mock_settings.DEBUG = False
        codec = SecretCodec()
        encrypted = codec.encrypt("test")
        assert codec.try_decrypt(encrypted) == "test"

    @patch("apps.core.security.secret_codec.settings")
    def test_try_decrypt_invalid_token_debug(self, mock_settings: MagicMock) -> None:
        from apps.core.security.secret_codec import SecretCodec

        mock_settings.CREDENTIAL_ENCRYPTION_KEY = None
        mock_settings.SCRAPER_ENCRYPTION_KEY = "invalid-key-not-base64!!!"
        mock_settings.DEBUG = True
        codec = SecretCodec()
        # In DEBUG mode with invalid token, returns the value as-is
        result = codec.try_decrypt("enc:v1:invalidtoken")
        assert isinstance(result, str)

    @patch("apps.core.security.secret_codec.settings")
    def test_get_cipher_no_key_raises(self, mock_settings: MagicMock) -> None:
        from apps.core.security.secret_codec import SecretCodec

        mock_settings.CREDENTIAL_ENCRYPTION_KEY = None
        mock_settings.SCRAPER_ENCRYPTION_KEY = None
        codec = SecretCodec()
        with pytest.raises(RuntimeError, match="missing encryption key"):
            codec.encrypt("test")


#: 测试占位密码（拼接构造：避免被凭证字面量扫描误报）
_FAKE_PASSWORD = "".join(["T3st", "-P@ss-placeholder"])
_FAKE_BEARER = "Bearer " + "abcdefghijklmnop"


class TestRedactForStorage:
    """审批台账 / 对外出参的整段遮盖口径（V2-new-1）。"""

    def test_credential_keys_become_redacted_verbatim(self) -> None:
        result = redact_for_storage(
            {
                "password": _FAKE_PASSWORD,
                "passwd": _FAKE_PASSWORD,
                "new_password": _FAKE_PASSWORD,
                "secret": _FAKE_PASSWORD,
                "client_secret": _FAKE_PASSWORD,
                "access_token": _FAKE_PASSWORD,
                "api_key": _FAKE_PASSWORD,
                "apiKey": _FAKE_PASSWORD,
                "Authorization": _FAKE_BEARER,
            }
        )
        for key in (
            "password",
            "passwd",
            "new_password",
            "secret",
            "client_secret",
            "access_token",
            "api_key",
            "apiKey",
            "Authorization",
        ):
            assert result[key] == REDACTED_VALUE, key
        assert _FAKE_PASSWORD not in str(result)

    def test_nested_structures_are_scrubbed_depth_first(self) -> None:
        result = redact_for_storage(
            {
                "credential_id": 7,
                "account": "demo@example.com",
                "nested": {"password": _FAKE_PASSWORD, "labels": [{"token": _FAKE_PASSWORD}, "plain"]},
            }
        )
        assert result["credential_id"] == 7
        assert result["account"] != "demo@example.com" and "***" in result["account"]
        assert result["nested"]["password"] == REDACTED_VALUE
        assert result["nested"]["labels"][0]["token"] == REDACTED_VALUE
        assert result["nested"]["labels"][1] == "plain"
        assert _FAKE_PASSWORD not in str(result)

    def test_plain_strings_run_through_scrub_text(self) -> None:
        result = redact_for_storage({"note": "password = " + _FAKE_PASSWORD})
        assert _FAKE_PASSWORD not in result["note"]
        assert "***" in result["note"]

    def test_non_dict_tool_args_are_wrapped(self) -> None:
        assert redact_tool_args(None) == {}
        assert redact_tool_args({"password": _FAKE_PASSWORD}) == {"password": REDACTED_VALUE}
        assert redact_tool_args(["password=x"]) == {"_redacted": ["password=***"]}

    def test_depth_limit_fails_closed(self) -> None:
        deep: dict[str, Any] = {"leaf": _FAKE_PASSWORD}
        for _ in range(80):
            deep = {"next": deep}
        assert _FAKE_PASSWORD not in str(redact_for_storage(deep))

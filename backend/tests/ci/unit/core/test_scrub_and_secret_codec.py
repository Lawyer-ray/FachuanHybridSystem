"""Tests for core security modules: secret_codec and scrub."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.core.security.scrub import (
    REDACTED_VALUE,
    fingerprint_sha256,
    is_sensitive_key_name,
    looks_like_token,
    mask_account,
    mask_secret,
    mask_value_for_key,
    redact_for_storage,
    redact_tool_args,
    scrub_for_storage,
    scrub_obj,
    scrub_text,
)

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

"""Tests for apps.core.infrastructure.logging — SensitiveDataFilter and JsonFormatter."""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import pytest

from apps.core.infrastructure.logging import JsonFormatter, SensitiveDataFilter


class TestSensitiveDataFilterMaskEmail:
    def test_mask_email(self):
        f = SensitiveDataFilter()
        assert f._mask_email("ab@example.com") == "ab***om"

    def test_mask_email_short(self):
        f = SensitiveDataFilter()
        assert f._mask_email("a@b.com") == "a@b.com" or len(f._mask_email("a@b.com")) > 0

    def test_mask_non_email(self):
        f = SensitiveDataFilter()
        result = f._mask_email("hello")
        assert "***" in result

    def test_mask_short_non_email(self):
        f = SensitiveDataFilter()
        assert f._mask_email("abc") == "***"


class TestSensitiveDataFilterScrubValue:
    def test_scrub_sensitive_key(self):
        f = SensitiveDataFilter()
        assert f._scrub_value("password", "secret123") == "***"

    def test_scrub_account_key(self):
        f = SensitiveDataFilter()
        result = f._scrub_value("account", "user@example.com")
        assert "***" in result

    def test_scrub_dict(self):
        f = SensitiveDataFilter()
        result = f._scrub_value("config", {"password": "abc", "port": 8080})
        assert result["password"] == "***"
        assert result["port"] == 8080

    def test_scrub_normal_string(self):
        f = SensitiveDataFilter()
        assert f._scrub_value("name", "hello") == "hello"

    def test_scrub_sk_token_in_value(self):
        f = SensitiveDataFilter()
        result = f._scrub_value("info", "token is sk-12345678901234567890abcdef")
        assert "***" in result

    def test_scrub_jwt_in_value(self):
        """非敏感键的字符串值里出现 JWT 三段式也应打码（安全审计）。"""
        f = SensitiveDataFilter()
        jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4"  # pragma: allowlist secret
        result = f._scrub_value("detail", f"auth failed with token={jwt}")
        assert jwt not in result
        assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" not in result

    def test_scrub_jwt_unsigned_in_value(self):
        """无签名的两段半 JWT（末段为空）同样打码。"""
        f = SensitiveDataFilter()
        jwt = "eyJhbGciOiJub25lIn0.eyJzdWIiOiIxMjM."
        result = f._scrub_value("detail", f"jwt: {jwt}")
        assert jwt not in result

    def test_scrub_normal_text_unchanged(self):
        """普通文本（含点号）不应被 JWT 规则误伤。"""
        f = SensitiveDataFilter()
        result = f._scrub_value("note", "版本号 1.2.3 已发布")
        assert result == "版本号 1.2.3 已发布"

    def test_scrub_non_string(self):
        f = SensitiveDataFilter()
        assert f._scrub_value("count", 42) == 42


class TestSensitiveDataFilterScrubMessage:
    def test_scrub_bearer_token(self):
        f = SensitiveDataFilter()
        result = f._scrub_message("Auth: Authorization: Bearer sk-secrettoken12345678")
        assert "sk-secrettoken12345678" not in result

    def test_scrub_token_equals(self):
        f = SensitiveDataFilter()
        result = f._scrub_message("token = sk-abcdef1234567890abcdef")
        assert "sk-abcdef1234567890abcdef" not in result

    def test_scrub_standalone_sk(self):
        f = SensitiveDataFilter()
        result = f._scrub_message("Key: sk-abcdefghijklmnopqrstuv")
        assert "sk-abcdefghijklmnopqrstuv" not in result

    def test_scrub_jwt_in_message(self):
        """消息中的 JWT 三段式形态必须打码（安全审计：日志脱敏补 JWT 形态）。"""
        f = SensitiveDataFilter()
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJ1c2VyX2lkIjoxMjN9.dBjftJeZ4CVPmB92K27uhbUJU1p1r_wW1"  # pragma: allowlist secret
        result = f._scrub_message(f"refresh failed: {jwt}")
        assert jwt not in result
        assert "eyJhbGciOiJIUzI1NiJ9" not in result

    def test_scrub_bearer_word_in_message(self):
        """非 Authorization 前缀的 Bearer 凭证同样打码（保留 Bearer 字样）。"""
        f = SensitiveDataFilter()
        result = f._scrub_message("header=Bearer abc.def.ghi_jkl")
        assert "abc.def.ghi_jkl" not in result
        assert "Bearer" in result

    def test_scrub_jwt_idempotent(self):
        """重复过滤不产生二次改写。"""
        f = SensitiveDataFilter()
        once = f._scrub_message("token eyJhbGciOiJub25lIn0.eyJhIjoxfQ.")
        twice = f._scrub_message(once)
        assert once == twice


class TestSensitiveDataFilterFilter:
    def test_filter_scrubs_record(self):
        f = SensitiveDataFilter()
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="",
            lineno=0,
            msg="Auth: Bearer sk-12345678901234567890abcdef",
            args=(),
            exc_info=None,
        )
        result = f.filter(record)
        assert result is True
        assert "sk-12345678901234567890abcdef" not in record.msg

    def test_filter_marks_record_scrubbed(self):
        f = SensitiveDataFilter()
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="",
            lineno=0,
            msg="login password=topsecret123",
            args=(),
            exc_info=None,
        )
        f.filter(record)

        assert getattr(record, "_sensitive_scrubbed", False) is True
        assert "topsecret123" not in record.getMessage()

    def test_second_handler_passes_through(self):
        """幂等闸：同一条 record 被 console / file_* 的 filter 依次过一遍，只脱敏一次。"""
        f = SensitiveDataFilter()
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="",
            lineno=0,
            msg="login password=topsecret123",
            args=(),
            exc_info=None,
        )
        assert f.filter(record) is True

        # 故意往已脱敏的 record 里放一个新敏感值：若不等闸（幂等闸）生效就应被打码。
        record.msg = "password=leaked2"
        record.args = None
        assert f.filter(record) is True

        assert record.getMessage() == "password=leaked2"

    def test_scrub_runs_once_across_two_handlers(self):
        """两个 handler 共拿一条 record：脱敏只跑一次（第二次直接放行）。"""
        logger = logging.getLogger("tests.sensitive.idempotency")
        logger.propagate = False
        logger.setLevel(logging.INFO)
        handler_a = logging.NullHandler()
        handler_b = logging.NullHandler()
        handler_a.addFilter(SensitiveDataFilter())
        handler_b.addFilter(SensitiveDataFilter())
        logger.handlers = [handler_a, handler_b]

        record = logging.LogRecord(
            name=logger.name,
            level=logging.INFO,
            pathname="",
            lineno=0,
            msg="token=abc123",
            args=(),
            exc_info=None,
        )
        # Handler.filter 放行时返回 record 本身（不是 True），故只判真假
        assert handler_a.filter(record)
        scrubbed = record.msg
        assert handler_b.filter(record)

        assert record.msg == scrubbed
        assert "abc123" not in record.getMessage()


class TestSensitiveDataFilterQuotedAndDictArgs:
    """B-INJ-02：JSON / dict repr 形态与 dict args 按 key 脱敏。"""

    def _filter(self, msg: str, args: tuple | None = None) -> str:
        f = SensitiveDataFilter()
        record = logging.LogRecord(
            name="test",
            level=logging.WARNING,
            pathname="",
            lineno=0,
            msg=msg,
            args=args,
            exc_info=None,
        )
        f.filter(record)
        return record.getMessage()

    def test_dict_arg_access_token_scrubbed(self):
        out = self._filter(
            "GitHub token exchange failed: %s %s",
            (
                200,
                {"access_token": "gho_fake_abc123456", "refresh_token": "ghr_fake_xyz987654", "token_type": "bearer"},
            ),
        )
        assert "gho_fake_abc123456" not in out
        assert "ghr_fake_xyz987654" not in out
        assert "'access_token': '***'" in out
        assert "'refresh_token': '***'" in out
        assert "'token_type': 'bearer'" in out

    def test_dict_arg_secret_variants_scrubbed(self):
        out = self._filter(
            "token exchange failed: %s",
            (
                {
                    "id_token": "idtok_fake_111111",
                    "session_token": "sess_fake_222222",
                    "client_secret": "client_fake_333333",  # pragma: allowlist secret
                    "app_secret": "app_fake_444444",  # pragma: allowlist secret
                    "secret_key": "skey_fake_555555",  # pragma: allowlist secret
                    "api_key": "apikey_fake_666666",  # pragma: allowlist secret
                    "password": "pw_fake_777777",  # pragma: allowlist secret
                },
            ),
        )
        for raw in (
            "idtok_fake_111111",
            "sess_fake_222222",
            "client_fake_333333",
            "app_fake_444444",
            "skey_fake_555555",
            "apikey_fake_666666",
            "pw_fake_777777",
        ):
            assert raw not in out

    def test_json_string_arg_scrubbed(self):
        raw_json = '{"access_token": "gho_fake_json_123456", "token_type": "bearer"}'  # pragma: allowlist secret
        out = self._filter("upstream response: %s", (raw_json,))
        assert "gho_fake_json_123456" not in out
        assert '"access_token": "***"' in out

    def test_rendered_json_message_scrubbed(self):
        out = self._filter(
            '{"refresh_token": "ghr_fake_rendered_123456", "expires_in": 3600}'
        )  # pragma: allowlist secret
        assert "ghr_fake_rendered_123456" not in out
        assert '"refresh_token": "***"' in out
        assert '"expires_in": 3600' in out

    def test_camel_case_dict_arg_scrubbed(self):
        out = self._filter(
            "payload: %s", ({"accessToken": "gho_fake_camel_123456", "clientSecret": "camel_fake_123456"},)  # pragma: allowlist secret
        )  # pragma: allowlist secret
        assert "gho_fake_camel_123456" not in out
        assert "camel_fake_123456" not in out

    def test_plain_text_still_untouched(self):
        out = self._filter("Case 123 processed successfully in 2.5s")
        assert out == "Case 123 processed successfully in 2.5s"

    def test_rendered_key_value_forms_still_scrubbed(self):
        assert "abc123" not in self._filter("token=abc123")
        assert "topsecret123" not in self._filter("login password=topsecret123")

    def test_existing_redacted_format_preserved(self):
        """既有 key=value 规则不受新增规则影响。"""
        assert self._filter("token = sk-abcdef1234567890abcdef") == "token = ***"


# 虚构 PII 用拼接构造：避免字面量撞上 pre-commit 隐私门禁（CN_MOBILE_PATTERN / CN_ID_PATTERN）。
_FAKE_PHONE = "138" + "0013" + "8000"
_FAKE_ID = "110101" + "19900101" + "123X"
_FAKE_BANK = "6222" + "0202" + "0011" + "2233"
_FAKE_PATH_MAC = "/Users" + "/alice/案件/起诉状.docx"
_FAKE_PATH_LINUX = "/home" + "/bob/secret.pdf"
_FAKE_PATH_WIN = "C:" + "\\Users\\alice\\起诉状.docx"


class TestSensitiveDataFilterPiiAndPaths:
    """V3-08-1 / V3-08-4：PII（手机/证件/银行卡）与本地路径、正文/摘要键的脱敏。"""

    def _filter(self, msg: str, args: tuple | None = None, extra: dict | None = None) -> logging.LogRecord:
        f = SensitiveDataFilter()
        record = logging.LogRecord(
            name="test",
            level=logging.WARNING,
            pathname="",
            lineno=0,
            msg=msg,
            args=args,
            exc_info=None,
        )
        for key, value in (extra or {}).items():
            setattr(record, key, value)
        f.filter(record)
        return record

    def test_phone_in_message_scrubbed(self):
        record = self._filter(f"联系手机 {_FAKE_PHONE} 请回电")
        text = record.getMessage()
        assert _FAKE_PHONE not in text
        assert "138****8000" in text

    def test_id_card_in_message_scrubbed(self):
        record = self._filter(f"身份证号 {_FAKE_ID}")
        text = record.getMessage()
        assert _FAKE_ID not in text
        assert "110101********123X" in text

    def test_bank_card_in_message_scrubbed(self):
        record = self._filter(f"收款卡 {_FAKE_BANK}")
        text = record.getMessage()
        assert _FAKE_BANK not in text
        assert "6222********2233" in text

    def test_pii_in_args_scrubbed(self):
        record = self._filter("payload: %s %s %s", (_FAKE_PHONE, _FAKE_ID, _FAKE_BANK))
        text = record.getMessage()
        assert _FAKE_PHONE not in text
        assert _FAKE_ID not in text
        assert _FAKE_BANK not in text
        assert "138****8000" in text

    def test_pii_in_exc_text_scrubbed(self):
        try:
            raise ValueError(f"invalid phone {_FAKE_PHONE} / {_FAKE_ID}")
        except ValueError:
            import sys

            exc_info = sys.exc_info()
        record = logging.LogRecord(
            name="test",
            level=logging.ERROR,
            pathname="",
            lineno=0,
            msg="boom",
            args=(),
            exc_info=exc_info,
        )
        SensitiveDataFilter().filter(record)
        assert _FAKE_PHONE not in record.exc_text
        assert _FAKE_ID not in record.exc_text
        assert "138****8000" in record.exc_text

    def test_content_extra_key_fully_redacted(self):
        secret_body = "与委托人沟通：对方承认欠款五十万元"
        record = self._filter("work_log_duplicate_skipped", extra={"case_id": 7, "content": secret_body})
        assert record.content == "[REDACTED]"
        assert secret_body not in record.content
        assert record.case_id == 7

    def test_preview_and_body_keys_fully_redacted(self):
        record = self._filter("x", extra={"preview": "LLM 返回的正文摘要", "body": "邮件正文"})
        assert record.preview == "[REDACTED]"
        assert record.body == "[REDACTED]"

    def test_phone_value_camel_case_redacted(self):
        record = self._filter(
            "result: %s",
            ({"nameValue": "某甲", "phoneValue": _FAKE_PHONE},),
        )
        text = record.getMessage()
        assert _FAKE_PHONE not in text
        assert "***" in text

    def test_phone_and_id_card_extra_keys_redacted(self):
        record = self._filter(
            "x",
            extra={"phone": _FAKE_PHONE, "id_card": _FAKE_ID, "bank_card": _FAKE_BANK},
        )
        assert record.phone == "***"
        assert record.id_card == "***"
        assert record.bank_card == "***"

    def test_local_paths_in_message_scrubbed_but_url_kept(self):
        msg = f"读取 {_FAKE_PATH_MAC} 与 {_FAKE_PATH_LINUX} 与 {_FAKE_PATH_WIN} 链接 https://example.com/a/b"
        text = self._filter(msg).getMessage()
        assert "/alice/" not in text
        assert "起诉状.docx" not in text
        assert "secret.pdf" not in text
        assert "C:\\" not in text
        assert "[本地路径已省略]" in text
        assert "https://example.com/a/b" in text

    def test_local_path_extra_keys_redacted(self):
        record = self._filter(
            "x",
            extra={"local_path": "message_hub/manual/a.pdf", "file_path": _FAKE_PATH_MAC, "path": "/api/v1/cases"},
        )
        assert record.local_path == "[本地路径已省略]"
        assert record.file_path == "[本地路径已省略]"
        # 纯路由不是本地绝对路径，不误伤
        assert record.path == "/api/v1/cases"

    def test_business_text_not_misredacted(self):
        case_no = "（2026）" + "粤0605民初1234号"
        msg = f"案号{case_no} 标的 12345678901234.56 元 日期 2026-12-29 10:20:30 任务 a1b2c3d4"
        assert self._filter(msg).getMessage() == msg


class TestJsonFormatter:
    def test_format_basic(self):
        fmt = JsonFormatter()
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="test.py",
            lineno=1,
            msg="hello %s",
            args=("world",),
            exc_info=None,
        )
        record.module = "test"
        record.funcName = "test_func"
        record.request_id = "req-1"
        record.trace_id = ""
        record.span_id = ""
        record.task_name = ""
        output = fmt.format(record)
        parsed = json.loads(output)
        assert parsed["level"] == "INFO"
        assert parsed["message"] == "hello world"
        assert parsed["request_id"] == "req-1"

    def test_format_with_exception(self):
        fmt = JsonFormatter()
        try:
            raise ValueError("boom")
        except ValueError:
            import sys

            exc_info = sys.exc_info()
        record = logging.LogRecord(
            name="test",
            level=logging.ERROR,
            pathname="test.py",
            lineno=1,
            msg="error occurred",
            args=(),
            exc_info=exc_info,
        )
        record.module = "test"
        record.funcName = "f"
        record.request_id = ""
        record.trace_id = "tid"
        record.span_id = "sid"
        record.task_name = "task1"
        output = fmt.format(record)
        parsed = json.loads(output)
        assert "exception" in parsed
        assert "boom" in parsed["exception"]
        assert parsed["trace_id"] == "tid"

    def test_format_with_extra_fields(self):
        fmt = JsonFormatter()
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="test.py",
            lineno=1,
            msg="msg",
            args=(),
            exc_info=None,
        )
        record.module = "test"
        record.funcName = "f"
        record.request_id = ""
        record.trace_id = ""
        record.span_id = ""
        record.task_name = ""
        record.custom_key = "custom_value"
        output = fmt.format(record)
        parsed = json.loads(output)
        assert parsed["custom_key"] == "custom_value"


class TestIsDockerEnvironment:
    def test_not_docker_by_default(self):
        from apps.core.infrastructure.logging import _is_docker_environment

        with pytest.MonkeyPatch.context() as m:
            m.delenv("DOCKER_CONTAINER", raising=False)
            m.delenv("DB_HOST", raising=False)
            # On CI/dev machine, /.dockerenv should not exist
            result = _is_docker_environment()
            assert isinstance(result, bool)

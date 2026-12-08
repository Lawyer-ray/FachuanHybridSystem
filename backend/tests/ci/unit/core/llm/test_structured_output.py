"""受控输出:结构化解析/校验与面向模型的重试原语单元测试。"""

from __future__ import annotations

from typing import Literal

import pytest
from pydantic import BaseModel, Field

from apps.core.llm.structured_output import (
    StructuredValidationError,
    aretry_structured,
    parse_json_content,
    parse_model_content,
    retry_structured,
)


class _Demo(BaseModel):
    name: str = Field(description="名字")
    kind: Literal["a", "b"] = Field(description="类型")


class TestStructuredValidationError:
    def test_is_valueerror_subclass(self):
        err = StructuredValidationError("boom", raw_text="x")
        assert isinstance(err, ValueError)  # 兼容既有 except ValueError 调用方

    def test_feedback_message_with_errors(self):
        err = StructuredValidationError(
            "invalid",
            raw_text='{"name": 1}',
            errors=[{"loc": ("name",), "msg": "Input should be a valid string"}],
        )
        msg = err.feedback_message
        assert "name" in msg
        assert "Input should be a valid string" in msg
        assert '{"name"' in msg  # 原始片段被回注

    def test_feedback_message_with_error_map(self):
        err = StructuredValidationError("no json", raw_text="hello", error_map={"parse": "no valid JSON"})
        assert "no valid JSON" in err.feedback_message


class TestParseModelContent:
    def test_valid(self):
        model = parse_model_content('{"name": "x", "kind": "a"}', _Demo)
        assert model.name == "x"

    def test_invalid_json_raises_structured(self):
        with pytest.raises(StructuredValidationError) as exc:
            parse_model_content("not json at all", _Demo)
        assert exc.value.error_map["parse"]

    def test_schema_violation_carries_errors(self):
        with pytest.raises(StructuredValidationError) as exc:
            parse_model_content('{"name": 1, "kind": "a"}', _Demo)
        assert exc.value.errors
        assert any(error["loc"][0] == "name" for error in exc.value.errors)


class TestRetryStructured:
    def test_retry_succeeds_and_feeds_error_back(self):
        calls = []

        def responder(last_err):
            calls.append(None if last_err is None else last_err.feedback_message)
            if last_err is not None:
                return '{"name": "fixed", "kind": "a"}'
            return "garbage"

        model = retry_structured(model_cls=_Demo, responder=responder, max_attempts=2)
        assert model.name == "fixed"
        assert len(calls) == 2
        assert calls[0] is None
        assert "上次输出未通过校验" in str(calls[1])

    def test_retry_exhausted_raises(self):
        def responder(last_err):
            return "still garbage"

        with pytest.raises(StructuredValidationError):
            retry_structured(model_cls=_Demo, responder=responder, max_attempts=3)

    def test_max_attempts_validation(self):
        def responder(last_err):
            return "x"

        with pytest.raises(ValueError):
            retry_structured(model_cls=_Demo, responder=responder, max_attempts=0)

    @pytest.mark.asyncio
    async def test_aretry_structured(self):
        async def responder(last_err):
            if last_err is not None:
                return '{"name": "ok", "kind": "b"}'
            return "???"

        model = await aretry_structured(model_cls=_Demo, responder=responder, max_attempts=2)
        assert model.name == "ok"
        assert model.kind == "b"


class TestJsonRepairSalvage:
    """语法级坏 JSON 的本地修复层：只在严格解析全败、且括号平衡时才兜底。

    设计约束（不要放宽）：**截断的响应一律不许修**。修截断等于替模型编造缺失字段，
    会把「这次调用失败」悄悄变成「一条看似合法的记录」。
    """

    def test_trailing_comma_is_repaired(self):
        parsed = parse_json_content('{"name": "张三", "kind": "a",}')
        assert parsed == {"name": "张三", "kind": "a"}

    def test_single_quotes_and_unquoted_key_are_repaired(self):
        parsed = parse_json_content("{name: '张三', kind: 'b'}")
        assert parsed == {"name": "张三", "kind": "b"}

    def test_python_literals_are_repaired(self):
        parsed = parse_json_content('{"name": "张三", "kind": "a", "ok": True}')
        assert parsed["ok"] is True

    def test_prose_around_balanced_object_is_repaired(self):
        parsed = parse_json_content('好的，结果如下：{"name": "张三", "kind": "a",} 希望有帮助')
        assert parsed == {"name": "张三", "kind": "a"}

    @pytest.mark.parametrize(
        "truncated",
        [
            '{"name": "张三", "kind": "a"',  # 对象未闭合
            '{"name": "张三", "kind": "a",',  # 尾逗号 + 未闭合
            '{"name": "张三", "kind": "a',  # 字符串未闭合
            '[{"name": "张三"}, {"name": "李',  # 数组内截断
        ],
    )
    def test_truncated_response_is_not_repaired(self, truncated):
        with pytest.raises(ValueError, match="does not contain valid JSON"):
            parse_json_content(truncated)

    @pytest.mark.parametrize("text", ["希望这对你有帮助", "", "   ", "[1, 2"])
    def test_non_json_or_truncated_keeps_failing(self, text):
        with pytest.raises(ValueError):
            parse_json_content(text)

    def test_never_returns_repaired_scalar(self):
        # json-repair 会把这行散文修成一个裸字符串；结构化输出必须拒绝。
        with pytest.raises(ValueError):
            parse_json_content("这段文字不是 JSON")

    def test_balanced_brackets_inside_strings_are_not_counted(self):
        parsed = parse_json_content('{"name": "含 { 与 [ 的名字", "kind": "a",}')
        assert parsed == {"name": "含 { 与 [ 的名字", "kind": "a"}

    def test_apostrophe_inside_double_quoted_string(self):
        parsed = parse_json_content('{"name": "it\'s ok", "kind": "a",}')
        assert parsed["name"] == "it's ok"

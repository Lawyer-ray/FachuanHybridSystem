"""JSON Schema → ``inspect.Signature``：让外部源工具拥有「真参数」。

## 为什么必须有这一层

MCP 的 ``inputSchema`` 由函数签名生成（本仓从不手写 schema），而外部源的工具
只有远端的 JSON Schema、没有 Python 函数。两条看起来都行的捷径实测都不行：

- **只改 ``Tool.parameters``**：``tools/list`` 里参数看着齐全，但调用时参数被
  参数模型**静默丢弃**——``func_metadata`` 生成的 ``arg_model`` 只认签名里声明
  过的字段，工具「能用」，只是永远按默认值跑，比注册失败难查得多。
- **写 ``**kwargs``**：FastMCP/MCPServer 会把它编译成一个**必填的对象参数**
  ``kwargs``，模型得把参数塞进 ``{"kwargs": {...}}``，同样不可用。

所以这里把远端 schema 翻译成一串 ``inspect.Parameter``，由注册器挂到
``fn.__signature__``，SDK 反射到的就是真参数。

## 刻意收窄的支持面

只覆盖外部检索源实际在用的子集：object 根、string/integer/number/boolean/
array（元素为字符串或对象）、``enum``（→ ``Literal``）、object（→ ``dict``）。
``oneOf`` / ``anyOf`` / ``$ref`` 这类没有等价表达能力的构造一律抛
:class:`UnsupportedSchema`，注册器据此**跳过该工具**：少一个工具只是少一个能力，
而猜错类型会得到一个「看着正常、实际传错参」的工具——那是静默错误。

## 中文参数名

jufa第一个工具的参数就叫「法律法规依据」。中文是合法 Python 标识符
（``"法律法规依据".isidentifier()`` 为真），``inspect.Parameter`` 直接接受；
真正会被拒绝的是 Python 关键字（``from`` 之类）与下划线开头的名字（MCP SDK 的
``func_metadata`` 明令禁止），遇到时照样抛 :class:`UnsupportedSchema`。
"""

from __future__ import annotations

import inspect
from collections.abc import Mapping, Sequence
from typing import Annotated, Any, Literal, cast

from pydantic import Field
from pydantic.fields import FieldInfo


class UnsupportedSchema(ValueError):
    """远端 schema 里有本模块无法等价表达的构造（调用方应跳过该工具）。"""


#: JSON Schema 标量 ``type`` → Python 注解。array / object 单独处理。
_SCALAR_ANNOTATIONS: dict[str, Any] = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
}

#: 会让「这个参数到底是什么类型」变得不可知的构造，命中即拒绝。
_UNSUPPORTED_KEYWORDS: frozenset[str] = frozenset(
    {
        "$ref",
        "oneOf",
        "anyOf",
        "allOf",
        "not",
        "if",
        "then",
        "else",
        "patternProperties",
        "prefixItems",
    }
)

#: 原样透传到参数 schema 的约束：pi 把 inputSchema 原样发给模型，这些是模型能
#: 直接看见的结构化提示（``Field(...)`` 没有对应形参，只能走 ``json_schema_extra``）。
_EXTRA_SCHEMA_KEYS: tuple[str, ...] = ("pattern", "minItems", "maxItems")

#: **根级**可以忽略的组合关键字。
#:
#: jufa的 ``search_cases`` / ``search_laws`` 在根上写了
#: ``oneOf: [{required:[keyword]}, {required:[query_groups]}]``——它约束的是
#: 「keyword 与 query_groups 二选一」这种**参数组合**，不改变任何参数的类型。
#: 如果连根级也拒，恰好会把这两个最值钱的工具丢掉（实测：44 个工具里 case/law
#: 的 5 个工具根上都带组合关键字）。
#:
#: 参数组合错了由远端自己拦：它回 ``isError=true`` + ``structuredContent.error_code
#: =PARAM_INVALID`` + ``suggestion``（实测），模型能自纠；而「类型猜错」的代价是
#: 静默传错参，所以 property / items 内部仍然一律拒绝。
_ROOT_IGNORED_KEYWORDS: frozenset[str] = frozenset({"oneOf", "anyOf", "allOf", "not", "if", "then", "else"})


def build_signature(schema: Mapping[str, Any] | None) -> inspect.Signature:
    """把远端 object schema 翻译成 keyword-only 参数表。

    ``required`` 里的参数不给默认值；其余一律 ``default=None``——SDK 会把没传的
    可选参数补成 ``None`` 后全量 dump，``forward_call`` 再把 ``None`` 丢掉，等价于
    「没传」（理由见 ``forward`` 模块）。
    """
    root = schema if isinstance(schema, Mapping) else {}
    _reject_unsupported(root, where="根 schema", ignored=_ROOT_IGNORED_KEYWORDS)

    root_type = root.get("type")
    if root_type is not None and root_type != "object":
        raise UnsupportedSchema(f"根 schema 的 type={root_type!r} 不是 object，无法映射成工具参数")

    raw_properties = root.get("properties")
    if raw_properties is None:
        raw_properties = {}
    if not isinstance(raw_properties, Mapping):
        raise UnsupportedSchema("根 schema 的 properties 不是对象")

    raw_required = root.get("required") or []
    if isinstance(raw_required, str) or not isinstance(raw_required, Sequence):
        raise UnsupportedSchema("根 schema 的 required 不是数组")
    required = {str(item) for item in raw_required}

    parameters = [
        _build_parameter(str(name), spec, required=str(name) in required) for name, spec in raw_properties.items()
    ]
    return inspect.Signature(parameters=parameters)


def _build_parameter(name: str, spec: Any, *, required: bool) -> inspect.Parameter:
    """一条 property → 一个 keyword-only 参数。"""
    where = f"参数 {name!r}"
    if not isinstance(spec, Mapping):
        raise UnsupportedSchema(f"{where} 的定义不是对象")
    _reject_unsupported(spec, where=where)
    if name.startswith("_"):
        raise UnsupportedSchema(f"{where} 以下划线开头，MCP SDK 会拒绝该参数名")

    annotation = _annotation_for(spec, where=where)
    field = _field_for(spec)
    try:
        return inspect.Parameter(
            name=name,
            kind=inspect.Parameter.KEYWORD_ONLY,
            annotation=Annotated[annotation, field],
            default=inspect.Parameter.empty if required else None,
        )
    except ValueError as exc:
        # Python 关键字（``from``）之类的名字过不了 inspect 自己的校验。这不是 bug，
        # 而是这条 schema 变不成真参数——交给调用方跳过该工具。
        raise UnsupportedSchema(f"{where} 不能作为 Python 参数名：{exc}") from exc


def _annotation_for(spec: Mapping[str, Any], *, where: str) -> Any:
    """一条 property 的 schema → Python 类型注解。"""
    enum_values = spec.get("enum")
    if enum_values is not None:
        if isinstance(enum_values, str) or not isinstance(enum_values, Sequence) or not enum_values:
            raise UnsupportedSchema(f"{where} 的 enum 不是非空数组")
        values = list(enum_values)
        if not all(isinstance(item, (str, int, float, bool)) for item in values):
            raise UnsupportedSchema(f"{where} 的 enum 含非标量取值，无法映射成 Literal")
        # ``Literal[("a", "b")]`` 是 ``Literal["a", "b"]`` 的运行期写法（typing 会摊平元组）。
        return Literal[tuple(values)]

    raw_type = spec.get("type")
    if raw_type is None:
        # 没写 type：有对象特征就按 dict 收，否则不约束。``Any`` 不会丢参数，
        # 只是少一层类型校验，比直接拒掉整条工具划算。
        if "properties" in spec or "additionalProperties" in spec:
            return dict[str, Any]
        return Any

    type_name = _single_type(raw_type, where=where)
    if type_name in _SCALAR_ANNOTATIONS:
        return _SCALAR_ANNOTATIONS[type_name]
    if type_name == "array":
        return _array_annotation(spec, where=where)
    if type_name == "object":
        return dict[str, Any]
    raise UnsupportedSchema(f"{where} 的 type={type_name!r} 没有对应的 Python 类型")


def _single_type(raw_type: Any, *, where: str) -> str:
    """``type`` 字段 → 单个类型名。

    接受 ``["string", "null"]`` 这种 nullable 写法（语义仍是单个类型）；两个及以上
    非 null 的联合类型没有等价的参数类型，拒绝。
    """
    if isinstance(raw_type, str):
        return raw_type
    if isinstance(raw_type, Sequence) and not isinstance(raw_type, str):
        non_null = [str(item) for item in raw_type if item != "null"]
        if len(non_null) == 1:
            return non_null[0]
    raise UnsupportedSchema(f"{where} 的 type={raw_type!r} 不是单一类型")


def _array_annotation(spec: Mapping[str, Any], *, where: str) -> Any:
    """``array`` → ``list[...]``；元素只支持字符串 / 对象（外部检索源的实际用法）。"""
    items = spec.get("items")
    if items is None:
        return list[Any]
    if not isinstance(items, Mapping):
        raise UnsupportedSchema(f"{where} 的 items 不是对象")
    if not items:
        return list[Any]

    item_type = _single_type(items.get("type"), where=f"{where} 的 items")
    if item_type == "object":
        # 对象元素一律收成 ``dict``：它的内部结构由 ``_field_for`` 原样透传进
        # inputSchema（模型能看见 ``companies[].company_id`` 这类字段），而校验上
        # ``dict`` 是不会误拒的超集。jufa 5 个批量工具的元素 schema 里都有 ``oneOf``
        # （company_id / credit_code 二选一）——那是组合约束，不是类型。
        return list[dict[str, Any]]

    _reject_unsupported(items, where=f"{where} 的 items")
    if item_type == "string":
        return list[str]
    raise UnsupportedSchema(f"{where} 的数组元素类型 {item_type!r} 不支持（只支持字符串/对象）")


def _field_for(spec: Mapping[str, Any]) -> FieldInfo:
    """schema 上的描述与约束 → pydantic ``Field``（会进 ``tools/list`` 的 inputSchema）。"""
    kwargs: dict[str, Any] = {}
    description = str(spec.get("description") or "").strip()
    if description:
        kwargs["description"] = description
    extra = {key: spec[key] for key in _EXTRA_SCHEMA_KEYS if key in spec}
    # 对象数组的**元素结构**原样透传：注解那头是 ``list[dict]``，元素细节只能靠 schema。
    # 不这样做的话，模型只能看到「一个对象列表」，不知道每个对象该写哪些字段——
    # jufa 5 个批量工具的可用性全押在这里（实测：去掉后模型只会传空 dict）。
    items_spec = spec.get("items")
    if spec.get("type") == "array" and isinstance(items_spec, Mapping) and items_spec.get("type") == "object":
        extra["items"] = dict(items_spec)
    if extra:
        kwargs["json_schema_extra"] = extra
    return cast(FieldInfo, Field(**kwargs))


def _reject_unsupported(
    spec: Mapping[str, Any],
    *,
    where: str,
    ignored: frozenset[str] = frozenset(),
) -> None:
    """命中不支持构造就抛（调用方据此跳过整个工具）。

    ``ignored`` 只给根级用（见 :data:`_ROOT_IGNORED_KEYWORDS`）：根上的组合关键字
    只表达「参数之间怎么搭配」，不会让参数类型变得不可知。
    """
    hits = _UNSUPPORTED_KEYWORDS.intersection(spec) - ignored
    if hits:
        raise UnsupportedSchema(f"{where} 使用了不支持的构造 {sorted(hits)}")


__all__ = ["UnsupportedSchema", "build_signature"]

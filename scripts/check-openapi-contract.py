#!/usr/bin/env python3
"""OpenAPI 契约静态校验（DAST 第 0 层，D-BENCHMARK Q2）。

为什么需要它（而不是只靠 CI 里临时装 openapi-spec-validator）：

- ``backend/openapi.json`` 是代码生成的**静态契约快照**；PR 上真正被检查的是
  ``backend-lint`` 里的结构测试（``test_openapi_contract_lint.py`` 直接调用本脚本的
  ``check_spec()``），所以本脚本只用标准库、不联网、可在任意解释器上跑；
- ``.github/workflows/dast.yml``（每周 schedule）在它之后再跑
  openapi-spec-validator 3.1 规范校验与 schemathesis 动态 fuzz。本脚本守的是
  「不需要第三方库就能判死」的硬约束：2026-12-27 DAST 评估实测
  openapi-spec-validator 在 main 上报出的 2 个错误（``invoiced_amount`` 的
  default 类型错配、GET/HEAD 共用 operationId）正是这里第 6 条与第 1 条。

检查项（与 ``check_spec()`` 注释里的编号一一对应）：

1. operationId 非空且全仓唯一（GET+HEAD 共用一个 operation id 会被 OpenAPI 3.1
   校验器判 ``Operation ID ... is not unique``——``stream_recording`` 实测命中）；
2. path 模板参数（``{x}``）与 ``parameters`` 里 ``in: path`` 的声明双向一致，且
   path 参数必须 ``required: true``；
3. 每个 operation 必须有非空 ``responses``，状态码只能是三位数字（100–599）、
   ``default`` 或 ``1XX``–``5XX``；
4. 所有本地 ``$ref``（``#/...``）必须能解析；不接受外部 ``$ref``（快照必须自包含）；
5. ``security`` 引用到的 scheme 必须在 ``components.securitySchemes`` 里有定义；
6. schema 节点里 ``default`` 的字面量类型必须与 ``type`` 一致（``type: string`` +
   ``default: 0`` 是 OpenAPI 3.1 校验器报的另一个真实错误，来源是 ModelSchema 对
   DecimalField 的自动生成）；
7. ``paths`` 每个 path item 至少有一个 HTTP 方法；``tags`` 必须是字符串数组。

用法：``python3 scripts/check-openapi-contract.py [spec_path]``（默认 backend/openapi.json）。
退出码：0 无问题；1 有问题；2 参数/读取错误。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SPEC = REPO_ROOT / "backend" / "openapi.json"
HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
_STATUS_CODE = re.compile(r"^[1-5]\d\d$")
_STATUS_CLASS = re.compile(r"^[1-5]XX$")
_PATH_PARAM = re.compile(r"\{([^}]+)\}")
_SECURITY_LOCATIONS = ("query", "header", "path", "cookie")


def _matches_type(value: Any, declared: str) -> bool:
    if declared == "string":
        return isinstance(value, str)
    if declared == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if declared == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if declared == "boolean":
        return isinstance(value, bool)
    if declared == "array":
        return isinstance(value, list)
    if declared == "object":
        return isinstance(value, dict)
    if declared == "null":
        return value is None
    return True


def _collect_refs(node: Any, out: list[str]) -> None:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str):
            out.append(ref)
        for value in node.values():
            _collect_refs(value, out)
    elif isinstance(node, list):
        for item in node:
            _collect_refs(item, out)


def _resolve_local_ref(spec: dict[str, Any], ref: str) -> bool:
    if not ref.startswith("#/"):
        return False
    current: Any = spec
    for raw in ref[2:].split("/"):
        part = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return False
    return True


def _iter_default_nodes(node: Any, path: str) -> Any:
    if isinstance(node, dict):
        if "default" in node and "type" in node:
            yield path, node
        for key, value in node.items():
            yield from _iter_default_nodes(value, f"{path}/{key}")
    elif isinstance(node, list):
        for index, item in enumerate(node):
            yield from _iter_default_nodes(item, f"{path}/{index}")


def _declared_types(node: dict[str, Any]) -> list[str]:
    declared = node.get("type")
    if isinstance(declared, str):
        return [declared]
    if isinstance(declared, list):
        return [item for item in declared if isinstance(item, str)]
    return []


def _check_operation(
    path: str, method: str, operation: Any, schemes: set[str]
) -> tuple[list[str], str | None]:
    """校验单个 operation；返回 (问题列表, operationId)。"""
    problems: list[str] = []
    where = f"{method.upper()} {path}"
    if not isinstance(operation, dict):
        return [f"{where}: operation 不是对象"], None

    # 1. operationId（唯一性在调用方统一判）
    op_id = operation.get("operationId")
    if not isinstance(op_id, str) or not op_id.strip():
        problems.append(f"{where}: 缺少 operationId")
        op_id = None

    # 7. tags 形态
    tags = operation.get("tags")
    if tags is not None and (
        not isinstance(tags, list)
        or any(not isinstance(t, str) or not t.strip() for t in tags)
    ):
        problems.append(f"{where}: tags 必须是字符串数组")

    # 2. path 模板参数 <-> parameters 双向一致
    template_params = set(_PATH_PARAM.findall(path))
    declared_path_params: set[str] = set()
    parameters = operation.get("parameters", [])
    if not isinstance(parameters, list):
        problems.append(f"{where}: parameters 必须是数组")
        parameters = []
    for param in parameters:
        if not isinstance(param, dict):
            problems.append(f"{where}: parameter 不是对象")
            continue
        name = param.get("name")
        location = param.get("in")
        if not isinstance(name, str) or not name:
            problems.append(f"{where}: parameter 缺少 name")
            continue
        if location not in _SECURITY_LOCATIONS:
            problems.append(f"{where}: parameter {name} 的 in={location!r} 非法")
            continue
        if location == "path":
            declared_path_params.add(name)
            if param.get("required") is not True:
                problems.append(f"{where}: path 参数 {name} 必须 required: true")
    missing = sorted(template_params - declared_path_params)
    extra = sorted(declared_path_params - template_params)
    if missing:
        problems.append(f"{where}: path 模板参数未在 parameters 声明：{missing}")
    if extra:
        problems.append(f"{where}: parameters 声明了模板里不存在的 path 参数：{extra}")

    # 3. responses
    responses = operation.get("responses")
    if not isinstance(responses, dict) or not responses:
        problems.append(f"{where}: 缺少 responses")
    else:
        for code in responses:
            text = str(code)
            if not (
                _STATUS_CODE.match(text)
                or _STATUS_CLASS.match(text)
                or text == "default"
            ):
                problems.append(f"{where}: 非法响应状态码 {code!r}")

    # 5. security 引用的 scheme
    security = operation.get("security", [])
    if not isinstance(security, list):
        problems.append(f"{where}: security 必须是数组")
    else:
        for requirement in security:
            if not isinstance(requirement, dict):
                problems.append(f"{where}: security 条目不是对象")
                continue
            for name in requirement:
                if name not in schemes:
                    problems.append(f"{where}: security 引用了未定义的 scheme {name!r}")

    request_body = operation.get("requestBody")
    if request_body is not None and (
        not isinstance(request_body, dict)
        or not isinstance(request_body.get("content"), dict)
    ):
        problems.append(f"{where}: requestBody 必须含 content 对象")

    return problems, op_id


def check_spec(spec: Any) -> list[str]:
    """对一份 OpenAPI 3.x 规格做静态契约校验，返回问题列表（空列表 = 通过）。"""
    if not isinstance(spec, dict):
        return ["顶层必须是 JSON 对象"]
    problems: list[str] = []

    version = spec.get("openapi")
    if not isinstance(version, str) or not version.startswith("3."):
        problems.append(f"openapi 版本应为 3.x，实际：{version!r}")

    paths = spec.get("paths")
    if not isinstance(paths, dict) or not paths:
        return [*problems, "paths 为空或不是对象"]

    schemes: set[str] = set()
    components = spec.get("components")
    if isinstance(components, dict):
        security_schemes = components.get("securitySchemes")
        if isinstance(security_schemes, dict):
            schemes = set(security_schemes)

    top_security = spec.get("security", [])
    if isinstance(top_security, list):
        for requirement in top_security:
            if isinstance(requirement, dict):
                for name in requirement:
                    if name not in schemes:
                        problems.append(f"顶层 security 引用了未定义的 scheme {name!r}")

    # 1. operationId 收集与唯一性
    first_seen: dict[str, str] = {}
    for path, path_item in paths.items():
        if not isinstance(path, str) or not path.startswith("/"):
            problems.append(f"path 必须以 / 开头：{path!r}")
            continue
        if not isinstance(path_item, dict):
            problems.append(f"{path}: path item 不是对象")
            continue
        methods = [method for method in HTTP_METHODS if method in path_item]
        if not methods:
            problems.append(f"{path}: path item 没有任何 HTTP 方法")
        for method in methods:
            operation_problems, op_id = _check_operation(
                path, method, path_item[method], schemes
            )
            problems.extend(operation_problems)
            if op_id is not None:
                if op_id in first_seen:
                    problems.append(
                        f"{method.upper()} {path}: operationId {op_id!r} 重复（首次出现：{first_seen[op_id]}）"
                    )
                else:
                    first_seen[op_id] = f"{method.upper()} {path}"

    # 4. $ref 必须可解析且自包含
    refs: list[str] = []
    _collect_refs(spec, refs)
    for ref in sorted(set(refs)):
        if not ref.startswith("#/"):
            problems.append(f"$ref 必须是本地引用（#/...），实际：{ref!r}")
        elif not _resolve_local_ref(spec, ref):
            problems.append(f"$ref 无法解析：{ref}")

    # 6. default 字面量类型必须与 type 一致
    for node_path, node in _iter_default_nodes(spec, "#"):
        types = _declared_types(node)
        if not types:
            continue
        if not any(_matches_type(node["default"], declared) for declared in types):
            problems.append(
                f"{node_path}: default={node['default']!r} 与 type={types!r} 不符"
            )

    return problems


def main(argv: list[str]) -> int:
    spec_path = DEFAULT_SPEC
    args = [arg for arg in argv[1:] if not arg.startswith("-")]
    if args:
        spec_path = Path(args[0])
    try:
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        sys.stderr.write(f"✗ 无法读取规格文件 {spec_path}: {exc}\n")
        return 2
    problems = check_spec(spec)
    if problems:
        sys.stderr.write(
            f"✗ OpenAPI 契约校验发现 {len(problems)} 个问题（{spec_path}）：\n"
        )
        for problem in problems:
            sys.stderr.write(f"  - {problem}\n")
        return 1
    paths = spec.get("paths", {}) if isinstance(spec, dict) else {}
    operation_count = sum(
        1
        for item in paths.values()
        if isinstance(item, dict)
        for method in HTTP_METHODS
        if method in item
    )
    sys.stdout.write(
        f"✓ OpenAPI 契约校验通过：{spec_path}（{len(paths)} 条路径 / {operation_count} 个操作）\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

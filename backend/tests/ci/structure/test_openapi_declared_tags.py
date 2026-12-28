"""api.py 用到的 OpenAPI tag 必须在 `_OPENAPI_TAGS` 顶层标签目录中声明。

该清单经 `NinjaAPI(openapi_extra=...)` 是生成文档顶层 tags 的唯一来源（决定分组排序与
中文描述）；django-ninja 不会为未声明的 tag 自动补条目，故用静态扫描兜底防静默漂移。

另含 OpenAPI 契约静态校验（DAST 第 0 层，D-BENCHMARK Q2）：`scripts/check-openapi-contract.py`
对 `backend/openapi.json` 做不依赖第三方库的硬校验（operationId 唯一、path 参数一致、
$ref 可解析、default 与 type 一致等），保证 `.github/workflows/dast.yml` 之前 PR 阶段就能拦住契约回归。
"""

from __future__ import annotations

import ast
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[3]
API_PY = BACKEND_DIR / "apiSystem" / "apiSystem" / "api.py"
REPO_ROOT = Path(__file__).resolve().parents[4]
CONTRACT_SCRIPT = REPO_ROOT / "scripts" / "check-openapi-contract.py"
OPENAPI_JSON = REPO_ROOT / "backend" / "openapi.json"


def _declared_tags(tree: ast.Module) -> set[str]:
    for node in ast.walk(tree):
        targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", None)]
        if not any(isinstance(t, ast.Name) and t.id == "_OPENAPI_TAGS" for t in targets):
            continue
        return {
            v.value
            for e in getattr(node.value, "elts", [])
            if isinstance(e, ast.Dict)
            for k, v in zip(e.keys, e.values)
            if isinstance(k, ast.Constant) and k.value == "name" and isinstance(v, ast.Constant)
        }
    return set()


def _used_tags(tree: ast.Module) -> set[str]:
    return {
        e.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        for kw in node.keywords
        if kw.arg == "tags" and isinstance(kw.value, (ast.List, ast.Tuple))
        for e in kw.value.elts
        if isinstance(e, ast.Constant) and isinstance(e.value, str)
    }


def test_mounted_tags_are_declared_in_openapi_tag_catalog() -> None:
    tree = ast.parse(API_PY.read_text(encoding="utf-8"))
    declared = _declared_tags(tree)
    assert declared, "未能从 api.py 解析出 _OPENAPI_TAGS 的 name 集合"
    undeclared = sorted(_used_tags(tree) - declared)
    assert not undeclared, f"api.py 挂载级 tags 未在 _OPENAPI_TAGS 声明：{undeclared}"


def _load_contract_module() -> Any:
    assert CONTRACT_SCRIPT.is_file(), "缺少 scripts/check-openapi-contract.py（DAST 第 0 层静态校验）"
    spec = importlib.util.spec_from_file_location("check_openapi_contract", CONTRACT_SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_openapi_contract_script_accepts_committed_snapshot() -> None:
    """提交的 ``backend/openapi.json`` 必须通过自身 check_spec()（对应 3.1 规范校验的两类真实错误）。

    2026-12-27 DAST 评估实测 main 上 openapi-spec-validator 3.1 校验报 2 个错误：
    ``ContractPaymentOut.invoiced_amount`` 的 default 是整数 0 却声明为 ``type: string``；
    ``stream_recording`` 的 GET 与 HEAD 共用同一个 operationId。两处已在源码修掉
    （``payment_schemas.py`` 显式 ``Decimal`` 覆写 / ``chat_records_api.py`` 拆分 GET+HEAD），
    本用例把同样的约束钉成 CI 会红的硬检查，不依赖 runner 临时装第三方库。
    """
    module = _load_contract_module()
    spec = json.loads(OPENAPI_JSON.read_text(encoding="utf-8"))
    problems = module.check_spec(spec)
    assert not problems, "OpenAPI 契约校验失败（backend/openapi.json）：\n  " + "\n  ".join(problems)


def test_openapi_contract_script_flags_known_regressions() -> None:
    """check_spec() 必须真的能拦住几类真实回归（不能只对好数据发绿）。"""
    module = _load_contract_module()
    spec = json.loads(OPENAPI_JSON.read_text(encoding="utf-8"))

    # 1) default 与 type 错配（原 invoiced_amount 形态）
    bad_default = json.loads(json.dumps(spec))
    bad_default["components"]["schemas"]["ContractPaymentOut"]["properties"]["invoiced_amount"] = {
        "default": 0,
        "title": "已开票金额",
        "type": "string",
    }
    assert any("default=0" in p and "不符" in p for p in module.check_spec(bad_default))

    # 2) operationId 重复（原 GET/HEAD 共用形态）
    bad_dup = json.loads(json.dumps(spec))
    bad_dup["paths"]["/api/v1/chat-records/recordings/{recording_id}/stream"]["head"]["operationId"] = (
        "apps_chat_records_api_chat_records_api_stream_recording"
    )
    assert any("operationId" in p and "重复" in p for p in module.check_spec(bad_dup))

    # 3) path 模板参数未声明
    bad_param = json.loads(json.dumps(spec))
    bad_param["paths"]["/api/v1/chat-records/recordings/{recording_id}/stream"]["get"]["parameters"] = []
    assert any("path 模板参数未在 parameters 声明" in p for p in module.check_spec(bad_param))

    # 4) 悬空本地 $ref
    bad_ref = json.loads(json.dumps(spec))
    bad_ref["paths"]["/api/v1/health"]["get"]["responses"]["200"]["content"] = {
        "application/json": {"schema": {"$ref": "#/components/schemas/__Missing__"}}
    }
    assert any("$ref 无法解析" in p for p in module.check_spec(bad_ref))


def test_openapi_contract_script_cli_runs_clean() -> None:
    """CLI 入口对提交快照返回 0（dast.yml 直接调用它）。"""
    assert CONTRACT_SCRIPT.is_file(), "缺少 scripts/check-openapi-contract.py"
    result = subprocess.run(
        [sys.executable, str(CONTRACT_SCRIPT), str(OPENAPI_JSON)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"check-openapi-contract.py 失败：{result.stdout}\n{result.stderr}"
    assert "OpenAPI 契约校验通过" in result.stdout

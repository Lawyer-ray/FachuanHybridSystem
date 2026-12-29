"""Structure guard: 多律所 OA 隔离——所目录零交叉 import + 所外引用只减不增。

两条断言（纯 AST 静态扫描，不连库、不 import Django models）：

1. **所目录之间零交叉 import**：遍历
   ``backend/apps/oa_filing/services/oa_scripts/<firm>/`` 下所有 ``.py``，
   解析全部 ``Import`` / ``ImportFrom``（含函数体内懒导入与 ``if TYPE_CHECKING:``，
   相对导入按文件路径解析成绝对模块名），不得出现指向其他 ``<other>`` 所目录的 import。
   今天只有一个 ``jtn`` 目录，这条断言空绿，防未来复制目录后横向借代码。

2. **所目录之外只有注册表可以引用具体所**：AST 收集 ``backend/apps/**/*.py``
   （排除 ``backend/apps/oa_filing/services/oa_scripts/**``、``migrations/``、
   ``oa_firm_registry.py``）中 import 目标含
   ``apps.oa_filing.services.oa_scripts.<slug>`` 的 (文件, 模块集合)，
   与下面的冻结基线 ``FROZEN_OA_SCRIPT_IMPORTS`` 比较：
   ``current <= baseline``（只减不增）。

维护规则（基线只减不增）：

- **修掉即删基线**：某文件不再引用具体所脚本时，必须同步删除基线条目
  （基线腐化由 ``_scan_offenders`` 反向检查并失败）。
- **新增必须先修代码**：在基线之外新增对具体所目录的 import 会失败——请上提中性模块
  或让调用方走 ``oa_firm_registry``，确有必要须先与 owner 说明并在评审中登记。
"""

from __future__ import annotations

import ast
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[3]
_APPS_DIR = _BACKEND_ROOT / "apps"
_SCRIPTS_DIR = _APPS_DIR / "oa_filing" / "services" / "oa_scripts"
_SCRIPTS_PREFIX = "apps.oa_filing.services.oa_scripts"
_REGISTRY_REL = "apps/oa_filing/services/oa_firm_registry.py"
_SKIP_PARTS = {"__pycache__", "migrations"}

# ---------------------------------------------------------------------------
# 冻结基线：oa_scripts/ 之外对具体所脚本的 import（文件相对 backend/ → 允许的模块集合）。
# 2026-12-29 实测：5 个文件、9 处 import（去重后 6 个模块）。
# 只减不增：修掉一处就删一行；新增依赖不允许进入本基线。
# ---------------------------------------------------------------------------
FROZEN_OA_SCRIPT_IMPORTS: dict[str, set[str]] = {
    "apps/contracts/services/contract/conflict/oa_login.py": {
        "apps.oa_filing.services.oa_scripts.jtn.auth.service",
    },
    "apps/contracts/services/contract/integrations/_oa_field_mixin.py": {
        "apps.oa_filing.services.oa_scripts.jtn.case_import",
    },
    "apps/contracts/services/contract/integrations/_oa_matching_mixin.py": {
        "apps.oa_filing.services.oa_scripts.jtn.case_import",
    },
    "apps/contracts/services/contract/integrations/_oa_service_contract.py": {
        "apps.oa_filing.services.oa_scripts.jtn.case_import",
    },
    "apps/contracts/services/contract/integrations/_oa_sync_task_mixin.py": {
        "apps.oa_filing.services.oa_scripts.jtn.case_import",
        "apps.oa_filing.services.oa_scripts.jtn.case_import.models",
    },
}


def _module_name_for(path: Path, root: Path) -> str:
    """把文件路径转成绝对模块名（``__init__.py`` 归到包本身）。"""
    rel = path.relative_to(root).with_suffix("")
    parts = list(rel.parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _resolve_import_from(node: ast.ImportFrom, path: Path, root: Path) -> str:
    """把 ``ImportFrom`` 解析成绝对模块名（相对导入按文件所在包回溯）。"""
    if node.level == 0:
        return node.module or ""

    module_name = _module_name_for(path, root)
    package_parts = module_name.split(".") if path.name == "__init__.py" else module_name.split(".")[:-1]
    # level=1 是当前包；level=2 上退一级……
    base_parts = package_parts[: len(package_parts) - (node.level - 1)]
    base = ".".join(base_parts)
    if node.module:
        return f"{base}.{node.module}" if base else node.module
    return base


def _iter_import_targets(path: Path, root: Path) -> list[tuple[int, str]]:
    """解析一个文件里所有 import 的 (行号, 绝对模块名)。

    遍历整棵 AST：函数体内懒导入与 ``if TYPE_CHECKING:`` 块内的导入都算。
    对 ``from apps.oa_filing.services.oa_scripts import jtn`` 这种「从包导入子包」
    的写法，额外展开出 ``...oa_scripts.jtn``，避免只看到父包而漏判。
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                out.append((node.lineno, alias.name))
        elif isinstance(node, ast.ImportFrom):
            resolved = _resolve_import_from(node, path, root)
            out.append((node.lineno, resolved))
            if resolved == _SCRIPTS_PREFIX:
                for alias in node.names:
                    if alias.name != "*":
                        out.append((node.lineno, f"{_SCRIPTS_PREFIX}.{alias.name}"))
    return out


def _firm_dirs(root: Path) -> list[Path]:
    """返回 ``oa_scripts/`` 下的真实所子目录（跳过 ``__pycache__`` 与非包目录）。"""
    scripts_dir = root / "apps" / "oa_filing" / "services" / "oa_scripts"
    if not scripts_dir.is_dir():
        return []
    return sorted(
        d for d in scripts_dir.iterdir() if d.is_dir() and d.name not in _SKIP_PARTS and (d / "__init__.py").is_file()
    )


def _scan_cross_firm_offenders(root: Path) -> list[str]:
    """扫 ``oa_scripts/<firm>/`` 下所有 .py，找出指向其他所目录的 import。"""
    firm_dirs = _firm_dirs(root)
    firm_slugs = {d.name for d in firm_dirs}
    offenders: list[str] = []
    for firm_dir in firm_dirs:
        slug = firm_dir.name
        for py_file in sorted(firm_dir.rglob("*.py")):
            if any(part in _SKIP_PARTS for part in py_file.parts):
                continue
            rel = py_file.relative_to(root).as_posix()
            for lineno, module in _iter_import_targets(py_file, root):
                if not module.startswith(_SCRIPTS_PREFIX + "."):
                    continue
                target_slug = module[len(_SCRIPTS_PREFIX) + 1 :].split(".", 1)[0]
                if target_slug in firm_slugs and target_slug != slug:
                    offenders.append(
                        f"{rel}:{lineno}: 所目录 '{slug}' 越界 import 了其他所 '{target_slug}'（{module}）"
                    )
    return offenders


def _collect_oa_script_imports(root: Path) -> dict[str, set[str]]:
    """收集 ``apps/**/*.py``（排除所目录/迁移/注册表）对具体所脚本的 import 目标。"""
    apps_dir = root / "apps"
    if not apps_dir.is_dir():
        return {}
    scripts_rel_prefix = "apps/oa_filing/services/oa_scripts/"
    current: dict[str, set[str]] = {}
    for py_file in sorted(apps_dir.rglob("*.py")):
        if any(part in _SKIP_PARTS for part in py_file.parts):
            continue
        rel = py_file.relative_to(root).as_posix()
        if rel.startswith(scripts_rel_prefix) or rel == _REGISTRY_REL:
            continue
        for _lineno, module in _iter_import_targets(py_file, root):
            if module.startswith(_SCRIPTS_PREFIX + "."):
                current.setdefault(rel, set()).add(module)
    return current


def _scan_offenders(root: Path, baseline: dict[str, set[str]]) -> list[str]:
    """比对当前 import 与冻结基线，返回问题列表（纯函数，便于 tmp_path 自测）。

    - 新增（current - baseline）→ 违规（只减不增）；
    - 基线腐化（baseline 中文件/模块已不再出现）→ 违规（修掉即删基线）。
    """
    current = _collect_oa_script_imports(root)
    problems: list[str] = []

    for rel, modules in sorted(current.items()):
        allowed = baseline.get(rel, set())
        added = sorted(modules - allowed)
        if added:
            problems.append(
                f"{rel}: 新增对具体所脚本的 import {added}——"
                "所目录外只允许注册表引用具体所；请上提中性模块或走 oa_firm_registry（基线只减不增）"
            )

    for rel, allowed_modules in sorted(baseline.items()):
        if rel not in current:
            problems.append(f"{rel}: 基线里的文件已不再引用 oa_scripts（基线腐化，请删除该条）")
            continue
        removed = sorted(allowed_modules - current[rel])
        if removed:
            problems.append(
                f"{rel}: 基线里的模块已不再被引用 {removed}（基线腐化，请从 FROZEN_OA_SCRIPT_IMPORTS 删掉）"
            )
    return problems


def test_firm_dirs_do_not_cross_import_each_other() -> None:
    """所目录之间零交叉 import（今天仅一个所目录 → 空绿，防未来横向借用）。"""
    offenders = _scan_cross_firm_offenders(_BACKEND_ROOT)
    assert not offenders, "发现跨所目录 import：\n" + "\n".join(offenders)


def test_oa_script_imports_match_frozen_baseline() -> None:
    """所目录之外只有注册表可以引用具体所；基线只减不增且不得腐化。"""
    problems = _scan_offenders(_BACKEND_ROOT, FROZEN_OA_SCRIPT_IMPORTS)
    assert not problems, "oa_scripts 引用越过冻结基线：\n" + "\n".join(problems)


def test_guard_actually_detects_bad_imports(tmp_path: Path) -> None:
    """自检：注入越界 import 时两条扫描都必须能抓住，否则守卫是空转摆设。"""
    scripts = tmp_path / "apps" / "oa_filing" / "services" / "oa_scripts"
    jtn = scripts / "jtn"
    dacheng = scripts / "dacheng"
    jtn.mkdir(parents=True)
    dacheng.mkdir(parents=True)
    (scripts / "__init__.py").write_text("", encoding="utf-8")
    (jtn / "__init__.py").write_text("", encoding="utf-8")
    (dacheng / "__init__.py").write_text("", encoding="utf-8")
    (jtn / "adapter.py").write_text("class JTNAdapter:\n    pass\n", encoding="utf-8")

    # ① 所目录之间：dacheng 同时用绝对 import 与相对 import 借 jtn 的模块
    (dacheng / "adapter.py").write_text(
        "from __future__ import annotations\n"
        "from typing import TYPE_CHECKING\n"
        "from apps.oa_filing.services.oa_scripts.jtn.adapter import JTNAdapter\n"
        "if TYPE_CHECKING:\n"
        "    from apps.oa_filing.services.oa_scripts.jtn import adapter\n"
        "def lazy() -> None:\n"
        "    from ..jtn.adapter import JTNAdapter as Inner\n",
        encoding="utf-8",
    )

    cross = _scan_cross_firm_offenders(tmp_path)
    assert len(cross) == 3, f"应抓到 3 处越界 import（含懒导入与 TYPE_CHECKING），实得: {cross}"
    assert all("dacheng" in item and "jtn" in item for item in cross), cross

    # ② 所目录之外：contracts 里的文件绕过注册表直接 import 具体所
    outside = tmp_path / "apps" / "contracts" / "services"
    outside.mkdir(parents=True)
    (outside / "bad.py").write_text(
        "def run() -> None:\n    from apps.oa_filing.services.oa_scripts.jtn.adapter import JTNAdapter\n",
        encoding="utf-8",
    )

    problems = _scan_offenders(tmp_path, baseline={})
    assert len(problems) == 1, f"应抓到 1 处所外越界 import，实得: {problems}"
    assert "apps/contracts/services/bad.py" in problems[0]
    assert "apps.oa_filing.services.oa_scripts.jtn.adapter" in problems[0]

    # 反向：基线腐化（文件已不再引用却还留在基线）也必须失败
    stale_baseline = {
        "apps/contracts/services/gone.py": {"apps.oa_filing.services.oa_scripts.jtn.adapter"},
        "apps/contracts/services/bad.py": {"apps.oa_filing.services.oa_scripts.jtn.adapter"},
    }
    stale_problems = _scan_offenders(tmp_path, baseline=stale_baseline)
    assert any("gone.py" in item and "基线腐化" in item for item in stale_problems), stale_problems

    # 干净对照：当前引用正好等于基线时零问题（证明不是永远失败）
    clean = _scan_offenders(
        tmp_path, baseline={"apps/contracts/services/bad.py": {"apps.oa_filing.services.oa_scripts.jtn.adapter"}}
    )
    assert clean == []

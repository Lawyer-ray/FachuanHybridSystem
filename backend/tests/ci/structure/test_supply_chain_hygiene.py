"""供应链门禁加固守卫（安全审查 V4-新-3 / V4-新-6 / V4-新-7）。

四块机检：

1. **pip-audit 豁免棘轮不再可绕过（V4-新-3a）**：``backend/devtools/pip-audit-ignores.txt``
   每条数据行必须 8 列完整（含责任人列）、日期/状态/理由合法、复评日 > 添加日且 ≤ +6 个月、
   未过期；``backend-ci.yml`` 与 ``scripts/ci-local.sh`` 必须调用同一校验器（唯一实现
   ``supply_chain_exemptions.py``，纯标准库），且 ``--ignore-vuln`` 参数只能从校验通过的
   清单生成——旧 ``NF>=7`` 口径下少列行会被过期检查跳过却照样生效的绕过路径彻底封死。
2. **pnpm 冷却豁免元数据（V4-新-3b）**：``frontend/pnpm-workspace.yaml`` 的
   ``minimumReleaseAge`` 存在且 ≥ 1440 分钟；``allowBuilds`` / ``minimumReleaseAgeExclude``
   每条条目上方必须紧跟 ``# exempt: owner=... ; added=... ; review=... ; reason=...``
   元数据注释且未过期；yaml 仍是合法 pnpm 配置（不新增非 pnpm 认的键）。
3. **Dependabot 覆盖（V4-新-7a）**：``.github/dependabot.yml`` 既有 ``/deploy/onlyoffice``
   的 docker-compose 条目，也有 ``/backend`` 的 docker-compose 条目（覆盖
   ``backend/docker-compose.yml`` 的 postgres / valkey 镜像）。
4. **周期扫描 + 冷却配置（V4-新-7b / V4-新-6）**：``frontend-ci.yml`` / ``apple-ci.yml``
   有 weekly ``schedule``（且 schedule 不改 PR/push 语义、无部署发布 job；
   frontend guardrails-wired 接线 pnpm 冷却校验）；``backend/pyproject.toml`` 的
   ``exclude-newer`` 与 ``backend/uv.lock`` 的 ``exclude-newer-span`` 口径一致；
   受管 workflow 的 ``pull_request.paths`` 仍保留（merge-gate placeholder 前提不破）。
"""

from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
STRUCTURE_DIR = Path(__file__).resolve().parent
PIP_AUDIT_IGNORES = REPO_ROOT / "backend" / "devtools" / "pip-audit-ignores.txt"
PNPM_WORKSPACE = REPO_ROOT / "frontend" / "pnpm-workspace.yaml"
BACKEND_CI = REPO_ROOT / ".github" / "workflows" / "backend-ci.yml"
FRONTEND_CI = REPO_ROOT / ".github" / "workflows" / "frontend-ci.yml"
APPLE_CI = REPO_ROOT / ".github" / "workflows" / "apple-ci.yml"
DEPENDABOT = REPO_ROOT / ".github" / "dependabot.yml"
CI_LOCAL = REPO_ROOT / "scripts" / "ci-local.sh"
PYPROJECT = REPO_ROOT / "backend" / "pyproject.toml"
UV_LOCK = REPO_ROOT / "backend" / "uv.lock"
COMPOSE = REPO_ROOT / "backend" / "docker-compose.yml"
VALIDATOR_REL = "tests/ci/structure/supply_chain_exemptions.py"

if str(STRUCTURE_DIR) not in sys.path:
    sys.path.insert(0, str(STRUCTURE_DIR))
import supply_chain_exemptions as sce


def _load_yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _triggers(data: dict) -> dict:
    # PyYAML 把 `on:` 解析成布尔 True
    return data.get("on") or data.get(True) or {}


def _non_comment_lines(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


# 真实清单的添加/复评日期是动态的，固定日期会让之后新增的每个豁免批次都必红（添加日晚于今天）；统一取运行当天。
_TODAY = date.today()
_GOOD_PIP_ROW = "CVE-2026-000001 | demo-package@1.2.3 | Medium | 2026-12-01 | 2027-02-01 | active | 演示理由 | security"


# ── 1. pip-audit 豁免棘轮（V4-新-3a）────────────────────────────────────────


def test_pip_audit_ignores_real_file_is_valid_8_columns_with_owner() -> None:
    """仓库现行清单必须通过 8 列严格校验：每行都有责任人、合法复评日且未过期。"""
    text = PIP_AUDIT_IGNORES.read_text(encoding="utf-8")
    errors = sce.validate_pip_audit_text(text, today=_TODAY, source="pip-audit-ignores.txt")
    assert errors == [], "pip-audit-ignores.txt 不合规：\n" + "\n".join(errors)

    rows = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    assert rows, "豁免清单不应为空（若已全部清退，请同步删除本断言前的空清单预期）"
    for row in rows:
        columns = [part.strip() for part in row.split("|")]
        assert len(columns) == 8, f"必须是 8 列（含责任人）：{row}"
        # 责任人列不得为真实人名形态（中文姓名 / 带空格姓名）：只接受小写角色名 token。
        assert re.fullmatch(r"[a-z][a-z0-9-]{1,31}", columns[7]), f"责任人须为通用角色名：{columns[7]!r}"


def test_pip_audit_short_row_is_rejected_even_with_valid_other_rows() -> None:
    """负例：6 列少列行（旧 ``NF>=7`` 会跳过过期检查却仍生效）必须被直接判红。"""
    short_row = "CVE-2026-000002 | demo-package@1.2.3 | Medium | 2026-12-01 | 2027-02-01 | active"
    errors = sce.validate_pip_audit_text(f"{_GOOD_PIP_ROW}\n{short_row}\n", today=_TODAY)
    assert errors, "少列（6 列）行必须 fail，不能因 NF 不足被跳过"
    assert any("恰好 8 列" in error and "实际 6 列" in error for error in errors), errors


@pytest.mark.parametrize(
    ("row", "expected_fragment"),
    [
        # 复评日为空（旧 ``$5 != ""`` 会跳过）
        (
            "CVE-2026-000003 | demo-package@1.2.3 | Medium | 2026-12-01 |  | active | 理由 | security",
            "复评日期 必须是 YYYY-MM-DD 格式",
        ),
        # 复评日非日期字符串（字典序可能永不过期）
        (
            "CVE-2026-000004 | demo-package@1.2.3 | Medium | 2026-12-01 | 2099-12-31 | active | 理由 | security",
            "超过添加日 +6 个月上限",
        ),
        # 过期
        (
            "CVE-2026-000005 | demo-package@1.2.3 | Medium | 2026-01-01 | 2026-06-01 | active | 理由 | security",
            "已过复评日期",
        ),
        # 复评日 ≤ 添加日
        (
            "CVE-2026-000006 | demo-package@1.2.3 | Medium | 2026-12-01 | 2026-12-01 | active | 理由 | security",
            "必须晚于添加日期",
        ),
        # 负例：责任人缺失
        (
            "CVE-2026-000007 | demo-package@1.2.3 | Medium | 2026-12-01 | 2027-02-01 | active | 理由 | ",
            "缺少责任人",
        ),
        # 负例：责任人写成带空格姓名/团队名（非通用角色 token）
        (
            "CVE-2026-000008 | demo-package@1.2.3 | Medium | 2026-12-01 | 2027-02-01 | active | 理由 | Security Team",
            "不合法——只能填通用角色名",
        ),
        # 负例：状态非法
        (
            "CVE-2026-000009 | demo-package@1.2.3 | Medium | 2026-12-01 | 2027-02-01 | pending | 理由 | security",
            "状态不合法",
        ),
        # 负例：理由为空
        (
            "CVE-2026-000010 | demo-package@1.2.3 | Medium | 2026-12-01 | 2027-02-01 | active |  | security",
            "豁免理由不能为空",
        ),
        # 负例：添加日期在未来（可借虚假日期拉长 +6 月窗口）
        (
            "CVE-2026-000011 | demo-package@1.2.3 | Medium | 2027-06-01 | 2027-12-01 | active | 理由 | security",
            "晚于今天",
        ),
        # 负例：包名@版本格式坏
        (
            "CVE-2026-000012 | demo-package | Medium | 2026-12-01 | 2027-02-01 | active | 理由 | security",
            "包名@锁定版本 不合法",
        ),
    ],
)
def test_pip_audit_row_problems_are_caught(row: str, expected_fragment: str) -> None:
    errors = sce.validate_pip_audit_text(row, today=_TODAY)
    assert any(expected_fragment in error for error in errors), errors


def test_pip_audit_duplicate_vuln_id_is_rejected() -> None:
    """同一漏洞 ID 重复出现会被重复喂给 --ignore-vuln，必须判红。"""
    errors = sce.validate_pip_audit_text(f"{_GOOD_PIP_ROW}\n{_GOOD_PIP_ROW}\n", today=_TODAY)
    assert any("重复" in error for error in errors), errors


def test_pip_audit_print_args_only_emits_after_validation_passes() -> None:
    """``print-pip-audit-args``：合规清单输出参数串；不合规清单一律空串 + 错误（fail-closed）。"""
    ok_args, ok_errors = sce.pip_audit_ignore_args(f"{_GOOD_PIP_ROW}\n", today=_TODAY)
    assert ok_errors == []
    assert ok_args == "--ignore-vuln CVE-2026-000001"

    bad_args, bad_errors = sce.pip_audit_ignore_args(
        f"{_GOOD_PIP_ROW}\nCVE-2026-000002 | demo@1.0 | High | 2026-12-01 | 2027-01-01 | active\n",
        today=_TODAY,
    )
    assert bad_args == "", "校验失败时不得输出任何 --ignore-vuln 参数"
    assert bad_errors, "校验失败必须返回错误列表"


def test_backend_ci_and_ci_local_use_shared_validator_and_no_legacy_awk_ratchet() -> None:
    """CI 与本地共用同一校验器；旧 ``NF>=7`` 过期检查 / 无校验 awk 取参写法不得回流。"""
    workflow = _load_yaml(BACKEND_CI)
    steps = workflow["jobs"]["backend-security-scan"]["steps"]
    hygiene = next(s for s in steps if str(s.get("name", "")).startswith("Dependency audit ignore-list hygiene"))
    audit = next(s for s in steps if str(s.get("name", "")).startswith("Dependency audit (pip-audit)"))
    hygiene_run = hygiene["run"]
    audit_run = audit["run"]
    assert VALIDATOR_REL in hygiene_run and "check-pip-audit" in hygiene_run, (
        "backend-ci hygiene step 必须调用共享校验器 check-pip-audit"
    )
    assert "NF>=7" not in hygiene_run, "旧 NF>=7 口径（少列行被跳过）不得回流"
    assert "check-pip-audit" not in audit_run, "audit step 不应重复跑校验（参数生成器内部已校验）"
    assert VALIDATOR_REL in audit_run and "print-pip-audit-args" in audit_run, (
        "backend-ci pip-audit step 必须用同一校验器生成 --ignore-vuln 参数（校验不通过即 fail）"
    )
    assert "awk -F" not in audit_run, "禁止再绕过校验器用裸 awk 取第 1 列喂给 pip-audit"

    ci_local = CI_LOCAL.read_text(encoding="utf-8")
    assert VALIDATOR_REL in ci_local, "scripts/ci-local.sh 必须调用同一校验器"
    assert "check-pip-audit" in ci_local and "print-pip-audit-args" in ci_local, (
        "ci-local.sh 必须做清单 hygiene 校验并用校验通过的参数生成器调 pip-audit"
    )
    assert "awk -F' *[|] *' '{printf \"--ignore-vuln %s \", $1}'" not in ci_local, (
        "ci-local.sh 不得保留未经校验的 awk 取参路径"
    )
    # hygiene 失败必须真 fail（不能只 echo 后继续）
    hygiene_block = ci_local[ci_local.index("check-pip-audit") : ci_local.index("check-pip-audit") + 400]
    assert 'fail "pip-audit-ignores-hygiene"' in hygiene_block


# ── 2. pnpm 冷却豁免元数据（V4-新-3b）──────────────────────────────────────


def test_pnpm_workspace_real_file_has_valid_cooldown_and_exemption_metadata() -> None:
    """现行 pnpm-workspace.yaml：minimumReleaseAge ≥ 1440，每个豁免条目都有未过期元数据。"""
    text = PNPM_WORKSPACE.read_text(encoding="utf-8")
    errors = sce.validate_pnpm_cooldown_text(text, today=_TODAY, source="pnpm-workspace.yaml")
    assert errors == [], "pnpm-workspace.yaml 冷却豁免不合规：\n" + "\n".join(errors)

    data = yaml.safe_load(text)
    assert data["minimumReleaseAge"] == 1440
    assert data.get("minimumReleaseAgeExclude"), "minimumReleaseAgeExclude 若已整组清退请连同本断言更新"
    # 不得添加非 pnpm 认的顶层键（会破坏 pnpm install 的配置 schema）：只允许这些顶层键
    assert set(data) <= {"minimumReleaseAge", "minimumReleaseAgeExclude", "allowBuilds", "packages"}, (
        f"pnpm-workspace.yaml 出现不可预期的顶层键：{sorted(set(data) - {'minimumReleaseAge', 'minimumReleaseAgeExclude', 'allowBuilds', 'packages'})}"
    )
    # 每条 exclude 与 allowBuilds 的**紧邻上一行**必须是 `# exempt:` 元数据注释
    lines = text.splitlines()
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("- ") or re.match(r"^\s*['\"]?[@a-z0-9][^:]*['\"]?\s*:\s*(true|false)$", line):
            previous = lines[index - 1].strip() if index > 0 else ""
            assert previous.startswith("# exempt:"), (
                f"第 {index + 1} 行条目缺少紧邻上一行 `# exempt:` 元数据注释：{line}"
            )


def _pnpm_sample(
    *,
    min_age: int = 1440,
    exclude_comment: str | None = ("  # exempt: owner=security ; added=2026-12-01 ; review=2027-02-01 ; reason=演示"),
    age_kind: str = "default",
) -> str:
    lines = [f"minimumReleaseAge: {min_age}", "allowBuilds:"]
    if age_kind == "default":
        lines.append("  # exempt: owner=security ; added=2026-12-01 ; review=2027-02-01 ; reason=演示")
    lines.append("  '@swc/core': true")
    lines.append("minimumReleaseAgeExclude:")
    if exclude_comment is not None:
        lines.append(exclude_comment)
    lines.append("  - 'typescript-eslint@8.71.0'")
    return "\n".join(lines) + "\n"


def test_pnpm_cooldown_valid_sample_passes() -> None:
    assert sce.validate_pnpm_cooldown_text(_pnpm_sample(), today=_TODAY) == []


@pytest.mark.parametrize(
    ("sample", "expected_fragment"),
    [
        # 无元数据注释
        (_pnpm_sample(exclude_comment=None), "缺少紧邻上一行的 `# exempt:"),
        # 元数据已过期
        (
            _pnpm_sample(
                exclude_comment="  # exempt: owner=security ; added=2026-01-01 ; review=2026-06-01 ; reason=演示"
            ),
            "已过复评日期",
        ),
        # 元数据缺 owner
        (
            _pnpm_sample(exclude_comment="  # exempt: added=2026-12-01 ; review=2027-02-01 ; reason=演示"),
            "缺少责任人",
        ),
        # 元数据缺 reason
        (
            _pnpm_sample(exclude_comment="  # exempt: owner=security ; added=2026-12-01 ; review=2027-02-01 ; reason="),
            "reason 不能为空",
        ),
        # 元数据含未知字段
        (
            _pnpm_sample(
                exclude_comment="  # exempt: owner=security ; added=2026-12-01 ; review=2027-02-01 ; reason=演示 ; note=x"
            ),
            "未知字段",
        ),
        # 两行 exempt 注释（歧义）
        (
            _pnpm_sample(
                exclude_comment=(
                    "  # exempt: owner=security ; added=2026-12-01 ; review=2027-02-01 ; reason=演示\n"
                    "  # exempt: owner=security ; added=2026-12-01 ; review=2027-02-01 ; reason=演示2"
                )
            ),
            "多行 `# exempt:`",
        ),
        # 冷却期低于 24h 下限
        (_pnpm_sample(min_age=60), "小于 24h 冷却下限"),
        # 缺 minimumReleaseAge
        (
            "allowBuilds:\n  # exempt: owner=security ; added=2026-12-01 ; review=2027-02-01 ; reason=演示\n  '@swc/core': true\n",
            "缺少 minimumReleaseAge",
        ),
        # 豁免 review 超过 added+6 月
        (
            _pnpm_sample(
                exclude_comment="  # exempt: owner=security ; added=2026-12-01 ; review=2028-01-01 ; reason=演示"
            ),
            "超过添加日 +6 个月上限",
        ),
        # allowBuilds 条目缺元数据
        (_pnpm_sample(age_kind="missing"), "allowBuilds 条目 '@swc/core' 缺少"),
    ],
)
def test_pnpm_cooldown_problems_are_caught(sample: str, expected_fragment: str) -> None:
    errors = sce.validate_pnpm_cooldown_text(sample, today=_TODAY)
    assert any(expected_fragment in error for error in errors), errors


def test_frontend_ci_guardrails_job_runs_pnpm_cooldown_validator() -> None:
    """frontend-ci 的 guardrails-wired job 必须接线 pnpm 冷却校验（否则护栏永不执行）。"""
    workflow = _load_yaml(FRONTEND_CI)
    job = workflow["jobs"]["guardrails-wired"]
    runs = "\n".join(str(step.get("run", "")) for step in job["steps"])
    assert "supply_chain_exemptions.py" in runs and "check-pnpm-cooldown" in runs, (
        "guardrails-wired job 必须跑 pnpm 冷却豁免元数据校验"
    )
    assert "frontend/pnpm-workspace.yaml" in runs, "必须指向 frontend/pnpm-workspace.yaml"
    ci_local = CI_LOCAL.read_text(encoding="utf-8")
    assert "check-pnpm-cooldown" in ci_local, "scripts/ci-local.sh 也必须跑同一 pnpm 冷却校验"


# ── 3. Dependabot 覆盖（V4-新-7a）──────────────────────────────────────────


def test_dependabot_covers_backend_docker_compose_alongside_onlyoffice() -> None:
    """docker-compose ecosystem 必须同时覆盖 /deploy/onlyoffice 与 /backend。"""
    data = _load_yaml(DEPENDABOT)
    updates = data.get("updates") or []
    compose_dirs = {entry.get("directory") for entry in updates if entry.get("package-ecosystem") == "docker-compose"}
    assert "/deploy/onlyoffice" in compose_dirs, "既有 /deploy/onlyoffice docker-compose 条目不得丢"
    assert "/backend" in compose_dirs, (
        "缺 /backend 的 docker-compose Dependabot 条目：backend/docker-compose.yml 的 postgres/valkey 镜像无人盯"
    )
    backend_entry = next(
        e for e in updates if e.get("package-ecosystem") == "docker-compose" and e.get("directory") == "/backend"
    )
    assert backend_entry["schedule"]["interval"] == "weekly", "与 /deploy/onlyoffice 同口径 weekly"
    assert backend_entry.get("open-pull-requests-limit") == 5
    # 真实文件在 /backend 下确实存在，且含两个无 digest 的镜像。
    # 只约束「镜像名 + 版本 tag、未钉 digest」，不写死具体版本号——否则 Dependabot
    # 升级 postgres / valkey 大版本时，这条依赖覆盖测试会把升级 PR 必然打红。
    assert COMPOSE.is_file()
    services = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]
    postgres_image = services["postgres"]["image"]
    valkey_image = services["redis"]["image"]
    assert re.fullmatch(r"postgres:\d+(?:\.\d+)*", postgres_image), postgres_image
    assert re.fullmatch(r"valkey/valkey:\d+(?:-alpine)?", valkey_image), valkey_image
    assert "@sha256:" not in postgres_image and "@sha256:" not in valkey_image, "应为可被 Dependabot 跟进的 tag，不得钉 digest"


# ── 4. 周期扫描 + 冷却配置（V4-新-7b / V4-新-6）─────────────────────────────


@pytest.mark.parametrize("workflow_path", [FRONTEND_CI, APPLE_CI])
def test_frontend_and_apple_workflows_have_weekly_schedule(workflow_path: Path) -> None:
    """frontend-ci / apple-ci 必须有 weekly schedule，且 PR/push 的 paths 与 job 语义不被改坏。"""
    data = _load_yaml(workflow_path)
    triggers = _triggers(data)
    schedule = triggers.get("schedule")
    assert isinstance(schedule, list) and schedule, f"{workflow_path.name} 缺少 schedule 触发器"
    crons = [item.get("cron", "") for item in schedule]
    assert any(re.fullmatch(r"\d+ \d+ \* \* [0-6]", cron) for cron in crons), (
        f"{workflow_path.name} 的 schedule 应为 weekly（周几 + 时:分），实际 {crons}"
    )
    # pull_request / push 仍带 paths（不扩大 PR 触发面，merge-gate placeholder 前提不变）
    for event in ("pull_request", "push"):
        assert isinstance(triggers.get(event), dict), f"{workflow_path.name} 缺少 {event} 触发器"
        assert triggers[event].get("paths"), f"{workflow_path.name} 的 {event} 不应丢 paths 过滤"
    # 所有 job 不得按 event_name == 'schedule' 排除，也不得依赖 github.head_ref / PR-only 字段
    dumped = yaml.safe_dump(data.get("jobs", {}), allow_unicode=True)
    assert "github.head_ref" not in dumped, "workflow 不得引用仅 PR 才有的 head_ref（schedule 下会为空）"
    assert "github.event.pull_request" not in dumped, (
        "workflow 不得引用仅 PR 才有的 pull_request 事件字段（schedule 下不存在）"
    )
    # 不得含部署/发布类 job 或 run 命令（schedule 只跑审计/测试；步骤名不算）
    jobs = data.get("jobs", {})
    job_keys = "\n".join(jobs.keys()).lower()
    runs_lower = "\n".join(str(step.get("run", "")) for job in jobs.values() for step in job.get("steps", [])).lower()
    for forbidden in ("deploy", "publish", "release", "gh release"):
        assert forbidden not in job_keys, (
            f"{workflow_path.name} 出现部署/发布类 job：{forbidden!r}（schedule 不应触发发布）"
        )
        assert forbidden not in runs_lower, (
            f"{workflow_path.name} 的 run 命令出现部署/发布类 token {forbidden!r}（schedule 不应触发发布）"
        )


def test_schedule_crons_are_staggered_across_workflows() -> None:
    """各 workflow 的 schedule cron 不得完全撞在同一时刻（错开避免 runner 撞车）。"""
    crons_by_workflow: dict[str, list[str]] = {}
    for path in sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml")):
        triggers = _triggers(_load_yaml(path))
        schedule = triggers.get("schedule")
        if isinstance(schedule, list):
            crons_by_workflow[path.name] = [str(item.get("cron", "")) for item in schedule if "cron" in item]
    seen: dict[str, str] = {}
    duplicates: list[str] = []
    for workflow, crons in crons_by_workflow.items():
        for cron in crons:
            if cron in seen:
                duplicates.append(f"{cron}: {seen[cron]} 与 {workflow}")
            seen[cron] = workflow
    assert not duplicates, "schedule cron 撞车：\n" + "\n".join(duplicates)


def test_dependency_cooldown_config_backend_and_frontend_are_pinned() -> None:
    """V4-新-6：后端 uv exclude-newer 与前端 pnpm minimumReleaseAge 存在且值合理。"""
    pyproject_text = PYPROJECT.read_text(encoding="utf-8")
    matched = re.search(r'^exclude-newer\s*=\s*"([^"]+)"', pyproject_text, re.MULTILINE)
    assert matched, "backend/pyproject.toml 缺少 [tool.uv] exclude-newer（依赖冷却期）"
    raw_value = matched.group(1).strip()
    # 支持 "<N> days" / "<N>d" / "<N> hours" 等相对值；要求 ≥ 3 天（低于 3 天给投毒的发现窗口过短）
    days_match = re.fullmatch(r"(\d+)\s*(?:d|days?)", raw_value, re.IGNORECASE)
    hours_match = re.fullmatch(r"(\d+)\s*(?:h|hours?)", raw_value, re.IGNORECASE)
    seconds_match = re.fullmatch(r"(\d+)\s*(?:s|seconds?)", raw_value, re.IGNORECASE)
    if days_match:
        days = int(days_match.group(1))
    elif hours_match:
        days = int(hours_match.group(1)) / 24
    elif seconds_match:
        days = int(seconds_match.group(1)) / 86400
    else:
        pytest.fail(f"exclude-newer 值无法解析为冷却期：{raw_value!r}")
    assert days >= 3, f"exclude-newer={raw_value!r} 冷却窗口过短（应 ≥ 3 天）"

    pnpm_data = yaml.safe_load(PNPM_WORKSPACE.read_text(encoding="utf-8"))
    assert pnpm_data.get("minimumReleaseAge") == 1440, (
        f"frontend/pnpm-workspace.yaml minimumReleaseAge 应为 1440（24h），实际 {pnpm_data.get('minimumReleaseAge')!r}"
    )

    uv_lock_text = UV_LOCK.read_text(encoding="utf-8")
    span_match = re.search(r'^exclude-newer-span\s*=\s*"(P[^"]+)"', uv_lock_text, re.MULTILINE)
    assert span_match, "backend/uv.lock 缺少 [options] exclude-newer-span（与 pyproject exclude-newer 口径应一致）"
    assert span_match.group(1).startswith("P"), f"exclude-newer-span 应为 ISO-8601 duration：{span_match.group(1)!r}"
    expected_span = f"P{int(days) if days == int(days) else days}D"
    assert span_match.group(1) == expected_span, (
        f"uv.lock exclude-newer-span={span_match.group(1)!r} 与 pyproject exclude-newer={raw_value!r} 口径不一致"
    )

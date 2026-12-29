"""供应链豁免清单校验（pip-audit 豁免 + pnpm 发布冷却豁免）。

安全审查 V4（V4-新-3a / V4-新-3b）确认的两处棘轮可绕过：

1. ``backend/devtools/pip-audit-ignores.txt`` 旧格式只有 7 列（无责任人），
   ``backend-ci.yml`` 的 hygiene 步骤用 ``NF>=7`` 判过期——少列（6 列）或复评日
   为空/非日期的行会被过期检查跳过，却仍被 ``--ignore-vuln`` 使用；本地
   ``scripts/ci-local.sh`` 则完全没有过期检查。
2. ``frontend/pnpm-workspace.yaml`` 的 ``minimumReleaseAgeExclude`` / ``allowBuilds``
   没有任何原因/责任人/复评日期，也没有过期检查。

本模块是**唯一**校验实现：``backend-ci.yml``（backend-security-scan）、
``frontend-ci.yml``（guardrails-wired）、``scripts/ci-local.sh`` 与结构测试共同调用，
避免三处各写一份规则后漂移。刻意只用标准库（Ubuntu runner 的裸 ``python3`` 不保证
装 PyYAML）；``pnpm-workspace.yaml`` 的豁免元数据以紧邻条目的
``# exempt: owner=... ; added=YYYY-MM-DD ; review=YYYY-MM-DD ; reason=...``
注释承载，结构测试另用 ``yaml.safe_load`` 断言文件仍是合法 YAML 且值未走样。

口径：
- pip-audit：每个数据行必须恰好 8 列（ID | 包@版本 | 严重度 | 添加日期 | 复评日期 |
  状态 | 豁免理由 | 责任人），日期严格 ``YYYY-MM-DD`` 且真实存在，添加日不得晚于今天，
  复评日 > 添加日、≤ 添加日 + 6 个月、且不早于今天；状态 ∈ {active, stale}；
  理由非空；责任人必须是通用角色名（小写字母/数字/连字符，如 ``security``，不得填
  真实人名）；同一漏洞 ID 不许重复出现（重复等于重复传 ``--ignore-vuln``）。
- pnpm 冷却：``minimumReleaseAge`` 必须存在且为 ≥ 1440（24h）的整数分钟；
  ``allowBuilds`` 与 ``minimumReleaseAgeExclude`` 的每一条条目上一行（无空行隔开）
  必须紧跟一行 ``# exempt: ...``，含 owner/added/review/reason，日期与责任人校验同
  pip-audit（复评日 > 添加日、≤ +6 个月、未过期）。
"""

from __future__ import annotations

import argparse
import calendar
import re
import sys
from datetime import UTC, date, datetime
from pathlib import Path

MAX_REVIEW_MONTHS = 6
MIN_RELEASE_AGE_MINUTES = 1440

PIP_AUDIT_COLUMNS = 8
PIP_AUDIT_STATUSES = frozenset({"active", "stale"})
PIP_AUDIT_SEVERITIES = frozenset({"low", "medium", "high", "critical"})

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
#: 责任人只接受通用角色名（小写 token），从格式上挡住真实人名/带空格姓名/中文名。
_OWNER_RE = re.compile(r"^[a-z][a-z0-9-]{1,31}$")
_VULN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{3,}$")
_PACKAGE_RE = re.compile(r"^[^@\s|]+@[^@\s|]+$")
_EXEMPT_COMMENT_RE = re.compile(r"^\s*#\s*exempt:\s*(?P<body>.*?)\s*$")
_TOP_LEVEL_KV_RE = re.compile(r"^(?P<key>[A-Za-z][A-Za-z0-9_-]*):\s*(?P<value>.*)$")
_EXCLUDE_ITEM_RE = re.compile(r"^\s+-\s+(?P<quote>['\"]?)(?P<item>[^'\"\s#]+)(?P=quote)\s*(?:#.*)?$")
_ALLOW_BUILD_ITEM_RE = re.compile(
    r"^\s+(?P<quote>['\"]?)(?P<item>[^'\"\s#]+)(?P=quote)\s*:\s*(?P<value>true|false)\s*(?:#.*)?$"
)


def _today_utc() -> date:
    return datetime.now(UTC).date()


def add_months(anchor: date, months: int) -> date:
    """返回 ``anchor`` 之后 ``months`` 个自然月的日期（月末自动收敛到当月最后一天）。"""
    total = anchor.year * 12 + (anchor.month - 1) + months
    year, month_index = divmod(total, 12)
    month = month_index + 1
    day = min(anchor.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _parse_date(raw: str, *, label: str, where: str, errors: list[str]) -> date | None:
    if not _DATE_RE.match(raw):
        errors.append(f"{where}：{label} 必须是 YYYY-MM-DD 格式，实际 {raw!r}")
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        errors.append(f"{where}：{label} 不是合法日期：{raw!r}")
        return None


def _check_owner(owner: str, *, where: str, errors: list[str]) -> None:
    if not owner:
        errors.append(f"{where}：缺少责任人（owner 列/字段不能为空，须为通用角色名如 security）")
    elif not _OWNER_RE.match(owner):
        errors.append(
            f"{where}：责任人 {owner!r} 不合法——只能填通用角色名（小写字母/数字/连字符，如 security），不得填真实人名"
        )


def _check_added_not_future(added: date | None, *, today: date, where: str, errors: list[str]) -> None:
    """添加日期不得晚于今天：否则可借「未来添加日」把 +6 个月复评窗口往后拖。"""
    if added is not None and added > today:
        errors.append(f"{where}：添加日期 {added.isoformat()} 晚于今天 {today.isoformat()}，不能虚报未来日期")


def _check_review_window(
    *, added: date | None, review: date | None, today: date, where: str, errors: list[str]
) -> None:
    if added is None or review is None:
        return
    if review <= added:
        errors.append(f"{where}：复评日期 {review.isoformat()} 必须晚于添加日期 {added.isoformat()}")
        return
    latest = add_months(added, MAX_REVIEW_MONTHS)
    if review > latest:
        errors.append(
            f"{where}：复评日期 {review.isoformat()} 超过添加日 +{MAX_REVIEW_MONTHS} 个月上限"
            f"（最晚 {latest.isoformat()}）——豁免不得一次续到长期"
        )
    if review < today:
        errors.append(
            f"{where}：豁免已过复评日期（{review.isoformat()} < 今天 {today.isoformat()}），请复评后清退或续期"
        )


def validate_pip_audit_text(
    text: str, *, today: date | None = None, source: str = "pip-audit-ignores.txt"
) -> list[str]:
    """校验 pip-audit 豁免清单全文，返回错误列表（空列表=通过）。"""
    today = today or _today_utc()
    errors: list[str] = []
    seen_vuln_ids: dict[str, int] = {}
    rows = 0

    for lineno, raw in enumerate(text.splitlines(), 1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        where = f"{source}:{lineno}"
        parts = [part.strip() for part in stripped.split("|")]
        if len(parts) != PIP_AUDIT_COLUMNS:
            errors.append(
                f"{where}：必须恰好 {PIP_AUDIT_COLUMNS} 列"
                "（漏洞ID|包名@锁定版本|严重度|添加日期|复评日期|状态|豁免理由|责任人），"
                f"实际 {len(parts)} 列——所有数据行都会被 --ignore-vuln 使用，少列不得跳过检查"
            )
            continue
        rows += 1
        vuln_id, package, severity, added_raw, review_raw, status, reason, owner = parts

        if not _VULN_ID_RE.match(vuln_id):
            errors.append(f"{where}：漏洞 ID 不合法：{vuln_id!r}")
        elif vuln_id in seen_vuln_ids:
            errors.append(
                f"{where}：漏洞 ID {vuln_id} 重复（首次出现于第 {seen_vuln_ids[vuln_id]} 行）"
                "——重复条目会被重复喂给 --ignore-vuln"
            )
        else:
            seen_vuln_ids[vuln_id] = lineno

        if not _PACKAGE_RE.match(package):
            errors.append(f"{where}：包名@锁定版本 不合法（需形如 pillow@13.0.0）：{package!r}")
        if severity.lower() not in PIP_AUDIT_SEVERITIES:
            errors.append(f"{where}：严重度不合法：{severity!r}（允许 Low/Medium/High/Critical）")

        added = _parse_date(added_raw, label="添加日期", where=where, errors=errors)
        review = _parse_date(review_raw, label="复评日期", where=where, errors=errors)
        _check_added_not_future(added, today=today, where=where, errors=errors)
        _check_review_window(added=added, review=review, today=today, where=where, errors=errors)

        if status not in PIP_AUDIT_STATUSES:
            errors.append(f"{where}：状态不合法：{status!r}（只允许 active / stale）")
        if not reason.strip():
            errors.append(f"{where}：豁免理由不能为空")
        _check_owner(owner, where=where, errors=errors)

    if rows == 0 and any(line.strip() for line in text.splitlines() if not line.lstrip().startswith("#")):
        # 有非注释内容却一条合法数据行都没解析出来（例如整段被写坏）——上面已报列数错，这里兜底。
        errors.append(f"{source}：没有解析出任何豁免行，请检查清单格式")
    return errors


def _parse_exempt_metadata(comment_lines: list[str]) -> tuple[dict[str, str] | None, str | None]:
    """从紧邻条目的注释块中取最后一行 ``# exempt:`` 并解析为键值对。"""
    candidates = []
    for line in comment_lines:
        matched = _EXEMPT_COMMENT_RE.match(line)
        if matched is not None:
            candidates.append(matched.group("body"))
    if not candidates:
        return (
            None,
            "缺少紧邻上一行的 `# exempt: owner=... ; added=YYYY-MM-DD ; review=YYYY-MM-DD ; reason=...` 元数据注释",
        )
    if len(candidates) > 1:
        return None, "同一条目上方出现多行 `# exempt:` 元数据（只能保留一行，避免歧义）"
    body = candidates[0]
    fields: dict[str, str] = {}
    for chunk in body.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "=" not in chunk:
            return None, f"元数据片段缺少 `=`：{chunk!r}"
        key, value = chunk.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            return None, f"元数据片段缺少字段名：{chunk!r}"
        if key in fields:
            return None, f"元数据字段 {key!r} 重复"
        fields[key] = value
    return fields, None


def validate_pnpm_cooldown_text(
    text: str, *, today: date | None = None, source: str = "pnpm-workspace.yaml"
) -> list[str]:
    """校验 pnpm 冷却配置与豁免元数据，返回错误列表（空列表=通过）。"""
    today = today or _today_utc()
    errors: list[str] = []
    minimum_release_age: int | None = None
    section: str | None = None
    pending_comments: list[str] = []
    seen_items: set[str] = set()
    counts: dict[str, int] = {"allowBuilds": 0, "minimumReleaseAgeExclude": 0}

    for lineno, raw in enumerate(text.splitlines(), 1):
        where = f"{source}:{lineno}"
        stripped = raw.strip()
        if not stripped:
            pending_comments = []
            continue
        if stripped.startswith("#"):
            pending_comments.append(raw)
            continue

        if not raw[0].isspace():
            pending_comments = []
            matched_kv = _TOP_LEVEL_KV_RE.match(stripped)
            section = None
            if matched_kv is None:
                errors.append(f"{where}：无法解析的顶层行：{stripped!r}")
                continue
            key = matched_kv.group("key")
            value = matched_kv.group("value").split("#", 1)[0].strip()
            if key == "minimumReleaseAge":
                if not re.fullmatch(r"\d+", value):
                    errors.append(f"{where}：minimumReleaseAge 必须是整数分钟数，实际 {value!r}")
                else:
                    minimum_release_age = int(value)
            elif key in {"allowBuilds", "minimumReleaseAgeExclude"}:
                section = key
                if value:
                    errors.append(f"{where}：{key} 应以块（缩进列表/映射）形式维护，不能写成行内值")
            # 其他顶层键（workspace 配置等）不归本校验管。
            continue

        if section is None:
            # 不属于受管 section 的缩进行（例如未来其他配置的子键）跳过。
            pending_comments = []
            continue

        item: str | None = None
        if section == "minimumReleaseAgeExclude":
            matched = _EXCLUDE_ITEM_RE.match(raw)
            if matched is None:
                errors.append(f"{where}：无法解析 minimumReleaseAgeExclude 条目：{stripped!r}")
                pending_comments = []
                continue
            item = matched.group("item")
        else:  # allowBuilds
            matched = _ALLOW_BUILD_ITEM_RE.match(raw)
            if matched is None:
                errors.append(f"{where}：无法解析 allowBuilds 条目：{stripped!r}")
                pending_comments = []
                continue
            item = matched.group("item")

        if item in seen_items:
            errors.append(f"{where}：条目 {item!r} 重复出现")
        seen_items.add(item)
        counts[section] += 1

        metadata, metadata_error = _parse_exempt_metadata(pending_comments)
        pending_comments = []
        if metadata_error is not None or metadata is None:
            errors.append(f"{where}：{section} 条目 {item!r} {metadata_error or '缺少元数据'}")
            continue

        unknown = sorted(set(metadata) - {"owner", "added", "review", "reason"})
        if unknown:
            errors.append(f"{where}：{item!r} 元数据含未知字段 {unknown}（只允许 owner/added/review/reason）")
        owner = metadata.get("owner", "")
        _check_owner(owner, where=f"{where}（{item}）", errors=errors)
        added = _parse_date(metadata.get("added", ""), label="added", where=f"{where}（{item}）", errors=errors)
        review = _parse_date(metadata.get("review", ""), label="review", where=f"{where}（{item}）", errors=errors)
        _check_added_not_future(added, today=today, where=f"{where}（{item}）", errors=errors)
        _check_review_window(added=added, review=review, today=today, where=f"{where}（{item}）", errors=errors)
        if not metadata.get("reason", "").strip():
            errors.append(f"{where}：{item!r} 元数据 reason 不能为空")

    if minimum_release_age is None:
        errors.append(f"{source}：缺少 minimumReleaseAge（发布冷却期，必须 ≥ {MIN_RELEASE_AGE_MINUTES} 分钟）")
    elif minimum_release_age < MIN_RELEASE_AGE_MINUTES:
        errors.append(
            f"{source}：minimumReleaseAge={minimum_release_age} 小于 24h 冷却下限 {MIN_RELEASE_AGE_MINUTES} 分钟"
        )
    if counts["allowBuilds"] == 0 and counts["minimumReleaseAgeExclude"] == 0:
        # 没有豁免条目也可接受（说明已全部清退）；但若两个 section 有内容却一条都没解析出来，
        # 循环里已经逐行报错。
        pass
    return errors


def pip_audit_ignore_args(
    text: str, *, today: date | None = None, source: str = "pip-audit-ignores.txt"
) -> tuple[str, list[str]]:
    """校验通过后输出 ``--ignore-vuln <ID> ...`` 参数串；校验失败返回 ``(\"\", errors)``。"""
    errors = validate_pip_audit_text(text, today=today, source=source)
    if errors:
        return "", errors
    ids = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        ids.append(stripped.split("|", 1)[0].strip())
    return " ".join(f"--ignore-vuln {vuln_id}" for vuln_id in ids), []


def _emit_result(label: str, path: Path, errors: list[str]) -> int:
    # 刻意不用 print()：仓库 pre-commit 的 forbid-added-print 钩子会拦新增 print 调用。
    if errors:
        sys.stderr.write(f"{label} 校验失败（{path}）：\n")
        for error in errors:
            sys.stderr.write(f"  - {error}\n")
        return 1
    sys.stdout.write(f"{label} 校验通过：{path}\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="供应链豁免清单（pip-audit / pnpm 冷却）校验")
    subparsers = parser.add_subparsers(dest="command", required=True)
    pip_parser = subparsers.add_parser("check-pip-audit", help="校验 pip-audit-ignores.txt")
    pip_parser.add_argument("path", type=Path)
    args_parser = subparsers.add_parser(
        "print-pip-audit-args", help="校验 pip-audit-ignores.txt 并输出 --ignore-vuln 参数串"
    )
    args_parser.add_argument("path", type=Path)
    pnpm_parser = subparsers.add_parser("check-pnpm-cooldown", help="校验 pnpm-workspace.yaml 冷却豁免")
    pnpm_parser.add_argument("path", type=Path)
    args = parser.parse_args(argv)

    path: Path = args.path
    if not path.is_file():
        sys.stderr.write(f"找不到文件：{path}\n")
        return 1
    text = path.read_text(encoding="utf-8")
    if args.command == "check-pip-audit":
        return _emit_result("pip-audit 豁免清单", path, validate_pip_audit_text(text, source=str(path)))
    if args.command == "print-pip-audit-args":
        ignore_args, errors = pip_audit_ignore_args(text, source=str(path))
        if errors:
            _emit_result("pip-audit 豁免清单", path, errors)
            return 1
        sys.stdout.write(f"{ignore_args}\n")
        return 0
    if args.command == "check-pnpm-cooldown":
        return _emit_result("pnpm 冷却豁免元数据", path, validate_pnpm_cooldown_text(text, source=str(path)))
    parser.error(f"未知命令：{args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

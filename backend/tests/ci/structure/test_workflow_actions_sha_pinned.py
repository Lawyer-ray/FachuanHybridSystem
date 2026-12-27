"""GitHub Actions 供应链守卫：workflow 的每个 ``uses:`` 都必须钉到 40 位 commit SHA。

D-BENCHMARK §2.11：tag（``@v7`` / ``@stable``）是可变引用——上游把 tag 移到新提交
（或仓库被接管后重打 tag）时，CI 会在本仓不改任何一行的情况下执行新代码。钉到
``owner/repo@<40 位小写 hex> # <版本注释>`` 后，升级必须经过一次可见的 PR diff，
Dependabot 的 ``github-actions`` 生态也会保持 SHA 形式继续更新。

只解析 YAML 原文里的 ``uses:`` 行（``yaml.safe_load`` 会丢注释，而 ``# vX.Y.Z``
版本注释是人工审计的关键线索），纯正则实现、不依赖网络或 action 目录清单。
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"

#: YAML 里的 ``uses:`` 行：``- uses: owner/repo@ref # 注释``
_USES_LINE = re.compile(r"^\s*(?:-\s*)?uses:\s*(?P<ref>\S+)(?P<rest>.*)$")
#: 合法钉法：``owner/repo[/path]@<40 位小写 commit SHA>``
_PINNED_SHA = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*@[0-9a-f]{40}$")
#: 版本注释：`` # v7.0.1`` / `` # 1.120.0``
_VERSION_COMMENT = re.compile(r"^\s+#\s*\S")


def _workflow_files() -> list[Path]:
    return sorted(p for p in WORKFLOWS.iterdir() if p.is_file() and p.suffix in {".yml", ".yaml"})


def _uses_lines(path: Path) -> list[tuple[int, str, str]]:
    rows: list[tuple[int, str, str]] = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        matched = _USES_LINE.match(raw)
        if matched is not None:
            rows.append((lineno, matched.group("ref"), matched.group("rest")))
    return rows


def test_workflows_have_action_uses() -> None:
    files = _workflow_files()
    assert files, "找不到 .github/workflows/*.yml"
    assert any(_uses_lines(p) for p in files), "所有 workflow 都没有 uses: 行——守卫扫错了目录？"


def test_every_workflow_uses_is_pinned_to_commit_sha_with_version_comment() -> None:
    problems: list[str] = []
    for path in _workflow_files():
        for lineno, ref, rest in _uses_lines(path):
            shown = f"{path.relative_to(REPO_ROOT)}:{lineno}"
            if ref.startswith("./"):
                continue
            if not _PINNED_SHA.match(ref):
                problems.append(f"{shown}：{ref} 未钉 40 位 commit SHA（tag/分支是可变引用）")
                continue
            if not _VERSION_COMMENT.match(rest):
                problems.append(f"{shown}：{ref} 缺少 `# <版本>` 注释（升级审计需要人眼可读版本）")
    assert not problems, "GitHub Actions 供应链钉法不合规：\n" + "\n".join(problems)

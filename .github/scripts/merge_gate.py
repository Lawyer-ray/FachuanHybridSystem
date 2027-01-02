#!/usr/bin/env python3
"""merge-gate placeholder 规划器（W4，参考 LibreChat `.github/scripts/merge-gate.mjs`）。

## 为什么存在

GitHub 分支保护里一旦把**带 paths 过滤**的 workflow 里的 job 设为 required status check，
不满足 paths 的 PR（例如纯文档 / 纯 Android PR）根本不会触发该 workflow，required check
就永远停在 "Expected — Waiting for status to be reported"，PR 合不了（`enforce_admins`
下连 owner 也无法 --admin 绕过）。

`merge-gate.yml` 在每个 PR 上运行（`pull_request_target`，workflow 与脚本来自 base/
默认分支，不执行 PR 里的脚本）：`plan` 用 GitHub API 查本次 PR head 实际启动了哪些
pathway-filtered workflow，对**没有启动**的那些，把它们的 check context 交给
`placeholder` job 用同名 job 上报 success。已经启动的 suite 绝不上报 placeholder——同一个
context 只能由一个 job 报（否则同一提交上会出现两条同名 check）。

## 保守边界（刻意不做的事）

- 只处理 `pull_request_target` 事件；`push` 不跑（main 上的 push 不受 required checks 约束）。
- 只列**无重名歧义**的 check：`android-ci.yml` / `apple-ci.yml` / `windows-ci.yml` 的 job
  都叫 `build`，同名 context 在分支保护里分不清是哪一个 workflow，owner 不应把它设为
  required（需先把 job 名改成互不相同，另案处理）；`linux-ci.yml` 同理不纳入。
- 查询失败时重试（默认 3 次 × 10s）；最后一次仍失败 → plan 失败（红），**不**补 placeholder
  （宁可让 owner 看到查询失败，也不在同一 context 上撞出两条 check）。
- 本 workflow 不改 branch protection：required checks 是 owner 在 GitHub Settings 操作。

## 建议 owner 设为 required 的 check 清单（context 名与 `SUITES` 逐字一致）

| workflow（paths 过滤） | 建议 required 的 context |
|:--|:--|
| `backend-ci.yml`（`backend/**` / `changelog/**` / `scripts/changelog-*.sh` / `.pre-commit-config.yaml` / `scripts/check-openapi-fresh.sh` / 自身 yml） | `backend-security-guard`、`privacy-review`、`backend-lint (3.12)`、`backend (3.12)` |
| `frontend-ci.yml`（`frontend/**` / `scripts/check-guardrails-wired.mjs` / 自身 yml） | `guardrails-wired`、`frontend` |
| `container-scan.yml`（`backend/Dockerfile` / `.dockerignore` / `pyproject.toml` / `uv.lock` / `backend/docker/**` / `deploy/onlyoffice/compose.yaml` / 自身 yml） | `backend-image`、`onlyoffice-image` |

`Alerts gate`（`codeql.yml`）的 `pull_request` 已刻意不加 paths 过滤，永远会自己上报，
不在本表里。
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Suite:
    """一个带 paths 过滤的 workflow 以及它未被触发时需要补报的 check context。"""

    workflow: str
    contexts: tuple[str, ...]


#: 受管 suite 清单（结构测试 `test_merge_gate_workflow.py` 会核对每个 context 与
#: 对应 workflow 实际 job 名 / matrix 展开逐字一致，防 job 改名或 matrix 变动后漂移）。
SUITES: tuple[Suite, ...] = (
    Suite(
        workflow="backend-ci.yml",
        contexts=(
            "backend-security-guard",
            "privacy-review",
            "backend-lint (3.12)",
            "backend (3.12)",
        ),
    ),
    Suite(
        workflow="frontend-ci.yml",
        contexts=(
            "guardrails-wired",
            "frontend",
        ),
    ),
    Suite(
        workflow="container-scan.yml",
        contexts=(
            "backend-image",
            "onlyoffice-image",
        ),
    ),
)

PLAN_ATTEMPTS = 3
PLAN_INTERVAL_SECONDS = 10.0


def plan(
    *,
    started: Callable[[str], bool],
    suites: tuple[Suite, ...] = SUITES,
    attempts: int = PLAN_ATTEMPTS,
    interval: float = PLAN_INTERVAL_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> list[str]:
    """返回本次 PR head **未启动**的 suite 应补报的 context 列表。

    `started(workflow)` 返回该 workflow 是否已为本次 PR 启动 run。查询异常/超时视为
    「尚未确认启动」并在下一轮重试；最后一次仍失败则向上抛（fail loud，不补 placeholder，
    防同一 context 被报两次）。workflow run 与 PR 事件是同一批创建的，仍缺的 suite 就是被
    paths 过滤掉了。
    """

    def _failed(error: BaseException) -> None:
        raise error

    remaining: list[Suite] = list(suites)
    last_error: BaseException | None = None
    for attempt in range(1, attempts + 1):
        is_last = attempt >= attempts
        next_remaining: list[Suite] = []
        for suite in remaining:
            try:
                did_start = started(suite.workflow)
            except Exception as exc:
                if is_last:
                    last_error = exc
                    log(f"::error::查询 {suite.workflow} 的 pull_request runs 失败：{exc}")
                else:
                    log(f"warning: 查询 {suite.workflow} 失败（第 {attempt}/{attempts} 次），稍后重试：{exc}")
                next_remaining.append(suite)
                continue
            if not did_start:
                next_remaining.append(suite)
        remaining = next_remaining
        if not remaining:
            return []
        if not is_last:
            sleep(interval)
    if last_error is not None:
        _failed(last_error)
    return [context for suite in remaining for context in suite.contexts]


def _http_started(workflow: str, *, repo: str, head_sha: str, token: str) -> bool:
    # 固定 https 的 GitHub API 主机（GITHUB_API_URL 在 GitHub Actions 里也是 https）；
    # 明确校协议 + urllib.request.urlopen 只做 GET，防 S310 的 file:/自定义 scheme 误用。
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    if not api.startswith("https://"):
        raise RuntimeError(f"GITHUB_API_URL 必须是 https：{api!r}")
    url = f"{api}/repos/{repo}/actions/workflows/{workflow}/runs?event=pull_request&head_sha={head_sha}&per_page=1"
    request = urllib.request.Request(  # noqa: S310 - 已校验 https 前缀
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310 - 已校验 https 前缀
        payload = json.loads(response.read().decode("utf-8"))
    return int(payload.get("total_count", 0)) > 0


def known_contexts(suites: tuple[Suite, ...] = SUITES) -> frozenset[str]:
    """返回固定 SUITES 白名单里的全部 context（供 plan 输出前自检）。"""
    return frozenset(context for suite in suites for context in suite.contexts)


def _validate_contexts(contexts: list[str], suites: tuple[Suite, ...] = SUITES) -> list[str]:
    """只允许 SUITES 白名单里的 context；任何非法值抛错（fail-closed）。"""
    allowed = known_contexts(suites)
    unknown = sorted(set(contexts) - allowed)
    if unknown:
        raise RuntimeError(f"plan 输出了固定 SUITES 白名单之外的 context：{unknown}")
    return contexts


def _write_contexts(contexts: list[str]) -> None:
    line = f"contexts={json.dumps(contexts)}\n"
    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with open(output_path, "a", encoding="utf-8") as handle:
            handle.write(line)
    print(f"placeholder contexts: {contexts}")


def _run_plan() -> None:
    head_sha = os.environ.get("HEAD_SHA", "")
    if len(head_sha) != 40 or any(ch not in "0123456789abcdef" for ch in head_sha):
        raise SystemExit("HEAD_SHA 必须是 PR head 的 40 位小写 commit SHA")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("GITHUB_TOKEN", "")
    if not repo or not token:
        raise SystemExit("缺少 GITHUB_REPOSITORY / GITHUB_TOKEN")

    contexts = plan(
        started=lambda workflow: _http_started(workflow, repo=repo, head_sha=head_sha, token=token),
    )
    _write_contexts(_validate_contexts(contexts))


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] != "plan":
        print("usage: merge_gate.py plan", file=sys.stderr)
        return 2
    try:
        _run_plan()
    except SystemExit:
        raise
    except Exception as exc:
        print(f"::error::merge-gate plan 失败：{exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

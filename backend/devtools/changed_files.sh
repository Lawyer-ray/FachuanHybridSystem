#!/usr/bin/env bash
# changed_files.sh — Compute changed Python files for CI and local checks.
#
# Usage:
#   ./devtools/changed_files.sh [BASE_REF]
#
# If BASE_REF is not provided:
#   - In CI (GITHUB_BASE_REF set): use $GITHUB_BASE_REF (merge-base for PRs)
#   - Otherwise: try upstream branch, then HEAD~1, then "main"
#
# Output: one changed .py file per line, relative to backend/ root,
#         with the "backend/" prefix stripped (for ruff/mypy consumption).
#
# Scope: apps/ + mcp_server/（D-BENCHMARK §2.6：mcp_server 是运行时安全敏感源码，
# 必须与 apps 同一口径进 changed-files 门）。apiSystem 不在 changed-files 门内：
# 它存量有 13 条 mypy 错，改了会让普通 PR 无故变红——由 curated gate 单点覆盖。

set -euo pipefail

BASE="${1:-}"

if [ -z "$BASE" ]; then
    if [ -n "${GITHUB_BASE_REF:-}" ]; then
        # CI: use the merge base of the PR
        BASE="origin/${GITHUB_BASE_REF}"
    else
        # Local: try upstream, then HEAD~1, then main
        UPSTREAM=$(git rev-parse --abbrev-ref @{u} 2>/dev/null | sed 's|origin/||' || true)
        if [ -n "$UPSTREAM" ] && git rev-parse "$UPSTREAM" &>/dev/null; then
            BASE="$UPSTREAM"
        elif git rev-parse HEAD~1 &>/dev/null; then
            BASE="HEAD~1"
        else
            BASE="main"
        fi
    fi
fi

# If base doesn't exist, try merge-base
if ! git rev-parse "$BASE" &>/dev/null; then
    BASE=$(git merge-base HEAD HEAD~1 2>/dev/null || echo "")
fi

if [ -z "$BASE" ]; then
    echo "ERROR: Cannot determine base ref" >&2
    exit 1
fi

# Compute changed files
CHANGED=$(git diff --name-only --diff-filter=ACMRT "$BASE" HEAD 2>/dev/null | grep -E '^backend/(apps|mcp_server)/.*\.py$$' | sed 's|^backend/||' || true)

if [ -z "$CHANGED" ]; then
    exit 0
fi

echo "$CHANGED"

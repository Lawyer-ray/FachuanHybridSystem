"""LLM-based privacy review for changed files.

Uses Claude Code CLI to detect PII that regex cannot catch:
real person names, company names, court case numbers, addresses, etc.

Requires: `claude` CLI installed locally (npm i -g @anthropic-ai/claude-code)
and ``ANTHROPIC_API_KEY`` (or Claude CLI auth).

Security notes (D-BENCHMARK §2.9):
- This script is **not** executed on ``pull_request`` events with secrets. CI runs the
  deterministic regex privacy gate (``security_guard.py --check privacy``) on PRs and
  runs this LLM audit only from the trusted-events workflow ``privacy-review-llm.yml``
  (``workflow_dispatch`` / ``schedule``), checking out ``main``; PR-controlled code is
  never executed with the secret.
- Set ``FACHUAN_PRIVACY_REVIEW_STRICT=1`` to fail closed: missing CLI / key, CLI
  timeouts/non-zero exits and malformed or unparsable output exit non-zero instead of
  silently passing. Without the env var (local default), failures print a warning and
  are treated as advisory for backwards compatibility.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from typing import Any

#: Maximum characters sent to Claude in one request. Added lines beyond this budget
#: are split into additional chunks (never silently dropped like the old 8000-char cut).
MAX_CHARS_PER_REQUEST = 8000

#: Strict-mode env switch: any of these values turns advisory skips into hard failures.
_STRICT_ENV = "FACHUAN_PRIVACY_REVIEW_STRICT"
_TRUTHY = frozenset({"1", "true", "yes", "on"})

SYSTEM_PROMPT = """\
你是一个隐私信息审查专家。你的任务是检查代码/文档变更中是否包含真实的个人隐私信息。

需要检测的隐私信息类型：
1. 真实人名（非示例名，如"张三"、"李四"这种常见占位符不算）
2. 真实公司/组织名称
3. 法院案号（如"(2024)粤01民初123号"）
4. 真实地址（具体到门牌号的地址）
5. 身份证号、手机号、银行卡号
6. 其他可识别个人身份的信息

不算隐私信息的：
- 代码中的变量名、函数名、类名
- 测试用的占位符（如"张三"、"测试用户"、"example"）
- 已脱敏的内容（如"138****1234"、"张*三"）
- 技术文档中的通用描述
- URL、文件路径、配置项

对每个文件，分析新增的行（以 + 开头的行），判断是否包含真实隐私信息。

返回严格的 JSON 格式（不要包含 markdown 代码块标记）：
{"issues": [{"file": "文件路径", "line": "涉及的原文片段", "reason": "说明为什么这是隐私信息"}]}

如果没有发现问题，返回：{"issues": []}
"""

USER_PROMPT_TEMPLATE = """\
请检查以下文件变更中的隐私信息：

文件：{filepath}

新增内容：
{added_lines}

请返回 JSON 格式的审查结果。"""


class PrivacyReviewError(RuntimeError):
    """LLM 复审无法得出可信结论（缺依赖 / CLI 失败 / 输出解析失败）。

    Strict 模式下必须转为非零退出（fail-closed）；非 strict 模式下调用方可以降级为
    警告并放行（仅用于本地兼容，CI 审计工作流始终开 strict）。
    """


def strict_mode() -> bool:
    """是否启用 fail-closed 严格模式（``FACHUAN_PRIVACY_REVIEW_STRICT=1``）。"""
    return os.environ.get(_STRICT_ENV, "").strip().lower() in _TRUTHY


def _run_git(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, check=False)


def _git_error_detail(result: subprocess.CompletedProcess[str]) -> str:
    # 只给退出码和短错误说明，不打印 diff 内容 / 凭据
    return f"exit={result.returncode}"


def _get_changed_files(base: str, head: str) -> list[str]:
    result = _run_git(["git", "diff", "--name-only", "--diff-filter=ACMR", f"{base}..{head}"])
    if result.returncode != 0:
        raise PrivacyReviewError(f"git diff --name-only failed ({_git_error_detail(result)})")
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def _get_added_lines(filepath: str, base: str, head: str) -> list[tuple[int, str]]:
    result = _run_git(["git", "diff", f"{base}..{head}", "-U0", "--", filepath])
    if result.returncode != 0:
        raise PrivacyReviewError(f"git diff failed for {filepath} ({_git_error_detail(result)})")
    lines: list[tuple[int, str]] = []
    current_line = 0
    for line in result.stdout.splitlines():
        if line.startswith("@@"):
            match = re.search(r"\+(\d+)", line)
            if match:
                current_line = int(match.group(1)) - 1
            continue
        if line.startswith("+") and not line.startswith("+++"):
            current_line += 1
            lines.append((current_line, line[1:]))
            continue
        if line.startswith("-"):
            continue
        current_line += 1
    return lines


def _chunk_added_lines(
    added_lines: list[tuple[int, str]],
    max_chars: int = MAX_CHARS_PER_REQUEST,
) -> list[list[tuple[int, str]]]:
    """把新增行按字符预算切成多片，**每一行都送审**。

    旧实现把整个文件的新增行截断到前 8000 字符（``... (truncated)``），超出的
    隐私内容永远不会被模型看到。这里改为多片：普通行整行进入某一片；单行超过预算时
    把该行切成多段（同一行号），确保没有内容被静默丢弃。
    """
    if max_chars <= 2:
        raise ValueError("max_chars must be > 2")
    piece_limit = max_chars - 2  # 留出 "+ " 前缀
    chunks: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    current_size = 0

    def flush() -> None:
        nonlocal current, current_size
        if current:
            chunks.append(current)
            current = []
            current_size = 0

    for lineno, content in added_lines:
        step = max(1, min(piece_limit, max(1, len(content))))
        pieces = [content[i : i + step] for i in range(0, max(1, len(content)), step)] or [""]
        for piece in pieces:
            rendered_len = len(piece) + 2  # "+ "
            if current and current_size + rendered_len + 1 > max_chars:
                flush()
            current.append((lineno, piece))
            current_size += rendered_len + 1
    flush()
    return chunks


def _strip_markdown_fence(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.split("\n", 1)[1] if "\n" in stripped else stripped[3:]
    if stripped.endswith("```"):
        stripped = stripped[:-3]
    return stripped.strip()


def _parse_issues_payload(text: str, filepath: str) -> list[dict[str, Any]]:
    """解析模型输出的 ``{"issues": [...]}``；任何偏差都抛 PrivacyReviewError。"""
    cleaned = _strip_markdown_fence(text)
    if not cleaned:
        raise PrivacyReviewError(f"Claude CLI returned empty result for {filepath}")
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise PrivacyReviewError(f"Failed to parse Claude output for {filepath}: {exc.msg}") from exc
    if not isinstance(parsed, dict):
        raise PrivacyReviewError(f"Claude output for {filepath} is not a JSON object")
    issues = parsed.get("issues")
    if not isinstance(issues, list):
        raise PrivacyReviewError(f"Claude output for {filepath} is missing an issues array")
    return [item for item in issues if isinstance(item, dict)]


def _review_chunk(filepath: str, added_lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """Send one chunk of added lines to Claude Code CLI for privacy review.

    Raises ``PrivacyReviewError`` for transport / CLI / parse failures so strict mode
    can fail closed instead of silently returning ``[]``.
    """
    if not added_lines:
        return []

    lines_text = "\n".join(f"+ {content}" for _, content in added_lines)
    user_msg = USER_PROMPT_TEMPLATE.format(filepath=filepath, added_lines=lines_text)
    prompt = f"{SYSTEM_PROMPT}\n\n{user_msg}"

    claude_bin = shutil.which("claude")
    if not claude_bin:
        raise PrivacyReviewError("`claude` CLI not found. Install with: npm i -g @anthropic-ai/claude-code")
    try:
        result = subprocess.run(
            [
                claude_bin,
                "--bare",
                "-p",
                "--output-format",
                "json",
                "--tools",
                "",
                "--no-session-persistence",
                prompt,
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise PrivacyReviewError(f"Claude CLI timed out for {filepath}") from exc
    except FileNotFoundError as exc:
        raise PrivacyReviewError("`claude` CLI not found. Install with: npm i -g @anthropic-ai/claude-code") from exc

    if result.returncode != 0:
        raise PrivacyReviewError(
            f"Claude CLI failed for {filepath} (exit {result.returncode}); stderr omitted to avoid leaking content"
        )

    try:
        envelope = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise PrivacyReviewError(f"Claude CLI returned a non-JSON envelope for {filepath}") from exc
    if not isinstance(envelope, dict):
        raise PrivacyReviewError(f"Claude CLI returned an unexpected envelope for {filepath}")
    if envelope.get("is_error"):
        raise PrivacyReviewError(f"Claude CLI reported an error for {filepath}")

    text = envelope.get("result")
    if not isinstance(text, str) or not text.strip():
        raise PrivacyReviewError(f"Claude CLI returned an empty result for {filepath}")
    return _parse_issues_payload(text, filepath)


def _review_file(filepath: str, added_lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """Review all added lines of one file in chunks (backwards-compatible entry point)."""
    issues: list[dict[str, Any]] = []
    for chunk in _chunk_added_lines(added_lines):
        issues.extend(_review_chunk(filepath, chunk))
    return issues


def _warn(message: str) -> None:
    sys.stderr.write(f"⚠ {message}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="LLM-based privacy review for changed files")
    parser.add_argument("--base", required=True, help="Base commit SHA")
    parser.add_argument("--head", default="HEAD", help="Head commit SHA")
    args = parser.parse_args()

    strict = strict_mode()

    # Check claude CLI is available
    if not shutil.which("claude"):
        message = "`claude` CLI not found; cannot run LLM privacy review."
        if strict:
            sys.stderr.write(f"❌ {message} (strict mode: failing closed)\n")
            sys.exit(2)
        sys.stdout.write(f"⚠ {message} Skipping LLM privacy review (advisory; set {_STRICT_ENV}=1 to fail closed).\n")
        sys.exit(0)

    # Check API key is available (avoids noisy failures when CLI exists but auth is missing)
    if not os.environ.get("ANTHROPIC_API_KEY"):
        message = "ANTHROPIC_API_KEY not set; cannot run LLM privacy review."
        if strict:
            sys.stderr.write(f"❌ {message} (strict mode: failing closed)\n")
            sys.exit(2)
        sys.stdout.write(f"⚠ {message} Skipping LLM privacy review (advisory; set {_STRICT_ENV}=1 to fail closed).\n")
        sys.exit(0)

    try:
        changed_files = _get_changed_files(args.base, args.head)
    except PrivacyReviewError as exc:
        if strict:
            sys.stderr.write(f"❌ {exc}\n")
            sys.exit(1)
        _warn(f"{exc} (strict mode off; treating as advisory)")
        sys.exit(0)

    if not changed_files:
        sys.stdout.write("No changed files found.\n")
        sys.exit(0)

    sys.stdout.write(f"Reviewing {len(changed_files)} changed file(s) for privacy issues...\n")

    all_issues: list[dict[str, Any]] = []
    errors: list[str] = []
    for filepath in changed_files:
        try:
            added = _get_added_lines(filepath, args.base, args.head)
        except PrivacyReviewError as exc:
            if strict:
                errors.append(str(exc))
                sys.stderr.write(f"::error::{exc}\n")
            else:
                _warn(f"{exc} (strict mode off; treating as advisory)")
            continue
        if not added:
            continue
        for chunk in _chunk_added_lines(added):
            sys.stdout.write(f"  Checking {filepath} ({len(chunk)} added lines)...\n")
            try:
                issues = _review_chunk(filepath, chunk)
            except PrivacyReviewError as exc:
                if strict:
                    errors.append(str(exc))
                    sys.stderr.write(f"::error::{exc}\n")
                else:
                    _warn(f"{exc} (strict mode off; treating as advisory)")
                continue
            all_issues.extend(issues)

    if errors:
        sys.stderr.write(
            f"\n❌ LLM privacy review could not complete ({len(errors)} error(s)); refusing to report success.\n"
        )
        sys.exit(1)

    if all_issues:
        sys.stdout.write("\n❌ Privacy issues found:\n\n")
        for issue in all_issues:
            sys.stdout.write(f"  File: {issue.get('file', 'unknown')}\n")
            sys.stdout.write(f"  Text: {issue.get('line', '')}\n")
            sys.stdout.write(f"  Reason: {issue.get('reason', '')}\n\n")
        sys.exit(1)

    sys.stdout.write("\n✅ No privacy issues found.\n")
    sys.exit(0)


if __name__ == "__main__":
    main()

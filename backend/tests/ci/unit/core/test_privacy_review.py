"""`devtools/privacy_review.py` 的严格模式与分片回归（D-BENCHMARK §2.9）。

## 为什么需要

旧实现在以下情况都 ``return []`` / ``sys.exit(0)``：
- 缺 ``claude`` CLI 或 ``ANTHROPIC_API_KEY`` → 静默跳过（CI 因此永久假绿）；
- CLI 超时 / 非零退出 / 输出不是 JSON / 缺 ``issues`` 数组 → ``return []`` 放行；
- 每个文件只送前 8000 字符，超出直接截断（后面的内容永不送审）。

加固后：
- ``FACHUAN_PRIVACY_REVIEW_STRICT=1`` 下，缺依赖 / CLI 失败 / 解析失败都是非零退出
  （fail-closed）；非 strict（本地默认）仍降级为 advisory 放行；
- 新增行按字符预算分片，每一行都会送审，不再截断丢弃。

测试不调用真实 Claude CLI：用临时 ``claude`` 可执行桩（python 脚本）模拟不同输出，
并以 ``monkeypatch`` 驱动 ``main()``。
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from devtools import privacy_review as pr

_GIT = shutil.which("git")


def _write_executable(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _git(
    args: list[str], repo: Path, env: dict[str, str], *, capture: bool = False
) -> subprocess.CompletedProcess[str]:
    assert _GIT, "需要 git"
    return subprocess.run([_GIT, *args], cwd=repo, check=True, env=env, capture_output=capture, text=True)


def _git_repo_with_change(tmp_path: Path, content: str = "新增测试内容\n") -> tuple[Path, str]:
    """建一个临时 git 仓：base 提交 + 一次新增，返回 (repo, base_sha)。"""
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
        "GIT_AUTHOR_NAME": "ci-test",
        "GIT_AUTHOR_EMAIL": "ci-test@example.invalid",
        "GIT_COMMITTER_NAME": "ci-test",
        "GIT_COMMITTER_EMAIL": "ci-test@example.invalid",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
    }
    _git(["init", "-q", "-b", "main"], repo, env)
    (repo / "file.txt").write_text("base\n", encoding="utf-8")
    _git(["add", "file.txt"], repo, env)
    _git(["commit", "-qm", "base"], repo, env)
    base = _git(["rev-parse", "HEAD"], repo, env, capture=True).stdout.strip()
    (repo / "file.txt").write_text(f"base\n{content}", encoding="utf-8")
    _git(["-c", "core.hooksPath=/dev/null", "commit", "-qam", "change"], repo, env)
    return repo, base


def _run_main(
    monkeypatch: pytest.MonkeyPatch,
    repo: Path,
    base: str,
    *,
    bin_dir: Path,
    strict: bool,
    monkeypatch_claude: bool = True,
    api_key: str | None = "dummy-key-for-test",  # pragma: allowlist secret
) -> int:
    """在临时仓里调用 privacy_review.main()，返回退出码。"""
    monkeypatch.chdir(repo)
    if monkeypatch_claude:
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    else:
        # 清掉 PATH 里的 claude（只留系统基本路径）
        monkeypatch.setenv("PATH", "/usr/bin:/bin")
    if api_key is None:
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    else:
        monkeypatch.setenv("ANTHROPIC_API_KEY", api_key)
    if strict:
        monkeypatch.setenv("FACHUAN_PRIVACY_REVIEW_STRICT", "1")
    else:
        monkeypatch.delenv("FACHUAN_PRIVACY_REVIEW_STRICT", raising=False)
    monkeypatch.setattr(sys, "argv", ["privacy_review.py", "--base", base, "--head", "HEAD"])
    with pytest.raises(SystemExit) as excinfo:
        pr.main()
    return int(excinfo.value.code or 0)


def _fake_claude(bin_dir: Path, body: str) -> None:
    bin_dir.mkdir(exist_ok=True)
    _write_executable(bin_dir / "claude", "#!/usr/bin/env python3\n" + body)


# ── 严格模式：缺依赖 / 缺 key ──────────────────────────────────────────────


def test_strict_missing_cli_exits_nonzero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)
    code = _run_main(monkeypatch, repo, base, bin_dir=tmp_path / "bin", strict=True, monkeypatch_claude=False)
    assert code == 2, "strict 模式下缺 claude CLI 必须非零退出（不能静默 exit 0 假绿）"


def test_strict_missing_api_key_exits_nonzero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)
    bin_dir = tmp_path / "bin"
    _fake_claude(bin_dir, "print('{}')\n")
    code = _run_main(monkeypatch, repo, base, bin_dir=bin_dir, strict=True, api_key=None)
    assert code == 2, "strict 模式下缺 ANTHROPIC_API_KEY 必须非零退出"


def test_advisory_missing_key_still_exits_zero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """非 strict（本地默认）保持原语义：缺 key 只警告并 exit 0。"""
    repo, base = _git_repo_with_change(tmp_path)
    bin_dir = tmp_path / "bin"
    _fake_claude(bin_dir, "print('{}')\n")
    code = _run_main(monkeypatch, repo, base, bin_dir=bin_dir, strict=False, api_key=None)
    assert code == 0


# ── 严格模式：解析失败 / CLI 失败 ──────────────────────────────────────────


def test_strict_bad_json_output_exits_nonzero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """模型输出不是合法 JSON → strict 非零退出（旧实现 return [] 放行）。"""
    repo, base = _git_repo_with_change(tmp_path)
    bin_dir = tmp_path / "bin"
    # claude --output-format json 的 envelope 合法，但 result 文本不是 JSON
    _fake_claude(
        bin_dir,
        "import json\nprint(json.dumps({'result': '这几行没有隐私，看起来没问题'}))\n",
    )
    code = _run_main(monkeypatch, repo, base, bin_dir=bin_dir, strict=True)
    assert code == 1, "strict 模式解析失败必须非零退出"


def test_strict_missing_issues_key_exits_nonzero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)
    bin_dir = tmp_path / "bin"
    _fake_claude(bin_dir, "import json\nprint(json.dumps({'result': '{\"wrong\": []}'}))\n")
    code = _run_main(monkeypatch, repo, base, bin_dir=bin_dir, strict=True)
    assert code == 1


def test_strict_cli_nonzero_exit_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)
    bin_dir = tmp_path / "bin"
    _fake_claude(bin_dir, "import sys\nsys.stderr.write('boom')\nsys.exit(3)\n")
    code = _run_main(monkeypatch, repo, base, bin_dir=bin_dir, strict=True)
    assert code == 1, "strict 模式下 CLI 非零退出必须 fail-closed"


def test_strict_envelope_is_error_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)
    bin_dir = tmp_path / "bin"
    _fake_claude(bin_dir, "import json\nprint(json.dumps({'is_error': True, 'result': ''}))\n")
    code = _run_main(monkeypatch, repo, base, bin_dir=bin_dir, strict=True)
    assert code == 1


def test_advisory_parse_failure_exits_zero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)
    bin_dir = tmp_path / "bin"
    _fake_claude(bin_dir, "import json\nprint(json.dumps({'result': 'not json at all'}))\n")
    code = _run_main(monkeypatch, repo, base, bin_dir=bin_dir, strict=False)
    assert code == 0


def test_strict_exit_zero_on_clean_issues_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """strict 模式下模型明确返回 issues: [] → 退出 0。"""
    repo, base = _git_repo_with_change(tmp_path)
    bin_dir = tmp_path / "bin"
    _fake_claude(bin_dir, "import json\nprint(json.dumps({'result': '{\"issues\": []}'}))\n")
    code = _run_main(monkeypatch, repo, base, bin_dir=bin_dir, strict=True)
    assert code == 0


def test_strict_issues_found_exits_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path, content="新增测试内容\n")
    bin_dir = tmp_path / "bin"
    issue = {"issues": [{"file": "file.txt", "line": "新增测试内容", "reason": "示例命中"}]}
    _fake_claude(
        bin_dir,
        f"import json\nprint(json.dumps({{'result': json.dumps({issue!r})}}))\n",
    )
    code = _run_main(monkeypatch, repo, base, bin_dir=bin_dir, strict=True)
    assert code == 1


# ── 分片：不再截断丢弃 ────────────────────────────────────────────────────


def test_chunk_added_lines_covers_every_line_without_truncation() -> None:
    """超过单请求预算的新增行必须分成多片、全部覆盖，而不是截断到前 8000 字符。"""
    lines = [(i, f"第{i}行 中文内容 " + "x" * 100) for i in range(1, 301)]
    chunks = pr._chunk_added_lines(lines, max_chars=500)
    assert len(chunks) > 1, "300 行 × 100+ 字符应当触发分片"
    seen = [(lineno, content) for chunk in chunks for lineno, content in chunk]
    assert seen == lines, "每一行都必须出现在某一分片里，不能因预算被截断丢弃"
    for chunk in chunks:
        rendered = "\n".join(f"+ {content}" for _, content in chunk)
        assert len(rendered) <= 500, f"单片超过预算：{len(rendered)}"


def test_chunk_added_lines_splits_oversized_single_line() -> None:
    """单行自身超过预算时切成多段（同行号），内容不丢。"""
    long_line = [(7, "长" * 1000)]
    chunks = pr._chunk_added_lines(long_line, max_chars=200)
    assert len(chunks) > 1
    pieces = [content for chunk in chunks for _, content in chunk]
    assert all(lineno == 7 for chunk in chunks for lineno, _ in chunk)
    assert "".join(pieces) == "长" * 1000, "长行内容必须全部保留（只切段不丢弃）"


def test_review_file_sends_all_chunks_to_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    """_review_file 要把所有分片都送给模型，而不是只送第一片。"""
    calls: list[int] = []

    def fake_review_chunk(filepath: str, added_lines: list[tuple[int, str]]) -> list[dict]:
        calls.append(len(added_lines))
        return []

    monkeypatch.setattr(pr, "_review_chunk", fake_review_chunk)
    lines = [(i, "中" * 50) for i in range(1, 50)]
    pr._review_file("file.txt", lines)
    assert sum(calls) == len(lines), "所有新增行都必须进入某一分片送审"

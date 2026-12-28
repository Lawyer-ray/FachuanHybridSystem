"""`devtools/privacy_review.py` 的严格模式、HTTP 调用与分片回归（D-BENCHMARK §2.9）。

## 为什么需要

旧实现用 Claude Code CLI，在缺 CLI / 缺 ANTHROPIC_API_KEY / CLI 失败 / 输出不是 JSON 时
都 ``return []`` / ``sys.exit(0)``（永久假绿）；每个文件只送前 8000 字符，超出直接截断。

现在改走 OpenAI 兼容 Chat Completions（CI 用 GitHub Models + 内置 GITHUB_TOKEN，无需任何
仓库 secret），不变量不变：
- ``FACHUAN_PRIVACY_REVIEW_STRICT=1`` 下，缺 key / 非 2xx / 超时 / 非 JSON / 缺字段都是
  非零退出（fail-closed）；非 strict（本地默认）仍降级为 advisory 放行；
- 新增行按字符预算分片，每一行都会送审，不再截断丢弃；
- 错误信息不泄漏 API key 或送审内容。

测试不访问真实网络：monkeypatch ``urllib.request.urlopen`` 返回假的响应对象。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from devtools import privacy_review as pr

_GIT = shutil.which("git")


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


class _FakeResponse:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self._body = body
        self.status = status

    def read(self, amt: int = -1) -> bytes:
        return self._body if amt < 0 else self._body[:amt]

    def getcode(self) -> int:
        return self.status

    def close(self) -> None:
        return None

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def _chat_response(content: str) -> _FakeResponse:
    envelope = {"choices": [{"message": {"role": "assistant", "content": content}}]}
    return _FakeResponse(json.dumps(envelope).encode("utf-8"))


def _capture_requests(monkeypatch: pytest.MonkeyPatch, handler: Any) -> list[dict[str, Any]]:
    """替换 urlopen：记录每次请求的 URL/headers/body，并把请求交给 handler 决定响应。"""
    seen: list[dict[str, Any]] = []

    def fake_urlopen(request: Any, timeout: float | None = None) -> Any:
        raw = request.data or b""
        seen.append(
            {
                "url": request.full_url,
                "headers": {k.lower(): v for k, v in request.header_items()},
                "body": json.loads(raw.decode("utf-8")),
                "timeout": timeout,
            }
        )
        return handler(request, seen[-1])

    monkeypatch.setattr(pr.urllib.request, "urlopen", fake_urlopen)
    return seen


def _run_main(
    monkeypatch: pytest.MonkeyPatch,
    repo: Path,
    base: str,
    *,
    strict: bool,
    api_key: str | None = "dummy-key-for-test",  # pragma: allowlist secret
    handler: Any | None = None,
) -> tuple[int, str]:
    """在临时仓里调用 privacy_review.main()，返回 (退出码, 捕获的 stderr)。"""
    monkeypatch.chdir(repo)
    if api_key is None:
        monkeypatch.delenv(pr.API_KEY_ENV, raising=False)
    else:
        monkeypatch.setenv(pr.API_KEY_ENV, api_key)
    monkeypatch.delenv(pr.API_BASE_ENV, raising=False)
    monkeypatch.delenv(pr.MODEL_ENV, raising=False)
    if strict:
        monkeypatch.setenv("FACHUAN_PRIVACY_REVIEW_STRICT", "1")
    else:
        monkeypatch.delenv("FACHUAN_PRIVACY_REVIEW_STRICT", raising=False)
    if handler is None:

        def handler(_req: Any, _seen: dict[str, Any]) -> Any:
            return _chat_response('{"issues": []}')

    _capture_requests(monkeypatch, handler)
    monkeypatch.setattr(sys, "argv", ["privacy_review.py", "--base", base, "--head", "HEAD"])
    with pytest.raises(SystemExit) as excinfo:
        pr.main()
    return int(excinfo.value.code or 0), ""


def _run_main_captured(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    base: str,
    **kwargs: Any,
) -> tuple[int, str, str]:
    code, _ = _run_main(monkeypatch, repo, base, **kwargs)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


# ── 严格模式：缺 key ────────────────────────────────────────────────────────


def test_strict_missing_api_key_exits_nonzero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)
    code, _ = _run_main(monkeypatch, repo, base, strict=True, api_key=None)
    assert code == 2, "strict 模式下缺 FACHUAN_PRIVACY_REVIEW_API_KEY 必须非零退出（不能静默 exit 0 假绿）"


def test_advisory_missing_key_still_exits_zero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """非 strict（本地默认）保持原语义：缺 key 只警告并 exit 0。"""
    repo, base = _git_repo_with_change(tmp_path)
    code, _ = _run_main(monkeypatch, repo, base, strict=False, api_key=None)
    assert code == 0


# ── 请求形状（OpenAI 兼容 Chat Completions）─────────────────────────────────


def test_request_is_openai_compatible_chat_completions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)
    seen = _capture_requests(monkeypatch, lambda _req, _seen: _chat_response('{"issues": []}'))
    monkeypatch.chdir(repo)
    monkeypatch.setenv(pr.API_KEY_ENV, "dummy-key-for-test")  # pragma: allowlist secret
    monkeypatch.setenv(pr.API_BASE_ENV, "https://example.invalid/inference/")
    monkeypatch.setenv(pr.MODEL_ENV, "openai/gpt-4o-mini")
    monkeypatch.setenv(pr.TIMEOUT_ENV, "12.5")
    monkeypatch.setenv("FACHUAN_PRIVACY_REVIEW_STRICT", "1")
    monkeypatch.setattr(sys, "argv", ["privacy_review.py", "--base", base, "--head", "HEAD"])
    with pytest.raises(SystemExit) as excinfo:
        pr.main()
    assert int(excinfo.value.code or 0) == 0

    assert len(seen) == 1
    req = seen[0]
    assert req["url"] == "https://example.invalid/inference/chat/completions"
    assert req["headers"]["authorization"] == "Bearer dummy-key-for-test"
    assert req["headers"]["content-type"] == "application/json"
    assert req["timeout"] == 12.5
    body = req["body"]
    assert body["model"] == "openai/gpt-4o-mini"
    assert body["temperature"] == 0
    assert isinstance(body["max_tokens"], int) and body["max_tokens"] > 0
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert "+ 新增测试内容" in body["messages"][1]["content"]


def test_default_base_and_model_when_env_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)
    seen = _capture_requests(monkeypatch, lambda _req, _seen: _chat_response('{"issues": []}'))
    monkeypatch.chdir(repo)
    monkeypatch.setenv(pr.API_KEY_ENV, "dummy-key-for-test")  # pragma: allowlist secret
    monkeypatch.setenv("FACHUAN_PRIVACY_REVIEW_STRICT", "1")
    monkeypatch.setattr(sys, "argv", ["privacy_review.py", "--base", base, "--head", "HEAD"])
    with pytest.raises(SystemExit):
        pr.main()
    assert seen[0]["url"] == "https://models.github.ai/inference/chat/completions"
    assert seen[0]["body"]["model"] == "openai/gpt-4o-mini"


# ── 严格模式：解析失败 / HTTP 失败 ─────────────────────────────────────────


def test_strict_bad_content_json_exits_nonzero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """模型 message.content 不是合法 JSON → strict 非零退出（旧实现 return [] 放行）。"""
    repo, base = _git_repo_with_change(tmp_path)
    code, _ = _run_main(
        monkeypatch,
        repo,
        base,
        strict=True,
        handler=lambda _req, _seen: _chat_response("这几行没有隐私，看起来没问题"),
    )
    assert code == 1, "strict 模式解析失败必须非零退出"


def test_strict_missing_issues_key_exits_nonzero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)
    code, _ = _run_main(
        monkeypatch,
        repo,
        base,
        strict=True,
        handler=lambda _req, _seen: _chat_response('{"wrong": []}'),
    )
    assert code == 1


def test_strict_bare_array_output_is_accepted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """模型直接返回裸数组 [...] 也接受（旧 Claude解析只认 object，新方案兼容两种）。"""
    repo, base = _git_repo_with_change(tmp_path)
    code, _ = _run_main(
        monkeypatch,
        repo,
        base,
        strict=True,
        handler=lambda _req, _seen: _chat_response("[]"),
    )
    assert code == 0


def test_strict_bare_array_with_issue_exits_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)
    payload = json.dumps([{"file": "file.txt", "line": "新增测试内容", "reason": "示例命中"}])
    code, _ = _run_main(
        monkeypatch,
        repo,
        base,
        strict=True,
        handler=lambda _req, _seen: _chat_response(payload),
    )
    assert code == 1


def test_strict_http_non_2xx_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)

    def handler(request: Any, _seen: dict[str, Any]) -> Any:
        raise pr.urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, None)  # type: ignore[arg-type]

    code, _ = _run_main(monkeypatch, repo, base, strict=True, handler=handler)
    assert code == 1, "strict 模式下 HTTP 非 2xx 必须 fail-closed"


def test_strict_http_200_non_2xx_status_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)
    code, _ = _run_main(
        monkeypatch,
        repo,
        base,
        strict=True,
        handler=lambda _req, _seen: _FakeResponse(b"{}", status=500),
    )
    assert code == 1


def test_strict_timeout_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)

    def handler(request: Any, _seen: dict[str, Any]) -> Any:
        raise pr.urllib.error.URLError(TimeoutError("timed out"))

    code, _ = _run_main(monkeypatch, repo, base, strict=True, handler=handler)
    assert code == 1, "strict 模式下超时必须 fail-closed"


def test_strict_socket_timeout_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)

    def handler(request: Any, _seen: dict[str, Any]) -> Any:
        raise TimeoutError("timed out")

    code, _ = _run_main(monkeypatch, repo, base, strict=True, handler=handler)
    assert code == 1


def test_strict_non_json_response_body_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)
    code, _ = _run_main(
        monkeypatch,
        repo,
        base,
        strict=True,
        handler=lambda _req, _seen: _FakeResponse(b"<html>gateway error</html>"),
    )
    assert code == 1


def test_strict_missing_choices_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)
    code, _ = _run_main(
        monkeypatch,
        repo,
        base,
        strict=True,
        handler=lambda _req, _seen: _FakeResponse(json.dumps({"id": "x"}).encode("utf-8")),
    )
    assert code == 1


def test_strict_empty_choices_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)
    code, _ = _run_main(
        monkeypatch,
        repo,
        base,
        strict=True,
        handler=lambda _req, _seen: _FakeResponse(json.dumps({"choices": []}).encode("utf-8")),
    )
    assert code == 1


def test_strict_error_envelope_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)
    code, _ = _run_main(
        monkeypatch,
        repo,
        base,
        strict=True,
        handler=lambda _req, _seen: _FakeResponse(json.dumps({"error": {"message": "bad"}}).encode("utf-8")),
    )
    assert code == 1


def test_advisory_api_failure_exits_zero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path)

    def handler(request: Any, _seen: dict[str, Any]) -> Any:
        raise pr.urllib.error.HTTPError(request.full_url, 500, "boom", {}, None)  # type: ignore[arg-type]

    code, _ = _run_main(monkeypatch, repo, base, strict=False, handler=handler)
    assert code == 0


def test_strict_exit_zero_on_clean_issues_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """strict 模式下模型明确返回 issues: [] → 退出 0。"""
    repo, base = _git_repo_with_change(tmp_path)
    code, _ = _run_main(monkeypatch, repo, base, strict=True)
    assert code == 0


def test_strict_issues_found_exits_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo_with_change(tmp_path, content="新增测试内容\n")
    issue = {"issues": [{"file": "file.txt", "line": "新增测试内容", "reason": "示例命中"}]}
    code, _ = _run_main(
        monkeypatch,
        repo,
        base,
        strict=True,
        handler=lambda _req, _seen: _chat_response(json.dumps(issue, ensure_ascii=False)),
    )
    assert code == 1


# ── 不泄漏 API key / 送审内容 ───────────────────────────────────────────────


def test_error_messages_do_not_leak_key_or_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """HTTP 错误 / 超时 / 解析失败时，错误输出不得包含 API key 或送审内容。"""
    secret_key = "dummy-api-key-SENTINEL-12345"  # pragma: allowlist secret
    content = "超机密新增行内容-SENTINEL-7890"
    repo, base = _git_repo_with_change(tmp_path, content=f"{content}\n")

    def http_error(request: Any, _seen: dict[str, Any]) -> Any:
        # 即便响应体回显 key/内容，也不应被打到日志
        body = f"echo {secret_key} {content}".encode()
        raise pr.urllib.error.HTTPError(request.full_url, 400, "bad", {}, _FakeResponse(body))  # type: ignore[arg-type]

    code, _out, err = _run_main_captured(
        monkeypatch, capsys, repo, base, strict=True, api_key=secret_key, handler=http_error
    )
    assert code == 1
    combined = err
    assert secret_key not in combined
    assert content not in combined

    code, _out, err = _run_main_captured(
        monkeypatch,
        capsys,
        repo,
        base,
        strict=True,
        api_key=secret_key,
        handler=lambda _req, _seen: _chat_response("not json"),
    )
    assert code == 1
    assert secret_key not in err
    assert content not in err

    code, _out, err = _run_main_captured(
        monkeypatch,
        capsys,
        repo,
        base,
        strict=True,
        api_key=secret_key,
        handler=lambda _req, _seen: _FakeResponse(b"not json"),
    )
    assert code == 1
    assert secret_key not in err
    assert content not in err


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


def test_review_file_sends_all_chunks_to_api(monkeypatch: pytest.MonkeyPatch) -> None:
    """_review_file 要把所有分片都送给模型（每片一次 HTTP 请求），而不是只送第一片。"""
    monkeypatch.setenv(pr.API_KEY_ENV, "dummy-key-for-test")  # pragma: allowlist secret
    seen = _capture_requests(monkeypatch, lambda _req, _seen: _chat_response('{"issues": []}'))
    lines = [(i, "中" * 2000) for i in range(1, 30)]
    pr._review_file("file.txt", lines)
    assert len(seen) > 1, "超过 MAX_CHARS_PER_REQUEST 必须拆成多次请求"
    sent = "\n".join(req["body"]["messages"][1]["content"] for req in seen)
    for i in range(1, 30):
        assert f"+ {'中' * 2000}" in sent, f"第 {i} 行的整行内容必须进入某一分片送审"

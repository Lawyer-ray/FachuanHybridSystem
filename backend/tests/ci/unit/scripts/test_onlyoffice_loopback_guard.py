"""守 ``scripts/verify_onlyoffice_plugin_e2e.py::_loopback_download_url`` 的回环白名单。

## 这份测试是为什么存在

``cd9cb4424`` 给 harness 里**真正发请求的那一行**（``_Handler.do_POST`` 里的
``httpx.get(target, ...)``）加了行内抑制 ``# codeql[py/full-ssrf]``。理由写在被注释的
函数 docstring 里：CodeQL 不认「先白名单校验、再请求」这种写法（实测加了回环校验仍报
error 级告警），只能按仓库既有口径在源码内登记豁免。

豁免的代价是**这个 sink 从此对扫描器永久闭嘴**：将来若有人把
:func:`_loopback_download_url` 的某一道校验放宽或删掉，告警不会再响，而回调体里的
``url`` 是外部服务（DS）POST 进来的可控字符串——一步就变成 SSRF。所以「回调体里的
url 只可能指向本机 DS」这个保证，改由本文件逐条买回来。

## 一道用例守一道约束

被守的函数的四道约束 + 一条补全规则，与用例的对应关系：

- scheme 只允许 ``http`` → :func:`test_rejects_https_scheme`
- host 必须是回环字面量 → :func:`test_allows_ipv4_loopback_with_port`、
  :func:`test_allows_localhost_host`、:func:`test_allows_ipv6_loopback_in_brackets`、
  :func:`test_rejects_private_lan_host`、:func:`test_rejects_public_hostname`、
  :func:`test_rejects_host_that_merely_starts_with_loopback_literal`
- 不许带 userinfo → :func:`test_rejects_userinfo_before_loopback_host`
- path 必须以 ``/`` 开头 → :func:`test_rejects_url_without_absolute_path`
- 缺省端口补 80 / query 原样保留 → :func:`test_defaults_missing_port_to_80`、
  :func:`test_preserves_query_string`
- ``parts.port`` 解析失败（非数字 / 超范围）→ :func:`test_rejects_unparsable_port`

## 纯度

被测函数只吃字符串、只吐字符串或 ``None``，所以本文件**不联网、不开子进程、不碰
数据库**，也不加 ``pytest.mark.django_db``；导入被测脚本本身同样不联网（``main()``
在 ``if __name__ == "__main__"`` 守卫后面）。
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

# 与同目录的 test_onlyoffice_callback_no_redirect.py 保持一致：仓内 unit 用例普遍打这个标。
# CI 走目录收集（backend-ci.yml 的 `pytest ... tests/ci/unit/`，不带 -m），漏标不会漏跑；
# 但任何人用 `-m unit` 选择时，缺标会让整个守卫文件被静默跳过。
pytestmark = pytest.mark.unit

#: 被测脚本在**仓库根**的 ``scripts/``（``backend/scripts/`` 被 gitignore，验收交付物
#: 不放那儿）。``parents[5]`` 从本文件往上数：``unit/scripts`` → ``unit`` → ``ci`` →
#: ``tests`` → ``backend`` → 仓库根。
_SCRIPT_PATH = Path(__file__).resolve().parents[5] / "scripts" / "verify_onlyoffice_plugin_e2e.py"


def _load_script() -> ModuleType:
    """按绝对路径导入被测脚本：``scripts/`` 不是包，也没挂在 ``sys.path`` 上。

    导入期只有两处副作用，实测都不联网、也不会污染同进程的其他用例：
    ``sys.path.insert(BACKEND_DIR)`` 多出一条指向不存在目录的项（脚本仍按旧布局推
    ``parents[3]/backend``），以及 ``os.environ.setdefault("DJANGO_SETTINGS_MODULE", ...)``
    在 pytest-django 已按 ``pytest.ini`` 设好该变量时是 no-op（实测导入前后都是
    ``apiSystem.settings``）。脚本顶层只 import 标准库，所以导入既不拉 playwright 也不起
    HTTP 服务。
    """
    spec = importlib.util.spec_from_file_location("_onlyoffice_plugin_e2e_under_test", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None, f"无法为 {_SCRIPT_PATH} 建出 import spec"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(spec.name, None)
        raise
    return module


@pytest.fixture(scope="module")
def loopback_download_url() -> Callable[[str], str | None]:
    """被测纯函数本体：整个模块只导入一次，用例之间不带状态。"""
    assert _SCRIPT_PATH.is_file(), f"找不到被测脚本：{_SCRIPT_PATH}"
    return _load_script()._loopback_download_url


def test_allows_ipv4_loopback_with_port(loopback_download_url: Callable[[str], str | None]) -> None:
    """守 host 白名单第一项：``127.0.0.1`` + 显式端口原样放行（harness 的常规形态）。"""
    assert loopback_download_url("http://127.0.0.1:8000/cache/a.docx") == "http://127.0.0.1:8000/cache/a.docx"


def test_allows_localhost_host(loopback_download_url: Callable[[str], str | None]) -> None:
    """守 host 白名单的域名形态：DS 在容器里回给自己时也可能写 ``localhost``。"""
    assert loopback_download_url("http://localhost:8000/cache/a.docx") == "http://localhost:8000/cache/a.docx"


def test_allows_ipv6_loopback_in_brackets(loopback_download_url: Callable[[str], str | None]) -> None:
    """守 host 白名单的 IPv6 形态：``::1`` 重建 URL 时必须原样带方括号。

    拼接时漏掉方括号（``http://::1:8000/...``）就不再是合法 URL，httpx 解析出的 host
    会变成别的东西——等于白名单放行了一个不受控目标。
    """
    assert loopback_download_url("http://[::1]:8000/cache/a.docx") == "http://[::1]:8000/cache/a.docx"


def test_defaults_missing_port_to_80(loopback_download_url: Callable[[str], str | None]) -> None:
    """守端口补全：省略端口要补成 80，既不原样返回也不拒收。

    容器里的 DS 把结果回给自己时常给 ``http://127.0.0.1/cache/...`` 这种不带端口的
    地址，拒收会让 harness 收不到产物；补成与 httpx 自身行为一致的 80 才是对的。
    """
    assert loopback_download_url("http://127.0.0.1/cache/x") == "http://127.0.0.1:80/cache/x"


def test_rejects_private_lan_host(loopback_download_url: Callable[[str], str | None]) -> None:
    """守「只回环」这条线：内网地址必须拒绝（10/8 是 SSRF 打内网的典型目标）。"""
    assert loopback_download_url("http://10.0.0.1:8000/x") is None


def test_rejects_public_hostname(loopback_download_url: Callable[[str], str | None]) -> None:
    """守「只回环」这条线：公网域名必须拒绝（回调体里的 url 完全由对方决定）。"""
    assert loopback_download_url("http://evil.com/x") is None


def test_rejects_host_that_merely_starts_with_loopback_literal(
    loopback_download_url: Callable[[str], str | None],
) -> None:
    """守白名单比对**精确相等**，而不是前缀/子串匹配。

    ``127.0.0.1.evil.com`` 是攻击者自己的域名，只是长得像回环；校验若写成
    ``startswith("127.0.0.1")`` 或 ``"127.0.0.1" in host`` 就会放它出去（同族问题见
    ``cd9cb4424`` 顺手修掉的 ``py/incomplete-url-substring-sanitization``）。
    """
    assert loopback_download_url("http://127.0.0.1.evil.com/x") is None


def test_rejects_https_scheme(loopback_download_url: Callable[[str], str | None]) -> None:
    """守 scheme 白名单只有 ``http``：本机 DS 不开 TLS，放开 https 只扩大攻击面。"""
    assert loopback_download_url("https://127.0.0.1:8000/x") is None


def test_rejects_userinfo_before_loopback_host(loopback_download_url: Callable[[str], str | None]) -> None:
    """守「不许带 userinfo」：``user:pass@`` 是混淆 host 边界的经典写法。

    校验函数对 ``username`` 与 ``password`` 分别判空，因此两半都要有点：带账号段的
    写法，以及只带密码段的 ``http://:pass@host/``（``urlsplit`` 给的是空串而不是
    ``None``，靠 ``is not None`` 才能拦住）。
    """
    # 这两条是**故意构造的恶意 URL 字符串**，不是凭据；detect-secrets 会把
    # `user:pass@` 判成 Basic Auth，按它自己的建议就地标记白名单。
    assert loopback_download_url("http://user:pass@127.0.0.1/x") is None  # pragma: allowlist secret
    assert loopback_download_url("http://:pass@127.0.0.1/x") is None  # pragma: allowlist secret


def test_rejects_url_without_absolute_path(loopback_download_url: Callable[[str], str | None]) -> None:
    """守「path 必须以 ``/`` 开头」：没有 path 的地址不重建成绝对 URL。

    ``urlsplit`` 在 netloc 存在时只会给出 ``""`` 或 ``"/..."`` 两种 path，空串正是这条
    分支在真实输入里的形态（光主机、以及只带 query 的写法）。放行它们等于把「回环
    主机 + 空路径」当成可下载地址交给 httpx。
    """
    assert loopback_download_url("http://127.0.0.1:8000") is None
    assert loopback_download_url("http://127.0.0.1:8000?x=1") is None


def test_rejects_unparsable_port(loopback_download_url: Callable[[str], str | None]) -> None:
    """守端口解析失败一律返回 ``None``，不让 ``ValueError`` 冒到回调处理里（会吞成 500）。

    两种子形态：非数字（``:abc``）与超范围（``:99999``），对应源码里 ``parts.port``
    那一行注释点明的「非数字 / 超范围」。
    """
    assert loopback_download_url("http://127.0.0.1:abc/x") is None
    assert loopback_download_url("http://127.0.0.1:99999/x") is None


def test_preserves_query_string(loopback_download_url: Callable[[str], str | None]) -> None:
    """守 query 原样保留：DS 给的下载地址可能靠查询串区分产物，丢了就取错文件。"""
    assert loopback_download_url("http://127.0.0.1:8000/cache/x?a=1") == "http://127.0.0.1:8000/cache/x?a=1"

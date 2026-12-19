"""AI 子进程的环境变量白名单。

## 为什么不能整份继承宿主 ``os.environ``

Django 进程的环境里有数据库连接与密码、``DJANGO_SECRET_KEY``、Redis URL、
内部 token（``FACHUAN_INTERNAL_TOKEN`` / ``FACHUAN_USER_TOKEN``）、各家 LLM 的
API key，以及开发机上指向 Clash 的代理变量。整份复制给第三方 agent 子进程
（Node CLI / pi 之类）会让这些凭据进入第三方进程，并随它的崩溃日志、遥测、
调试输出外流——律师对话场景下这是不可逆的信息外泄。

所以子进程环境**一律从白名单重建**：只有运行时真正需要的少量键（可执行文件
查找、locale、临时目录、CA 证书）继承宿主，其余全由调用方经 ``extra`` 显式塞入。
不写黑名单：黑名单永远追不上新增的凭据变量名。
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping

#: 基础白名单（精确键名）：进程启动与本地化必需，且都不含凭据。
_BASE_ALLOWLIST: frozenset[str] = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "SHELL",
        "LANG",
        "TZ",
        "TMPDIR",
        "TEMP",
        "TMP",
        # CA 证书：律所内网网关用自签证书时，剔掉这些键会让子进程 TLS 校验失败。
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
        # Windows 上创建进程必需。
        "SYSTEMROOT",
    }
)

#: 基础白名单（前缀）：全部 locale 变量（``LC_ALL`` / ``LC_CTYPE`` / …）。
_BASE_ALLOW_PREFIXES: tuple[str, ...] = ("LC_",)


def child_env(extra: Mapping[str, str | None] | None = None, *, allow: Iterable[str] = ()) -> dict[str, str]:
    """按白名单重建子进程环境。

    三层依次叠加，后面的覆盖前面的：

    1. **基础白名单**：宿主 ``os.environ`` 里命中键名/前缀的才继承；
    2. **``allow``**：调用方 opt-in 的额外宿主键（精确键名，宿主没有就跳过）——
       为「某个后端确实要透传宿主某变量」留的口子，写在调用点上可审；
    3. **``extra``**：本轮显式注入的键值；``None`` 表示**从结果里删掉该键**
       （SDK 的 ``env`` 是叠加语义时，靠它表达「删掉宿主同名变量」）。

    值统一成 str；宿主 ``os.environ`` 里的非 str 值（正常不会出现，嵌套/测试会塞
    None）直接忽略，不把 ``"None"`` 写进子进程环境。
    """
    env: dict[str, str] = {}
    for key, value in os.environ.items():
        if not isinstance(value, str):
            continue
        if key in _BASE_ALLOWLIST or key.startswith(_BASE_ALLOW_PREFIXES):
            env[key] = value
    for key in allow:
        value = os.environ.get(key)
        if isinstance(value, str):
            env[key] = value
    for key, value in (extra or {}).items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = str(value)
    return env

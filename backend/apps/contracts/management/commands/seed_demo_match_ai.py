"""把开发库的 AI 平台配置搬进比赛演示库（只搬配置，幂等）。

## 为什么单独一个命令

演示库 `fachuan_match_demo` 是空库起出来的，AI 平台（`core_llmprovider`）与
OCR/企业数据密钥（`core_systemconfig`）不会跟着业务数据一起 seed。演示现场
要能打开模型列表、能对话，这两块就必须在。业务数据由 `seed_demo_match` 负责，
本命令只补「能用大模型」所需的最小配置。

## 边界

- **源库只读**：连接参数从主仓 `backend/.env` 读取，psycopg 独立连接开启
  `read_only`，只跑 SELECT，绝不写/DDL；
- **目标库硬闸门**：只允许写 `*_demo` 库（与 `seed_demo_match` 同一判据）；
- 只写 `core_llmprovider` 与 `core_systemconfig` 两张表，按 `name` / `key`
  `update_or_create`，不搬 `id`、`created_at`、`updated_at`；
- `api_keys` / `value` 是 `enc:v1` 密文，两库共用同一 `CREDENTIAL_ENCRYPTION_KEY`，
  密文按字节直写，不在代码里出现任何密钥明文。
  注意 `api_keys` 是 `EncryptedTextField`：走 ORM `save()` 会先把密文解密再用新 IV
  重新加密，虽然同 key 下可用，但就不再是「复制」了；因此该列由下面的
  `_write_raw_api_keys()` 直接 UPDATE 原密文。

## 用法

```bash
cd backend/apiSystem && DB_NAME=fachuan_match_demo \
  /path/to/backend/.venv/bin/python manage.py seed_demo_match_ai
```

重复执行只会更新同一行，不产生新行。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import psycopg
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from psycopg import sql
from psycopg.rows import dict_row

DEMO_DB_SUFFIX = "_demo"

#: 主仓开发环境配置。worktree 里没有 backend/.env，所以必须读主仓那份。
SOURCE_ENV_PATH = Path("/Users/huangsong21/Downloads/Coding/AI/FachuanHybridSystem/backend/.env")

#: 只搬这些系统配置键；源库缺哪条就跳过哪条，不用空值覆盖演示库。
SYSTEM_CONFIG_KEYS = ("PADDLEOCR_API_TOKEN", "YUANDIAN_API_KEYS")

#: `core_llmprovider` 的配置列（不含 id / created_at / updated_at）。
LLM_PROVIDER_FIELDS = (
    "name",
    "base_url",
    "api_keys",
    "default_model",
    "fallback_models",
    "extra_models",
    "embedding_model",
    "vision_model",
    "enable_thinking",
    "timeout",
    "concurrency_per_key",
    "rpm_limit",
    "tpm_limit",
    "priority",
    "enabled",
)

#: `core_systemconfig` 的配置列（不含 id / created_at / updated_at）。
SYSTEM_CONFIG_FIELDS = ("key", "value", "category", "description", "is_secret", "is_active")


def _read_env_file(path: Path) -> dict[str, str]:
    """读取 KEY=VALUE 形式的 .env（不执行 shell，避免特殊字符被解释）。"""
    if not path.is_file():
        raise CommandError(f"找不到源库连接配置文件：{path}")
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[key.strip()] = value
    return values


def _source_connection_params() -> dict[str, Any]:
    """从主仓 .env 拼出源库连接参数；缺任何一项都直接拒绝运行。"""
    env = _read_env_file(SOURCE_ENV_PATH)
    required = ("DB_NAME", "DB_USER", "DB_HOST", "DB_PORT")
    missing = [key for key in required if not env.get(key)]
    if missing:
        raise CommandError(f"源库连接配置缺少：{', '.join(missing)}（{SOURCE_ENV_PATH}）")
    engine = (env.get("DB_ENGINE") or "postgresql").lower()
    if "postgres" not in engine:
        raise CommandError(f"源库只支持 PostgreSQL（当前 DB_ENGINE={engine}）")
    return {
        "dbname": env["DB_NAME"],
        "user": env["DB_USER"],
        "password": env.get("DB_PASSWORD") or None,
        "host": env["DB_HOST"],
        "port": env["DB_PORT"],
    }


def _fetch_source_config(params: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """在只读连接里取源库配置；本函数是唯一接触源库的入口。"""
    with psycopg.connect(**params, autocommit=True) as conn:
        # 服务端级只读：即使后续误加了写语句也会被 PostgreSQL 拒绝。
        conn.read_only = True
        with conn.cursor(row_factory=dict_row) as cursor:
            # 列名用 `sql.Identifier` 组合、不拼字符串：bandit B608 分不清「常量列名」与
            # 「用户输入」，而这些语句确实在给 SQL 做字符串插值——用驱动自带的标识符
            # 引用既消除告警，也让「列名不是参数」这件事在类型上就成立。
            cursor.execute(
                sql.SQL("SELECT {cols} FROM core_llmprovider ORDER BY name").format(
                    cols=sql.SQL(", ").join(sql.Identifier(field) for field in LLM_PROVIDER_FIELDS)
                )
            )
            providers = list(cursor.fetchall())

            cursor.execute(
                sql.SQL("SELECT {cols} FROM core_systemconfig WHERE key = ANY(%s) ORDER BY key").format(
                    cols=sql.SQL(", ").join(sql.Identifier(field) for field in SYSTEM_CONFIG_FIELDS)
                ),
                (list(SYSTEM_CONFIG_KEYS),),
            )
            configs = list(cursor.fetchall())
    return providers, configs


def _write_raw_api_keys(model: Any, name: str, api_keys: str) -> None:
    """把源库密文按字节写进演示库，避免 ``EncryptedTextField`` 解密后重新加密。

    该字段的 ``get_prep_value()`` 会先调 ``to_python()``（解密）再加密，所以
    ``update_or_create(api_keys=<enc:v1:...>)`` 得到的是一段**新密文**，不是原密文。
    同 key 下两者都能用，但「搬配置」应当保持字节一致，故这里直接 UPDATE 原文。
    """
    field = model._meta.get_field("api_keys")
    if api_keys and not api_keys.startswith(field.prefix):
        raise CommandError(f"源库 {name} 的 api_keys 不是 {field.prefix} 密文，拒绝明文落库")
    with connection.cursor() as cursor:
        cursor.execute(
            sql.SQL("UPDATE {tbl} SET {col} = %s WHERE name = %s").format(
                tbl=sql.Identifier(model._meta.db_table),
                col=sql.Identifier("api_keys"),
            ),
            [api_keys, name],
        )


def _value_lengths(config_model: Any) -> dict[str, int]:
    """演示库当前两条系统配置的值长度（只看长度，不打印密文）。"""
    return {
        key: len(value or "")
        for key, value in config_model.objects.filter(key__in=SYSTEM_CONFIG_KEYS).values_list("key", "value")
    }


class Command(BaseCommand):
    help = "把开发库的 AI 平台配置（LLM 平台 + OCR/企业数据密钥）搬进演示库"

    def handle(self, *args: Any, **options: Any) -> None:
        db_name = str(connection.settings_dict.get("NAME") or "")
        if not db_name.endswith(DEMO_DB_SUFFIX):
            raise CommandError(f"只允许写 *{DEMO_DB_SUFFIX} 库（当前：{db_name or '未知'}）")

        source_params = _source_connection_params()
        source_db = str(source_params["dbname"])
        if source_db == db_name:
            raise CommandError(f"源库与目标库相同（{db_name}），拒绝执行")

        self.stdout.write(self.style.SUCCESS(f"AI 配置搬家 —— 源库：{source_db}（只读） -> 目标库：{db_name}"))

        providers, configs = _fetch_source_config(source_params)

        from apps.core.models import LLMProvider, SystemConfig

        llm_before = LLMProvider.objects.count()
        config_before = _value_lengths(SystemConfig)

        with transaction.atomic():
            for provider in providers:
                name = str(provider["name"])
                defaults = {
                    field: provider[field] for field in LLM_PROVIDER_FIELDS if field not in ("name", "api_keys")
                }
                _, created = LLMProvider.objects.update_or_create(name=name, defaults=defaults)
                _write_raw_api_keys(LLMProvider, name, str(provider["api_keys"] or ""))
                self.stdout.write(f"   [{'NEW ' if created else 'UPD '}] LLM 平台：{name}")

            for config in configs:
                key = str(config["key"])
                defaults = {field: config[field] for field in SYSTEM_CONFIG_FIELDS if field != "key"}
                _, created = SystemConfig.objects.update_or_create(key=key, defaults=defaults)
                self.stdout.write(f"   [{'NEW ' if created else 'UPD '}] 系统配置：{key}")

        llm_after = LLMProvider.objects.count()
        config_after = _value_lengths(SystemConfig)

        self.stdout.write("")
        self.stdout.write(f"core_llmprovider: {llm_before} -> {llm_after} 行")
        for key in SYSTEM_CONFIG_KEYS:
            self.stdout.write(
                f"core_systemconfig[{key}]: value 长度 {config_before.get(key, 0)} -> {config_after.get(key, 0)}"
            )

        self.stdout.write(self.style.SUCCESS("AI 平台配置就绪"))

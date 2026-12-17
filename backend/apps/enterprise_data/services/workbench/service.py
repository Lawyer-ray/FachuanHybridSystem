"""MCP 调试工作台服务实现。"""

from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Any

from django.core.cache import cache
from django.db.models import QuerySet
from django.utils import timezone

from apps.core.exceptions import PermissionDenied, ValidationException
from apps.core.security.scrub import scrub_for_storage
from apps.enterprise_data.models import McpWorkbenchExecution
from apps.enterprise_data.services import mcp_sources
from apps.enterprise_data.services.metrics_service import EnterpriseDataMetricsService
from apps.enterprise_data.services.provider_registry import EnterpriseProviderRegistry
from apps.enterprise_data.services.types import (
    DEFAULT_ALERT_AVG_LATENCY_MS_THRESHOLD,
    DEFAULT_ALERT_FALLBACK_RATE_THRESHOLD,
    DEFAULT_ALERT_MIN_SAMPLES,
    DEFAULT_ALERT_SUCCESS_RATE_THRESHOLD,
    DEFAULT_METRICS_WINDOW_SECONDS,
)
from apps.enterprise_data.services.workbench.remote_source import RemoteSourceProvider

_SAMPLE_CACHE_TTL_SECONDS = 24 * 60 * 60
_DESCRIBE_TOOLS_CACHE_TTL_SECONDS = 10 * 60  # 10 minutes
_MAX_SAMPLE_JSON_CHARS = 12000

#: 外部 MCP 源在下拉里的说明。内置 provider 没有 note 键（历史键集不动），只有外部源带它。
_EXTERNAL_SOURCE_NOTE = "外部 MCP 数据源"


class McpWorkbenchService:
    """供 Admin 调试页面使用的 MCP 工具编排服务。"""

    def __init__(
        self,
        *,
        registry: EnterpriseProviderRegistry | None = None,
        sample_ttl_seconds: int = _SAMPLE_CACHE_TTL_SECONDS,
        persist_history: bool = True,
        enforce_superuser: bool = True,
        metrics_service: EnterpriseDataMetricsService | None = None,
    ) -> None:
        self._registry = registry or EnterpriseProviderRegistry()
        self._sample_ttl_seconds = max(60, int(sample_ttl_seconds))
        self._persist_history = bool(persist_history)
        self._enforce_superuser = bool(enforce_superuser)
        self._metrics = metrics_service or EnterpriseDataMetricsService(
            window_seconds=self._read_registry_int("get_metrics_window_seconds", DEFAULT_METRICS_WINDOW_SECONDS),
            alert_min_samples=self._read_registry_int("get_alert_min_samples", DEFAULT_ALERT_MIN_SAMPLES),
            alert_success_rate_threshold=self._read_registry_float(
                "get_alert_success_rate_threshold",
                DEFAULT_ALERT_SUCCESS_RATE_THRESHOLD,
            ),
            alert_fallback_rate_threshold=self._read_registry_float(
                "get_alert_fallback_rate_threshold",
                DEFAULT_ALERT_FALLBACK_RATE_THRESHOLD,
            ),
            alert_avg_latency_ms_threshold=self._read_registry_int(
                "get_alert_avg_latency_ms_threshold",
                DEFAULT_ALERT_AVG_LATENCY_MS_THRESHOLD,
            ),
        )

    def list_providers(self) -> list[dict[str, Any]]:
        descriptors = self._registry.list_providers()
        providers = [
            {
                "name": item.name,
                "enabled": item.enabled,
                "is_default": item.is_default,
                "transport": item.transport,
                "capabilities": item.capabilities,
            }
            for item in descriptors
        ]
        # 外部 MCP 源也进调试台。按**全量**列（含未启用的）：工作台就是「上线前先试调一行」
        # 的地方，藏掉未启用的源等于逼人先打开开关才能看工具面；enabled 字段随之透出。
        providers.extend(
            {
                "name": spec.name,
                "enabled": spec.enabled,
                "is_default": False,
                "transport": spec.transport,
                "capabilities": [],
                "note": _EXTERNAL_SOURCE_NOTE,
            }
            for spec in mcp_sources.list_sources(only_enabled=False)
        )
        return providers

    def describe_tools(
        self, *, provider: str | None = None, actor_is_superuser: bool = False
    ) -> dict[str, Any]:  # pragma: no cover
        self._ensure_superuser(actor_is_superuser=actor_is_superuser)

        # Resolve provider name cheaply (without building full config) for cache-key lookup.
        provider_name = (provider or self._registry.get_default_provider_name()).strip().lower()
        full_cache_key = f"mcp_workbench:describe_tools_full:{provider_name}"
        cached = cache.get(full_cache_key)
        if isinstance(cached, dict) and "tools" in cached:
            return cached

        # Cache miss — build provider, fetch from MCP, load samples.
        selected_provider = self._resolve_provider(provider_name)

        raw_cache_key = f"mcp_workbench:describe_tools:{provider_name}"
        tools = cache.get(raw_cache_key)
        if tools is None:
            tools = selected_provider.describe_tools()
            cache.set(raw_cache_key, tools, timeout=_DESCRIBE_TOOLS_CACHE_TTL_SECONDS)

        tool_names = [
            str(tool.get("name", "") or "").strip() for tool in tools if str(tool.get("name", "") or "").strip()
        ]
        samples = self._load_samples_batch(provider=provider_name, tool_names=tool_names)

        normalized_tools: list[dict[str, Any]] = []
        for tool in tools:
            tool_name = str(tool.get("name", "") or "").strip()
            if not tool_name:
                continue
            input_schema = tool.get("input_schema")
            if not isinstance(input_schema, dict):
                input_schema = {}
            required = input_schema.get("required")
            if not isinstance(required, list):
                required = []
            sample = samples.get(tool_name)
            normalized_tools.append(
                {
                    "name": tool_name,
                    "description": str(tool.get("description", "") or "").strip(),
                    "input_schema": input_schema,
                    "required_fields": [str(item) for item in required if isinstance(item, str)],
                    "sample": sample if isinstance(sample, dict) else None,
                }
            )
        normalized_tools.sort(key=lambda item: item["name"])
        result = {
            "provider": provider_name,
            "transport": selected_provider.transport,
            "tools": normalized_tools,
        }
        cache.set(full_cache_key, result, timeout=_DESCRIBE_TOOLS_CACHE_TTL_SECONDS)
        return result

    def execute_tool(
        self,
        *,
        provider: str | None = None,
        tool_name: str,
        arguments: dict[str, Any],
        actor_username: str = "",
        actor_is_superuser: bool = False,
        replay_of_id: int | None = None,
    ) -> dict[str, Any]:
        self._ensure_superuser(actor_is_superuser=actor_is_superuser)
        normalized_tool = str(tool_name or "").strip()
        if not normalized_tool:
            raise ValidationException(message="tool_name 不能为空", code="INVALID_TOOL_NAME")
        if not isinstance(arguments, dict):
            raise ValidationException(message="arguments 必须为 JSON Object", code="INVALID_TOOL_ARGUMENTS")

        selected_provider = self._resolve_provider(provider)
        started = time.perf_counter()
        replay_of = _resolve_replay_record(replay_of_id=replay_of_id)
        try:
            response = selected_provider.execute_tool(tool_name=normalized_tool, arguments=arguments)
            duration_ms = int((time.perf_counter() - started) * 1000)

            meta = {
                "provider": selected_provider.name,
                "tool": response.tool,
                "duration_ms": duration_ms,
            }
            if response.meta:
                meta.update(response.meta)
            duration_for_metrics = int(meta.get("duration_ms", duration_ms) or duration_ms)
            fallback_used = bool(meta.get("fallback_used", False))
            observability = self._metrics.record(
                provider=selected_provider.name,
                capability=f"workbench:{response.tool}",
                success=True,
                duration_ms=duration_for_metrics,
                fallback_used=fallback_used,
            )
            meta["observability"] = observability
            masked_arguments = _mask_payload(arguments)
            masked_data = _mask_payload(response.data)
            masked_raw = _mask_payload(response.raw)
            masked_meta = _mask_payload(meta)
            payload = {
                "provider": selected_provider.name,
                "tool": response.tool,
                "arguments": masked_arguments,
                "meta": masked_meta,
                "data": masked_data,
                "raw": masked_raw,
            }
            self._store_sample(
                provider=selected_provider.name,
                tool_name=response.tool,
                data=masked_data,
                captured_at=timezone.now(),
            )
            _invalidate_describe_cache(selected_provider.name)
            self._create_history(
                provider=selected_provider.name,
                tool_name=response.tool,
                arguments=masked_arguments,
                response_data=masked_data,
                response_raw=masked_raw,
                response_meta=masked_meta,
                success=True,
                error_code="",
                error_message="",
                duration_ms=duration_ms,
                operator_username=actor_username,
                replay_of=replay_of,
            )
            return payload
        except Exception as exc:
            duration_ms = int((time.perf_counter() - started) * 1000)
            self._metrics.record(
                provider=selected_provider.name,
                capability=f"workbench:{normalized_tool}",
                success=False,
                duration_ms=duration_ms,
                fallback_used=False,
            )
            self._create_history(
                provider=selected_provider.name,
                tool_name=normalized_tool,
                arguments=_mask_payload(arguments),
                response_data={},
                response_raw={},
                response_meta={},
                success=False,
                error_code=type(exc).__name__,
                error_message=str(exc).strip() or type(exc).__name__,
                duration_ms=duration_ms,
                operator_username=actor_username,
                replay_of=replay_of,
            )
            raise

    def replay_execution(
        self,
        *,
        execution_id: int,
        actor_username: str = "",
        actor_is_superuser: bool = False,
    ) -> dict[str, Any]:
        self._ensure_superuser(actor_is_superuser=actor_is_superuser)
        try:
            record = McpWorkbenchExecution.objects.get(id=execution_id)
        except McpWorkbenchExecution.DoesNotExist as exc:
            raise ValidationException(
                message=f"未找到执行记录: {execution_id}",
                code="WORKBENCH_EXECUTION_NOT_FOUND",
                errors={"execution_id": execution_id},
            ) from exc

        arguments = record.arguments if isinstance(record.arguments, dict) else {}
        if _contains_masked_value(arguments):
            raise ValidationException(
                message="历史参数已脱敏，无法原样重放；请重新填写参数后执行",
                code="REPLAY_ARGUMENTS_MASKED",
                errors={"execution_id": record.id},
            )
        payload = self.execute_tool(
            provider=record.provider,
            tool_name=record.tool_name,
            arguments=arguments,
            actor_username=actor_username,
            actor_is_superuser=actor_is_superuser,
            replay_of_id=record.id,
        )
        payload["replay_of"] = record.id
        return payload

    def list_history(
        self,
        *,
        provider: str | None = None,
        tool_name: str | None = None,
        limit: int = 20,
        actor_is_superuser: bool = False,
    ) -> list[dict[str, Any]]:  # pragma: no cover
        self._ensure_superuser(actor_is_superuser=actor_is_superuser)
        queryset: QuerySet[McpWorkbenchExecution] = McpWorkbenchExecution.objects.all()
        normalized_provider = str(provider or "").strip()
        if normalized_provider:
            queryset = queryset.filter(provider=normalized_provider)
        normalized_tool = str(tool_name or "").strip()
        if normalized_tool:
            queryset = queryset.filter(tool_name=normalized_tool)
        # Defer large JSON blobs that are never shown in the history table.
        rows = queryset.defer("response_data", "response_raw", "response_meta").order_by("-created_at")[
            : max(1, min(100, int(limit or 20)))
        ]
        return [
            {
                "id": row.id,
                "provider": row.provider,
                "tool_name": row.tool_name,
                "success": row.success,
                "duration_ms": row.duration_ms,
                "error_code": row.error_code,
                "error_message": row.error_message,
                "operator_username": row.operator_username,
                "requested_transport": row.requested_transport,
                "actual_transport": row.actual_transport,
                "created_at": row.created_at.isoformat() if row.created_at else "",
                "arguments": row.arguments if isinstance(row.arguments, dict) else {},
                "replay_of_id": row.replay_of_id,
            }
            for row in rows
        ]

    def _resolve_provider(self, provider: str | None) -> Any:
        """内置注册表优先，其次才是外部 MCP 源。

        为什么先 registry：内置 provider 有业务语义归一化，同名时不能被外部源盖掉；
        注册表不认识的 name 才有资格落到外部源（``get_source`` 不看 enabled——调试台
        要能试调还没启用的源，能不能真用由 ``source_ready`` 在注册侧把关）。
        两边都没有就把注册表那句 ``UNSUPPORTED_PROVIDER`` 原样抛出去。
        """
        provider_name = str(provider or self._registry.get_default_provider_name()).strip().lower()
        try:
            return self._registry.get_provider(provider_name)
        except ValidationException as exc:
            if str(getattr(exc, "code", "") or "") != "UNSUPPORTED_PROVIDER":
                raise
            spec = mcp_sources.get_source(provider_name)
            if spec is None:
                raise
            return RemoteSourceProvider(spec)

    def _ensure_superuser(self, *, actor_is_superuser: bool) -> None:
        if not self._enforce_superuser:
            return
        if bool(actor_is_superuser):
            return
        raise PermissionDenied(message="仅超级管理员可使用 MCP 调试工作台", code="PERMISSION_DENIED")

    def _read_registry_int(self, method_name: str, default: int) -> int:
        getter = getattr(self._registry, method_name, None)
        if not callable(getter):
            return default
        try:
            value = int(getter() or default)
        except (TypeError, ValueError):
            return default
        return value if value > 0 else default

    def _read_registry_float(self, method_name: str, default: float) -> float:
        getter = getattr(self._registry, method_name, None)
        if not callable(getter):
            return default
        try:
            value = float(getter() or default)
        except (TypeError, ValueError):
            return default
        return value

    def _create_history(
        self,
        *,
        provider: str,
        tool_name: str,
        arguments: dict[str, Any],
        response_data: Any,
        response_raw: Any,
        response_meta: dict[str, Any],
        success: bool,
        error_code: str,
        error_message: str,
        duration_ms: int,
        operator_username: str,
        replay_of: McpWorkbenchExecution | None,
    ) -> None:  # pragma: no cover
        if not self._persist_history:
            return

        requested_transport = str(response_meta.get("requested_transport", "") or "").strip()
        actual_transport = str(response_meta.get("transport", "") or "").strip()
        McpWorkbenchExecution.objects.create(
            provider=provider,
            tool_name=tool_name,
            arguments=arguments if isinstance(arguments, dict) else {},
            response_data=response_data if isinstance(response_data, (dict, list)) else {"value": str(response_data)},
            response_raw=response_raw if isinstance(response_raw, (dict, list)) else {"value": str(response_raw)},
            response_meta=response_meta if isinstance(response_meta, dict) else {},
            success=success,
            error_code=str(error_code or "").strip(),
            error_message=str(error_message or "").strip(),
            duration_ms=max(0, int(duration_ms or 0)),
            requested_transport=requested_transport,
            actual_transport=actual_transport,
            operator_username=str(operator_username or "").strip()[:150],
            replay_of=replay_of,
        )

    def _load_sample(self, *, provider: str, tool_name: str) -> dict[str, Any] | None:  # pragma: no cover
        sample = cache.get(_sample_cache_key(provider=provider, tool_name=tool_name))
        if isinstance(sample, dict):
            return sample

        record = (
            McpWorkbenchExecution.objects.filter(provider=provider, tool_name=tool_name, success=True)
            .order_by("-created_at")
            .first()
        )
        if record is None:
            return None
        sample = {
            "captured_at": record.created_at.isoformat() if record.created_at else "",
            "data": record.response_data if isinstance(record.response_data, (dict, list)) else {},
        }
        cache.set(_sample_cache_key(provider=provider, tool_name=tool_name), sample, timeout=self._sample_ttl_seconds)
        return sample

    def _load_samples_batch(
        self, *, provider: str, tool_names: list[str]
    ) -> dict[str, dict[str, Any]]:  # pragma: no cover
        if not tool_names:
            return {}
        result: dict[str, dict[str, Any]] = {}
        # Batch cache lookup — single round-trip instead of N individual gets.
        key_to_name: dict[str, str] = {
            _sample_cache_key(provider=provider, tool_name=name): name for name in tool_names
        }
        cached_map = cache.get_many(list(key_to_name.keys()))
        uncached_names: list[str] = []
        for cache_key, name in key_to_name.items():
            sample = cached_map.get(cache_key)
            if isinstance(sample, dict):
                result[name] = sample
            else:
                uncached_names.append(name)
        if uncached_names:
            from django.db.models import Max

            latest_records = (
                McpWorkbenchExecution.objects.filter(provider=provider, tool_name__in=uncached_names, success=True)
                .values("tool_name")
                .annotate(latest_id=Max("id"))
            )
            record_ids = [row["latest_id"] for row in latest_records if row["latest_id"] is not None]
            if record_ids:
                records = {r.id: r for r in McpWorkbenchExecution.objects.filter(id__in=record_ids)}
                for row in latest_records:
                    tool_name = row["tool_name"]
                    record = records.get(row["latest_id"])
                    if record is None:
                        continue
                    sample = {
                        "captured_at": record.created_at.isoformat() if record.created_at else "",
                        "data": record.response_data if isinstance(record.response_data, (dict, list)) else {},
                    }
                    cache.set(
                        _sample_cache_key(provider=provider, tool_name=tool_name),
                        sample,
                        timeout=self._sample_ttl_seconds,
                    )
                    result[tool_name] = sample
        return result

    def _store_sample(
        self, *, provider: str, tool_name: str, data: Any, captured_at: datetime
    ) -> None:  # pragma: no cover
        sample = {
            "captured_at": captured_at.isoformat(),
            "data": _truncate_data(data),
        }
        cache.set(
            _sample_cache_key(provider=provider, tool_name=tool_name),
            sample,
            timeout=self._sample_ttl_seconds,
        )


# ↓↓ 由 McpWorkbenchService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _mask_payload(payload: Any) -> Any:
    return scrub_for_storage(payload)


# ↓↓ 由 McpWorkbenchService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _contains_masked_value(value: Any) -> bool:
    """历史 arguments 是否带脱敏痕迹（``mask_secret`` 产物必含 ``***``）。

    history 落库前经 ``scrub_for_storage`` / 模型钩子脱敏且掩码不可逆；原样重放会把
    掩码值当真实参数发给上游，必须显式拒绝而不是「重放执行成功」。
    """
    if isinstance(value, str):
        return "***" in value
    if isinstance(value, dict):
        return any(_contains_masked_value(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_contains_masked_value(item) for item in value)
    return False


# ↓↓ 由 McpWorkbenchService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _invalidate_describe_cache(provider_name: str) -> None:
    """Drop the full describe_tools cache so the next page load picks up fresh samples/history."""
    cache.delete(f"mcp_workbench:describe_tools_full:{provider_name}")


# ↓↓ 由 McpWorkbenchService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _resolve_replay_record(*, replay_of_id: int | None) -> McpWorkbenchExecution | None:
    if not replay_of_id:
        return None
    try:
        return McpWorkbenchExecution.objects.get(id=int(replay_of_id))
    except (TypeError, ValueError, McpWorkbenchExecution.DoesNotExist):
        return None


# ↓↓ 由 McpWorkbenchService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _truncate_data(data: Any) -> Any:
    try:
        serialized = json.dumps(data, ensure_ascii=False, sort_keys=True, default=str)
    except TypeError:
        return data
    if len(serialized) <= _MAX_SAMPLE_JSON_CHARS:
        return data
    return {
        "_truncated": True,
        "preview": serialized[:_MAX_SAMPLE_JSON_CHARS],
        "original_length": len(serialized),
    }


# ↓↓ 由 McpWorkbenchService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _sample_cache_key(*, provider: str, tool_name: str) -> str:
    return f"mcp_workbench:sample:{provider}:{tool_name}"

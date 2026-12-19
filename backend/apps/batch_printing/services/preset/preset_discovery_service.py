from __future__ import annotations

import logging
import plistlib
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.batch_printing.models import PrintPresetSnapshot

logger = logging.getLogger("apps.batch_printing")

_PRESET_FILENAME_PREFIX = "com.apple.print.custompresets.forprinter."
_PRESET_FILENAME_SUFFIX = ".plist"
_PRESET_METADATA_PREFIX = "com.apple.print."
_PRESET_SETTINGS_KEY = "com.apple.print.preset.settings"
_PRESET_ID_KEY = "com.apple.print.preset.id"
#: 探测不到驱动支持选项时的白名单（失败模式收窄，不得把全部 raw_settings 下传 lp）。
_FALLBACK_EXECUTABLE_OPTIONS = frozenset({"number-up", "sides"})
#: 快照来源标记：macOS 解析 plist，Linux 解析 CUPS lpoptions。
_MAC_PRESET_SOURCE = "mac_plist"
_CUPS_PRESET_SOURCE = "cups_lpoptions"
#: Linux 上每台打印机只读 lpoptions 的当前默认选项，作为唯一的内置预置名。
_CUPS_DEFAULT_PRESET_NAME = "系统默认"
_CUPS_COMMAND_TIMEOUT = 30


@dataclass
class PresetRecord:
    printer_name: str
    preset_name: str
    raw_settings: dict[str, Any]


class PresetDiscoveryService:
    #: macOS 打印预置 plist 目录；None 时按当前 HOME 延迟解析（不在 import 时固化，实例可覆盖）。
    preferences_dir: Path | None = None

    def _resolve_preferences_dir(self) -> Path:
        if self.preferences_dir is not None:
            return self.preferences_dir
        return Path.home() / "Library" / "Preferences"

    def _resolve_preset_source(self) -> str:
        """当前平台对应的快照来源标记；不支持的平台返回空串（发现阶段已返回空列表）。"""
        if sys.platform == "darwin":
            return _MAC_PRESET_SOURCE
        if sys.platform.startswith("linux"):
            return _CUPS_PRESET_SOURCE
        return ""

    def sync_presets(self) -> dict[str, int]:
        records = self.discover_presets()
        preset_source = self._resolve_preset_source()
        upserted = 0
        now = timezone.now()
        supported_by_printer: dict[str, set[str]] = {}

        with transaction.atomic():
            for record in records:
                supported = supported_by_printer.get(record.printer_name)
                if supported is None:
                    supported = self._read_supported_options(record.printer_name)
                    supported_by_printer[record.printer_name] = supported
                supported_options = sorted(supported)
                executable_options = self._extract_executable_options(record.raw_settings, supported)

                PrintPresetSnapshot.objects.update_or_create(
                    printer_name=record.printer_name,
                    preset_name=record.preset_name,
                    defaults={
                        "printer_display_name": record.printer_name,
                        "preset_source": preset_source,
                        "raw_settings_payload": record.raw_settings,
                        "executable_options_payload": executable_options,
                        "supported_option_names": supported_options,
                        "last_synced_at": now,
                    },
                )
                upserted += 1

            if records and preset_source:
                self._delete_stale_snapshots(records, preset_source=preset_source)

        return {"discovered": len(records), "upserted": upserted}

    def _delete_stale_snapshots(self, records: list[PresetRecord], *, preset_source: str) -> int:
        """删除同来源中已不存在的预置快照（被关键词规则引用的保留，避免 PROTECT 中断同步）。"""
        kept = {(record.printer_name, record.preset_name) for record in records}
        stale_ids = [
            snapshot_id
            for snapshot_id, printer_name, preset_name in PrintPresetSnapshot.objects.filter(
                preset_source=preset_source
            )
            .exclude(rules__isnull=False)
            .values_list("id", "printer_name", "preset_name")
            if (printer_name, preset_name) not in kept
        ]
        if not stale_ids:
            return 0
        PrintPresetSnapshot.objects.filter(id__in=stale_ids).delete()
        logger.info("batch_printing_stale_presets_deleted", extra={"count": len(stale_ids)})
        return len(stale_ids)

    def discover_presets(self) -> list[PresetRecord]:
        if sys.platform == "darwin":
            return self._discover_mac_presets()
        if sys.platform.startswith("linux"):
            return self._discover_cups_presets()
        logger.warning("batch_printing_presets_unsupported_platform", extra={"platform": sys.platform})
        return []

    def _discover_mac_presets(self) -> list[PresetRecord]:
        records: list[PresetRecord] = []
        preferences_dir = self._resolve_preferences_dir()
        if not preferences_dir.exists():
            logger.warning("batch_printing_preferences_dir_missing", extra={"path": str(preferences_dir)})
            return records

        for plist_path in sorted(preferences_dir.glob(f"{_PRESET_FILENAME_PREFIX}*{_PRESET_FILENAME_SUFFIX}")):
            printer_name = self._extract_printer_name(plist_path)
            if not printer_name:
                continue
            parsed = self._load_plist(plist_path)
            if parsed is None:
                continue
            records.extend(self._collect_preset_records(parsed, printer_name))

        return records

    def _discover_cups_presets(self) -> list[PresetRecord]:
        """Linux：每台 CUPS 打印机读 lpoptions 当前默认选项，作为一条内置预置。"""
        records: list[PresetRecord] = []
        for printer_name in self._list_cups_printers():
            records.append(
                PresetRecord(
                    printer_name=printer_name,
                    preset_name=_CUPS_DEFAULT_PRESET_NAME,
                    raw_settings=self._read_cups_current_options(printer_name),
                )
            )
        return records

    def _list_cups_printers(self) -> list[str]:
        stdout = self._run_cups_command(["lpstat", "-p"])
        if stdout is None:
            return []
        printer_names: list[str] = []
        seen: set[str] = set()
        for line in stdout.splitlines():
            tokens = line.split()
            if len(tokens) < 2 or tokens[0] != "printer":
                continue
            name = tokens[1].strip()
            if name and name not in seen:
                seen.add(name)
                printer_names.append(name)
        return printer_names

    def _read_cups_current_options(self, printer_name: str) -> dict[str, str]:
        """读 `lpoptions -p <printer>`（不带 -l）的当前默认选项。"""
        stdout = self._run_cups_command(["lpoptions", "-p", printer_name])
        if stdout is None:
            return {}
        return self._parse_lpoptions_pairs(stdout)

    def _parse_lpoptions_pairs(self, text: str) -> dict[str, str]:
        """解析 lpoptions 输出里的 k=v 片段；多行合并，无法解析的行与裸 token 忽略。"""
        options: dict[str, str] = {}
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            try:
                tokens = shlex.split(stripped)
            except ValueError:
                logger.warning("batch_printing_lpoptions_parse_failed", extra={"line": stripped})
                continue
            for token in tokens:
                key, separator, value = token.partition("=")
                key = key.strip()
                if not separator or not key:
                    continue
                options[key] = value.strip()
        return options

    def _run_cups_command(self, command: list[str]) -> str | None:
        """执行 CUPS 命令返回 stdout；命令缺失、超时或非零退出返回 None。"""
        try:
            result = subprocess.run(command, capture_output=True, text=True, check=False, timeout=_CUPS_COMMAND_TIMEOUT)
        except (OSError, subprocess.SubprocessError):
            logger.warning("batch_printing_cups_command_failed", extra={"command": command}, exc_info=True)
            return None
        if result.returncode != 0:
            logger.warning(
                "batch_printing_cups_command_nonzero",
                extra={"command": command, "returncode": result.returncode},
            )
            return None
        return result.stdout

    def _extract_printer_name(self, plist_path: Path) -> str:
        name = plist_path.name
        if not name.startswith(_PRESET_FILENAME_PREFIX) or not name.endswith(_PRESET_FILENAME_SUFFIX):
            return ""
        token = name.removeprefix(_PRESET_FILENAME_PREFIX).removesuffix(_PRESET_FILENAME_SUFFIX)
        return token.strip()

    def _load_plist(self, plist_path: Path) -> Any | None:
        try:
            with plist_path.open("rb") as fp:
                return plistlib.load(fp)
        except Exception:
            logger.exception("batch_printing_plist_parse_failed", extra={"path": str(plist_path)})
            return None

    def _collect_preset_records(self, payload: Any, printer_name: str) -> list[PresetRecord]:
        records: list[PresetRecord] = []
        self._walk_preset_nodes(payload, printer_name=printer_name, records=records)

        dedup: dict[tuple[str, str], PresetRecord] = {}
        for item in records:
            key = (item.printer_name, item.preset_name)
            dedup[key] = item
        return list(dedup.values())

    def _walk_preset_nodes(self, node: Any, *, printer_name: str, records: list[PresetRecord]) -> None:
        if isinstance(node, dict):
            self._append_legacy_preset_record(node, printer_name=printer_name, records=records)
            self._append_modern_preset_records(node, printer_name=printer_name, records=records)
            for child in node.values():
                self._walk_preset_nodes(child, printer_name=printer_name, records=records)
            return

        if isinstance(node, list):
            for item in node:
                self._walk_preset_nodes(item, printer_name=printer_name, records=records)

    def _append_legacy_preset_record(
        self,
        node: dict[str, Any],
        *,
        printer_name: str,
        records: list[PresetRecord],
    ) -> None:
        preset_name = node.get("PMPresetName")
        print_settings = node.get("PMPrintSettings")
        if isinstance(preset_name, str) and isinstance(print_settings, dict):
            self._append_record(
                printer_name=printer_name,
                preset_name=preset_name,
                raw_settings=print_settings,
                records=records,
            )

    def _append_modern_preset_records(
        self,
        node: dict[str, Any],
        *,
        printer_name: str,
        records: list[PresetRecord],
    ) -> None:
        for key, value in node.items():
            if not isinstance(key, str) or not isinstance(value, dict):
                continue
            if key.startswith(_PRESET_METADATA_PREFIX):
                continue

            raw_settings = value.get(_PRESET_SETTINGS_KEY)
            if not isinstance(raw_settings, dict):
                continue

            preset_id = value.get(_PRESET_ID_KEY)
            preset_name = preset_id if isinstance(preset_id, str) and preset_id.strip() else key
            self._append_record(
                printer_name=printer_name,
                preset_name=preset_name,
                raw_settings=raw_settings,
                records=records,
            )

    def _append_record(
        self,
        *,
        printer_name: str,
        preset_name: str,
        raw_settings: dict[str, Any],
        records: list[PresetRecord],
    ) -> None:
        normalized_name = (preset_name or "").strip()
        if not normalized_name:
            return

        records.append(
            PresetRecord(
                printer_name=printer_name,
                preset_name=normalized_name,
                raw_settings=raw_settings,
            )
        )

    def _read_supported_options(self, printer_name: str) -> set[str]:  # pragma: no cover
        command = ["lpoptions", "-p", printer_name, "-l"]
        try:
            result = subprocess.run(command, capture_output=True, text=True, check=False, timeout=30)
        except (OSError, subprocess.SubprocessError):
            logger.warning("batch_printing_lpoptions_failed", extra={"printer_name": printer_name}, exc_info=True)
            return set()
        if result.returncode != 0:
            logger.warning(
                "batch_printing_lpoptions_nonzero",
                extra={"printer_name": printer_name, "returncode": result.returncode},
            )
            return set()

        option_names: set[str] = set()
        for line in result.stdout.splitlines():
            line = line.strip()
            if not line or ":" not in line:
                continue
            name = line.split(":", 1)[0].strip()
            if not name:
                continue
            option_names.add(name)

        return option_names

    def _extract_executable_options(
        self, raw_settings: dict[str, Any], supported_option_names: set[str]
    ) -> dict[str, str]:
        executable: dict[str, str] = {}
        allowed = supported_option_names | _FALLBACK_EXECUTABLE_OPTIONS
        for key, value in raw_settings.items():
            normalized = str(key).strip()
            if not normalized or normalized not in allowed:
                continue
            value_text = self._normalize_option_value(value)
            if value_text:
                executable[normalized] = value_text
        return executable

    def _normalize_option_value(self, value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, (int, float)):
            return str(value)
        if isinstance(value, bytes):
            try:
                return value.decode("utf-8", errors="ignore").strip()
            except Exception:
                return ""
        text = str(value).strip()
        text = re.sub(r"\s+", " ", text)
        return text
